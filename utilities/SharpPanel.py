"""Interactive Sharp viewer. All data stays local until the operator exports a CSV."""
import asyncio
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

from PIL import Image, ImageTk
from printlogger.sharp_jobs import (HEADERS, PAGE_DOWN, PAGE_UP, completed_page, export_rows, page_digest,
                                    read_rows, row_image, scan_page, valid)
from printlogger.sharp_copy import CopyAccounts

from printlogger.sharp_tally import PRINTER

HOST = PRINTER
SIZE = (840, 670)


class Panel:
    def __init__(self, root):
        self.root = root
        root.title("SharpPanel • Completed jobs")
        root.geometry("1120x610")
        root.minsize(930, 530)
        self.frame = self.connection = None
        self.disconnecting = False
        self.placeholder = "Sharp panel offline"
        self.events = queue.Queue()
        self.review = []
        self.pages = set()
        self.batch = self.reading = None
        self.allow = tk.BooleanVar()
        self.status = tk.StringVar(value="Connect to the office Sharp or open a native panel image.")
        self.kind = tk.StringVar(value="Print / Copy")
        self.count = tk.StringVar(value="0 rows")
        bar = ttk.Frame(root, padding=10)
        bar.pack(fill="x")
        ttk.Label(bar, text="MX-M356NV   ·   " + HOST, font=("Segoe UI", 11, "bold")).pack(side="left")
        self.link = ttk.Button(bar, text="Connect", command=self.toggle)
        self.link.pack(side="left", padx=12)
        self.control = ttk.Checkbutton(bar, text="Enable panel taps", variable=self.allow, state="disabled")
        self.control.pack(side="left")
        ttk.Button(bar, text="Open image", command=self.open_image).pack(side="right")
        self.accounts = None
        ttk.Button(bar, text="Copy accounts", command=self.copy_accounts).pack(side="right", padx=8)
        ttk.Label(root, textvariable=self.status, padding=(10, 0, 10, 8),
                  wraplength=880).pack(fill="x")
        body = ttk.Panedwindow(root, orient="horizontal")
        body.pack(fill="both", expand=True, padx=10)
        self.canvas = tk.Canvas(body, bg="#16242c", highlightthickness=0, width=570)
        self.canvas.bind("<Configure>", self.draw)
        self.canvas.bind("<Button-1>", self.tap)
        body.add(self.canvas, weight=6)
        right = ttk.Frame(body, padding=(10, 0))
        body.add(right, weight=5)
        tools = ttk.Frame(right)
        tools.pack(fill="x")
        self.mode = ttk.Combobox(tools, textvariable=self.kind, values=("Print / Copy", "Scan"), width=12,
                                 state="readonly")
        self.mode.pack(side="left")
        self.read = ttk.Button(tools, text="Read visible page", command=self.extract)
        self.read.pack(side="left", padx=6)
        self.read_all = ttk.Button(tools, text="Read all pages", command=self.all_pages)
        self.read_all.pack(side="left")
        ttk.Label(tools, textvariable=self.count).pack(side="right")
        ttk.Label(right, text="Open Job Status → Print Job or Scan to → Complete. "
                  "Enable panel taps for all pages. Double-click a row to review it.",
                  wraplength=400).pack(anchor="w", pady=7)
        listing = ttk.Frame(right)
        listing.pack(fill="both", expand=True)
        self.table = ttk.Treeview(listing, columns=HEADERS[:5]+("Status",), show="headings", height=10)
        for name, title, width in zip(self.table["columns"], ("Day", "Time", "Type", "Label / address", "Count", "Status"),
                                      (52, 52, 52, 133, 72, 72)):
            self.table.heading(name, text=title)
            self.table.column(name, width=width, minwidth=35)
        self.table.tag_configure("review", background="#ffedc4")
        scroll = ttk.Scrollbar(listing, command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.table.pack(side="left", fill="both", expand=True)
        self.table.bind("<Double-1>", self.edit)
        self.table.bind("<<TreeviewSelect>>", self.preview)
        self.sample = ttk.Label(right)
        self.sample.pack(anchor="w", pady=5)
        ttk.Label(right, text="Print and copy counts are sets. Scan labels are destinations. "
                  "Use Copy accounts for pages per account. Copy rows omit user names.", wraplength=410).pack(anchor="w")
        self.foot = foot = ttk.Frame(right, padding=(0, 8))
        foot.pack(fill="x")
        for title, callback in (("Review", self.edit), ("Remove", self.remove), ("Clear", self.clear), ("Save CSV", self.save)):
            ttk.Button(foot, text=title, command=callback).pack(side="left", padx=2)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)

    def copy_accounts(self):
        if self.accounts is None or not self.accounts.winfo_exists():
            self.accounts = CopyAccounts(self.root)
        else:
            self.accounts.deiconify()
            self.accounts.lift()

    def toggle(self):
        if self.connection:
            if self.batch:
                self.finish_read("Reading stopped.")
            self.disconnecting = True
            self.connection.disconnect()
            self.allow.set(False)
            self.control.configure(state="disabled")
            self.link.configure(state="disabled")
            self.status.set("Disconnecting…")
            return
        pw = simpledialog.askstring("Sharp panel", "VNC password for " + HOST +
            "\nUse only on the trusted office network. VNC is unencrypted.\nThe password is not saved.", show="*", parent=self.root)
        if not pw:
            return
        if not pw.isascii():
            return messagebox.showerror("Sharp panel", "This VNC viewer requires an ASCII password.", parent=self.root)
        self.frame = None
        self.link.configure(text="Disconnect")
        self.connection_status("Connecting to the Sharp panel…")
        try:
            from printlogger.sharp_panel import PanelConnection
            self.connection = PanelConnection(HOST, pw, self.events)
            self.connection.start()
        except Exception as exc:
            self.events.put(("end", f"Could not start the VNC viewer ({type(exc).__name__}). Check the SharpPanel installation."))

    def connection_status(self, message):
        self.status.set(message)
        self.placeholder = message
        self.draw()

    def poll(self):
        while not self.events.empty():
            action, data = self.events.get_nowait()
            if action == "status" and not self.disconnecting:
                self.connection_status(data)
            elif action == "frame" and self.connection and not self.disconnecting:
                first = self.frame is None
                self.frame = data
                self.draw()
                if first:
                    self.control.configure(state="normal")
                    self.status.set("Connected. Panel taps are off until enabled.")
            elif action == "end":
                if self.batch:
                    self.finish_read("Reading stopped.")
                    data += " Reading stopped. Previously read rows are still available."
                self.allow.set(False)
                self.connection = None
                self.disconnecting = False
                self.control.configure(state="disabled")
                self.link.configure(text="Connect", state="normal")
                self.frame = None
                self.connection_status(data)
            elif action == "ocr":
                self.receive_rows(*data)
        self.root.after(100, self.poll)

    def draw(self, event=None):
        self.canvas.delete("all")
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        if self.frame is None:
            self.canvas.create_text(w//2, h//2, text=self.placeholder, fill="white", width=max(1, w-42),
                                    justify="center", font=("Segoe UI", 15))
            return
        self.scale = min(w/self.frame.width, h/self.frame.height)
        size = tuple(max(1, round(n*self.scale)) for n in self.frame.size)
        self.origin = ((w-size[0])//2, (h-size[1])//2)
        self.photo = ImageTk.PhotoImage(self.frame.resize(size))
        self.canvas.create_image(*self.origin, image=self.photo, anchor="nw")

    def tap(self, event):
        if self.batch or not self.connection or not self.allow.get() or self.frame is None:
            return
        x, y = int((event.x-self.origin[0])/self.scale), int((event.y-self.origin[1])/self.scale)
        if 0 <= x < self.frame.width and 0 <= y < self.frame.height:
            self.connection.tap(x, y)

    def open_image(self):
        if self.connection:
            return self.status.set("Disconnect before opening an image.")
        path = filedialog.askopenfilename(filetypes=[("Panel image", "*.png *.bmp")])
        if path:
            with Image.open(path) as image:
                self.frame = image.convert("RGB")
            self.draw()
            self.status.set("Local image. Panel taps are disabled.")

    def set_reading(self, busy):
        state = "disabled" if busy else "normal"
        self.mode.configure(state="disabled" if busy else "readonly")
        self.read.configure(state=state)
        self.read_all.configure(text="Stop reading" if self.batch else "Read all pages",
                                state="normal" if self.batch else state)
        for button in self.foot.winfo_children():
            button.configure(state=state)

    def finish_read(self, message):
        self.batch = self.reading = None
        self.set_reading(False)
        self.status.set(message)

    def all_pages(self):
        if self.batch:
            return self.finish_read("Stopped reading. Completed pages are still in the review.")
        page = scan_page(self.frame)
        self.batch_scan = bool(page)
        if not page:
            page = completed_page(self.frame, False)
        if not self.connection or self.disconnecting or not page:
            return self.status.set("Connect and open the Print Job or Scan to Complete list on the live panel.")
        if not self.allow.get():
            return self.status.set("Enable panel taps so SharpPanel can turn the list pages.")
        self.kind.set("Scan" if self.batch_scan else "Print / Copy")
        self.batch = object()
        self.set_reading(True)
        self.visit_page(page, rewind=True)

    def visit_page(self, page, rewind=False):
        number, total = page
        if rewind and number > 1:
            self.turn_page(page, -1)
        elif page_digest(self.frame, self.batch_scan) in self.pages:
            self.next_page(page)
        else:
            self.extract(page)

    def next_page(self, page):
        number, total = page
        if number == total:
            rows = [row for row, _ in self.review if (row[2] == "Scan") == self.batch_scan]
            check = sum(not valid(row) for row in rows)
            self.finish_read(f"Finished {total} pages. {len(rows)} {self.kind.get()} rows in review, "
                             f"{check} incomplete. Check rows before exporting.")
        else:
            self.turn_page(page, 1)

    def turn_page(self, page, step):
        number, total = page
        target = number + step
        if (not self.connection or not self.allow.get() or self.disconnecting
                or completed_page(self.frame, self.batch_scan) != page or not 1 <= target <= total):
            return self.finish_read("Stopped before turning the page. Check the list and enable panel taps.")
        run = self.batch
        self.status.set(f"Moving to page {target} of {total}…")
        self.connection.tap(*(PAGE_UP if step < 0 else PAGE_DOWN))
        deadline = time.monotonic() + 10

        def wait_for_page(previous=None):
            if run is not self.batch:
                return
            if not self.allow.get() or time.monotonic() >= deadline:
                return self.finish_read(f"Stopped waiting for page {target}. Check the list and retry.")
            # A VNC update can paint the counter before it paints the rows.
            # Never send a second tap while waiting for a stable target page.
            current = completed_page(self.frame, self.batch_scan)
            if current == (target, total):
                digest = page_digest(self.frame, self.batch_scan)
                if digest == previous:
                    return self.visit_page(current, rewind=step < 0)
            else:
                digest = None
            self.root.after(400, wait_for_page, digest)

        self.root.after(400, wait_for_page)

    def extract(self, page=None):
        if self.frame is None or self.frame.size != SIZE:
            return self.status.set("Open the native 840 × 670 Sharp panel, without desktop or window borders.")
        frame = self.frame.copy()
        if scan_page(frame):
            self.kind.set("Scan")
        elif completed_page(frame, False):
            self.kind.set("Print / Copy")
        scan = self.batch_scan if page else self.kind.get() == "Scan"
        digest = page_digest(frame, scan)
        if digest in self.pages:
            return self.status.set("This page is already in the review.")
        token = self.reading = object()
        self.set_reading(True)
        self.status.set(f"Reading page {page[0]} of {page[1]}…" if page else "Reading the visible page…")
        def work():
            try:
                result = asyncio.run(read_rows(frame, scan))
            except Exception as exc:
                result = "OCR failed (%s). Check Windows language support." % type(exc).__name__
            self.events.put(("ocr", (token, page, frame, scan, digest, result)))
        threading.Thread(target=work, daemon=True).start()

    def receive_rows(self, token, page, frame, scan, digest, rows):
        if token is not self.reading:
            return
        self.reading = None
        if isinstance(rows, str):
            return self.finish_read(rows)
        if page:
            if completed_page(self.frame, scan) != page or page_digest(self.frame, scan) != digest:
                return self.finish_read("The list changed during reading. Check the current page and retry.")
            if (page[0] < page[1] and len(rows) != 8) or (page[1] > 1 and not rows):
                return self.finish_read(f"Page {page[0]} looks incomplete. Check the panel and retry.")
        if rows and not any(any(row[j] for j in (0, 1, 3, 4, 6)) for _, row in rows):
            return self.finish_read("No readable jobs found. Check that the matching Complete list is open.")
        if rows:
            self.pages.add(digest)
        first = len(self.review)
        for i, row in rows:
            self.review.append((row, row_image(frame, i, scan)))
        self.render()
        if rows and not page:
            self.table.see(str(first))
            self.table.selection_set(str(first))
        if page:
            self.next_page(page)
        else:
            incomplete = sum(not valid(row) for _, row in rows)
            hint = "Check destination names." if scan else "Use Copy accounts to see photocopy usage by account."
            self.finish_read(f"Read {len(rows)} rows, {incomplete} incomplete. " + hint)

    def render(self):
        self.table.delete(*self.table.get_children())
        for i, (row, _) in enumerate(self.review):
            self.table.insert("", "end", iid=str(i), values=row[:5]+[row[6]], tags=() if valid(row) else ("review",))
        self.count.set("%d rows" % len(self.review))
        self.sample.configure(image="")

    def preview(self, event=None):
        if self.table.selection():
            self.strip = ImageTk.PhotoImage(self.review[int(self.table.selection()[0])][1])
            self.sample.configure(image=self.strip)

    def edit(self, event=None):
        if self.reading or self.batch or not self.table.selection():
            return
        row, strip = self.review[int(self.table.selection()[0])]
        dialog = tk.Toplevel(self.root)
        dialog.title("Check the original row")
        dialog.transient(self.root)
        dialog.grab_set()
        original = ImageTk.PhotoImage(strip.resize((strip.width * 2, 56)))
        label = ttk.Label(dialog, image=original)
        label.image = original
        label.grid(row=0, columnspan=2, padx=10, pady=10)
        fields = {}
        for i in (0, 1, 2, 3, 4, 6):
            ttk.Label(dialog, text=HEADERS[i]).grid(row=i+1, column=0, sticky="w", padx=10)
            fields[i] = ttk.Entry(dialog, width=62)
            fields[i].insert(0, row[i])
            fields[i].grid(row=i+1, column=1, sticky="w", pady=3)
        def apply():
            for i, field in fields.items():
                row[i] = field.get().strip()
            row[5] = "Pages" if row[2] == "Scan" else "Sets"
            self.render()
            dialog.destroy()
        ttk.Button(dialog, text="Apply", command=apply).grid(row=8, column=1, pady=10)

    def remove(self):
        for i in sorted(map(int, self.table.selection()), reverse=True):
            self.review.pop(i)
        self.render()

    def clear(self):
        if self.review and not messagebox.askyesno("Clear", "Discard all rows in this review?"):
            return
        self.review.clear()
        self.pages.clear()
        self.render()

    def save(self):
        if not self.review or not all(valid(row) for row, _ in self.review):
            return self.status.set("Read a page and correct or remove amber rows first.")
        path = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if path:
            try:
                with open(path, "w", newline="", encoding="utf-8-sig") as stream:
                    export_rows(stream, (row for row, _ in self.review))
                self.status.set("Saved " + path)
            except OSError as exc:
                self.status.set(str(exc))

    def close(self):
        if self.review and not messagebox.askyesno("Exit", "Close and discard the in-memory review?"):
            return
        if self.connection:
            self.connection.disconnect()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    Panel(root)
    root.mainloop()
