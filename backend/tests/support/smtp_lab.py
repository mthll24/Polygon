"""Test-only SMTP sink. No relay, no authentication or Internet delivery."""

import os
import socketserver
import ssl
from pathlib import Path
from uuid import uuid4


class Sink(socketserver.StreamRequestHandler):
    def handle(self):
        root = self.server.root
        self.connection.settimeout(10)

        def tls():
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(root / "host.pem", root / "host.key")
            self.connection = context.wrap_socket(self.connection, server_side=True)
            self.rfile = self.connection.makefile("rb")
            self.wfile = self.connection.makefile("wb", buffering=0)

        if self.server.implicit:
            tls()
        self.wfile.write(b"220 local.test ESMTP\r\n")
        while line := self.rfile.readline(8192):
            cmd = line.split()[0].upper()
            if cmd == b"EHLO":
                self.wfile.write(b"250-local.test\r\n250 STARTTLS\r\n")
            elif cmd == b"STARTTLS":
                self.wfile.write(b"220 Ready\r\n")
                tls()
            elif cmd == b"DATA":
                self.wfile.write(b"354 Go ahead\r\n")
                data = []
                while body := self.rfile.readline(8192):
                    if body == b".\r\n":
                        break
                    data.append(body)
                mode = (root / "mode").read_text().strip() if (root / "mode").exists() else "accept"
                if mode in ("451", "550"):
                    self.wfile.write(mode.encode() + b" Try other time\r\n")
                    continue
                (root / (uuid4().hex + ".eml")).write_bytes(b"".join(data))
                if mode == "disconnect":
                    return
                self.wfile.write(b"250 Accepted\r\n")
            elif cmd == b"QUIT":
                self.wfile.write(b"221 Bye\r\n")
                return
            else:
                self.wfile.write(b"250 OK\r\n")


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, root, implicit=False, host="127.0.0.1", port=0):
        self.root = root
        self.implicit = implicit
        super().__init__((host, port), Sink)

    def handle_error(self, *args):
        # Negative tests intentionally abort TLS or close during SMTP.
        return


if __name__ == "__main__":
    with Server(Path("/lab"), os.environ.get("IMPLICIT") == "1", "0.0.0.0", 2525) as server:
        print("ready", flush=True)
        server.serve_forever()
