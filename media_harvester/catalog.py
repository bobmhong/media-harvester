"""The catalog stores identities separately from their observed locations."""

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_path():
    return Path(os.environ.get("MEDIA_HARVESTER_DB", "~/.media-harvester/catalog.sqlite3")).expanduser()


SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    root TEXT UNIQUE NOT NULL,
    type TEXT NOT NULL,
    last_complete TEXT
);
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources,
    started TEXT NOT NULL,
    finished TEXT,
    errors INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS source_scans ON scans(source_id, id);
CREATE TABLE IF NOT EXISTS assets (
    id INTEGER PRIMARY KEY,
    sha256 TEXT UNIQUE NOT NULL,
    size INTEGER NOT NULL,
    kind TEXT NOT NULL,
    format TEXT,
    width INTEGER,
    height INTEGER,
    captured TEXT,
    duration REAL,
    dhash TEXT,
    color INTEGER,
    first_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS locations (
    source_id INTEGER NOT NULL REFERENCES sources,
    path TEXT NOT NULL,
    asset_id INTEGER NOT NULL REFERENCES assets,
    filename TEXT NOT NULL,
    stem TEXT NOT NULL,
    labels TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    ctime_ns INTEGER NOT NULL,
    file_id TEXT NOT NULL,
    scan_id INTEGER NOT NULL REFERENCES scans,
    present INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(source_id, path, asset_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS current_path ON locations(source_id,path) WHERE present=1;
CREATE INDEX IF NOT EXISTS asset_locations ON locations(asset_id, present);
CREATE INDEX IF NOT EXISTS by_stem ON locations(stem, present);
CREATE TABLE IF NOT EXISTS photos (
    source_id INTEGER NOT NULL REFERENCES sources,
    uuid TEXT NOT NULL,
    filename TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    stem TEXT NOT NULL,
    metadata TEXT NOT NULL,
    scan_id INTEGER NOT NULL REFERENCES scans,
    PRIMARY KEY(source_id, uuid)
);
CREATE TABLE IF NOT EXISTS photo_files (
    source_id INTEGER NOT NULL,
    uuid TEXT NOT NULL,
    role TEXT NOT NULL,
    path TEXT NOT NULL,
    PRIMARY KEY(source_id, uuid, role),
    FOREIGN KEY(source_id, uuid) REFERENCES photos ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS photos_by_path ON photo_files(source_id, path);
CREATE TABLE IF NOT EXISTS tags (
    asset_id INTEGER NOT NULL REFERENCES assets,
    tag TEXT NOT NULL,
    origin TEXT NOT NULL,
    PRIMARY KEY(asset_id, tag, origin)
);
PRAGMA user_version=1;
COMMIT;
"""


def connect(path, *, create=False, readonly=False):
    path = Path(path).expanduser().resolve()
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not path.exists():
            path.touch(mode=0o600, exist_ok=False)
    if not path.is_file():
        raise ValueError(f"No catalog at {path}. Run scan first.")
    mode = "ro" if readonly else "rw"
    db = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version == 0 and create and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
    elif (
        version != 1
        or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='assets'").fetchone()
    ):
        db.close()
        raise ValueError(f"Unsupported catalog at {path}")
    return db
