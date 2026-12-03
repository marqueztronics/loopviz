"""Serve the browser-only build (web/dist-pages) locally the way GitHub Pages does: under
/loopviz/, as plain static files. Python's standard library only.

Usage: python scripts/serve_pages.py [port]     then open http://127.0.0.1:8770/loopviz/
"""

from __future__ import annotations

import functools
import http.server
import sys
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "web" / "dist-pages"
PREFIX = "/loopviz/"


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - http.server's naming
        if not self.path.startswith(PREFIX):
            self.send_response(302)
            self.send_header("Location", PREFIX)
            self.end_headers()
            return
        self.path = "/" + self.path[len(PREFIX):]
        super().do_GET()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8770
    if not (SITE / "index.html").exists():
        sys.exit("web/dist-pages is not built: run `npm run build:pages` in web/")
    Handler.extensions_map[".mjs"] = "text/javascript"
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Handler, directory=str(SITE)))
    print(f"loopviz web build on http://127.0.0.1:{port}{PREFIX}  (Ctrl+C to stop)", flush=True)
    srv.serve_forever()
