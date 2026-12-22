from pathlib import Path
import socket
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch
from printlogger.capture import CaptureServer
from printlogger.core import Store, TYPES, MONO, form_values
from printlogger.demo import DemoDirectory
from printlogger.gateway import DirectoryUnavailable, FormRejected

META = dict(owner="OFFICE\\ana",printer="Office Sharp",document="Notice",color=MONO,paper="A4",pages=3,copies=2)
FORM = dict(requesterMode="self",project=TYPES[0],document="Notice",notes="")


class Jobs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = DemoDirectory()
        self.directory.assign("ana@example.org","OFFICE\\admin")
        self.store = Store(self.tmp.name, self.directory)
        self.jid = self.capture()
        self.records, self.output = [], []

    def capture(self):
        path = Path(self.tmp.name)/"incoming.part"
        path.write_bytes(b"driver output")
        return self.store.capture("source-1","ana",META,path)

    def submit(self):
        self.store.act("ana","submit",self.jid, FORM)

    def dispatch(self, meta, path, jid):
        self.output.append((jid,path.read_bytes()))

    def step(self):
        return self.store.step(self.records.append,self.dispatch)

    def state(self):
        return self.store.listing("ana")["jobs"][0]["state"]

    def test_owner_hold_and_delivery(self):
        self.assertFalse(self.step())
        self.assertEqual(self.store.listing("ben")["jobs"],[])
        with self.assertRaises(ValueError): self.store.act("ben","submit",self.jid,FORM)
        self.submit()
        self.submit()
        self.step()
        self.step()
        self.assertFalse(self.step())
        self.assertEqual(self.state(),"sent")
        self.assertEqual(self.output,[(self.jid,b"driver output")])
        self.assertEqual([r["status"] for r in self.records],["Logged","Sent to printer"])
        self.assertEqual(self.capture(),self.jid)
        self.assertFalse(self.step())

    def test_clear_finished_keeps_active_jobs_other_users_and_pending_sync(self):
        def capture(source, owner="ana"):
            path = Path(self.tmp.name) / "incoming.part"
            path.write_bytes(b"driver output")
            return self.store.capture(source, owner, META, path)

        self.submit()
        self.step()
        oldest = capture("first-canceled")
        self.store.act("ana", "cancel", oldest)
        for number in range(15):
            jid = capture(f"canceled-{number}")
            self.store.act("ana", "cancel", jid)
        held = capture("held")
        review = capture("review")
        waiting = capture("waiting")
        self.store.act("ana","submit",waiting,FORM)
        another_user = capture("other-cancel", "ben")
        self.store.act("ben","cancel",another_user)
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET state='review' WHERE id=?", (review,))
        self.assertEqual(self.store.clear_finished("ana"), {"cleared":17})
        self.assertEqual(self.store.clear_finished("ana"), {"cleared":0})
        reloaded = Store(self.tmp.name,self.directory)
        self.assertEqual({j["id"] for j in reloaded.listing("ana")["jobs"]}, {held,review,waiting})
        self.assertEqual([j["id"] for j in reloaded.listing("ben")["jobs"]], [another_user])
        self.step()
        self.assertEqual(self.records[-1]["status"], "Sent to printer")
        self.assertEqual(self.records[-1]["jobId"], self.jid)
        self.assertEqual(self.capture(), self.jid)

    def test_held_job_visible_when_directory_is_unavailable(self):
        with patch.object(self.directory, "workstation", side_effect=DirectoryUnavailable("Directory offline")):
            self.assertEqual(self.store.activity("ana"), {"held": [self.jid]})
            self.assertEqual(self.store.activity("ben"), {"held": []})
            view = self.store.listing("ana")
            self.assertEqual(view["jobs"][0]["id"], self.jid)
            self.assertTrue(view["assignmentBlocked"])
            self.assertEqual(view["warnings"], ["Directory offline"])
            with self.assertRaises(DirectoryUnavailable):
                self.submit()
            self.assertFalse(self.step())

    def test_offline_then_retry_and_terminal_sync(self):
        self.submit()
        def offline(_): raise ConnectionError("offline")
        with self.assertLogs(level="WARNING"):
            self.store.step(offline,self.dispatch)
        self.assertEqual((self.state(),self.output),("waiting",[]))
        self.store.act("ana","retry",self.jid)
        self.step()
        with self.assertLogs(level="WARNING"):
            self.store.step(offline,self.dispatch)
        with self.store.connect() as db: db.execute("UPDATE jobs SET due=0")
        self.step()
        self.assertEqual(len(self.output),1)

    def test_cancel_during_sheet_ack(self):
        self.submit()
        self.store.step(lambda _:self.store.act("ana","cancel",self.jid),self.dispatch)
        self.step()
        self.assertEqual(self.state(),"cancelled")
        self.assertFalse(self.output)
        self.assertEqual(self.records[-1]["status"],"Canceled")

    def test_printer_offline_restart_and_retry_without_duplicate_dispatch(self):
        self.store.printer_ready = lambda name: False
        self.submit()
        self.step()
        job = self.store.listing("ana")["jobs"][0]
        self.assertEqual(job["state"], "waiting")
        self.assertTrue(job["waitingForPrinter"])
        self.assertFalse(self.step())  # backoff
        self.assertFalse(self.output)
        self.store = Store(self.tmp.name, self.directory, printer_ready=lambda name: False)
        self.store.recover()
        self.store.act("ana", "retry", self.jid)
        self.step()
        self.assertEqual([r["status"] for r in self.records], ["Logged"])
        self.assertFalse(self.output)
        self.store.printer_ready = lambda name: name == META["printer"]
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET due=0")
        self.step()
        self.step()
        self.assertFalse(self.step())
        self.assertEqual(self.output, [(self.jid, b"driver output")])
        self.assertEqual([r["status"] for r in self.records], ["Logged", "Logged", "Sent to printer"])
        self.assertEqual({r["jobId"] for r in self.records}, {self.jid})

    def test_cancel_during_printer_check(self):
        for reachable in (True, False):
            with self.subTest(reachable=reachable):
                path = Path(self.tmp.name)/"cancel.part"
                path.write_bytes(b"output")
                jid = self.store.capture(str(reachable),"ana",META,path)
                self.store.act("ana", "submit", jid, FORM)
                def check(name):
                    self.store.act("ana", "cancel", jid)
                    return reachable
                self.store.printer_ready = check
                self.step()
                self.step()
                self.assertEqual(self.state(), "cancelled")
                self.assertFalse(self.output)
                self.assertEqual(self.records[-1]["status"], "Canceled")

    def test_offline_printer_does_not_hold_other_queues(self):
        self.store.printer_ready = lambda name: name == "EPSON"
        self.submit()
        path = Path(self.tmp.name)/"epson.part"
        path.write_bytes(b"epson")
        jid = self.store.capture("epson","ana",dict(META,printer="EPSON"),path)
        self.store.act("ana","submit",jid,FORM)
        self.step()
        self.step()
        self.assertEqual(self.output, [(jid, b"epson")])

    def test_restart_during_handoff(self):
        self.submit()
        with self.store.connect() as db: db.execute("UPDATE jobs SET state='sending'")
        self.store.recover()
        self.step()
        self.assertEqual(self.state(),"review")
        self.assertFalse(self.output)
        self.assertEqual(self.records[-1]["status"],"Needs review")

    def test_failed_handoff_does_not_print_again(self):
        self.submit()
        def uncertain(*_): raise OSError("unknown")
        with self.assertLogs(level="ERROR"):
            self.store.step(self.records.append,uncertain)
        self.step()
        self.assertEqual(self.state(),"review")
        self.assertFalse(self.output)

    def test_overnight_sharp_retry_needs_confirmation_after_restart(self):
        submitted = "2026-12-21T17:45:00+08:00"
        with patch("printlogger.core.now", return_value=submitted):
            self.store.printer_ready = lambda name: False
            self.submit()
            self.step()
        self.store = Store(self.tmp.name, self.directory)
        with patch("printlogger.core.now", return_value="2026-12-22T09:00:00+08:00"):
            self.store.recover()
            self.assertFalse(self.step())
            self.assertEqual(self.store.activity("ana")["held"], [self.jid])
            job = self.store.listing("ana")["jobs"][0]
            self.assertEqual(job["confirmationFor"], "2026-12-21")
            self.assertEqual(job["saved"]["document"], FORM["document"])
            with self.assertRaises(ValueError):
                self.store.act("ana", "retry", self.jid)
            with self.assertRaises(ValueError):
                self.submit()
            self.assertFalse(self.output)
            self.store.act("ana", "submit", self.jid, dict(FORM, confirmPrevious=job["confirmationFor"]))
            self.store.recover()
            self.step()
            self.store.recover()
            self.step()
            self.assertFalse(self.step())
        self.assertEqual(self.output, [(self.jid, b"driver output")])
        self.assertEqual([r["status"] for r in self.records], ["Logged", "Logged", "Sent to printer"])
        self.assertEqual({r["processed"] for r in self.records}, {submitted})
        self.assertEqual({r["jobId"] for r in self.records}, {self.jid})
        self.assertFalse(any("confirmPrevious" in r for r in self.records))

    def test_midnight_during_sheets_ack_holds_and_allows_cancel(self):
        submitted = "2026-12-21T23:59:59+08:00"
        with patch("printlogger.core.now", return_value=submitted) as clock:
            self.submit()
            def acknowledge(record):
                self.records.append(record)
                clock.return_value = "2026-12-22T00:00:02+08:00"
            self.store.step(acknowledge, self.dispatch)
            self.assertEqual(self.state(), "held")
            self.store.act("ana", "cancel", self.jid)
            self.step()
        self.assertFalse(self.output)
        self.assertEqual([r["status"] for r in self.records], ["Logged", "Canceled"])
        self.assertEqual(self.records[-1]["processed"], submitted)
        self.assertFalse((self.store.root / (self.jid + ".spl")).exists())

    def test_confirmation_cannot_be_reused_after_another_overnight_hold(self):
        with patch("printlogger.core.now", return_value="2026-12-21T16:00:00+08:00") as clock:
            self.submit()
            clock.return_value = "2026-12-22T09:00:00+08:00"
            self.step()
            approval = dict(FORM, confirmPrevious="2026-12-21")
            self.store.act("ana", "submit", self.jid, approval)
            clock.return_value = "2026-12-23T09:00:00+08:00"
            self.step()
            with self.assertRaises(ValueError):
                self.store.act("ana", "submit", self.jid, approval)
            self.assertEqual(self.store.listing("ana")["jobs"][0]["confirmationFor"], "2026-12-22")
            self.assertFalse(self.step())
            self.assertFalse(self.output)

    def test_overnight_without_restart_only_pauses_sharp(self):
        with patch("printlogger.core.now", return_value="2026-12-21T12:00:00+08:00"):
            self.submit()
            path = self.store.root / "epson.part"
            path.write_bytes(b"epson")
            other = self.store.capture("second", "ana", dict(META, printer="EPSON"), path)
            self.store.act("ana", "submit", other, FORM)
        with patch("printlogger.core.now", return_value="2026-12-22T08:30:00+08:00"):
            self.step()
            self.assertFalse(self.records)
            self.assertEqual(self.store.activity("ana")["held"], [self.jid])
            self.step()
            self.assertEqual(self.output, [(other, b"epson")])

    def test_independent_counts_classification_and_fields(self):
        directory = self.directory.workstation()
        people, assigned = directory["members"], directory["assignment"]
        def validate(**fields):
            return form_values(META,dict(FORM,**fields),people,assigned)
        val=validate(pages=999,copies=999,caseTitle="Stale",projectName="Stale",color="Colored",clientName="forged")
        self.assertEqual((val["pages"],val["copies"],val["color"],val["classification"],val["caseTitle"],val["projectName"]),(3,2,MONO,"Office","",""))
        self.assertEqual((val["clientName"],val["ownerEmail"]),("Office","ana@example.org"))
        val=form_values(dict(META,pages=None),dict(FORM,pages="5",copies="9"),people,assigned)
        self.assertEqual((val["pages"],val["copies"],val["pagesSource"],val["copiesSource"]),(5,2,"Employee correction","Detected"))
        with self.assertRaises(ValueError): form_values(dict(META,copies=0),FORM,people,assigned)
        with self.assertRaises(ValueError): validate(project="Litigation",caseNo="01-09",clientName="Acme")
        with self.assertRaises(ValueError): validate(project="Others",projectName="X",clientName="Acme")
        with self.assertRaisesRegex(ValueError,"client name"): validate(project="SEC",projectName="Filing",clientName=" ")
        with self.assertRaises(ValueError): validate(requesterMode="another",requester="unauthorized@example.org")
        for p in TYPES[1:]:
            val=validate(project=p,clientName="Acme",other="Audit",projectName="Case review",caseTitle="A v B",caseNo="01-09",requesterMode="another",requester="ben@example.org")
            self.assertEqual((val["requester"],val["requesterEmail"],val["clientName"]),("Ben Cruz","ben@example.org","Acme"))

    def test_roster_change_requires_new_form_before_dispatch(self):
        self.submit()
        def removed(_): raise FormRejected("Select a current employee.")
        self.store.step(removed,self.dispatch)
        self.assertEqual(self.state(),"held")
        self.assertFalse(self.output)
        self.submit()
        self.step()
        self.assertEqual(len(self.output),1)

    def test_default_uses_local_managed_queue(self):
        from printlogger import windows
        with patch.object(windows.win32print,"GetDefaultPrinter",return_value="Office Sharp"), \
             patch.object(windows.winreg,"CreateKey"), patch.object(windows.winreg,"SetValueEx") as remember, \
             patch.object(windows.win32print,"SetDefaultPrinter") as select:
            windows.select_managed_default({"Office Sharp":"Print Logger - Office Sharp"})
            select.assert_called_once_with("Print Logger - Office Sharp")
            remember.assert_called_once()
            self.assertEqual(remember.call_args.args[-1], "Office Sharp")

    def test_saved_sharp_preferences_seed_only_matching_unconfigured_queue(self):
        from printlogger import windows
        pairs = {"Sharp 1": "Managed 1", "Sharp 2": "Managed 2", "Sharp 3": "Managed 3"}
        drivers = {"Sharp 1": "Sharp PCL6", "Managed 1": "Sharp PCL6",
                   "Sharp 2": "Sharp PCL6", "Managed 2": "Sharp PCL6",
                   "Sharp 3": "Sharp PCL6", "Managed 3": "Sharp PS"}
        printers = [{"pPrinterName": queue, "pDriverName": driver} for queue, driver in drivers.items()]
        saved = {"Sharp 1": b"saved driver preferences", "Managed 2": b"manual preferences"}
        with patch.object(windows.win32print, "EnumPrinters", return_value=printers), \
             patch.object(windows, "saved_user_devmode", side_effect=saved.get), \
             patch.object(windows, "set_user_devmode") as apply:
            windows.inherit_sharp_preferences(pairs)
            apply.assert_called_once_with("Managed 1", saved["Sharp 1"])

    def test_upgrade_holds_old_waiting_job_for_client_name(self):
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET state='waiting',form='{}'")
        self.store.recover()
        self.assertEqual(self.state(),"held")
        self.assertFalse(self.step())

    def test_office_enrollment_recovers_a_lost_response_with_same_proof(self):
        import json
        from printlogger.provision import enroll
        settings = Path(self.tmp.name) / "office-setup.json"
        state = Path(self.tmp.name) / "workstation-enrollment.json"
        url = "https://script.google.com/macros/s/sample/exec"
        settings.write_text(json.dumps({"sheetsUrl": url, "setupCode": "a" * 64}), encoding="utf-8")
        with patch("printlogger.provision.post_json") as request, patch("printlogger.provision.Sheets") as gateway:
            request.side_effect = [TimeoutError(), {"ok": True, "device": "PC-WIN", "secret": "b" * 64}]
            with self.assertRaises(TimeoutError):
                enroll(settings, state, "PC-WIN")
            enroll(settings, state, "PC-WIN")
            self.assertEqual(request.call_args_list[0], request.call_args_list[1])
            self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["secret"], "b" * 64)
            gateway.assert_called_once_with(url, "b" * 64, "PC-WIN")

    def test_enrollment_resumes_after_deployment_url_changes(self):
        import json
        from printlogger.provision import enroll
        root = Path(self.tmp.name)
        settings = root / "office-setup.json"
        legacy = root / "workstation-enrollment.json"
        state = root / "workstation-enrollment-PC-WIN.json"
        url = "https://script.google.com/macros/s/current/exec"
        proof = "c" * 64
        secret = "b" * 64
        settings.write_text(json.dumps({"sheetsUrl": url, "setupCode": "a" * 64}), encoding="utf-8")
        legacy.write_text(json.dumps({
            "device": "PC-WIN", "sheetsUrl": "https://script.google.com/macros/s/old/exec", "proof": proof,
        }), encoding="utf-8")
        with patch("printlogger.provision.post_json", return_value={
            "ok": True, "device": "PC-WIN", "secret": secret
        }) as request, patch("printlogger.provision.Sheets") as gateway:
            enroll(settings, state, "PC-WIN", legacy_file=legacy)
            self.assertEqual(request.call_args.args[0], url)
            self.assertEqual(request.call_args.args[1]["proof"], proof)
            gateway.assert_called_once_with(url, secret, "PC-WIN")
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["sheetsUrl"], url)

    def test_two_pcs_with_the_same_hostname_keep_separate_enrollments(self):
        import json
        from printlogger.provision import enroll
        root = Path(self.tmp.name)
        settings = root / "office-setup.json"
        url = "https://script.google.com/macros/s/sample/exec"
        settings.write_text(json.dumps({"sheetsUrl": url, "setupCode": "a" * 64}))
        first, second = root / "first.json", root / "second.json"
        registered = {}
        lost = True

        def server(_, token):
            nonlocal lost
            device, proof = token["device"], token["proof"]
            if registered.setdefault(device, proof) != proof:
                return {"ok": False, "code": "DEVICE_REGISTERED"}
            if device != "PBLAW" and lost:
                lost = False
                raise TimeoutError()
            return {"ok": True, "device": device, "secret": proof}

        with patch("printlogger.provision.post_json", side_effect=server) as post, patch("printlogger.provision.Sheets"):
            enroll(settings, first, "PBLAW")
            with self.assertRaises(TimeoutError):
                enroll(settings, second, "PBLAW")
            alternate = json.loads(second.read_text())["device"]
            self.assertRegex(alternate, r"^PBLAW-[A-F0-9]{12}$")
            enroll(settings, second, "PBLAW")
            enroll(settings, second, "PBLAW")
            self.assertEqual(post.call_count, 4)
        self.assertEqual(json.loads(first.read_text())["device"], "PBLAW")
        self.assertEqual(json.loads(second.read_text())["device"], alternate)
        self.assertEqual(set(registered), {"PBLAW", alternate})

    def test_setup_diagnostics_distinguish_connection_and_directory_failures(self):
        from io import BytesIO
        import socket
        from urllib.error import HTTPError, URLError
        from printlogger.gateway import OfficeConnectionError, Sheets, post_json
        url = "https://script.google.com/macros/s/test/exec"
        with patch("urllib.request.urlopen", side_effect=URLError(socket.gaierror())):
            with self.assertRaisesRegex(OfficeConnectionError, "DNS"):
                post_json(url, {})
        with patch("urllib.request.urlopen", side_effect=HTTPError(url, 403, "Forbidden", None, None)):
            with self.assertRaisesRegex(OfficeConnectionError, "HTTP 403"):
                post_json(url, {})
        sign_in = BytesIO(b"<html>Sign in</html>")
        sign_in.geturl = lambda: "https://accounts.google.com/signin"
        with patch("urllib.request.urlopen", return_value=sign_in):
            with self.assertRaisesRegex(OfficeConnectionError, "requires sign-in"):
                post_json(url, {})
        gateway = Sheets(url, "a" * 64, "PBLAW")
        for code, hint in (("CLOCK_MISMATCH","Sync Windows"), ("DIRECTORY_SETUP","roster")):
            with patch.object(gateway, "_post", return_value={"ok":False,"code":code}):
                with self.assertRaisesRegex(DirectoryUnavailable, hint):
                    gateway.read_workstation()

    def test_existing_key_is_checked_against_new_deployment(self):
        import json
        from printlogger.provision import enroll
        root = Path(self.tmp.name)
        settings = root / "office-setup.json"
        state = root / "workstation-enrollment-PC-WIN.json"
        url = "https://script.google.com/macros/s/current/exec"
        settings.write_text(json.dumps({"sheetsUrl": url, "setupCode": "a" * 64}), encoding="utf-8")
        state.write_text(json.dumps({
            "device": "PC-WIN", "sheetsUrl": "https://script.google.com/macros/s/old/exec",
            "proof": "c" * 64, "secret": "b" * 64,
        }), encoding="utf-8")
        with patch("printlogger.provision.post_json") as request, patch("printlogger.provision.Sheets") as gateway:
            enroll(settings, state, "PC-WIN")
            request.assert_not_called()
            gateway.assert_called_once_with(url, "b" * 64, "PC-WIN")
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["sheetsUrl"], url)

    def test_new_pc_ignores_copied_enrollment_for_other_pc(self):
        import json
        from printlogger.provision import enroll
        root = Path(self.tmp.name)
        settings = root / "office-setup.json"
        legacy = root / "workstation-enrollment.json"
        state = root / "workstation-enrollment-PC-WIN.json"
        url = "https://script.google.com/macros/s/current/exec"
        settings.write_text(json.dumps({"sheetsUrl": url, "setupCode": "a" * 64}), encoding="utf-8")
        prior = {"device": "OTHER-PC", "sheetsUrl": url, "proof": "c" * 64, "secret": "b" * 64}
        legacy.write_text(json.dumps(prior), encoding="utf-8")
        with patch("printlogger.provision.post_json", return_value={
            "ok": True, "device": "PC-WIN", "secret": "d" * 64
        }) as request, patch("printlogger.provision.Sheets") as gateway:
            enroll(settings, state, "PC-WIN", legacy_file=legacy)
            self.assertNotEqual(request.call_args.args[1]["proof"], prior["proof"])
            gateway.assert_called_once_with(url, "d" * 64, "PC-WIN")
        self.assertEqual(json.loads(legacy.read_text(encoding="utf-8")), prior)

    def test_real_lpr_transport(self):
        server=CaptureServer(self.store,{"test":{}}, lambda _:("wire","ana",dict(META)),port=0,authorize=lambda *_:True)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            for order in [(2,3),(3,2)]:
                with socket.create_connection(server.server_address,3) as sock:
                    sock.sendall(b"\x02test\n")
                    self.assertEqual(sock.recv(1),b"\0")
                    for kind in order:
                        data=b"driver-page" if kind==3 else b"Hhost\nPuser\nlfile\nlfile\n"
                        sock.sendall(bytes([kind])+str(len(data)).encode()+b" file\n")
                        self.assertEqual(sock.recv(1),b"\0")
                        sock.sendall(data+b"\0")
                        self.assertEqual(sock.recv(1),b"\0")
            jobs=self.store.listing("ana")["jobs"]
            self.assertEqual(len(jobs),2)
            self.assertEqual(jobs[0]["transportCopies"],2)
            self.assertEqual((Path(self.tmp.name)/(jobs[0]["id"]+".spl")).read_bytes(),b"driver-page")
        finally:
            server.shutdown();server.server_close();thread.join()

    def test_gateway_requires_matching_ack(self):
        from io import BytesIO
        from printlogger.gateway import Sheets
        gateway = Sheets("https://script.google.com/macros/s/test/exec", "x"*32, "PC-A")
        self.submit()
        response = BytesIO(b'{"ok":true,"jobId":"another-job","status":"Logged"}')
        response.geturl = lambda: gateway.url
        with patch("urllib.request.urlopen", return_value=response):
            with self.assertLogs(level="WARNING"):
                self.store.step(gateway,self.dispatch)
        self.assertEqual(self.state(),"waiting")
        self.assertFalse(self.output)

    def test_windows_pipe_uses_signed_in_identity(self):
        import win32api, win32security
        from printlogger.ipc import serve, request
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(),8)
        try:
            sid=win32security.ConvertSidToStringSid(win32security.GetTokenInformation(token,win32security.TokenUser)[0])
        finally:
            token.Close()
        with self.store.connect() as db: db.execute("UPDATE jobs SET sid=?",(sid,))
        name="PrintLoggerTest"+uuid.uuid4().hex
        ready=threading.Event()
        threading.Thread(target=serve,args=(self.store,name,ready),daemon=True).start()
        self.assertTrue(ready.wait(4))
        with self.assertRaisesRegex(ValueError, "administrator must assign"):
            request({"action":"enroll","form":{"name":"Ben Cruz","email":"BEN@EXAMPLE.ORG"}},name)
        administrator = win32security.CreateWellKnownSid(win32security.WinBuiltinAdministratorsSid, None)
        if not win32security.CheckTokenMembership(None, administrator):
            with self.assertRaisesRegex(ValueError, "administrator approval"):
                request({"action":"adminDirectory","isAdmin":True},name)
            with self.assertRaisesRegex(ValueError, "administrator approval"):
                request({"action":"adminAssign","email":"ben@example.org","isAdmin":True},name)
        self.assertFalse(request({"action":"list"},name)["assignmentBlocked"])
        self.assertEqual(request({"action":"list"},name)["jobs"][0]["id"],self.jid)
        request({"action":"submit","id":self.jid,"form":FORM},name)
        with self.store.connect() as db: db.execute("UPDATE jobs SET sid='stranger'")
        self.assertEqual(request({"action":"list","sid":sid},name)["jobs"],[])

    def test_same_windows_account_can_use_new_employee_after_handover(self):
        self.directory.people.pop(0)
        self.assertIn("does not exist or is inactive", self.store.listing("ana")["warnings"][0])
        with self.assertRaisesRegex(ValueError, "does not exist or is inactive"):
            self.submit()
        with self.assertRaisesRegex(ValueError, "pending print jobs"):
            self.store.assign("ben@example.org", "OFFICE\\admin")
        self.store.act("ana", "cancel", self.jid)
        self.store.assign("ben@example.org", "OFFICE\\admin")
        page = Path(self.tmp.name) / "new.part"
        page.write_bytes(b"new employee document")
        self.jid = self.store.capture("source-2", "ana", META, page)
        self.submit()
        self.step()
        self.assertEqual(self.records[0]["owner"], "Ben Cruz")
        self.assertEqual(self.records[0]["windowsAccount"], META["owner"])


if __name__=="__main__":
    unittest.main()
