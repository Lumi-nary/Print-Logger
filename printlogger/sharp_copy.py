"""Read-only photocopy account totals, separate from VNC job labels."""
import datetime as dt
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from printlogger.sharp_tally import TallyError, take_snapshot


def _when(reading):
    return dt.datetime.fromisoformat(reading["time"].replace("Z", "+00:00")).astimezone()


def compare(current, baseline):
    """Keep unmatched and reset meters out of the known page changes."""
    def by_name(reading):
        return {" ".join(name.casefold().split()): (name, count)
                for name, count in reading["accounts"]}

    now = by_name(current)
    if not baseline or current["serial"] != baseline["serial"] or _when(current) < _when(baseline):
        return [(name, count, None, "") for name, count in sorted(now.values(), key=lambda r: -r[1])]
    old = by_name(baseline)
    rows = []
    for key, (name, count) in now.items():
        if key not in old:
            rows.append((name, count, None, "New"))
        elif count < old[key][1]:
            rows.append((name, count, None, "Reset"))
        else:
            rows.append((name, count, count - old[key][1], ""))
    rows.extend((old[key][0], None, None, "Missing") for key in old.keys() - now.keys())
    return sorted(rows, key=lambda r: (-(r[2] or 0), not r[3], r[0].casefold()))


def fetch_counts():
    from utilities.SharpTallySync import get_login
    login = get_login()
    if not login:
        raise TallyError("Set up the printer login in Sharp Tally Sync first.")
    data = take_snapshot(*login, mode="copy-scan")
    return {"time": data["capturedAt"], "serial": data["serial"],
            "accounts": [[name, copies] for name, copies, _ in data["accounts"]]}


def baseline_file():
    from utilities.SharpTallySync import DATA
    return DATA / "copy-baseline.bin"


class CopyAccounts(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title("SharpPanel • Copy accounts")
        self.geometry("620x520")
        self.minsize(540, 350)
        self.transient(parent)
        self.status = tk.StringVar()
        self.period = tk.StringVar()
        self.current = self.baseline = None
        top = ttk.Frame(self, padding=12)
        top.pack(fill="x")
        ttk.Label(top, text="Copy pages by account", font=("Segoe UI", 13, "bold")).pack(side="left")
        self.refresh_btn = ttk.Button(top, text="Refresh", command=self.refresh)
        self.refresh_btn.pack(side="right")
        self.start_btn = ttk.Button(top, text="Use reading as baseline", command=self.set_baseline)
        self.start_btn.pack(side="right", padx=8)
        ttk.Label(self, textvariable=self.status, wraplength=510).pack(anchor="w", padx=12)
        ttk.Label(self, textvariable=self.period).pack(anchor="w", padx=12, pady=(4, 10))
        ttk.Label(self, wraplength=510, text="Source is the copier’s user counters via Sharp Tally. "
                  "Shared accounts can include several people. The panel omits account names on "
                  "individual Copy jobs.").pack(side="bottom", padx=12, pady=10, anchor="w")
        listing = ttk.Frame(self)
        listing.pack(fill="both", expand=True, padx=12)
        self.table = ttk.Treeview(listing, columns=("Account", "Since baseline", "Meter total", "Note"),
                                  show="headings", height=12)
        for col, width, anchor in zip(self.table["columns"], (230, 120, 110, 80), ("w", "e", "e", "center")):
            self.table.heading(col, text=col, anchor=anchor)
            self.table.column(col, width=width, minwidth=55, anchor=anchor)
        self.table.tag_configure("active", background="#e2f4eb")
        scroll = ttk.Scrollbar(listing, command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.table.pack(fill="both", expand=True)
        self.refresh()

    def refresh(self):
        self.refresh_btn.state(["disabled"])
        self.start_btn.state(["disabled"])
        self.status.set("Reading the copier’s account counters…")
        result = queue.Queue()

        def work():
            try:
                result.put(fetch_counts())
            except TallyError as exc:
                result.put(str(exc))
            except Exception:
                result.put("Could not read counts. Check the saved login in Sharp Tally Sync.")

        def done():
            try:
                value = result.get_nowait()
            except queue.Empty:
                self.after(100, done)
                return
            self.refresh_btn.state(["!disabled"])
            if isinstance(value, str):
                self.status.set(value)
                return
            self.current = value
            self.start_btn.state(["!disabled"])
            try:
                from utilities.SharpTallySync import read_protected
                self.baseline = read_protected(baseline_file())
                self.render()
            except Exception:
                self.baseline = None
                self.render()
                self.status.set("Cannot read the local baseline. Showing meter totals only.")

        threading.Thread(target=work, daemon=True).start()
        self.after(100, done)

    def render(self):
        rows = compare(self.current, self.baseline)
        self.table.delete(*self.table.get_children())
        for name, count, delta, note in rows:
            self.table.insert("", "end", values=(name, "—" if delta is None else delta,
                              "—" if count is None else count, note), tags=("active",) if delta else ())
        stamp = "%d %b %Y, %H:%M:%S"
        end = _when(self.current).strftime(stamp)
        changes = [r[2] for r in rows if r[2] is not None]
        if changes:
            self.period.set(f"{_when(self.baseline).strftime(stamp)}  →  {end}  (local time)")
            skipped = len(rows) - len(changes)
            self.status.set(f"{sum(changes):,} copy pages across {sum(n > 0 for n in changes)} active accounts."
                            + (f" {skipped} unmatched or reset meters excluded." if skipped else ""))
        else:
            self.period.set(f"Meter reading on {end}  (local time)")
            self.status.set("No comparable baseline. Save this reading, then refresh after copying.")

    def set_baseline(self):
        if not messagebox.askyesno("Copy accounts", "Start measuring from the displayed reading? "
                                   "This replaces the local comparison for this Windows user. "
                                   "The copier’s counters stay unchanged.", parent=self):
            return
        try:
            from utilities.SharpTallySync import write_protected
            write_protected(baseline_file(), self.current)
        except Exception:
            return messagebox.showerror("Copy accounts", "Could not save the local baseline.", parent=self)
        self.baseline = self.current
        self.render()
