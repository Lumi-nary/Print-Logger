"""Offline checks for the MX-M356NV completed lists and account meters."""
import asyncio
import importlib.util
from pathlib import Path
import queue
import sys
import unittest
from unittest.mock import Mock, patch


libs = Path(__file__).resolve().parents[1] / "build" / "sharp-libs"
with patch.object(sys, "path", [str(libs), *sys.path]):
    if importlib.util.find_spec("PIL") is None:
        raise unittest.SkipTest("Install utilities/requirements-sharp-panel.txt to test Sharp OCR")
    from PIL import Image
    from printlogger import sharp_jobs as jobs
    from printlogger.sharp_copy import compare, fetch_counts
    from utilities.SharpPanel import Panel


FONT = {c: Image.frombytes("1", (8, 16), bits) for bits, c in jobs._CELLS.items()}


def label(frame, x, y, text):
    for i, letter in enumerate(text):
        frame.paste("white", (x + 8*i, y, x + 8*i + 8, y + 16), FONT[letter])


def screen(page, total=13, rows=8):
    frame = Image.new("RGB", (840, 670), "#3e3e3e")
    frame.paste("#0066ff", (160, 117, 280, 120))
    label(frame, 203, 125, "Scan to")
    frame.paste("#cac8c7", (551, 183, 644, 224))
    frame.paste("black", (551, 224, 644, 242))
    label(frame, 566, 225, "Complete")
    frame.paste("white", (501, 243, 533, 244))
    for n, y in ((page, 223), (total, 247)):
        label(frame, 517 - 4*len(str(n)), y, str(n))
    for enabled, y in ((page > 1, 307), (page < total, 361)):
        if enabled:
            frame.paste("#cac8c7", (500, y-14, 536, y+14))
    for i in range(rows):
        y = 189 + 34*i
        label(frame, 95, y, "Test Person")
        label(frame, 228, y, f"12:0{i} 05/06 00{i+1}/00{i+1} Send OK")
    return frame


def copy_screen(page, total=13, rows=8):
    frame = screen(page, total, 0)
    frame.paste("#3e3e3e", (160, 117, 280, 120))
    frame.paste("#0066ff", (32, 117, 150, 120))
    label(frame, 65, 125, "Print Job")
    for i in range(rows):
        y = 189 + 34*i
        label(frame, 95, y, "Copy")
        label(frame, 228, y, "12:04 05/06 001/001 OK")
    return frame


