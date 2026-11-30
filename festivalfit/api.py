"""Local demo HTTP service. Usage: python3 -m festivalfit.api."""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .contracts import InputError
from .demo import DemoPlanning, DemoRetrieval
from .orchestrator import Orchestrator
from .storage import Store

WEB = Path(__file__).resolve().parent.parent / "web"
ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css")}

def handler_for(service):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def reply(self, value, status=200):
            body = json.dumps(value, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path in ASSETS:
                filename, content_type = ASSETS[path]
                body = (WEB / filename).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", content_type + "; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.dispatch(path, "GET", {})

        def do_POST(self):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 65536:
                    raise ValueError
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError
            except (ValueError, UnicodeError):
                self.reply({"error": "请求格式无效。"}, 400)
                self.close_connection = True
                return
            self.dispatch(urlsplit(self.path).path, "POST", body)

        def dispatch(self, path, method, body):
            parts = path.strip("/").split("/")
            try:
                if parts == ["api", "sessions"] and method == "POST":
                    self.reply(service.create(), 201)
                    return
                if len(parts) < 3 or parts[:2] != ["api", "sessions"]:
                    self.reply({"error": "找不到接口。"}, 404)
                    return
                sid = parts[2]
                rest = parts[3:]
                if method == "GET" and not rest:
                    self.reply(service.snapshot(sid))
                elif method == "POST" and rest == ["runs"]:
                    self.reply(service.submit(sid, body.get("request"), body.get("request_id")), 202)
                elif method == "POST" and rest == ["messages"]:
                    self.reply(service.message(sid, body.get("text"), body.get("plan_id")))
                elif len(rest) == 3 and rest[0] == "runs":
                    rid, action = rest[1:]
                    if method == "GET" and action == "events":
                        self.stream(sid, rid)
                    elif method == "POST" and action == "cancel":
                        self.reply(service.cancel(sid, rid))
                    elif method == "POST" and action == "answers":
                        self.reply(service.answer(sid, rid, body.get("question_id"),
                                                  body.get("version"), body.get("patch")), 202)
                    else:
                        self.reply({"error": "找不到接口。"}, 404)
                else:
                    self.reply({"error": "找不到接口。"}, 404)
            except (InputError, ValueError) as exc:
                self.reply({"error": str(exc)}, 400)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def stream(self, sid, rid):
            after = max(0, int(self.headers.get("Last-Event-ID") or "0"))
            batch, finished = service.events(sid, rid, after, timeout=0)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            while True:
                for event in batch:
                    after = event["event_id"]
                    line = f"id: {after}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                    self.wfile.write(line.encode())
                if finished:
                    self.wfile.write(b"event: end\ndata: {}\n\n")
                    self.wfile.flush()
                    return
                if not batch:
                    self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
                batch, finished = service.events(sid, rid, after)

    return Handler

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", default="festivalfit.sqlite3")
    args = parser.parse_args()
    service = Orchestrator(Store(args.db), DemoRetrieval(), DemoPlanning())
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(service)) as server:
        print(f"FestivalFit · http://127.0.0.1:{args.port}", flush=True)
        server.serve_forever()

if __name__ == "__main__":
    main()
