"""Local entry point for the synthetic USD reviewer."""
import argparse
import json
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if sys.flags.isolated:
    sys.path.insert(0, str(ROOT))

import controls
import ledger
import package
import replay
import verify as v


class Handler(BaseHTTPRequestHandler):
    server_version = "Reviewer"
    sys_version = ""

    def log_message(self, *_):
        pass

    def reply(self, body, mime="application/json", status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime+"; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
                         "base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        host = f"127.0.0.1:{self.server.server_port}"
        return (self.headers.get_all("Host") == [host]
                and self.headers.get("Origin", "http://"+host) == "http://"+host
                and self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin"))

    def error(self, message, status=400):
        self.reply(v.canonical(dict(error=message)), status=status)

    def do_GET(self):
        routes = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                  "/style.css": ("style.css", "text/css")}
        if not self.allowed():
            return self.error("Local origin required", 403)
        if self.path == "/cases":
            return self.reply(v.canonical({k: ledger.scenario(k) for k in ledger.SCENARIOS}))
        if self.path not in routes:
            return self.error("Unknown path", 404)
        name, mime = routes[self.path]
        self.reply((ROOT/"web"/name).read_bytes(), mime)

    def do_POST(self):
        if not self.allowed() or not self.headers.get("Origin"):
            return self.error("Local origin required", 403)
        if self.path not in ("/review", "/controls"):
            return self.error("Unknown path", 404)
        if self.headers.get("Content-Type") != "application/json" or "Transfer-Encoding" in self.headers:
            return self.error("Use JSON", 415)
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.error("Invalid request length")
        if not 0 < size <= 4096:
            return self.error("Expected up to 4096 bytes", 413)
        try:
            data = v.decode(self.rfile.read(size))
            with self.server.replay_lock:
                if self.path == "/review":
                    result = replay.inspect(data)
                else:
                    ledger.require(data == {}, "Controls use the saved example only")
                    result = controls.run()
            self.reply(v.canonical(result))
        except (v.Refusal, ledger.Invalid) as exc:
            self.error(str(exc), 422)
        except (OSError, subprocess.SubprocessError):
            self.error("Local replay unavailable", 500)


class LocalServer(ThreadingHTTPServer):
    # Permit concurrent static reads while keeping all mutation controls isolated.
    replay_lock = Lock()

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(3)
        return conn, addr


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="mode", required=True)
    serve = sub.add_parser("serve", help="run a loopback-only browser walkthrough")
    serve.add_argument("--port", type=int, default=8765)
    sub.add_parser("replay", help="verify the saved package and compare the complete rebuild")
    sub.add_parser("controls", help="run deterministic refusal and PF controls")
    for command in ("compare", "build"):
        parser = sub.add_parser(command)
        parser.add_argument("input", type=Path)
        if command == "build":
            parser.add_argument("new_folder", type=Path)
    args = cli.parse_args()
    if args.mode == "serve":
        ledger.require(0 <= args.port < 65536, "Port outside range")
        replay.saved()
        with LocalServer(("127.0.0.1", args.port), Handler) as server:
            print(f"http://127.0.0.1:{server.server_port}/", flush=True)
            server.serve_forever()
    elif args.mode == "replay":
        print(v.canonical(replay.saved()[1]).decode())
    elif args.mode == "controls":
        print(json.dumps(controls.run(), indent=2))
    else:
        with args.input.open("rb") as stream:
            raw = stream.read(4097)
        ledger.require(len(raw) <= 4096, "Input exceeds 4096 bytes")
        data = v.decode(raw)
        if args.mode == "compare":
            print(json.dumps(replay.comparison(data), sort_keys=True, indent=2))
            return
        raw = package.build(data)
        pin = v.sha(raw)
        record = replay.verify_package(data, raw, pin)
        folder = args.new_folder
        folder.mkdir()
        (folder/"review.zip").write_bytes(raw)
        (folder/"pin.txt").write_bytes((pin+"\n").encode())
        (folder/"replay.json").write_bytes(v.canonical(record)+b"\n")
        print(pin)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (v.Refusal, ledger.Invalid) as exc:
        sys.exit(str(exc))
    except (OSError, subprocess.SubprocessError) as exc:
        sys.exit("Cannot complete local operation ("+type(exc).__name__+")")
