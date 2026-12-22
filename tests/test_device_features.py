import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from printlogger.core import Store
from printlogger.deliveries import Deliveries, validate_delivery
from printlogger.diagnostics import flush_events, queue_recent_reviews
from printlogger.rendered import complete_counts, REMOTE, UEL
from printlogger.updates import approved, check, UpdateOffers, print_access


class DeviceFeatures(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def counts(self, content, printer, pages=None, copies=None, repeats=1):
        path = self.root / "render.prn"
        path.write_bytes(content)
        meta = dict(printer=printer,pages=pages,copies=copies)
        complete_counts(meta,path,repeats)
        self.assertEqual(path.read_bytes(),content)
        return meta["pages"],meta["copies"],meta["transportCopies"]

    def test_epson_expanded_copies_and_embedded_ejects(self):
        header = REMOTE + b"LD\x00\x00\x1b\x00\x00\x00"
        # One compressed raster row containing two literal form feeds.
        page = b"\x1bi\x00\x01\x02\x02\x00\x01\x00\x01\x0c\x0c\r\x0c"
        self.assertEqual(self.counts(header+page*6,"EPSON L1250",copies=3),(2,3,1))
        self.assertEqual(self.counts(header+page*6,"EPSON L1250",pages=6,copies=3),(2,3,1))
        self.assertEqual(self.counts(header+page[:-3],"EPSON",copies=1),(None,None,1))
        self.assertEqual(self.counts(b"\x0c"*10,"EPSON"),(None,None,1))

    def test_sharp_and_other_copy_settings(self):
        sharp = UEL+b"@PJL JOB\r\n@PJL SET QTY=3\r\n@PJL ENTER LANGUAGE=PCLXL\r\n"
        sharp += b"raster\n@PJL SET COPIES=42\n"+UEL+b"@PJL SET ORIGINALCOUNTINFO=2\r\n@PJL EOJ\r\n"+UEL
        self.assertEqual(self.counts(sharp,"Sharp",copies=1),(2,3,1))
        self.assertEqual(self.counts(sharp,"Sharp",repeats=2),(2,6,2))
        self.assertEqual(self.counts(b"\x1bE\x1b&l0O\x1b&l4X","HP",1),(None,4,1))
        self.assertEqual(self.counts(b"%!PS-Adobe-3.0\n/#copies 5 def\n%%Page: 1 1\n","PS",1),(None,5,1))

    def test_high_copy_counts_for_selected_pages(self):
        path = self.root / "render.prn"
        header = REMOTE + b"\x1b\0\0\0"
        for selected in ((1,6), range(2,7)):
            pages = [b"\x1b(D\x04\0test\x1bi\0\0\x02\x01\0\x01\0"+bytes([i])+b"\r\x0c" for i in selected]
            for copies in (10,35,50):
                for payload in (b"".join(pages)*copies, b"".join(page*copies for page in pages)):
                    path.write_bytes(header + payload)
                    for spool_pages,spool_copies in [(len(selected),1),(6,copies)]:
                        meta = dict(printer="EPSON L1250 Series",pages=spool_pages,copies=spool_copies)
                        complete_counts(meta,path,1)
                        self.assertEqual((meta["pages"],meta["copies"]),(len(selected),copies))
                    meta = dict(printer="EPSON L1250 Series",pages=len(selected)*copies,copies=1)
                    complete_counts(meta,path,1)
                    self.assertIsNone(meta["copies"])
                    self.assertIsNone(meta["pages"])
                    self.assertEqual(meta["renderedImpressions"],len(selected)*copies)
                pjl = UEL + f"@PJL SET QTY={copies}\r\n@PJL ENTER LANGUAGE=PCLXL\r\n".encode()
                pjl += UEL + f"@PJL SET ORIGINALCOUNTINFO={len(selected)}\r\n@PJL EOJ\r\n".encode()+UEL
                self.assertEqual(self.counts(pjl,"Sharp",6,1),(len(selected),copies,1))

    def test_unsupported_driver_counts_remain_editable(self):
        path = self.root / "opaque.prn"
        path.write_bytes(b"vendor stream")
        meta = dict(printer="HP",pages=6,copies=1)
        complete_counts(meta,path,1)
        self.assertEqual((meta["suggestedPages"],meta["suggestedCopies"]),(6,1))
        self.assertEqual((meta["pages"],meta["copies"]),(None,None))

    def test_escpr_page_frames_and_hardware_copies(self):
        def packet(op, data=b""):
            return b"\x1bp"+len(data).to_bytes(4,"little")+op+data
        page=packet(b"sttp")+packet(b"dsnd",b"endp")+packet(b"endp",b"\x01")
        rendered=b"\x1b(R\x07\0\0ESCPRJ"+packet(b"setc",b"\x03")+page*2+packet(b"endj")
        self.assertEqual(self.counts(rendered,"EPSON L6390",copies=1),(2,3,1))

    def test_hp_dispatch_short_write_and_no_replay_after_write_error(self):
        import pywintypes
        from printlogger import windows
        from printlogger.core import PrinterHandoffError
        path=self.root/"render"
        path.write_bytes(b"abcdef")
        info=dict(pDriverName="Microsoft IPP Class Driver",pPrintProcessor="winprint")
        meta=dict(printer="HP Smart Tank 210-220 series [000000]")
        with patch.object(windows,"win32print") as spool, patch.object(windows,"v4_driver",return_value=True):
            spool.GetPrinter.return_value=info
            spool.EnumPrintProcessorDatatypes.return_value=("RAW",)
            spool.StartDocPrinter.side_effect=[pywintypes.error(1804,"StartDocPrinter","Invalid datatype"),30]
            spool.WritePrinter.side_effect=[2,4]
            windows.send_raw(meta,path,"id")
            self.assertEqual([call.args[2][2] for call in spool.StartDocPrinter.call_args_list],["XPS_PASS","RAW"])
            self.assertEqual([call.args[1] for call in spool.WritePrinter.call_args_list],[b"abcdef",b"cdef"])
            spool.reset_mock()
            spool.StartDocPrinter.side_effect=[31]
            spool.WritePrinter.side_effect=pywintypes.error(63,"WritePrinter","Error")
            with self.assertRaisesRegex(PrinterHandoffError,"Windows error 63"):
                windows.send_raw(meta,path,"id")
            spool.StartDocPrinter.assert_called_once()
            spool.AbortPrinter.assert_called_once()

    def test_ipp_dispatch_prefers_raw_when_it_is_the_queue_default(self):
        import pywintypes
        from printlogger import windows
        from printlogger.core import PrinterHandoffError

        path = self.root / "ipp-render"
        path.write_bytes(b"rendered test")
        meta = {"printer":"HP000000 (HP Smart Tank 210-220 series)"}
        with patch.object(windows,"win32print") as spool, patch.object(windows,"v4_driver",return_value=True):
            spool.GetPrinter.return_value = {
                "pDriverName":"Microsoft IPP Class Driver", "pPrintProcessor":"winprint", "pDatatype":"RAW"
            }
            spool.EnumPrintProcessorDatatypes.return_value = ("RAW", "XPS_PASS")
            spool.StartDocPrinter.return_value = 32
            spool.WritePrinter.return_value = len(b"rendered test")
            windows.send_raw(meta, path, "id")
            spool.StartDocPrinter.assert_called_once_with(spool.OpenPrinter.return_value, 1,
                                                         ("Print Logger id", None, "RAW"))
            spool.WritePrinter.assert_called_once_with(spool.OpenPrinter.return_value, b"rendered test")

            spool.reset_mock()
            spool.StartDocPrinter.side_effect = pywintypes.error(1060, "StartDocPrinter", "Missing service")
            with self.assertRaisesRegex(PrinterHandoffError, "Windows error 1060"):
                windows.send_raw(meta, path, "id")
            spool.StartDocPrinter.assert_called_once()
            spool.WritePrinter.assert_not_called()

    def test_debug_offline_retry_and_expiry(self):
        store = Store(self.root,None)
        file = self.root/"tmp"
        file.touch()
        job = store.capture("job","sid",dict(printer="Epson",owner="PC/user"),file)
        store.act("sid","cancel",job)
        gateway = Mock()
        gateway._post.side_effect = OSError
        with self.assertRaises(OSError):
            flush_events(store,gateway,"build")
        with store.connect() as db:
            db.execute("UPDATE device_events SET at=? WHERE state='held'",(int(time.time())-86401,))
        gateway._post.side_effect = lambda req: {"ok":True,"accepted":[e["id"] for e in req["events"]]}
        self.assertTrue(flush_events(store,gateway,"build"))
        events = gateway._post.call_args.args[0]["events"]
        self.assertEqual([e["state"] for e in events],["cancelled"])
        self.assertFalse(flush_events(store,gateway,"build"))

    def test_approved_package_install_and_busy_retry(self):
        previous,new = "20261203-123000000","20261204-121000000"
        client=self.root/"client.json"
        client.write_text(json.dumps(dict(release=previous)))
        payload=b"test package"
        url="https://office.example/setup.exe"
        manifest=dict(url=url,version=new,size=len(payload),sha256=hashlib.sha256(payload).hexdigest())
        gateway=Mock()
        gateway._post.return_value=dict(ok=True,release=manifest)
        offers = UpdateOffers(self.root,client,gateway)
        first = offers.offer()["offer"]
        def download(*args,**kwargs):
            stream=BytesIO(payload)
            stream.geturl=lambda:url
            return stream
        def install(args,**kwargs):
            self.assertEqual(Path(args[0]).read_bytes(),payload)
            self.assertEqual(args[1:],["--apply-update",new])
            client.write_text(json.dumps(dict(release=new)))
        with patch("urllib.request.urlopen",side_effect=download) as fetch, \
                patch("subprocess.run",side_effect=install) as run, \
                patch("printlogger.updates.start_update_task") as start:
            check(self.root,client,gateway)
            self.assertEqual(offers.choose(first["id"],"cancel"),{"accepted":False})
            self.assertIsNone(offers.offer()["offer"])
            check(self.root,client,gateway)
            fetch.assert_not_called()
            start.assert_not_called()
            self.assertEqual(offers.choose(first["id"],"update"),{"accepted":True})
            start.assert_called_once()
            with print_access(self.root) as available:
                self.assertTrue(available)
                check(self.root,client,gateway)
            run.assert_not_called()
            manifest["sha256"]="0"*64
            check(self.root,client,gateway)
            with self.assertRaisesRegex(ValueError,"no longer available"):
                offers.choose(first["id"],"update")
            updated=offers.offer()["offer"]
            self.assertNotEqual(updated["id"],first["id"])
            offers.choose(updated["id"],"update")
            with self.assertRaisesRegex(ValueError,"verification"):
                check(self.root,client,gateway)
            run.assert_not_called()
            manifest["sha256"]=hashlib.sha256(payload).hexdigest()
            offers.choose(first["id"],"update")
            check(self.root,client,gateway)
            check(self.root,client,gateway)
            run.assert_called_once()
        self.assertIsNone(approved(gateway,new))

    def test_file_delivery_saves_only_and_installer_launch_needs_approval(self):
        payload = b"test file"
        item = dict(id="b"*32, name="Office Guide.pdf", kind="file", url="https://office.example/guide.pdf",
                    size=len(payload), sha256=hashlib.sha256(payload).hexdigest())
        request = Mock(return_value={"deliveries":[item]})
        downloads = self.root / "Deliveries"
        delivery = Deliveries(downloads, request)

        def download(*args, **kwargs):
            stream = BytesIO(payload)
            stream.geturl = lambda: item["url"]
            return stream

        with patch("urllib.request.urlopen", side_effect=download) as fetch, patch("os.startfile") as launch:
            self.assertEqual(delivery.offer()["name"], item["name"])
            fetch.assert_not_called()
            with self.assertRaisesRegex(ValueError, "Choose the action"):
                delivery.choose(item["id"], "run")
            result = delivery.choose(item["id"], "save")
            saved = Path(result["path"])
            self.assertEqual(saved.read_bytes(), payload)
            self.assertIn("ZoneId=3", Path(str(saved) + ":Zone.Identifier").read_text())
            launch.assert_not_called()
            self.assertIsNone(delivery.offer())

            installer = dict(item, id="c"*32, name="Driver Setup.exe", kind="installer")
            request.side_effect = [{"deliveries":[installer]}, {"deliveries":[]}]
            with self.assertRaisesRegex(ValueError, "no longer offering"):
                delivery.choose(installer["id"], "run")
            launch.assert_not_called()
            request.side_effect = None
            request.return_value = {"deliveries":[installer]}
            result = delivery.choose(installer["id"], "run")
            self.assertTrue(result["launched"])
            launch.assert_called_once_with(Path(result["path"]), operation="open", cwd=str(Path(result["path"]).parent))
            self.assertEqual(delivery.choose(installer["id"], "run"), result)
            self.assertEqual(launch.call_count, 1)
        with self.assertRaisesRegex(ValueError,"Invalid file delivery name"):
            validate_delivery(dict(item, name=r"..\wrong.exe"))

    def test_inventory_poll_reports_build_version_and_receipts(self):
        client = self.root / "client.json"
        build = "20261214-012345678"
        client.write_text(json.dumps({"release":build}))
        (self.root / "build-info.json").write_text(json.dumps({"build":build,"version":"1.2.8"}))
        gateway = Mock()
        gateway._post.return_value = {"ok":True,"deliveries":[]}
        with patch("printlogger.updates.__file__", str(self.root / "printlogger" / "updates.py")):
            UpdateOffers(self.root,client,gateway).delivery_offers(None, {"a"*32:"Saved","b"*32:"untrusted"})
        gateway._post.assert_called_once_with({"action":"deliveryOffers","supportsAutoSave":True,
            "build":build,"version":"1.2.8","receipts":{"a"*32:"Saved"}})

    def test_automatic_delivery_saves_only_marked_files_and_retries(self):
        payload = b"automatic delivery"
        file = dict(id="d"*32, name="Guide.pdf", kind="file", url="https://office.example/guide.pdf",
                    size=len(payload), sha256=hashlib.sha256(payload).hexdigest(), autoSave=True)
        installer = dict(file, id="e"*32, name="Driver Setup.exe", kind="installer")
        del installer["autoSave"]
        items = {item["id"]:item for item in (file, installer)}
        request = lambda body: {"deliveries":[items[body["id"]]] if "id" in body else list(items.values())}
        delivery = Deliveries(self.root / "Deliveries", request)

        def download(*args, **kwargs):
            stream = BytesIO(payload)
            stream.geturl = lambda: file["url"]
            return stream

        with patch("urllib.request.urlopen", side_effect=OSError("offline")), self.assertLogs(level="WARNING"):
            delivery.save_pending()
        self.assertFalse(delivery.state(file["id"]).get("received"))
        self.assertTrue(delivery.state(file["id"])["failed"])
        with patch("urllib.request.urlopen", side_effect=download) as fetch, patch("os.startfile") as launch:
            self.assertEqual(delivery.offer(), installer)
            delivery.save_pending()
            delivery.save_pending()
            saved = delivery.state(file["id"])
            self.assertEqual(Path(saved["path"]).read_bytes(), payload)
            with patch.object(delivery, "request", wraps=request) as poll:
                delivery.next_check = 0
                delivery.save_pending()
                poll.assert_called_once_with({"action":"deliveryOffers","receipts":{file["id"]:"Saved"}})
            self.assertFalse(saved["launched"])
            self.assertEqual(delivery.offer(), installer)
            with self.assertRaisesRegex(ValueError, "Choose the action"):
                delivery.choose(installer["id"], "auto_save")
            fetch.assert_called_once()
            launch.assert_not_called()

    def test_preupgrade_review_recovers_only_recent_error_code(self):
        store=Store(self.root,None)
        spool=self.root/"tmp"
        spool.touch()
        jid=store.capture("source","sid",dict(owner="PC/user",printer="HP"),spool)
        with store.connect() as db:
            db.execute("UPDATE jobs SET state='review',error='Check the destination queue before reprinting.'")
            db.execute("DELETE FROM device_events")
        log=self.root/"broker.log"
        def write_error(when):
            timestamp=time.strftime("%Y-%m-%d %H:%M:%S",time.localtime(when))
            log.write_text(f"{timestamp},123 ERROR Printer dispatch needs review for {jid}\n"
                           "Traceback (most recent call last):\n"
                           "pywintypes.error: (1804, 'StartDocPrinter', 'private detail')\n")
        write_error(time.time()-86500)
        queue_recent_reviews(store,log)
        with store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM device_events").fetchone()[0],0)
        write_error(time.time()-3600)
        queue_recent_reviews(store,log)
        queue_recent_reviews(store,log)
        with store.connect() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT message FROM device_events")],
                             ["StartDocPrinter failed (Windows error 1804)"])
