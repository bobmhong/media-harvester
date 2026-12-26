"""Scan telemetry. The reporter thread never touches SQLite or source files."""

import json
import logging
import os
import sys
import threading
import time
from collections import deque
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .catalog import now
from .platforms import scan_locked

MAX_BYTES = 5 * 1024 * 1024
BACKUPS = 3
INTERVAL = 5


def log_path(database):
    return Path(str(Path(database).expanduser().resolve()) + ".scan.log")


class PrivateLog(RotatingFileHandler):
    def _open(self):
        def opener(path, flags):
            return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)

        return open(self.baseFilename, "a", encoding="utf-8", opener=opener)

    def handleError(self, record):
        if not getattr(self, "warned", False):
            self.warned = True
            print(f"Cannot write scan log: {sys.exc_info()[1]}", file=sys.stderr)


def _tail(path):
    """Read small blocks from the end so a monitor poll needn't load the entire log."""
    try:
        with path.open("rb") as stream:
            pos = stream.seek(0, os.SEEK_END)
            carry = b""
            while pos:
                length = min(pos, 65536)
                pos -= length
                stream.seek(pos)
                lines = (stream.read(length) + carry).split(b"\n")
                carry = lines[0]
                yield from reversed(lines[1:])
            if carry:
                yield carry
    except FileNotFoundError:
        return


def recent(database, limit, source=None, errors=False):
    """Read newest events first, including rotated logs and ignoring torn records."""
    path = log_path(database)
    found = 0
    for index in range(BACKUPS + 1):
        for line in _tail(Path(f"{path}.{index}") if index else path):
            if not line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict) or (source and event.get("source") != source):
                continue
            if errors and event.get("event") not in ("error", "failed", "warning"):
                continue
            yield event
            found += 1
            if found >= limit:
                return


def rates(done, rate, total):
    return {
        "items_per_minute": round(rate * 60, 2),
        "eta_seconds": round((total - done) / rate) if total and total > done and rate else None,
    }


def duration(seconds):
    if seconds is None:
        return "unknown"
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}"


def describe(data, *, detail=False):
    total = f"/{data['total']:,}" if data["total"] is not None else ""
    pieces = [
        f"{data['source']} #{data['scan_id']} {data['state']}",
        f"{data['processed']:,}{total} items",
    ]
    if "committed" in data and data["committed"] != data["processed"]:
        pieces.append(f"{data['committed']:,} committed")
    if data["elapsed_seconds"] is not None:
        pieces.extend(
            [f"{data['items_per_minute']:,.1f}/min", f"{duration(data['elapsed_seconds'])} elapsed"]
        )
    if data["state"] == "running":
        pieces.append(f"ETA {duration(data['eta_seconds'])}")
    if data.get("stage"):
        pieces.append(data["stage"])
    if data.get("current_file"):
        pieces.append(json.dumps(data["current_file"], ensure_ascii=False))
    line = " | ".join(pieces)
    if "bytes_hashed" in data:
        line += (
            f" | {data['bytes_hashed'] / 2**20:,.1f} MiB hashed"
            f" | {data['bytes_per_second'] / 2**20:.2f} MiB/s"
            f" | {data['counts']['errors']} errors"
        )
        if detail:
            line += "\n" + "  ".join(f"{k}={v:.2f}s" for k, v in data["stage_seconds"].items())
            line += "\n" + "  ".join(
                f"{k}={v:,}" for k, v in data["counts"].items() if v or k in ("hashed", "reused")
            )
    else:
        line += (
            f" | saved checkpoints only | {data['local_files']:,} local"
            f" | {data['local_bytes'] / 2**20:,.1f} MiB cataloged | {data['remote']:,} remote"
        )
        if data["errors"] is not None:
            line += f" | {data['errors']} errors"
    return line


