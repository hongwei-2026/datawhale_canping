from __future__ import annotations

import argparse
import functools
import mimetypes
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .db import ROOT

WEB_DIR = ROOT / "web"
STANDARDS_DIR = ROOT / "data" / "standards"


class StandardsHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, web_dir: Path, standards_dir: Path, **kwargs):
        self.web_dir = web_dir
        self.standards_dir = standards_dir
        super().__init__(*args, directory=str(web_dir), **kwargs)

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/data/standards/"):
            name = self.path[len("/data/standards/") :].split("?", 1)[0]
            # prevent path traversal
            target = (self.standards_dir / name).resolve()
            if not str(target).startswith(str(self.standards_dir.resolve())) or not target.is_file():
                self.send_error(404, "Not Found")
                return
            data = target.read_bytes()
            ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path in ("/", "/index.html"):
            self.path = "/index.html"
        return super().do_GET()

    def log_message(self, fmt: str, *args) -> None:
        print(f"[web] {self.address_string()} - {fmt % args}")


def serve(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    if not WEB_DIR.exists():
        raise FileNotFoundError(f"缺少 web 目录: {WEB_DIR}")
    handler = functools.partial(
        StandardsHandler,
        web_dir=WEB_DIR,
        standards_dir=STANDARDS_DIR,
    )
    server = ThreadingHTTPServer((host, port), handler)
    url = f"http://{host}:{port}/"
    print(f"标准浏览站点已启动: {url}")
    print("按 Ctrl+C 停止")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动工程认证标准浏览网站")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    serve(host=args.host, port=args.port, open_browser=not args.no_browser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