class ScanList(unittest.TestCase):
    def test_copy_rows_keep_repeated_times_and_last_row(self):
        image = copy_screen(1)
        self.assertIsNone(jobs.scan_page(image))
        self.assertEqual(jobs.completed_page(image, False), (1, 13))
        self.assertIsNone(jobs.completed_page(screen(1), False))
        self.assertNotEqual(jobs.page_digest(image, False), jobs.page_digest(copy_screen(2), False))
        rows = asyncio.run(jobs.read_rows(image, False))
        self.assertEqual(len(rows), 8)
        for i, row in rows:
            self.assertTrue(jobs.valid(row))
            self.assertEqual(row[:7], ["05/06", "12:04", "Copy", "Copy", "001/001", "Sets", "OK"])
            self.assertEqual(jobs._cells(jobs.row_image(image, i, False), 46, 6, 4), "Copy")
        image.paste("#3e3e3e", (95, 189, 220, 205))
        label(image, 95, 189, "Test Person")
        self.assertEqual(asyncio.run(jobs.read_rows(image, False))[0][1][2:4], ["Print", "Test Person"])

    def test_row_alignment_and_page_identity(self):
        first = screen(1)
        for i in range(8):
            row = jobs.row_image(first, i, True)
            self.assertEqual(jobs._cells(row, 179, 6, 5), f"12:0{i}")
            self.assertEqual(jobs._cells(row, 339, 6, 7), "Send OK")
        self.assertNotEqual(jobs.page_digest(first, True), jobs.page_digest(screen(2), True))
        self.assertNotEqual(jobs.page_digest(first, True), jobs.page_digest(first, False))

    def test_page_guards(self):
        for n in range(1, 14):
            self.assertEqual(jobs.scan_page(screen(n)), (n, 13))
        for xy in [(175, 118), (557, 193), (505, 243), (507, 361)]:
            f = screen(1)
            f.putpixel(xy, (0, 0, 0))
            self.assertIsNone(jobs.scan_page(f))
        self.assertIsNone(jobs.scan_page(None))
        self.assertIsNone(jobs.scan_page(screen(1).resize((744, 593))))

    def test_scan_fields_and_partial_last_page(self):
        with patch.object(sys, "path", [str(libs), *sys.path]):
            if importlib.util.find_spec("winrt") is None:
                self.skipTest("Windows OCR is optional outside the viewer build")
            for n in (0, 4, 8):
                rows = asyncio.run(jobs.read_rows(screen(13, rows=n), True))
                self.assertEqual(len(rows), n)
                for i, row in rows:
                    self.assertTrue(jobs.valid(row))
                    self.assertEqual(row[:7], ["05/06", f"12:0{i}", "Scan", "Test Person",
                                                f"00{i+1}/00{i+1}", "Pages", "Send OK"])

    def make_panel(self):
        p = Panel.__new__(Panel)
        for attr in ("mode", "read", "read_all", "foot", "status", "kind", "allow"):
            setattr(p, attr, Mock())
        p.kind.get.return_value = "Scan"
        p.allow.get.return_value = True
        p.foot.winfo_children.return_value = []
        p.connection = Mock()
        p.root = Mock()
        p.disconnecting = False
        p.frame = screen(1)
        p.reading = p.batch = None
        p.events = queue.Queue()
        p.review, p.pages = [], set()
        p.render = Mock()
        return p

    def test_stopping_invalidates_pending_page_turn(self):
        p = self.make_panel()
        p.frame = screen(2)
        p.all_pages()
        p.connection.tap.assert_called_once_with(*jobs.PAGE_UP)
        _, callback = p.root.after.call_args.args
        p.all_pages()
        callback()
        self.assertIsNone(p.batch)
        p.root.after.assert_called_once()

    def test_read_all_rewinds_and_skips_pages_already_in_review(self):
        p = self.make_panel()
        p.frame = screen(3)
        p.pages.add(jobs.page_digest(screen(1), True))
        turns = []
        callbacks = []

        def turn(x, y):
            current, total = jobs.scan_page(p.frame)
            target = current + (1 if (x, y) == jobs.PAGE_DOWN else -1)
            self.assertTrue(1 <= target <= total)
            turns.append(target)
            p.frame = screen(target, rows=4 if target == total else 8)

        def read(page):
            current, total = page
            rows = [(i, ["05/06", "12:00", "Scan", "Test", "001/001", "Pages", "Send OK", ""])
                    for i in range(4 if current == total else 8)]
            p.reading = object()
            p.receive_rows(p.reading, page, p.frame, True, jobs.page_digest(p.frame, True), rows)

        p.connection.tap.side_effect = turn
        p.root.after.side_effect = lambda delay, fn, *args: callbacks.append((fn, args))
        p.extract = read
        p.all_pages()
        for _ in range(50):
            if not callbacks:
                break
            fn, args = callbacks.pop(0)
            fn(*args)
        self.assertIsNone(p.batch)
        self.assertEqual(turns, [2, 1, *range(2, 14)])
        self.assertEqual(len(p.pages), 13)
        self.assertEqual(len(p.review), 92)

    def test_no_taps_without_permission_or_on_wrong_screen(self):
        p = self.make_panel()
        p.allow.get.return_value = False
        p.all_pages()
        p.allow.get.return_value = True
        p.frame = Image.new("RGB", (840, 670))
        p.all_pages()
        p.connection.tap.assert_not_called()
        self.assertFalse(p.batch)

    def test_copy_batch_stops_on_tab_change(self):
        p = self.make_panel()
        p.frame = copy_screen(2)
        p.all_pages()
        p.kind.set.assert_called_once_with("Print / Copy")
        p.connection.tap.assert_called_once_with(*jobs.PAGE_UP)
        p.frame = screen(1)
        p.turn_page((1, 13), 1)
        self.assertIsNone(p.batch)
        self.assertEqual(p.connection.tap.call_count, 1)


class CopyMeters(unittest.TestCase):
    def test_compare_handles_missing_new_and_reset_counters(self):
        old = dict(time="2026-03-10T00:00:00Z", serial="test", accounts=[["A", 5], ["B", 3], ["C", 4]])
        new = dict(time="2026-03-11T00:00:00Z", serial="test", accounts=[["a", 9], ["B", 2], ["D", 10]])
        self.assertEqual(compare(new, old), [("a", 9, 4, ""), ("B", 2, None, "Reset"),
                                            ("C", None, None, "Missing"), ("D", 10, None, "New")])
        for baseline in (None, dict(old, serial="other"), dict(old, time="2026-03-12T00:00:00Z")):
            self.assertTrue(all(r[2] is None for r in compare(new, baseline)))

    def test_counter_fetch_only_retains_copy_pages(self):
        tally = Mock()
        tally.get_login.return_value = ("test", "example")
        with patch.dict(sys.modules, {"utilities.SharpTallySync": tally}), patch("printlogger.sharp_copy.take_snapshot") as get:
            get.return_value = dict(capturedAt="now", serial="test", accounts=[["A", 123, 999]])
            self.assertEqual(fetch_counts()["accounts"], [["A", 123]])
            get.assert_called_once_with("test", "example", mode="copy-scan")
