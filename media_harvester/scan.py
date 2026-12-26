"""Incremental scanner with recoverable batches and conservative reconciliation."""

import hashlib
import json
import os
import stat
import sys
from pathlib import Path

from . import media, photos, wsl
from .catalog import now
from .monitor import Reporter
from .platforms import placeholder, scan_lock


def fingerprint(st):
    return (st.st_size, st.st_mtime_ns, st.st_ctime_ns, f"{st.st_dev}:{st.st_ino}")


def matches_handle(stream, expected):
    actual = fingerprint(os.fstat(stream.fileno()))
    # Windows file handles may report an unset creation time even when lstat has it.
    # Keep ctime for path-to-path checks and cache invalidation.
    if os.name == "nt":
        return actual[:2] == expected[:2] and actual[3] == expected[3]
    return actual == expected


def open_regular(path):
    if path.is_symlink() or placeholder(path.lstat()):
        raise OSError("Symlink or cloud placeholder")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags | getattr(os, "O_BINARY", 0))
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError("Not a regular file")
    return os.fdopen(fd, "rb")


def identify(db, path, kind, signature, verify, report):
    with open_regular(path) as stream:
        if not matches_handle(stream, signature):
            raise OSError("File replaced before reading")
        digest = hashlib.sha256()
        while True:
            report.switch("reading")
            block = stream.read(1024 * 1024)
            if not block:
                break
            report.switch("hashing")
            digest.update(block)
            report.bytes_hashed += len(block)
        report.switch("catalog")
        sha = digest.hexdigest()
        row = db.execute("SELECT id, width, height FROM assets WHERE sha256=?", (sha,)).fetchone()
        if row is None or verify:
            report.switch("metadata")
            info = media.inspect_media(stream, kind, report)
        report.switch("file_checks")
        if (
            not matches_handle(stream, signature)
            or fingerprint(path.lstat()) != signature
        ):
            raise OSError("File changed during scan")
    report.switch("catalog")
    if row is not None and not verify:
        return row
    values = [
        info.get(k) for k in ("format", "width", "height", "captured", "duration", "dhash", "color")
    ]
    if row is None:
        db.execute(
            """INSERT INTO assets(sha256, size, kind, first_seen, format, width,
                      height, captured, duration, dhash, color) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (sha, signature[0], kind, now(), *values),
        )
    elif info:
        db.execute(
            """UPDATE assets SET format=?, width=?, height=?, captured=?, duration=?,
                      dhash=?, color=? WHERE sha256=?""",
            (*values, sha),
        )
    return db.execute("SELECT id, width, height FROM assets WHERE sha256=?", (sha,)).fetchone()


def folder_entries(root, on_error, limit=0):
    if wsl.windows_mount(root):
        yield from wsl.entries(root, limit)
        return
    pending = [root]
    seen = 0
    while pending:
        base = pending.pop()
        try:
            with os.scandir(base) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    try:
                        if entry.name.startswith(".") or entry.is_symlink():
                            continue
                        st = entry.stat(follow_symlinks=False)
                        if stat.S_ISDIR(st.st_mode):
                            if (
                                path.suffix.lower() == ".photoslibrary"
                                or getattr(st, "st_reparse_tag", 0) == 0xA0000003
                            ):
                                continue
                            if placeholder(st):
                                raise OSError("Directory is not fully local, skipped")
                            pending.append(path)
                        elif stat.S_ISREG(st.st_mode):
                            yield path, placeholder(st), st.st_size, st.st_mtime_ns
                            seen += 1
                            if limit and seen >= limit:
                                return
                    except (OSError, ValueError) as exc:
                        on_error(path, exc)
        except OSError as exc:
            on_error(base, exc)


def probe(root, limit):
    if limit <= 0:
        raise ValueError("Sample size must be positive")

    def fail(path, exc):
        raise exc

    result = {"root": str(root), "entries": 0, "local_media": 0, "placeholders": 0, "other": 0}
    for path, remote, _, _ in folder_entries(root, fail, limit):
        result["entries"] += 1
        if path.suffix.lower() in media.KINDS:
            result["placeholders" if remote else "local_media"] += 1
        else:
            result["other"] += 1
    return result


class Scanner:
    def __init__(self, db, root, name, verify, progress, db_path, count):
        self.db, self.root, self.name = db, root, name
        self.verify, self.count = verify, count
        self.counts = {
            "hashed": 0,
            "reused": 0,
            "missing": 0,
            "errors": 0,
            "skipped": 0,
            "photos": 0,
            "placeholders": 0,
            "cloud_only": 0,
            "referenced": 0,
            "unavailable": 0,
        }
        self.report = Reporter(db_path, name, self.counts, progress)
        self.type = "photos" if root.suffix.lower() == ".photoslibrary" else "folder"

    def error(self, path, exc):
        self.counts["errors"] += 1
        self.report.publish("error", path=str(path), message=str(exc), exception=type(exc).__name__)
        print(f"{path}: {exc}", file=sys.stderr)

    def checkpoint(self):
        self.report.advance()
        if self.report.processed % 100 == 0:
            self.report.switch("catalog")
            self.db.commit()
            self.report.committed = self.report.processed
            self.report.publish("checkpoint")
        self.report.current_file = None
        self.report.switch("discovery")

    def file(self, path, filename, kind):
        self.report.current_file = filename
        self.report.switch("file_checks")
        relative = str(path.relative_to(self.root))
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("Not a regular file")
        if placeholder(st):
            raise OSError("Dataless placeholder, skipped")
        signature = fingerprint(st)
        self.report.switch("catalog")
        old = self.db.execute(
            """
            SELECT a.id, a.width, a.height, a.size, l.mtime_ns, l.ctime_ns, l.file_id
            FROM locations l JOIN assets a ON a.id=l.asset_id
            WHERE l.source_id=? AND l.path=? AND l.present""",
            (self.sid, relative),
        ).fetchone()
        if old and not self.verify and tuple(old)[3:] == signature:
            asset = old
            self.counts["reused"] += 1
        else:
            self.report.switch("file_checks")
            asset = identify(self.db, path, kind, signature, self.verify, self.report)
            self.counts["hashed"] += 1
        labels = list(
            media.labels(filename, asset["width"] if kind == "image" else None, asset["height"])
        )
        if old and old["id"] != asset["id"]:
            self.db.execute(
                "UPDATE locations SET present=0 WHERE source_id=? AND path=? AND present",
                (self.sid, relative),
            )
        self.db.execute(
            """
            INSERT OR REPLACE INTO locations
            (source_id,path,asset_id,filename,stem,labels,mtime_ns,ctime_ns,file_id,scan_id)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                self.sid,
                relative,
                asset["id"],
                filename,
                media.normalized_stem(filename),
                json.dumps(labels),
                *signature[1:],
                self.run_id,
            ),
        )
        return relative

    def folder(self):
        if self.count:
            self.report.switch("counting")
            # Directory metadata only. Re-enumerate so stale availability flags never
            # decide which files to open. Report per-entry errors on the real pass.
            self.report.total = sum(
                path.suffix.lower() in media.KINDS
                for path, *_ in folder_entries(self.root, lambda *_: None)
            )
            self.report.publish("counted")
        self.report.switch("discovery")
        for path, remote, size, modified in folder_entries(self.root, self.error):
            kind = media.KINDS.get(path.suffix.lower())
            if not kind:
                self.counts["skipped"] += 1
                continue
            self.report.current_file = path.name
            try:
                self.folder_file(path, kind, remote, size, modified)
            except (OSError, ValueError) as exc:
                self.error(path, exc)
            self.checkpoint()

    def folder_file(self, path, kind, remote, size, modified):
        relative = str(path.relative_to(self.root))
        if remote:
            self.report.switch("catalog")
            meta = json.dumps({"path": relative, "size": size, "mtime_ns": modified})
            self.db.execute(
                "INSERT OR REPLACE INTO photos VALUES (?,?,?,?,?,?,?,?)",
                (
                    self.sid,
                    relative,
                    path.name,
                    kind,
                    "placeholder",
                    media.normalized_stem(path.name),
                    meta,
                    self.run_id,
                ),
            )
            self.db.execute(
                "UPDATE locations SET present=0 WHERE source_id=? AND path=?", (self.sid, relative)
            )
            self.counts["placeholders"] += 1
        else:
            self.file(path, path.name, kind)
            self.db.execute("DELETE FROM photos WHERE source_id=? AND uuid=?", (self.sid, relative))

    def library(self, records):
        self.report.switch("discovery")
        for photo in records:
            self.counts["photos"] += 1
            try:
                status, metadata, files = photos.describe(photo, self.root)
                filename = photo.original_filename or photo.filename or photo.uuid
                kind = "video" if photo.ismovie else "image"
                links = []
                for role, path in files:
                    label = filename if role == "original" else Path(filename).stem + path.suffix
                    relative = self.file(path, label, "video" if role == "live" else kind)
                    links.append((self.sid, photo.uuid, role, relative))
                if status != "local":
                    self.counts[status.replace("-", "_")] += 1
                self.report.switch("catalog")
                self.db.execute(
                    "INSERT OR REPLACE INTO photos VALUES (?,?,?,?,?,?,?,?)",
                    (
                        self.sid,
                        photo.uuid,
                        filename,
                        kind,
                        status,
                        media.normalized_stem(filename),
                        json.dumps(metadata, ensure_ascii=False),
                        self.run_id,
                    ),
                )
                self.db.executemany("INSERT INTO photo_files VALUES (?,?,?,?)", links)
            except (OSError, ValueError, TypeError, AttributeError) as exc:
                self.error(getattr(photo, "uuid", self.root), exc)
            self.checkpoint()

    def run(self):
        start = self.root.stat()
        if not stat.S_ISDIR(start.st_mode):
            raise ValueError(f"Expected a directory: {self.root}")
        if not self.name.strip():
            raise ValueError("Source name cannot be empty")
        for src in self.db.execute("SELECT * FROM sources"):
            other = Path(src["root"])
            if (
                wsl.windows_mount(self.root)
                and str(other).casefold() == str(self.root).casefold()
                and self.root != other
            ):
                raise ValueError(f"Use the existing Windows path spelling {other}")
            if src["name"] == self.name and other != self.root:
                raise ValueError(f"{self.name} is already assigned to {other}")
            a, b = other, self.root
            if wsl.windows_mount(self.root):
                a, b = Path(str(a).casefold()), Path(str(b).casefold())
            if src["name"] != self.name and (a.is_relative_to(b) or b.is_relative_to(a)):
                raise ValueError(f"Source overlaps {src['name']} at {other}")
        self.report.switch("catalog")
        self.db.execute(
            "INSERT OR IGNORE INTO sources(name,root,type) VALUES (?,?,?)",
            (self.name, str(self.root), self.type),
        )
        self.sid = self.db.execute("SELECT id FROM sources WHERE name=?", (self.name,)).fetchone()[0]
        self.run_id = self.db.execute(
            "INSERT INTO scans(source_id,started) VALUES (?,?)", (self.sid, self.report.started)
        ).lastrowid
        self.db.commit()
        self.report.scan_id = self.run_id
        self.report.publish("start", root=str(self.root), verify=self.verify)
        if self.type == "photos":
            self.report.switch("discovery")
            records = photos.open_library(self.root)
            if hasattr(records, "__len__"):
                self.report.total = len(records)
            self.library(records)
        else:
            self.folder()
        self.report.switch("catalog")
        if not os.path.samestat(start, self.root.stat()):
            raise OSError("Source changed while scanning")
        if not self.counts["errors"]:
            self.counts["missing"] = self.db.execute(
                """
                UPDATE locations SET present=0 WHERE source_id=? AND scan_id<>? AND present=1""",
                (self.sid, self.run_id),
            ).rowcount
            self.db.execute(
                "DELETE FROM photos WHERE source_id=? AND scan_id<>?", (self.sid, self.run_id)
            )
            self.db.execute("UPDATE sources SET last_complete=? WHERE id=?", (now(), self.sid))
        self.db.execute(
            "UPDATE scans SET finished=?, errors=? WHERE id=?",
            (now(), self.counts["errors"], self.run_id),
        )
        self.db.commit()
        self.report.committed = self.report.processed


def scan(db, root, name=None, verify=False, progress=False, *, count=False):
    root = Path(root).expanduser().resolve(strict=True)
    db_path = Path(db.execute("PRAGMA database_list").fetchone()["file"])
    if db_path.is_relative_to(root):
        raise ValueError("Keep the catalog outside scanned sources")
    with scan_lock(db_path):
        scanner = Scanner(
            db, root, name if name is not None else root.name, verify, progress, db_path, count
        )
        with scanner.report, db:
            scanner.run()
        return dict(
            source=scanner.name, type=scanner.type, **scanner.counts, metrics=scanner.report.final
        )
