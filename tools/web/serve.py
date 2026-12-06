#!/usr/bin/env python3
"""Serve the local web build (PS2Recomp/out/web/site) on 127.0.0.1 only.

The build holds code made from the player's own disc: it must never be published or served to other machines.
Threads in the browser need SharedArrayBuffer, which needs a cross-origin isolated page, so every response carries
Cross-Origin-Opener-Policy: same-origin and Cross-Origin-Embedder-Policy: require-corp.

Usage: tools/web/serve.py [--port 8642] [--dir PS2Recomp/out/web/site] [--disc disc]

--disc DIR also offers the disc folder at /disc/ with a list at /disc-manifest.json, so the page can copy it into the
browser's storage without a folder picker (for automated testing). mc0/ and mc1/ are left out. Local only, like the rest.
"""
import argparse
import functools
import http.server
import json
import os
import urllib.parse

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


DISC = None
SKIP_TOP = {"MC0", "MC1"}


def manifest():
    out = []
    for dirpath, dirs, files in os.walk(DISC):
        rel_dir = os.path.relpath(dirpath, DISC)
        if rel_dir != "." and rel_dir.split(os.sep)[0].upper() in SKIP_TOP:
            continue
        for f in files:
            rel = os.path.normpath(os.path.join(rel_dir, f)).replace(os.sep, "/")
            out.append({"path": rel, "size": os.path.getsize(os.path.join(dirpath, f))})
    return sorted(out, key=lambda e: e["path"])


class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      ".wasm": "application/wasm", ".js": "text/javascript", ".html": "text/html"}

    def translate_path(self, path):
        p = urllib.parse.unquote(urllib.parse.urlsplit(path).path)
        if DISC and p.startswith("/disc/"):
            rel = os.path.normpath(p[len("/disc/"):])
            if rel.startswith("..") or os.path.isabs(rel) or rel.split(os.sep)[0].upper() in SKIP_TOP:
                return os.path.join(DISC, ".ps2x-not-served")
            return os.path.join(DISC, rel)
        return super().translate_path(path)

    def do_GET(self):
        if self.path.split("?")[0] == "/disc-manifest.json":
            if not DISC:
                self.send_error(404)
                return
            body = json.dumps(manifest()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def end_headers(self):
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8642)
    ap.add_argument("--dir", default=os.path.join(ROOT, "PS2Recomp", "out", "web", "site"))
    ap.add_argument("--disc", help="also offer this disc folder to the page (testing; 127.0.0.1 only)")
    a = ap.parse_args()
    global DISC
    DISC = os.path.abspath(a.disc) if a.disc else None
    handler = functools.partial(Handler, directory=a.dir)
    with http.server.ThreadingHTTPServer(("127.0.0.1", a.port), handler) as httpd:
        print(f"serving {a.dir} at http://127.0.0.1:{a.port}/ (local only)", flush=True)
        httpd.serve_forever()


if __name__ == "__main__":
    main()
