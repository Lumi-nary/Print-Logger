"""Run Sharp tally reconciliation interactively or as a daily Windows task."""
import datetime as dt
import json
import os
import sys
import threading
import time
import tkinter as tk
import webbrowser
from concurrent.futures import Future
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

import win32crypt
import win32event
import pywintypes
from win32com.shell import shell, shellcon

from printlogger.gateway import OfficeConnectionError, Sheets
from printlogger.sharp_tally import PRINTER, TallyError, office_tally_profile, split_snapshot, take_snapshot


DATA = Path(os.environ["LOCALAPPDATA"]) / "Office Print Logger" / "Sharp Tally"
BROKER = Path(os.environ["ProgramData"]) / "Office Print Logger" / "broker.json"
LOGIN = DATA / "printer.bin"
OFFICE = DATA / "office.bin"


def read_protected(path):
    if not path.is_file():
        return None
    _, data = win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)
    return json.loads(data)


def write_protected(path, payload):
    data = json.dumps(payload).encode("utf-8")
    encrypted = win32crypt.CryptProtectData(data, "Office Sharp tally", None, None, None, 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(encrypted)
    temporary.replace(path)


def get_login():
    account = read_protected(LOGIN)
    return (account["username"], account["password"]) if account else None


def save_login(username, password):
    write_protected(LOGIN, {"username": username, "password": password})


def office_connection():
    profile = read_protected(OFFICE)
    if profile is None:
        if not getattr(sys, "frozen", False):
            profile = office_tally_profile(BROKER)
        else:
            try:
                reset = "PYINSTALLER_RESET_ENVIRONMENT"
                previous = os.environ.get(reset)
                os.environ[reset] = "1"
                try:
                    action = shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS, lpVerb="runas",
                                                  lpFile=sys.executable, lpParameters="--link-office", nShow=0)
                finally:
                    if previous is None:
                        os.environ.pop(reset, None)
                    else:
                        os.environ[reset] = previous
                handle = action["hProcess"]
                try:
                    win32event.WaitForSingleObject(handle, win32event.INFINITE)
                finally:
                    handle.Close()
            except pywintypes.error as exc:
                raise TallyError("Approve the one-time Windows administrator prompt to link this PC.") from exc
            profile = read_protected(OFFICE)
            if profile is None:
                raise TallyError("Could not link this Windows account. Use an administrator account on a PC set up with Office Print Logger.")
    return Sheets(profile["url"], profile["key"], profile["device"])


def sync_daily():
    """Use only existing links. A scheduled run must never open a login or UAC prompt."""
    profile = read_protected(OFFICE)
    account = get_login()
    if not profile or not account:
        raise TallyError("Run an interactive sync first.")
    connection = Sheets(profile["url"], profile["key"], profile["device"])
    snapshots = split_snapshot(take_snapshot(*account, mode="all"))
    pending = {item["mode"]: item for item in snapshots}
    for delay in (0, 10, 30):
        if delay:
            time.sleep(delay)
        for mode, item in list(pending.items()):
            try:
                connection.sync_sharp_tally(item)
            except OfficeConnectionError:
                continue
            del pending[mode]
        if not pending:
            break
    return snapshots[0]["capturedAt"], list(pending)


def run_daily():
    DATA.mkdir(parents=True, exist_ok=True)
    try:
        captured, failed = sync_daily()
        status = "failed to confirm " + ", ".join(failed) if failed else "print, copy and scan synced"
        message = f"{captured} {status}"
        code = int(bool(failed))
    except Exception as exc:
        # Never log the printer login, signing key, account list or server response.
        message = f"{type(exc).__name__} - check the office connection and run an interactive sync"
        code = 1
    with (DATA / "daily.log").open("a", encoding="utf-8") as log:
        log.write(f"{dt.datetime.now().astimezone().isoformat()} {message}\n")
    return code


