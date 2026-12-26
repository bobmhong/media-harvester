import hashlib
import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from media_harvester import catalog, cli, media, platforms, query, web, wsl
from media_harvester.scan import fingerprint, matches_handle, probe, scan


class Library(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.dbfile = self.root / "catalog with spaces.sqlite"
        self.db = catalog.connect(self.dbfile, create=True)
        self.addCleanup(self.db.close)
        self.a, self.b = self.root / "A", self.root / "B"
        self.a.mkdir()
        self.b.mkdir()

    def records(self, *args, **kwargs):
        return list(query.listing(self.db, *args, **kwargs))

    def test_identity_and_coverage(self):
        p = self.a / "IMG_0123.JPG"
        p.write_bytes(b"abc")
        (self.a / "duplicate.jpg").write_bytes(b"abc")
        (self.a / "text.txt").write_bytes(b"extra")
        (self.a / "ignored.photoslibrary").mkdir()
        (self.a / "ignored.photoslibrary" / "test.jpg").write_bytes(b"ignore")
        before = p.stat().st_mtime_ns
        scan(self.db, self.a)
        self.assertEqual(len(self.records("single")), 1)
        (asset,) = self.records("duplicates")
        self.assertEqual(asset["sha256"], hashlib.sha256(b"abc").hexdigest())
        self.assertIn("camera-name", asset["tags"])
        self.assertEqual(asset["copies"], 2)
        (self.b / "renamed.png").write_bytes(b"abc")
        (self.b / "other.flac").write_bytes(b"audio")
        scan(self.db, self.b)
        self.assertEqual(query.stats(self.db)["repeat_bytes"], 6)
        self.assertEqual(self.records("single")[0]["kind"], "audio")
        (asset,) = self.records(source="B", q="img_", kind="image")
        self.assertEqual(asset["copies"], 3)
        self.assertEqual(asset["source_count"], 2)
        self.assertEqual(p.stat().st_mtime_ns, before)
        self.assertEqual(p.read_bytes(), b"abc")

    def test_incremental_verify_missing_and_restore(self):
        p = self.a / "file.mp4"
        p.write_bytes(b"abc")
        scan(self.db, self.a)
        with patch("media_harvester.scan.open_regular", side_effect=AssertionError):
            self.assertEqual(scan(self.db, self.a)["reused"], 1)
        self.assertEqual(scan(self.db, self.a, verify=True)["hashed"], 1)
        sha = self.records()[0]["sha256"]
        query.tag(self.db, sha[:12], "save")
        p.unlink()
        self.assertEqual(scan(self.db, self.a)["missing"], 1)
        self.assertFalse(self.records())
        self.assertEqual(self.records("missing")[0]["copies"], 0)
        p.write_bytes(b"abc")
        scan(self.db, self.a)
        self.assertEqual(self.records(q="save")[0]["sha256"], sha)
        query.tag(self.db, sha[:8], "save", remove=True)
        self.assertFalse(self.records(q="save"))
        p.write_bytes(b"changed")
        self.assertEqual(scan(self.db, self.a)["hashed"], 1)
        self.assertNotEqual(self.records()[0]["sha256"], sha)
        self.assertEqual(self.records("missing")[0]["sha256"], sha)

    def test_interrupted_scan_and_resume(self):
        def interrupted(*args):
            for i in range(101):
                yield self.a / f"image{i}.jpg", True, 10, 0
            raise KeyboardInterrupt

        with (
            patch("media_harvester.scan.folder_entries", interrupted),
            self.assertRaises(KeyboardInterrupt),
        ):
            scan(self.db, self.a)
        self.assertIsNone(query.stats(self.db)["sources"][0]["finished"])
        self.assertEqual(len(self.records("remote")), 100)
        scan(self.db, self.a)
        self.assertFalse(self.records("remote"))
        self.assertTrue(query.stats(self.db)["sources"][0]["finished"])

    def test_partial_scan_and_offline_drive(self):
        (self.a / "previous.jpg").write_bytes(b"previous")
        scan(self.db, self.a)
        (self.a / "previous.jpg").unlink()
        (self.a / "new.jpg").write_bytes(b"new")
        with (
            patch("media_harvester.scan.open_regular", side_effect=PermissionError("denied")),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(scan(self.db, self.a)["errors"], 1)
        self.assertEqual(len(self.records(q="previous")), 1)
        self.a.rename(self.root / "offline")
        with self.assertRaises(FileNotFoundError):
            scan(self.db, self.a)
        self.assertFalse(query.stats(self.db)["sources"][0]["online"])
        self.assertEqual(len(self.records()), 1)

    def test_safety(self):
        if os.name != "nt":
            (self.a / "link.jpg").symlink_to(self.b / "target.jpg")
            (self.b / "target.jpg").write_bytes(b"outside")
        scan(self.db, self.a)
        self.assertFalse(self.records())
        with self.assertRaises(ValueError):
            scan(self.db, self.b, "A")
        nested = self.a / "nested"
        nested.mkdir()
        with self.assertRaises(ValueError):
            scan(self.db, nested)
        with self.assertRaises(ValueError):
            scan(self.db, self.root)
        with platforms.scan_lock(self.dbfile), self.assertRaises(ValueError):
            scan(self.db, self.a)

    def test_windows_handle_creation_time(self):
        fields = dict(st_size=15, st_mtime_ns=123, st_ctime_ns=456, st_dev=1, st_ino=42)
        expected = fingerprint(SimpleNamespace(**fields))
        handle = SimpleNamespace(**(fields | {"st_ctime_ns": -11644473600000000000}))
        with patch("media_harvester.scan.os.name", "nt"), patch("os.fstat", return_value=handle):
            stream = SimpleNamespace(fileno=lambda: 5)
            self.assertTrue(matches_handle(stream, expected))
            for field in ("st_size", "st_mtime_ns", "st_dev", "st_ino"):
                with patch.object(handle, field, 0):
                    self.assertFalse(matches_handle(stream, expected))

    def test_unstable_file(self):
        path = self.a / "photo.jpg"
        path.write_bytes(b"data")

        def change(*args):
            path.write_bytes(b"changed")
            return {}

        with patch.object(media, "inspect_media", change), redirect_stderr(io.StringIO()):
            self.assertEqual(scan(self.db, self.a)["errors"], 1)
        self.assertFalse(self.records())

    def test_normalized_filenames(self):
        for name in ("IMG_1234.jpg", "IMG_1234 (1).jpeg", "IMG_1235.jpg"):
            (self.a / name).write_bytes(name.encode())
        scan(self.db, self.a)
        self.assertEqual(len(self.records()), 3)
        (pair,) = self.records("similar")
        self.assertEqual(pair["reasons"], ["filename"])
        self.assertFalse(self.records("duplicates"))

    @unittest.skipUnless(media.Image, "Pillow not installed")
    def test_preview_and_visual_matches(self):
        image = media.Image.linear_gradient("L").rotate(90)
        image.save(self.a / "image.png")
        image.resize((90, 90)).save(self.a / "different.png")
        scan(self.db, self.a)
        (pair,) = self.records("similar")
        self.assertIn("visual distance", pair["reasons"][0])
        asset = pair["left"]
        self.assertIn("small-image", asset["tags"])
        self.assertTrue(web.preview(self.db, asset["id"]).startswith(b"\xff\xd8"))
        (self.a / asset["locations"][0]["path"]).write_bytes(b"different")
        self.assertIsNone(web.preview(self.db, asset["id"]))

    @unittest.skipUnless(
        media.Image and "HEIF" in media.Image.registered_extensions().values(),
        "HEIC support not installed",
    )
    def test_heic(self):
        media.Image.new("RGB", (80, 64), "blue").save(self.a / "photo.heic", format="HEIF")
        scan(self.db, self.a)
        (item,) = self.records()
        self.assertEqual(item["width"], 80)
        self.assertTrue(web.preview(self.db, item["id"]))

    def test_windows_metadata_only(self):
        for flag in (0x1000, 0x40000, 0x400000, 4199968):
            self.assertTrue(platforms.placeholder(SimpleNamespace(st_file_attributes=flag)))
        self.assertFalse(platforms.placeholder(SimpleNamespace(st_file_attributes=0x420)))
        row = "4199968\t5\t621355968000000000\tSub\\café.jpg"
        with (
            patch.object(wsl, "convert", return_value="C:\\A"),
            patch.object(wsl, "lines", return_value=[row]),
        ):
            self.assertEqual(list(wsl.entries(self.a)), [(self.a / "Sub" / "café.jpg", True, 5, 0)])

    def test_placeholder_to_local_and_back(self):
        path = self.a / "IMG_1234.jpg"
        (self.b / "IMG_1234 (1).jpg").write_bytes(b"local")
        scan(self.db, self.b)
        rows = [(path, True, 5, 0)]
        with (
            patch("media_harvester.scan.folder_entries", return_value=rows),
            patch("media_harvester.scan.open_regular", side_effect=AssertionError),
        ):
            self.assertEqual(probe(self.a, 10)["placeholders"], 1)
            self.assertEqual(scan(self.db, self.a)["placeholders"], 1)
        self.assertEqual(self.records("remote")[0]["status"], "placeholder")
        self.assertEqual(
            self.records("cloud-matches")[0]["reasons"], ["filename", "same reported size"]
        )
        self.assertFalse(self.records("duplicates"))
        path.write_bytes(b"local")
        scan(self.db, self.a)
        self.assertFalse(self.records("remote"))
        self.assertEqual(len(self.records("duplicates")), 1)
        with patch("media_harvester.scan.folder_entries", return_value=rows):
            scan(self.db, self.a)
        self.assertFalse(self.records("duplicates"))

    def test_photos(self):
        root = self.root / "Test.photoslibrary"
        root.mkdir()
        original = root / "UUID.jpg"
        original.write_bytes(b"photo")
        live = root / "UUID.mov"
        live.write_bytes(b"video")

        def photo(uuid, **kwargs):
            fields = {
                "uuid": uuid,
                "original_filename": uuid + ".jpg",
                "title": "Holiday",
                "date": datetime(2020, 1, 1),
                "width": 100,
                "height": 100,
                "favorite": True,
                "albums": ["Beach"],
                "keywords": ["ocean"],
                "incloud": True,
                "isreference": False,
                "ismovie": False,
                "path": None,
                "path_raw": None,
                "path_live_photo": None,
                "original_filesize": 5,
            }
            return SimpleNamespace(**(fields | kwargs))

        rows = [
            photo("1", original_filename="IMG_8888.JPG", path=original, path_live_photo=live),
            photo("2"),
            photo("3", incloud=None),
            photo("4", isreference=True),
        ]
        with patch("media_harvester.photos.open_library", return_value=rows):
            result = scan(self.db, root)
            self.assertEqual(result["errors"], 0)
            self.assertEqual(result["cloud_only"], 1)
            self.assertEqual(len(self.records("remote")), 1)
            self.assertEqual(len(self.records("inventory")), 4)
            self.assertEqual(len(self.records()), 2)
            (asset,) = self.records(q="beach", kind="image")
            self.assertIn("ocean", asset["tags"])
            self.assertIn("favorite", asset["tags"])
            self.assertEqual(asset["locations"][0]["filename"], "IMG_8888.JPG")
            rows[0].path = rows[0].path_live_photo = None
            scan(self.db, root)
            self.assertEqual(len(self.records("remote")), 2)
            self.assertFalse(self.records())

    def test_cli(self):
        (self.a / "sample.jpg").write_bytes(b"abc")
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["--db", str(self.dbfile), "scan", str(self.a)]), 0)
        self.assertEqual(json.loads(output.getvalue())["hashed"], 1)
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(cli.main(["--db", str(self.dbfile), "list", "--jsonl"]), 0)
        self.assertEqual(json.loads(output.getvalue())["copies"], 1)

    def test_http(self):
        (self.a / "photo.jpg").write_bytes(b"abc")
        scan(self.db, self.a)
        with web.server(self.dbfile) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:

                def request(path, headers=None):
                    client = HTTPConnection(*server.server_address, timeout=5)
                    client.request("GET", path, headers=headers or {})
                    response = client.getresponse()
                    data = response.read()
                    client.close()
                    return response.status, data

                self.assertEqual(request("/")[0], 200)
                summary = json.loads(request("/api/status")[1])
                self.assertEqual(summary["committed"], 1)
                self.assertEqual(summary["state"], "complete")
                self.assertNotIn("path", summary)
                self.assertEqual(request("/api/items", {"Host": "example.com"})[0], 403)
                self.assertEqual(request("/api/items?view=bad")[0], 400)
                self.assertEqual(request("/preview/../../etc/passwd")[0], 404)
                self.assertEqual(json.loads(request("/api/items")[1])["items"][0]["copies"], 1)
            finally:
                server.shutdown()
                thread.join()
