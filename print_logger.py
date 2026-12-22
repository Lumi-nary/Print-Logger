import argparse
from contextlib import nullcontext
import json
import logging
import os
from pathlib import Path
import sys
import threading
import time
import webbrowser

from printlogger.agent import (AgentHTTP, RESUME_URL, assignment_notifications, notifications,
                              restart_after_update, resume_session, update_notifications)
from printlogger.core import Store
from printlogger.demo import Demo

DATA = Path(os.environ.get("ProgramData", ".")) / "Office Print Logger"
CLIENT = Path(os.environ.get("LOCALAPPDATA", ".")) / "Office Print Logger"
INSTALL_SETTINGS = Path(os.environ.get("ProgramFiles", ".")) / "Office Print Logger" / "client.json"


def worker(store, gateway, dispatch, access=lambda: nullcontext(True)):
    while True:
        try:
            with access() as available:
                if available and store.step(gateway, dispatch):
                    continue
        except Exception:
            logging.exception("Print worker could not complete an operation")
        time.sleep(1)


def broker():
    from printlogger.capture import CaptureServer
    from printlogger.gateway import Sheets
    from printlogger.diagnostics import monitor
    from printlogger.updates import print_access, UpdateOffers
    from printlogger.ipc import serve
    from printlogger.windows import log_sharp_queues, metadata, printer_ready, send_raw
    config = json.loads((DATA / "broker.json").read_text(encoding="utf-8-sig"))
    gateway = Sheets(config["sheetsUrl"], config["secret"], config["device"])
    store = Store(DATA/"spool", gateway, printer_ready=printer_ready)
    def access():
        return print_access(DATA)
    bind_deadline = time.monotonic() + 45
    while True:
        try:
            server = CaptureServer(store, config["routes"], metadata, print_access=access)
            break
        except OSError as exc:
            # During an upgrade the older broker can still be closing the port.
            if exc.winerror != 10048 or time.monotonic() >= bind_deadline:
                raise
            time.sleep(1)
    store.recover()
    threading.Thread(target=log_sharp_queues, args=(config["routes"],), daemon=True).start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=worker, args=(store,gateway,send_raw,access), daemon=True).start()
    threading.Thread(target=monitor, args=(store,gateway,config.get("release","")), daemon=True).start()
    serve(store, updates=UpdateOffers(DATA, INSTALL_SETTINGS, gateway))


class LocalClient:
    def __init__(self):
        from printlogger.deliveries import Deliveries
        from printlogger.ipc import request
        self.deliveries = Deliveries(CLIENT / "Deliveries", request)

    def __call__(self, body):
        from printlogger.ipc import request
        action = body.get("action")
        if action == "deliveryChoice":
            return self.deliveries.choose(body.get("id"), body.get("choice"))
        if action == "openDeliveryFolder":
            return self.deliveries.open_folder(body.get("id"))
        try:
            result = request(body)
        except ConnectionError as exc:
            if action != "list":
                raise
            return {"jobs": [], "employees": [], "assignmentBlocked": True, "warnings": [str(exc)]}
        if action == "updateOffer" and not (result.get("notice") or result.get("offer")):
            result["delivery"] = self.deliveries.offer()
        return result


