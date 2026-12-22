"""A local verification proxy, not a production load balancer."""

import http.client
import itertools
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BACKENDS = os.environ.get("BACKENDS", "127.0.0.1:18011,127.0.0.1:18012").split(",")
rotation = itertools.cycle(BACKENDS)
lock = threading.Lock()


class Proxy(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        with lock:
            backend = next(rotation)
        connection = http.client.HTTPConnection(backend, timeout=20)
        headers = {key: value for key, value in self.headers.items() if key.lower() not in {"connection", "host"}}
        connection.request("POST", self.path, body=body, headers=headers)
        response = connection.getresponse()
        data = response.read()
        self.send_response(response.status)
        for key, value in response.getheaders():
            if key.lower() not in {"connection", "content-length", "transfer-encoding"}:
                self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        connection.close()

    def log_message(self, format, *args):
        # Keep credentials and message bodies out of evidence.
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("PORT", "18000"))), Proxy).serve_forever()
