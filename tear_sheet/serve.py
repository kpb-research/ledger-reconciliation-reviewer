"""Small loopback-only app with fixed routes, no persistence and no public mounts."""
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
from socketserver import ThreadingMixIn
from threading import BoundedSemaphore

from engine import MAX_FILE, Invalid, analyze, parse, report

ROOT = Path(__file__).resolve().parent
ROUTES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css")}
for sample in ("statement", "review", "overlap", "equity"):
    path = f"examples/{sample}.json"
    ROUTES["/"+path] = path, "application/json"


class Handler(BaseHTTPRequestHandler):
    server_version = "Local"
    sys_version = ""

    def log_message(self, *_):
        pass

    def send(self, status, body, mime="text/plain"):
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", mime+"; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
                         "style-src 'self'; connect-src 'self'; base-uri 'none'; "
                         "frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        self.send(code, b"Unsupported request.")

    def authorized(self, post=False):
        host = f"127.0.0.1:{self.server.server_port}"
        origin = self.headers.get_all("Origin", [])
        # The kit has a separate ephemeral port. Only the first deliberate
        # document navigation can originate there. Never admit cross-port data.
        site = self.headers.get_all("Sec-Fetch-Site", [])
        launcher = getattr(self.server, "kit_origin", None)
        from_kit = (launcher is not None and not post and self.command == "GET"
                    and self.path == "/" and not origin and site == ["same-site"]
                    and self.headers.get_all("Referer") == [launcher]
                    and self.headers.get_all("Sec-Fetch-Mode") == ["navigate"]
                    and self.headers.get_all("Sec-Fetch-Dest") == ["document"]
                    and self.headers.get_all("Sec-Fetch-User") == ["?1"])
        valid = (self.headers.get_all("Host") == [host]
                 and (origin == ["http://"+host] or (not post and not origin))
                 and (site in ([], ["none"], ["same-origin"]) or from_kit)
                 and not self.headers.get_all("Transfer-Encoding")
                 and not self.headers.get_all("Content-Encoding"))
        if not valid:
            self.send(403, b"Open the original loopback address printed by the server.")
        return valid

    def do_GET(self):
        if not self.authorized():
            return
        if self.path not in ROUTES:
            self.send(404, b"Unknown route.")
            return
        filename, mime = ROUTES[self.path]
        self.send(200, (ROOT/filename).read_bytes(), mime)

    def do_POST(self):
        if not self.authorized(post=True):
            return
        if self.path != "/analyze":
            self.send(404, b"Unknown route.")
            return
        if self.headers.get_all("Content-Type") != ["application/json"]:
            self.send(415, b"Use application/json.")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch("[1-9][0-9]{0,6}", lengths[0]) or int(lengths[0]) > MAX_FILE:
            self.send(413, b"Provide a single JSON file of at most 6 MiB.")
            return
        length = int(lengths[0])
        body = self.rfile.read(length)
        if len(body) != length:
            self.send(400, b"Incomplete file.")
            return
        try:
            result = analyze(parse(body))
            # Keep the original numeric spelling produced by Python (e.g. 0.0).
            # Browser JSON.stringify would normalize some valid saved inputs.
            payload = json.dumps(dict(download=json.dumps(result, indent=2)+"\n",
                                      evidence=json.dumps(result["input"], indent=2),
                                      report=report(result))).encode()
            self.send(200, payload, "application/json")
        except Invalid as exc:
            self.send(422, str(exc).encode())


class Loopback(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    slots = BoundedSemaphore(8)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        request.settimeout(10)
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--launcher-port", type=int, help="allow navigation from this local kit port")
    args = parser.parse_args()
    if args.launcher_port is not None and not 1 <= args.launcher_port <= 65535:
        parser.error("Invalid local kit port.")
    with Loopback(("127.0.0.1", args.port), Handler) as listener:
        if args.launcher_port is not None:
            listener.kit_origin = f"http://127.0.0.1:{args.launcher_port}/"
        print(f"http://127.0.0.1:{listener.server_port}/", flush=True)
        try:
            listener.serve_forever()
        except KeyboardInterrupt:
            pass
