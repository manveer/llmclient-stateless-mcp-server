"""Loopback-only round-robin fixture for finite HTTP responses, not production."""
import http.client
import itertools
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

rotation = itertools.cycle([18111, 18112])
lock = threading.Lock()


class Proxy(BaseHTTPRequestHandler):
    def forward(self):
        with lock:
            port = next(rotation)
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        data = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        headers = {k: v for k, v in self.headers.items() if k.lower() not in {"host", "connection"}}
        connection.request(self.command, self.path, data, headers)
        response = connection.getresponse()
        content = response.read()
        self.send_response(response.status)
        for key, value in response.getheaders():
            if key.lower() not in {"content-length", "transfer-encoding", "connection"}:
                self.send_header(key, value)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)
        connection.close()
    do_POST = forward
    do_GET = forward
    def log_message(self, *args): pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 18100), Proxy).serve_forever()
