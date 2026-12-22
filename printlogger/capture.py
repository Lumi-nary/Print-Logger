"""Receive Windows Standard TCP/IP Port Monitor LPR transfers on loopback."""
import logging
from contextlib import nullcontext
import os
from pathlib import Path
import socketserver
import tempfile
import psutil
from .rendered import complete_counts


def from_spooler(peer, local):
    for c in psutil.net_connections(kind="tcp4"):
        if c.laddr == peer and c.raddr == local and c.pid:
            try:
                proc = psutil.Process(c.pid)
                root = Path(os.environ["SystemRoot"]) / "System32"
                return Path(proc.exe()).resolve() in {root / "spoolsv.exe", root / "PrintIsolationHost.exe"}
            except psutil.Error:
                return False
    return False


class Receiver(socketserver.StreamRequestHandler):
    def line(self):
        line = self.rfile.readline(2049)
        if not line.endswith(b"\n") or len(line) > 2048:
            raise ValueError("Invalid LPR header.")
        return line[:-1]

    def ack(self):
        self.wfile.write(b"\0")

    def handle(self):
        with self.server.print_access() as available:
            if not available:
                self.wfile.write(b"\x01")
                return
            self.receive_job()

    def receive_job(self):
        self.request.settimeout(120)
        temp = None
        try:
            if not self.server.authorize(self.client_address, self.request.getsockname()):
                raise ValueError("Only the local print spooler may submit jobs.")
            line = self.line()
            route = self.server.routes.get(line[1:].decode("ascii"))
            if route is None:
                raise ValueError("Unknown capture queue.")
            if line[:1] in (b"\x03", b"\x04"):
                self.wfile.write(b"no entries\n")
                return
            if line[:1] == b"\x01":
                self.ack()
                return
            if line[:1] != b"\x02":
                raise ValueError("Unsupported LPR command.")
            source, sid, meta = self.server.metadata(route)
            self.ack()
            received = set()
            control = b""
            data_name = b""
            for _ in range(2):
                line = self.line()
                kind = line[:1]
                if kind == b"\x01":
                    self.ack()
                    return
                if kind not in (b"\x02", b"\x03") or kind in received:
                    raise ValueError("Invalid LPR subcommand.")
                count, filename = line[1:].split(b" ", 1)
                size = int(count)
                limit = 65536 if kind == b"\x02" else self.server.max_bytes
                if not 0 < size <= limit:
                    raise ValueError("Unsupported transfer length. Enable LPR byte counting.")
                self.ack()
                if kind == b"\x03":
                    data_name = filename
                    with tempfile.NamedTemporaryFile(dir=self.server.store.root, prefix="incoming-", suffix=".part", delete=False) as file:
                        temp = Path(file.name)
                        remaining = size
                        while remaining:
                            block = self.rfile.read(min(1024 * 1024, remaining))
                            if not block:
                                raise EOFError("Interrupted print transfer.")
                            file.write(block)
                            remaining -= len(block)
                        file.flush()
                        os.fsync(file.fileno())
                else:
                    control = self.rfile.read(size)
                    if len(control) != size:
                        raise EOFError("Incomplete control file.")
                if self.rfile.read(1) != b"\0":
                    raise ValueError("Incomplete LPR payload.")
                received.add(kind)
                if len(received) == 2:
                    operations = [s[1:] for s in control.splitlines() if s[:1] in
                                  (b"c",b"d",b"f",b"g",b"l",b"n",b"o",b"p",b"r",b"t",b"v")]
                    if not operations or any(name != data_name for name in operations):
                        raise ValueError("LPR control file does not identify the rendered document.")
                    # Some drivers publish the page count only after rendering.
                    try:
                        final_source, _, final_meta = self.server.metadata(route)
                    except ValueError:
                        final_source, final_meta = source, {}
                    if final_source != source:
                        raise ValueError("Windows changed the active job during capture.")
                    for key in ("pages", "copies", "paper", "color"):
                        if final_meta.get(key):
                            if key == "copies" and final_meta[key] == 1 and (meta.get(key) or 0) > 1:
                                continue
                            meta[key] = final_meta[key]
                    complete_counts(meta, temp, len(operations))
                    self.server.store.capture(source, sid, meta, temp)
                    temp = None
                self.ack()
        except Exception:
            logging.exception("Capture declined or interrupted")
            try:
                self.wfile.write(b"\x01")
            except OSError:
                pass
        finally:
            if temp:
                temp.unlink(missing_ok=True)


class CaptureServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    def __init__(self, store, routes, metadata, port=515, authorize=from_spooler, print_access=lambda: nullcontext(True)):
        self.store = store
        self.routes = routes
        self.metadata = metadata
        self.authorize = authorize
        self.print_access = print_access
        self.max_bytes = 4 * 1024 ** 3
        super().__init__(("127.0.0.1", port), Receiver)
