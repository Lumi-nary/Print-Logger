import unittest
from unittest.mock import call, patch

import utilities.SharpTallySync as app
from printlogger.sharp_tally import _read_accounts, TallyError


EXPORT = (b"User Name,Printer:Black & White:Pages used,Copy:BW:Pages used,"
          b"Scan:Color:Pages used,Scan:BW:Pages used,Scan to HDD:BW:Pages used\n"
          b"Ana,102,53,12,7,1\n")


class DailySync(unittest.TestCase):
    def test_export(self):
        self.assertEqual(_read_accounts(EXPORT, "all"), [["Ana", 102, 53, 20]])
        self.assertEqual(_read_accounts(EXPORT, "print"), [["Ana", 102]])
        self.assertEqual(_read_accounts(EXPORT, "copy-scan"), [["Ana", 53, 20]])
        with self.assertRaises(TallyError):
            _read_accounts(EXPORT.replace(b"Printer:", b"Other:"), "all")

    @patch.object(app, "read_protected", return_value=None)
    @patch.object(app, "take_snapshot")
    def test_unlinked_run_never_prompts(self, take, read):
        with self.assertRaises(TallyError):
            app.sync_daily()
        take.assert_not_called()

    @patch.object(app.time, "sleep")
    @patch.object(app, "read_protected")
    @patch.object(app, "Sheets")
    @patch.object(app, "take_snapshot")
    def test_retries_keep_original_reading(self, take, sheets, read, sleep):
        read.side_effect = [{"url":"url", "key":"key", "device":"device"},
                            {"username":"user", "password":"pass"}]
        take.return_value = dict(mode="all", id="first", serial="SHARP1", capturedAt="stamp",
                                 accounts=_read_accounts(EXPORT, "all"))
        send = sheets.return_value.sync_sharp_tally
        send.side_effect = [app.OfficeConnectionError(), {}, app.OfficeConnectionError(), {}]
        self.assertEqual(app.sync_daily(), ("stamp", []))
        take.assert_called_once_with("user", "pass", mode="all")
        first, second, retry, last = send.call_args_list
        self.assertEqual(first, retry)
        self.assertEqual(retry, last)
        self.assertEqual(first.args[0]["accounts"], [["Ana", 102]])
        self.assertEqual(second.args[0]["accounts"], [["Ana", 53, 20]])
        self.assertEqual(first.args[0]["capturedAt"], second.args[0]["capturedAt"])
        self.assertEqual(second.args[0]["mode"], "copy-scan")
        self.assertNotEqual(first.args[0]["id"], second.args[0]["id"])
        self.assertEqual(sleep.call_args_list, [call(10), call(30)])