def main():
    opts = argparse.ArgumentParser(description="Office Print Logger")
    opts.add_argument("--broker", action="store_true")
    opts.add_argument("--update", action="store_true")
    opts.add_argument("--background", action="store_true")
    opts.add_argument("--demo", action="store_true")
    opts.add_argument("--check-profile", type=Path)
    opts.add_argument("--setup-error-file", type=Path)
    opts.add_argument("--provision-profile", type=Path)
    args = opts.parse_args()
    if args.provision_profile:
        from printlogger.provision import enroll
        try:
            hostname = os.environ["COMPUTERNAME"].upper()
            enroll(args.provision_profile, DATA / f"workstation-enrollment-{hostname}.json",
                   hostname, legacy_file=DATA / "workstation-enrollment.json")
        except ValueError as exc:
            args.provision_profile.with_name("enrollment-error.txt").write_text(str(exc), encoding="utf-8")
            sys.exit(1)
        except OSError:
            args.provision_profile.with_name("enrollment-error.txt").write_text(
                "Setup could not write this workstation's enrollment. Check access to the Print Logger folder in ProgramData.", encoding="utf-8")
            sys.exit(1)
        except Exception:
            args.provision_profile.with_name("enrollment-error.txt").write_text(
                "Setup could not read the office or workstation profile. Use the current office installer.", encoding="utf-8")
            sys.exit(1)
        return
    if args.check_profile:
        from printlogger.gateway import Sheets
        try:
            profile = json.loads(args.check_profile.read_text(encoding="utf-8-sig"))
            Sheets(profile["sheetsUrl"], profile["secret"], profile["device"]).read_workstation()
        except ValueError as exc:
            if args.setup_error_file:
                args.setup_error_file.write_text(str(exc), encoding="utf-8")
            sys.exit(2)
        except Exception:
            if args.setup_error_file:
                args.setup_error_file.write_text("Setup could not read the workstation profile or complete the directory check.", encoding="utf-8")
            sys.exit(2)
        return
    base = DATA if args.broker or args.update else CLIENT
    base.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=base/("update.log" if args.update else "broker.log" if args.broker else "agent.log"),
                        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.update:
        from printlogger.gateway import Sheets
        from printlogger.updates import check
        config = json.loads((DATA/"broker.json").read_text(encoding="utf-8-sig"))
        check(DATA, INSTALL_SETTINGS, Sheets(config["sheetsUrl"], config["secret"], config["device"]))
        return
    if args.broker:
        broker()
        return
    resume_url = os.environ.pop(RESUME_URL, "")
    config = INSTALL_SETTINGS
    if getattr(sys, "frozen", False):
        portable = Path(sys.executable).parent / "client.json"
        if portable.is_file() and not config.is_file():
            config = portable
    demo = args.demo or not config.exists()
    if demo:
        backend = Demo()
        threading.Thread(target=worker, args=(backend.store,lambda _:None,lambda *_:None), daemon=True).start()
    else:
        settings = json.loads(config.read_text(encoding="utf-8-sig"))
        backend = LocalClient()
    # One live agent per user session. Opening the shortcut reopens its form.
    mutex = None
    resuming = bool(resume_url and args.background and not demo)
    port, key = resume_session(resume_url) if resuming else (0, None)
    if not demo:
        import win32api, win32event
        deadline = time.monotonic() + 30
        while True:
            mutex = win32event.CreateMutex(None, False, "Local\\OfficePrintLogger.CloudEmployee")
            if win32api.GetLastError() != 183:
                break
            mutex.Close()
            if resuming and time.monotonic() < deadline:
                time.sleep(0.2)
                continue
            if resuming:
                raise TimeoutError("The previous Print Logger process is still running.")
            if not args.background:
                webbrowser.open((CLIENT/"cloud-session.url.txt").read_text(encoding="utf-8"))
            return
    build_file = Path(__file__).with_name("build-info.json")
    build_info = json.loads(build_file.read_text(encoding="ascii")) if build_file.is_file() else None
    server = AgentHTTP(backend, demo, port=port, build_info=build_info,
                       client_file=None if demo else config, key=key)
    if not demo:
        from printlogger.windows import inherit_sharp_preferences, select_managed_default
        defaults = settings.get("defaultMap", {})
        inherit_sharp_preferences(defaults)
        select_managed_default(defaults)
        (CLIENT/"cloud-session.url.txt").write_text(server.url, encoding="utf-8")
        seen = set()
        if not args.background or resuming:
            try:
                seen = set(backend({"action":"activity"})["held"])
            except (ConnectionError, ValueError):
                pass
        threading.Thread(target=notifications, args=(server, seen), daemon=True).start()
        threading.Thread(target=assignment_notifications, args=(server,), daemon=True).start()
        threading.Thread(target=update_notifications, args=(server,), daemon=True).start()
        threading.Thread(target=backend.deliveries.watch, daemon=True).start()
        if build_info and config == INSTALL_SETTINGS and getattr(sys, "frozen", False):
            threading.Thread(target=restart_after_update, args=(server,), daemon=True).start()
    else:
        server.last_seen = time.monotonic()
        def expire_demo():
            while time.monotonic() - server.last_seen < 120:
                time.sleep(10)
            server.shutdown()
        threading.Thread(target=expire_demo, daemon=True).start()
    if not args.background:
        server.last_seen = time.monotonic()
        webbrowser.open(server.url)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        if mutex is not None:
            mutex.Close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        logging.exception("Startup failed")
        if not {"--broker","--background","--update"}.intersection(sys.argv):
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, str(exc), "Print Logger", 16)
        sys.exit(1)
