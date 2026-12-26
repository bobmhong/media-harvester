"""Loopback-only read interface. Never serve a path supplied by a browser."""

import json
import logging
import os
import re
import sqlite3
import threading
import webbrowser
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from . import catalog, media, monitor, query, wsl
from .scan import fingerprint, open_regular

STATIC = Path(__file__).parent / "static"
PREVIEWS = threading.BoundedSemaphore(2)


def preview(db, asset_id):
    for loc in db.execute(
        """
            SELECT root,path,size,mtime_ns,ctime_ns,file_id FROM locations l
            JOIN sources s ON s.id=l.source_id JOIN assets a ON a.id=l.asset_id
            WHERE l.asset_id=? AND l.present AND a.kind='image'""",
        (asset_id,),
    ):
        root = Path(loc["root"])
        path = root / loc["path"]
        expected = tuple(loc)[2:]
        try:
            if (
                not path.resolve(strict=True).is_relative_to(root)
                or fingerprint(path.lstat()) != expected
            ):
                continue
            if wsl.windows_mount(path) and not wsl.local(path):
                continue
            with open_regular(path) as stream:
                if fingerprint(os.fstat(stream.fileno())) != expected:
                    continue
                result = media.thumbnail(stream)
                if fingerprint(os.fstat(stream.fileno())) == expected and result:
                    return result
        except Exception:
            logging.getLogger(__name__).debug("Preview unavailable", exc_info=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body=b"", mime="text/plain", status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; object-src 'none'"
        )
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            self.route()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (ValueError, OverflowError):
            self.reply(status=400)
        except (OSError, sqlite3.Error):
            self.reply(status=503)

    def route(self):
        port = self.server.server_port
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return self.reply(status=403)
        if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            return self.reply(status=403)
        url = urlsplit(self.path)
        static = {
            "/": ("index.html", "text/html"),
            "/app.js": ("app.js", "text/javascript"),
            "/style.css": ("style.css", "text/css"),
        }
        if url.path in static:
            name, mime = static[url.path]
            return self.reply((STATIC / name).read_bytes(), mime + "; charset=utf-8")
        with closing(catalog.connect(self.server.catalog_path)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            if match := re.fullmatch(r"/preview/([0-9]+)", url.path):
                with PREVIEWS:
                    data = preview(db, int(match[1]))
                return self.reply(data, "image/jpeg") if data else self.reply(status=404)
            if url.path == "/api/stats":
                result = dict(query.stats(db), images=bool(media.Image))
            elif url.path == "/api/status":
                result = None
                if db.execute("SELECT 1 FROM scans LIMIT 1").fetchone():
                    result = monitor.status(db)
                    for key in ("path", "message", "exception", "root"):
                        result.pop(key, None)
            elif url.path == "/api/items":
                filters = dict(parse_qsl(url.query))
                page = int(filters.get("page", 0))
                args = {k: filters[k] for k in ("view", "source", "kind", "q") if k in filters}
                rows = list(query.listing(db, **args, limit=37, offset=36 * page))
                result = {"items": rows[:36], "more": len(rows) > 36}
            else:
                return self.reply(status=404)
            self.reply(json.dumps(result).encode(), "application/json")


def server(path, port=0):
    http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    http.catalog_path = path
    return http


def serve(path, port, auto_open):
    with server(path, port) as http:
        url = f"http://127.0.0.1:{http.server_port}/"
        print(f"Media Harvester at {url} (Ctrl+C to stop)", flush=True)
        if auto_open:
            webbrowser.open(url)
        http.serve_forever()
