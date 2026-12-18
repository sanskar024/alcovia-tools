"""Run with python server.py. Only expose this test server on a trusted network."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from catalog import TOOLS, Refusal, invalid
from service import Service


def unique_object(items):
    if len(items) != len(dict(items)):
        invalid("Duplicate JSON keys.")
    return dict(items)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Do not log request paths or caller-controlled data.

    def reply(self, payload, status=200):
        encoded = json.dumps(payload).encode()
        self.send_response_only(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self):
        if self.path == "/tools":
            self.reply(list(TOOLS.values()))
        else:
            self.reply({"ok": False, "error": {"code": "not_found", "message": "Use GET /tools."}}, 404)

    def do_POST(self):
        try:
            if self.path == "/reset":
                result = self.server.service.reset()
            elif self.path.startswith("/tools/"):
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 65536:
                    invalid("Expected a JSON body up to 64 KiB.")
                body = json.loads(self.rfile.read(size).decode(), object_pairs_hook=unique_object)
                data = self.server.service.call(self.path[7:], body)
                result = {"ok": True, "data": data}
            else:
                raise Refusal("not_found", "Unknown endpoint.")
        except Refusal as exc:
            result = {"ok": False, "error": exc.error}
        except (ValueError, RecursionError):
            result = {"ok": False, "error": {"code": "invalid_request", "message": "Malformed JSON."}}
        except OSError:
            self.reply({"ok": False, "error": {"code": "invalid_request",
                        "message": "Storage unavailable. Verify state before retrying."}}, 503)
            return
        self.reply(result)


def create_server(address, service):
    server = ThreadingHTTPServer(address, Handler)
    server.service = service
    return server


if __name__ == "__main__":
    address = (os.getenv("HOST", "127.0.0.1"), int(os.getenv("PORT", "8000")))
    with create_server(address, Service()) as server:
        print(f"Listening on http://{address[0]}:{address[1]}", flush=True)
        server.serve_forever()
