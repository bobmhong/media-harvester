import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from media_harvester import catalog, cli, media, monitor
from media_harvester.scan import scan


class ScanMonitoring(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "Camera"
        self.root.mkdir()
        self.path = self.root.parent / "family.sqlite3"
        self.db = catalog.connect(self.path, create=True)
        self.addCleanup(self.db.close)
        self.log = monitor.log_path(self.path)

    def command(self, *args, code=0):
        output, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(stderr):
            result = cli.main(["--db", str(self.path), *args])
        self.assertEqual(result, code, stderr.getvalue())
        return output.getvalue(), stderr.getvalue()

    def test_counts_reuse_and_cli(self):
        (self.root / "file.mov").write_bytes(b"sample" * 1024)
        (self.root / "note.txt").write_bytes(b"not media")
        out, err = self.command("scan", str(self.root))
        result = json.loads(out)
        self.assertEqual(result["skipped"], 1)
        report = result["metrics"]
        self.assertEqual(report["total"], 1)
        self.assertEqual(report["bytes_hashed"], 6144)
        self.assertEqual(report["committed"], 1)
        self.assertIn("reading", report["stage_seconds"])
        self.assertIn("hashing", report["stage_seconds"])
        self.assertIn("metadata", report["stage_seconds"])
        self.assertAlmostEqual(
            sum(report["stage_seconds"].values()), report["elapsed_seconds"], delta=0.002
        )
        self.assertIn("complete", err)
        self.assertEqual(json.loads(self.command("status", "--json", "--watch")[0]), report)
        if os.name != "nt":
            self.assertEqual(self.log.stat().st_mode & 0o777, 0o600)
        out, _ = self.command("scan", str(self.root), "--no-count")
        second = json.loads(out)["metrics"]
        self.assertEqual(second["bytes_hashed"], 0)
        self.assertIsNone(second["total"])
        self.assertEqual(second["counts"]["reused"], 1)
        self.assertNotIn("counting", second["stage_seconds"])
        events = [json.loads(row) for row in self.command("logs", "--limit", "2")[0].splitlines()]
        self.assertEqual([r["event"] for r in events], ["start", "complete"])
        self.assertFalse(self.command("logs", "--source", "Other")[0])
        self.command("status", "--source", "Other", code=1)

    def test_live_heartbeat_during_single_file(self):
        (self.root / "frozen.mov").write_bytes(b"file contents")
        seen = threading.Event()
        original = monitor.Reporter.publish

        def publish(reporter, event, **kwargs):
            record = original(reporter, event, **kwargs)
            if event == "progress" and record["stage"] == "metadata":
                seen.set()
            return record

        def pause(*args):
            self.assertTrue(seen.wait(3))
            with closing(catalog.connect(self.path, readonly=True)) as reader:
                report = monitor.status(reader)
            self.assertEqual(report["state"], "running")
            self.assertEqual(report["stage"], "metadata")
            self.assertEqual(report["current_file"], "frozen.mov")
            self.assertEqual(report["bytes_hashed"], 13)
            self.assertEqual(report["committed"], 0)
            return {}

        with (
            patch.object(media, "inspect_media", pause),
            patch.object(monitor, "INTERVAL", 0.01),
            patch.object(monitor.Reporter, "publish", publish),
        ):
            scan(self.db, self.root, count=True)
        self.assertEqual(monitor.status(self.db)["state"], "complete")

    def test_estimate_excludes_count_and_adapts_after_reuse(self):
        with patch.object(monitor.time, "monotonic", return_value=0) as clock:
            report = monitor.Reporter(self.path, "Camera", {}, False)
            report.total = 200
            report.switch("counting")
            clock.return_value = 60
            report.switch("discovery")
            clock.return_value = 61
            report.advance()
            self.assertEqual(report.snapshot()["eta_seconds"], 199)
            for _ in range(100):
                clock.return_value += 2
                report.advance()
            snapshot = report.snapshot()
            self.assertEqual(snapshot["items_per_minute"], 30)
            self.assertEqual(snapshot["eta_seconds"], 198)
            self.assertIsNone(report.snapshot("interrupted")["eta_seconds"])

    def test_interruption_and_resume(self):
        def interrupted(*args):
            for i in range(103):
                yield self.root / f"{i}.jpg", True, 10, 0
            raise KeyboardInterrupt

        with patch("media_harvester.scan.folder_entries", interrupted):
            self.command("scan", str(self.root), "--no-count", code=130)
        status = monitor.status(self.db)
        self.assertEqual(status["state"], "interrupted")
        self.assertEqual(status["processed"], 103)
        self.assertEqual(status["committed"], 100)
        self.assertEqual(status["bytes_hashed"], 0)
        self.log.unlink()
        fallback = monitor.status(self.db)
        self.assertEqual(fallback["state"], "incomplete")
        self.assertEqual(fallback["processed"], 100)
        self.assertIsNone(fallback["elapsed_seconds"])
        scan(self.db, self.root)
        self.assertEqual(monitor.status(self.db)["state"], "complete")

    def test_file_errors_partial_and_fatal(self):
        (self.root / "hi.mov").write_bytes(b"abc")
        with patch("media_harvester.scan.open_regular", side_effect=PermissionError("no access")):
            out, _ = self.command("scan", str(self.root), code=1)
        self.assertEqual(json.loads(out)["metrics"]["state"], "partial")
        error = json.loads(self.command("logs", "--errors", "--source", "Camera")[0])
        self.assertEqual(error["message"], "no access")
        self.assertEqual(error["current_file"], "hi.mov")
        with patch("media_harvester.scan.folder_entries", side_effect=OSError("drive gone")):
            self.command("scan", str(self.root), code=1)
        self.assertEqual(monitor.status(self.db)["state"], "failed")
        last = json.loads(self.command("logs", "--errors", "--limit", "1")[0])
        self.assertEqual(last["message"], "drive gone")

    def test_rotation_and_incomplete_tail(self):
        with patch.object(monitor, "MAX_BYTES", 1000):
            for _ in range(4):
                scan(self.db, self.root)
        self.assertTrue(Path(str(self.log) + ".1").exists())
        self.assertLessEqual(len(list(self.path.parent.glob("*.scan.log.*"))), 3)
        with self.log.open("ab") as stream:
            stream.write(b'{"incomplete":')
        records = list(monitor.recent(self.path, 10))
        self.assertEqual(records[0]["event"], "complete")
        self.assertGreater(len(records), 1)
        self.assertEqual(monitor.status(self.db)["scan_id"], 4)

    def test_logging_failure_does_not_block_inventory(self):
        with patch.object(monitor, "PrivateLog", side_effect=OSError("no log space")):
            out, err = self.command("scan", str(self.root))
        self.assertEqual(json.loads(out)["metrics"]["state"], "complete")
        self.assertIn("no log space", err)
        self.assertEqual(monitor.status(self.db)["state"], "complete")