class TallyWindow:
    def __init__(self, root):
        self.root = root
        self.report_url = ""
        self.status = tk.StringVar(value="Choose what to sync while connected to the office network.")
        root.title("Sharp Tally Sync")
        root.geometry("520x255")
        root.minsize(490, 245)
        panel = ttk.Frame(root, padding=22)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Sharp Tally Sync", font=("Segoe UI", 19, "bold")).pack(anchor="w")
        ttk.Label(panel, text=f"MX-M356NV · {PRINTER}").pack(anchor="w", pady=(3, 15))
        ttk.Label(panel, textvariable=self.status, wraplength=450, justify="left").pack(anchor="w", fill="x")
        row = ttk.Frame(panel)
        row.pack(anchor="w", pady=(17, 5))
        self.sync_button = ttk.Button(row, text="Sync print", command=self.sync)
        self.sync_button.pack(side="left")
        self.copy_scan_button = ttk.Button(row, text="Sync copy & scan", command=lambda: self.sync("copy-scan"))
        self.copy_scan_button.pack(side="left", padx=(8, 0))
        self.login_button = ttk.Button(row, text="Change printer login", command=self.change_login)
        self.login_button.pack(side="left", padx=(8, 0))
        self.report_button = ttk.Button(panel, text="Open sync results", command=self.open_report, state="disabled")
        self.report_button.pack(anchor="w", pady=(4, 0))
        self.sync_button.focus_set()

    def prompt_login(self):
        username = simpledialog.askstring("Sharp login", "Printer username", initialvalue="admin", parent=self.root)
        if not username or not username.strip():
            return None
        password = simpledialog.askstring("Sharp login", "Printer password", show="•", parent=self.root)
        return (username.strip(), password) if password else None

    def change_login(self):
        self.sync("copy-scan", force_login=True)

    def sync(self, mode="print", *, force_login=False):
        try:
            account = None if force_login else get_login()
        except (OSError, ValueError, KeyError, pywintypes.error):
            account = None
        new_login = account is None
        if new_login:
            account = self.prompt_login()
            if account is None:
                return
        self.status.set("Reading the Sharp and refreshing the linked form log…" if mode=="copy-scan"
                        else "Reading the Sharp and matching the latest interval…")
        self.sync_button.state(["disabled"])
        self.copy_scan_button.state(["disabled"])
        self.login_button.state(["disabled"])
        future = Future()

        def run():
            try:
                connection = office_connection()
                snapshot = take_snapshot(*account, mode=mode)
                if new_login:
                    save_login(*account)
                future.set_result(connection.sync_sharp_tally(snapshot))
            except Exception as exc:
                future.set_exception(exc)

        threading.Thread(target=run, daemon=True).start()
        self.root.after(100, self.check, future, mode)

    def check(self, future, mode):
        if not future.done():
            self.root.after(100, self.check, future, mode)
            return
        self.sync_button.state(["!disabled"])
        self.copy_scan_button.state(["!disabled"])
        self.login_button.state(["!disabled"])
        try:
            result = future.result()
        except (TallyError, OfficeConnectionError, OSError, pywintypes.error) as exc:
            self.status.set(str(exc))
            return
        except Exception:
            self.status.set("The sync could not finish. Try again or ask the Print Logger administrator.")
            return
        self.report_url = result["url"]
        self.report_button.state(["!disabled"])
        accounts = result["accounts"]
        if mode=="copy-scan":
            action = "Saved the first Sharp copy and scan baseline" if result["baseline"] else "Updated Sharp copy and scan counts"
            self.status.set(f"{action} for {accounts} accounts. Form records from Dec 7: {result['formRows']}.")
        elif result["baseline"]:
            self.status.set(f"Baseline saved for {accounts} printer accounts. Run again after printing to compare counts.")
        else:
            self.status.set(f"Synced {accounts} printer accounts. {result['mismatches']} matched accounts have a page difference.")

    def open_report(self):
        if self.report_url.startswith("https://docs.google.com/spreadsheets/d/"):
            webbrowser.open(self.report_url)


if __name__ == "__main__":
    if sys.argv[1:] == ["--daily"]:
        sys.exit(run_daily())
    if sys.argv[1:] == ["--link-office"]:
        try:
            write_protected(OFFICE, office_tally_profile(BROKER))
        except (TallyError, OSError, pywintypes.error):
            sys.exit(1)
        sys.exit(0)
    window = tk.Tk()
    TallyWindow(window)
    window.mainloop()
