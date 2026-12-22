"""An employee's loopback-only browser interface and new-job notifications."""
import hmac
import json
import logging
import os
import re
import secrets
import subprocess
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

WEB = Path(__file__).resolve().parent / "web"
RESUME_URL = "OFFICE_PRINT_LOGGER_RESUME_URL"


class AgentHTTP(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, backend, demo=False, port=0, build_info=None, client_file=None, key=None):
        self.backend = backend
        self.demo = demo
        self.build_info = build_info
        self.client_file = client_file
        self.key = key or secrets.token_urlsafe(32)
        self.last_seen = 0.0
        super().__init__(("127.0.0.1", port), Handler)
        self.origin = "http://127.0.0.1:" + str(self.server_port)
        self.url = self.origin + "/#" + self.key
        self.update_url = self.origin + "/update#" + self.key


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, data, mime):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host") != "127.0.0.1:" + str(self.server.server_port):
            return self.send_error(403)
        path = {"/":"index.html", "/update":"update.html", "/update.js":"update.js",
                "/app.js":"app.js", "/app.css":"app.css", "/icon.svg":"icon.svg"}.get(self.path)
        if not path:
            return self.send_error(404)
        mime = {".js":"text/javascript", ".css":"text/css", ".html":"text/html", ".svg":"image/svg+xml"}[Path(path).suffix]
        self.reply(200, (WEB/path).read_bytes(), mime + "; charset=utf-8")

    def do_POST(self):
        srv = self.server
        if (self.path != "/api" or self.headers.get("Host") != "127.0.0.1:" + str(srv.server_port)
            or self.headers.get("Origin", srv.origin) != srv.origin
            or not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + srv.key)):
            return self.send_error(403)
        try:
            size = int(self.headers.get("Content-Length","0"))
            if not 0 < size <= 32768:
                raise ValueError("Request too large.")
            body = json.loads(self.rfile.read(size))
            action = body.get("action")
            if action == "installedRelease" and srv.client_file:
                from .updates import installed_release
                result = {"release":installed_release(srv.client_file),
                          "running":(srv.build_info or {}).get("build", "")}
            elif action in ("list", "submit", "cancel", "retry", "clearFinished",
                            "updateOffer", "updateChoice", "acknowledgeNotice", "deliveryChoice", "openDeliveryFolder"):
                result = srv.backend(body)
            else:
                raise ValueError("This action is unavailable from the print form.")
            srv.last_seen = time.monotonic()
            data = dict(result, demo=srv.demo)
            if action == "list":
                data["buildInfo"] = srv.build_info
            code = 200
        except (ConnectionError, ValueError, OSError) as exc:
            data, code = {"error":str(exc)}, 400
        except Exception:
            logging.exception("Employee request failed")
            data, code = {"error":"Unable to read this print job."}, 500
        self.reply(code, json.dumps(data).encode(), "application/json")


def resume_session(url):
    session = urlsplit(url)
    if (session.scheme != "http" or session.netloc != f"127.0.0.1:{session.port}"
            or not session.port or session.path != "/" or session.query
            or not re.fullmatch(r"[A-Za-z0-9_-]{43}", session.fragment)):
        raise ValueError("Invalid Print Logger session URL.")
    return session.port, session.fragment


def updated_agent(client_file, current):
    from .updates import VERSION

    settings = json.loads(client_file.read_text(encoding="utf-8-sig"))
    release = settings.get("release", "")
    if not isinstance(release, str) or not VERSION.fullmatch(release) or release <= current:
        return None
    target = Path(settings.get("agentPath") or client_file.parent / f"app-{release}" / "PrintLogger.exe").resolve()
    if (target.parent.parent != client_file.parent.resolve()
            or not re.fullmatch(rf"app-{release}(?:-[0-9a-f]{{32}})?", target.parent.name)
            or target.name.casefold() != "printlogger.exe" or not target.is_file()):
        raise ValueError("Invalid installed Print Logger path.")
    return target


def restart_after_update(server):
    while True:
        time.sleep(3)
        try:
            target = updated_agent(server.client_file, server.build_info["build"])
            if target:
                # Keep the browser's origin and authorization across the process switch.
                env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
                env[RESUME_URL] = server.url
                subprocess.Popen([str(target), "--background"], cwd=target.parent, env=env)
                server.shutdown()
                return
        except (OSError, ValueError, KeyError):
            logging.exception("Could not start the newly installed Print Logger")
            time.sleep(15)


def notifications(server, seen):
    while True:
        try:
            current = set(server.backend({"action":"activity"})["held"])
            if current - seen:
                if not webbrowser.open(server.url):
                    raise OSError("Windows could not open the default browser.")
            seen = current
        except (ConnectionError, ValueError):
            # The machine service may still be starting when the user signs in.
            pass
        except Exception:
            logging.exception("Could not open the print log form")
        time.sleep(2)


def assignment_notifications(server):
    reported = False
    while True:
        try:
            inactive = server.backend({"action":"assignmentStatus"})["state"] == "inactive"
            if inactive and not reported:
                reported = webbrowser.open(server.url)
            elif not inactive:
                reported = False
        except (ConnectionError, ValueError):
            pass
        except Exception:
            logging.exception("Could not show the inactive employee warning")
        time.sleep(15)


def open_update_window(url):
    # The Windows default browser may reuse a tab even when asked for a new
    # window. Edge's app mode gives the updater its own window when available.
    for location in ("ProgramFiles(x86)", "ProgramFiles"):
        root = os.environ.get(location)
        if root:
            edge = Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if edge.is_file():
                try:
                    subprocess.Popen([str(edge), "--app=" + url])
                    return True
                except OSError:
                    logging.warning("Could not launch the dedicated update window.")
    return webbrowser.open_new(url)


def check_update_notification(server, reported):
    reply = server.backend({"action":"updateOffer"})
    offer = reply.get("notice") or reply.get("offer") or reply.get("delivery")
    if not offer:
        return None
    if offer["id"] != reported and open_update_window(server.update_url):
        return offer["id"]
    return reported


def update_notifications(server):
    reported = None
    while True:
        try:
            reported = check_update_notification(server, reported)
        except (ConnectionError, ValueError):
            pass
        except Exception:
            logging.exception("Could not open the Print Logger update window")
        time.sleep(30)
