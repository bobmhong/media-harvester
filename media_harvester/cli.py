"""Command line interface."""

import argparse
import json
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

from . import catalog, media, monitor, query
from .platforms import icloud_folder
from .scan import probe, scan


def positive(value):
    n = int(value)
    if n <= 0:
        raise argparse.ArgumentTypeError("Expected a positive integer")
    return n


def parser():
    cli = argparse.ArgumentParser(
        prog="media-harvester", description="Inventory media without changing originals."
    )
    cli.add_argument("--db", type=Path, default=catalog.default_path(), help="SQLite catalog location")
    commands = cli.add_subparsers(dest="cmd", required=True)
    scan_cmd = commands.add_parser("scan", help="Index or refresh a source")
    sample = commands.add_parser(
        "probe", help="Count local files and placeholders without reading media"
    )
    sample.add_argument("--limit", type=int, default=10)
    for command in (sample, scan_cmd):
        target = command.add_mutually_exclusive_group(required=True)
        target.add_argument("path", nargs="?", type=Path, help="Folder or Mac .photoslibrary package")
        target.add_argument(
            "--icloud", action="store_true", help="Find the Windows iCloud Photos folder"
        )
    scan_cmd.add_argument("--name", help="Stable source name, defaults to the folder name")
    scan_cmd.add_argument(
        "--verify", action="store_true", help="Rehash and refresh metadata even for unchanged files"
    )
    scan_cmd.add_argument("--no-count", action="store_true", help="Skip folder counting and ETA")
    status = commands.add_parser("status", help="Show the latest scan and stage timings")
    status.add_argument(
        "--watch",
        nargs="?",
        type=positive,
        const=5,
        metavar="SECONDS",
        help="Repeat while scanning (default interval 5 seconds)",
    )
    status.add_argument("--json", action="store_true", help="Print a JSON object per update")
    status.add_argument("--total", type=positive, help="Override item count for a running scan ETA")
    logs = commands.add_parser("logs", help="Read recent scan events as JSON Lines")
    for command in (status, logs):
        command.add_argument("--source", help="Restrict to a named source")
    logs.add_argument("--errors", action="store_true", help="Only errors, warnings and failures")
    logs.add_argument("--limit", type=positive, default=20, help="Latest N events, default 20")
    commands.add_parser("stats", help="Show source status, copy counts and sizes")
    ls = commands.add_parser("list", help="Search and export catalog records")
    ls.add_argument("view", choices=query.VIEWS, nargs="?", default="all")
    ls.add_argument("--source", default="")
    ls.add_argument("--kind", choices=media.EXTENSIONS, default="")
    ls.add_argument("--search", default="", dest="q")
    ls.add_argument("--limit", type=int, default=-1)
    ls.add_argument("--offset", type=int, default=0)
    ls.add_argument("--jsonl", action="store_true", help="One JSON object per record")
    tag = commands.add_parser("tag", help="Label an asset by SHA-256 prefix")
    tag.add_argument("prefix")
    tag.add_argument("label")
    tag.add_argument("--remove", action="store_true")
    serve = commands.add_parser("serve", help="Open a read-only browser on 127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--no-open", action="store_true")
    return cli


def show(item):
    if "left" in item:
        print("Possible match — " + ", ".join(item["reasons"]))
        show(item["left"])
        show(item["right"])
    elif "status" in item:
        print(item["source"], item["status"], item["filename"], item["uuid"], sep="\t")
    else:
        print(
            item["sha256"][:12],
            item["kind"],
            f"{item['size']:,} B",
            f"{item['copies']} copies",
            ", ".join(item["tags"]),
            sep="\t",
        )
        for loc in item["locations"]:
            missing = "" if loc["present"] else " (missing)"
            print(f"  {loc['source']}  {Path(loc['root']) / loc['path']}{missing}")


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.cmd in ("scan", "probe"):
            path = (icloud_folder() if args.icloud else args.path).expanduser().resolve(strict=True)
            if args.cmd == "probe":
                print(json.dumps(probe(path, args.limit), indent=2))
                return 0
            if args.db.expanduser().resolve().is_relative_to(path):
                raise ValueError("Keep the catalog outside scanned sources")
        if args.cmd == "logs":
            events = list(monitor.recent(args.db, args.limit, args.source, args.errors))
            if not events:
                print(f"No matching events in {monitor.log_path(args.db)}", file=sys.stderr)
            for event in reversed(events):
                print(json.dumps(event))
            return 0
        with closing(
            catalog.connect(args.db, create=args.cmd == "scan", readonly=args.cmd == "status")
        ) as db:
            if args.cmd == "status":
                while True:
                    with db:
                        db.execute("BEGIN")
                        report = monitor.status(db, args.source, args.total)
                    print(
                        json.dumps(report) if args.json else monitor.describe(report, detail=True),
                        flush=True,
                    )
                    if not args.watch or report["state"] != "running":
                        return 0
                    time.sleep(args.watch)
            if args.cmd == "scan":
                if not media.Image:
                    print("Install the images extra for visual matching and previews.", file=sys.stderr)
                result = scan(
                    db,
                    path,
                    args.name or ("iCloud" if args.icloud else None),
                    args.verify,
                    progress=True,
                    count=not args.no_count,
                )
                print(json.dumps(result, indent=2))
                return int(bool(result["errors"]))
            if args.cmd == "stats":
                print(json.dumps(query.stats(db), indent=2, ensure_ascii=False))
            if args.cmd == "list":
                for item in query.listing(
                    db, args.view, args.q, args.source, args.kind, args.limit, args.offset
                ):
                    if args.jsonl:
                        print(json.dumps(item))
                    else:
                        show(item)
            if args.cmd == "tag":
                show(query.tag(db, args.prefix, args.label, args.remove))
            if args.cmd == "serve":
                from .web import serve

                serve(args.db, args.port, not args.no_open)
        return 0
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError, sqlite3.Error, OverflowError) as exc:
        print(f"media-harvester: {exc}", file=sys.stderr)
        return 1
