import sys, requests
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UP = sys.argv[1].rstrip("/")

class H(BaseHTTPRequestHandler):
    def _go(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        r = requests.request(self.command, UP + self.path, data=body,
                             headers={"Content-Type": "application/json"}, timeout=600)
        self.send_response(r.status_code)
        self.send_header("Content-Type", r.headers.get("Content-Type", "application/json"))
        self.send_header("Content-Length", str(len(r.content)))
        self.end_headers()
        self.wfile.write(r.content)
    do_GET = do_POST = do_DELETE = _go

ThreadingHTTPServer(("127.0.0.1", 11434), H).serve_forever()
