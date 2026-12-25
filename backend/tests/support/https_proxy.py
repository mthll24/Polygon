"""Isolated CONNECT endpoint: responds as the inspected origin, never forwards."""
import socketserver
import ssl


class Proxy(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline(4096)
        if not line.startswith(b"CONNECT "):
            return
        while self.rfile.readline(4096).strip():
            pass
        self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        name = "expired" if b"expired.test:" in line else "site"
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain("/lab/" + name + ".crt", "/lab/" + name + ".key")
        try:
            with context.wrap_socket(self.request, server_side=True) as conn:
                if conn.recv(4096).startswith(b"GET "):
                    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK")
        except (ssl.SSLError, OSError):
            pass


if __name__ == "__main__":
    with socketserver.ThreadingTCPServer(("0.0.0.0", 3128), Proxy) as server:
        print("ready", flush=True)
        server.serve_forever()