class Reporter:
    def __init__(self, database, source, counts, progress):
        self.path = log_path(database)
        self.source, self.counts, self.progress = source, counts, progress
        self.scan_id = self.total = self.current_file = None
        self.processed = self.bytes_hashed = self.committed = 0
        self.recent_items = deque(maxlen=101)
        self.started = now()
        self.start = self.since = time.monotonic()
        self.stage = "setup"
        self.seconds = {}
        self.guard = threading.Lock()
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self._heartbeat, daemon=True)

    def __enter__(self):
        try:
            self.handler = PrivateLog(self.path, maxBytes=MAX_BYTES, backupCount=BACKUPS)
        except OSError as exc:
            print(f"Cannot create scan log: {exc}", file=sys.stderr)
            self.handler = logging.NullHandler()
        self.worker.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop.set()
        self.worker.join()
        try:
            if exc is not None:
                state = "interrupted" if isinstance(exc, KeyboardInterrupt) else "failed"
                self.publish(state, message=str(exc))
            else:
                self.current_file = None
                self.final = self.publish("partial" if self.counts["errors"] else "complete")
        finally:
            self.handler.close()

    def switch(self, stage):
        with self.guard:
            t = time.monotonic()
            self.seconds[self.stage] = self.seconds.get(self.stage, 0) + t - self.since
            self.since, self.stage = t, stage

    def advance(self):
        with self.guard:
            self.processed += 1
            self.recent_items.append(time.monotonic())

    def snapshot(self, state="running"):
        with self.guard:
            t = time.monotonic()
            seconds = self.seconds.copy()
            seconds[self.stage] = seconds.get(self.stage, 0) + t - self.since
            elapsed = t - self.start
            done, size, total = self.processed, self.bytes_hashed, self.total
            # A fast stretch of cache hits should not skew the ETA for the rest of a resumed scan.
            window = elapsed - seconds.get("counting", 0)
            rate = done / window if window > 0 else 0
            if len(self.recent_items) == self.recent_items.maxlen and t > self.recent_items[0]:
                rate = 100 / (t - self.recent_items[0])
            speed = rates(done, rate, total)
            if state != "running":
                speed["eta_seconds"] = None
            return {
                "source": self.source,
                "scan_id": self.scan_id,
                "started": self.started,
                "state": state,
                "processed": done,
                "committed": self.committed,
                "total": total,
                "elapsed_seconds": round(elapsed, 3),
                **speed,
                "bytes_hashed": size,
                "bytes_per_second": round(size / elapsed, 2) if elapsed else 0,
                "stage": self.stage if state == "running" else None,
                "current_file": self.current_file,
                "stage_seconds": {k: round(v, 4) for k, v in seconds.items()},
                "counts": self.counts.copy(),
            }

    def publish(self, event, **extra):
        state = event if event in ("interrupted", "failed", "complete", "partial") else "running"
        record = {"time": now(), "event": event, **self.snapshot(state), **extra}
        message = json.dumps(record, separators=(",", ":"))
        self.handler.handle(logging.LogRecord("scan", logging.INFO, __file__, 0, message, (), None))
        if self.progress and event in ("start", "progress", "complete", "partial", "interrupted"):
            print(describe(record, detail=state != "running"), file=sys.stderr, flush=True)
        return record

    def _heartbeat(self):
        while not self.stop.wait(INTERVAL):
            self.publish("progress")


def status(db, source=None, total=None):
    """Combine the latest scan row with its last sampled event or legacy checkpoints."""
    database = Path(db.execute("PRAGMA database_list").fetchone()["file"])
    row = db.execute(
        """
        SELECT sc.*, s.name, s.type, sc.id=(SELECT max(id) FROM scans) latest
        FROM scans sc JOIN sources s ON s.id=sc.source_id
        WHERE (? IS NULL OR s.name=?) ORDER BY sc.id DESC LIMIT 1""",
        (source, source),
    ).fetchone()
    if row is None:
        raise ValueError(f"No scan found for {source}" if source else "No scans found")
    finished = row["finished"]
    if finished:
        state = "partial" if row["errors"] else "complete"
    else:
        state = "running" if row["latest"] and scan_locked(database) else "incomplete"

    for event in recent(database, 16, row["name"]):
        if event.get("scan_id") != row["id"] or event.get("started") != row["started"]:
            continue
        if not finished and event.get("state") in ("failed", "interrupted"):
            return event
        if state == event.get("state"):
            if total is not None and state == "running":
                event["total"] = total
                event.update(rates(event["processed"], event["items_per_minute"] / 60, total))
            return event
        break

    files, size = db.execute(
        """
        SELECT count(*), coalesce(sum(a.size),0) FROM locations l
        JOIN assets a ON a.id=l.asset_id WHERE l.source_id=? AND l.scan_id=? AND l.present""",
        (row["source_id"], row["id"]),
    ).fetchone()
    photos, remote = db.execute(
        """
        SELECT count(*), coalesce(sum(status IN ('placeholder','cloud-only')),0)
        FROM photos WHERE source_id=? AND scan_id=?""",
        (row["source_id"], row["id"]),
    ).fetchone()
    elapsed = max(
        0,
        (
            datetime.fromisoformat(finished or now()) - datetime.fromisoformat(row["started"])
        ).total_seconds(),
    )
    done = photos if row["type"] == "photos" else files + remote
    if state == "incomplete":
        elapsed = None
    return {
        "source": row["name"],
        "scan_id": row["id"],
        "started": row["started"],
        "state": state,
        "processed": done,
        "total": total,
        "elapsed_seconds": elapsed,
        "local_files": files,
        "local_bytes": size,
        "remote": remote,
        "errors": row["errors"] if finished else None,
        **(
            rates(done, done / elapsed if elapsed else 0, total if state == "running" else None)
            if elapsed is not None
            else {"items_per_minute": None, "eta_seconds": None}
        ),
    }
