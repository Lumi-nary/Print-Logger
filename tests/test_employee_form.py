"""Optional end-to-end UI test. Requires Playwright and Microsoft Edge."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from printlogger.agent import AgentHTTP, check_update_notification, resume_session
from printlogger.demo import Demo
from printlogger.updates import UpdateOffers

try:
    from playwright.sync_api import sync_playwright, expect
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "Playwright is optional")
class EmployeeForm(unittest.TestCase):
    def test_release_notification_and_choices(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            client = data / "client.json"
            client.write_text('{"release":"20261204-155259385"}')
            gateway = Mock()
            release = {"version":"20261207-100000000","displayVersion":"v1.2","changelog":["Clear finished jobs."],
                       "url":"https://updates.example.org/setup.exe","size":100,"sha256":"a"*64}
            gateway._post.return_value = {"ok":True,"release":release}
            updates = UpdateOffers(data,client,gateway)
            incoming = {}
            receive = Mock(return_value={"received": True, "launched": True, "path": "Driver Setup.exe"})
            def backend(body):
                if body["action"] == "updateOffer":
                    return {**updates.offer(), **incoming}
                if body["action"] == "acknowledgeNotice":
                    return updates.acknowledge_notice(body["id"])
                if body["action"] == "deliveryChoice":
                    return receive(body)
                return updates.choose(body["id"],body["choice"])
            server = AgentHTTP(backend, client_file=client, build_info={"build":"20261204-155259385"})
            thread = threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                with patch("printlogger.agent.open_update_window",return_value=True) as opened:
                    reported = check_update_notification(server,None)
                    self.assertEqual(check_update_notification(server,reported),reported)
                    opened.assert_called_once_with(server.update_url)
                with sync_playwright() as pw, patch("printlogger.updates.start_update_task") as start:
                    browser=pw.chromium.launch(channel="msedge",headless=True)
                    page=browser.new_page(viewport={"width":320,"height":700})
                    page.goto(server.update_url)
                    expect(page.get_by_role("heading",name="New update v1.2")).to_be_visible()
                    expect(page.get_by_role("listitem")).to_have_text("Clear finished jobs.")
                    self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                    with page.expect_response(lambda response: response.request.post_data_json.get("action")=="updateChoice") as result:
                        page.get_by_role("button",name="Cancel").click()
                    self.assertFalse(result.value.json()["accepted"])
                    start.assert_not_called()
                    page=browser.new_page()
                    page.goto(server.update_url)
                    expect(page.get_by_role("heading",name="No updates or files available")).to_be_visible()
                    gateway._post.return_value = {"ok":True,"release":{**release,"version":"20261207-110000000"}}
                    updates.next_check=0
                    page.reload()
                    page.get_by_role("button",name="Update",exact=True).click()
                    expect(page.get_by_role("heading",name="Updating Print Logger")).to_be_visible()
                    start.assert_called_once()
                    client.write_text('{"release":"20261207-110000000","defaultMap":{}}')
                    with page.expect_response(lambda resp: resp.request.post_data_json.get("action")=="installedRelease") as status:
                        expect(page.get_by_role("button",name="Done")).to_be_hidden()
                    self.assertEqual(status.value.json()["release"], "20261207-110000000")
                    expect(page.get_by_role("heading",name="Updating Print Logger")).to_be_visible()
                    port, key = resume_session(server.url)
                    server.shutdown()
                    server.server_close()
                    thread.join()
                    server = AgentHTTP(backend, client_file=client, port=port, key=key,
                                       build_info={"build":"20261207-110000000"})
                    thread = threading.Thread(target=server.serve_forever,daemon=True)
                    thread.start()
                    expect(page.get_by_role("heading",name="Update complete")).to_be_visible(timeout=10000)
                    expect(page.get_by_role("button",name="Done")).to_be_visible()
                    page.reload()
                    expect(page.get_by_role("heading",name="Update complete")).to_be_visible()
                    notice = {"id":"online-test", "message":"this is a online test"}
                    gateway._post.return_value = {"ok":True,"release":None,"notice":notice}
                    updates.next_check = 0
                    page = browser.new_page()
                    page.goto(server.update_url)
                    expect(page.get_by_role("heading",name=notice["message"])).to_be_visible()
                    expect(page.get_by_role("button")).to_have_count(1)
                    with page.expect_response(lambda res: res.request.post_data_json.get("action")=="acknowledgeNotice") as ack:
                        page.get_by_role("button",name="OK",exact=True).click()
                    self.assertTrue(ack.value.json()["acknowledged"])
                    gateway._post.assert_called_with({"action":"acknowledgeOnlineTest","id":"online-test"})
                    start.assert_called_once()
                    incoming["delivery"] = {"id": "d"*32, "name": "Driver Setup.exe", "kind": "installer"}
                    page = browser.new_page()
                    page.goto(server.update_url)
                    expect(page.get_by_role("heading", name="Driver Setup.exe")).to_be_visible()
                    receive.assert_not_called()
                    page.get_by_role("button", name="Run installer").click()
                    expect(page.get_by_role("status")).to_contain_text("Installer opened")
                    receive.assert_called_once_with({"action": "deliveryChoice", "id": "d"*32, "choice": "run"})
                    browser.close()
            finally:
                server.shutdown();server.server_close();thread.join()

    def test_employee_workflow(self):
        demo = Demo()
        server = AgentHTTP(demo, demo=True, build_info={"build":"20261207-113000000","version":"1.2.2"})
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            with sync_playwright() as pw:
                browser=pw.chromium.launch(channel="msedge",headless=True)
                page=browser.new_page(viewport={"width":1440,"height":1000})
                errors=[]
                page.on("pageerror",lambda error:errors.append(str(error)))
                page.goto(server.url)
                expect(page.locator("#title")).to_have_text("Client engagement letter.pdf")
                expect(page.locator("#appVersion")).to_have_text("Version: 20261207-113000000 | 1.2.2")
                self.assertGreater(page.locator("#appVersion").bounding_box()["y"],
                                   page.locator("#footerText").bounding_box()["y"])
                clear_jobs=page.get_by_role("button",name="Clear all")
                expect(clear_jobs).to_be_disabled()
                expect(page.locator("#owner")).to_have_value("Ana Reyes")
                demo.store.directory.people.pop(0)
                expect(page.locator("#warning")).to_contain_text("Employee does not exist or is inactive")
                expect(page.locator("#submit")).to_be_disabled()
                demo.store.directory.people.insert(0, {"name":"Ana Reyes", "email":"ana@example.org"})
                expect(page.locator("#warning")).to_be_hidden()
                self.assertTrue(page.locator("#pages").evaluate("(e)=>e.readOnly"))
                self.assertTrue(page.locator("#copies").evaluate("(e)=>e.readOnly"))
                expect(page.locator("#color")).to_be_disabled()
                expect(page.locator("#submit")).to_be_disabled()
                page.get_by_label("BIR",exact=True).check()
                expect(page.locator("#clientName")).to_be_editable()
                expect(page.locator("#projectName")).to_be_editable()
                expect(page.locator("#caseTitle")).to_be_hidden()
                page.get_by_label("Litigation",exact=True).check()
                page.locator("#caseTitle").fill("Acme v Demo")
                page.locator("#caseNo").fill("001-02")
                expect(page.locator("#submit")).to_be_disabled()
                page.locator("#clientName").fill("Acme")
                expect(page.locator("#submit")).to_be_enabled()
                page.get_by_label("Administrative/Office/Billing",exact=True).check()
                expect(page.locator("#clientName")).to_have_value("Office")
                self.assertFalse(page.locator("#clientName").is_editable())
                page.get_by_label("SEC",exact=True).check()
                expect(page.locator("#clientName")).to_have_value("")
                page.get_by_label("Administrative/Office/Billing",exact=True).check()
                expect(page.locator("#caseTitle")).to_be_hidden()
                expect(page.locator("#caseTitle")).to_have_value("")
                page.get_by_label("Another employee",exact=True).check()
                page.locator("#requester").select_option("ben@example.org")
                page.locator("#notes").fill("Office copy")
                if os.getenv("PRINTLOGGER_TEST_SCREENSHOT"):
                    page.screenshot(path=os.environ["PRINTLOGGER_TEST_SCREENSHOT"],full_page=True)
                for width in (320,768,1024,1440):
                    page.set_viewport_size({"width":width,"height":850})
                    self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
                page.get_by_role("button",name="Submit and print").click()
                expect(page.locator("#status")).to_have_text("Waiting for Google Sheets")
                records, output = [], []
                demo.store.printer_ready = lambda name: False
                demo.store.step(records.append,lambda *args:output.append(args[2]))
                expect(page.locator("#status")).to_have_text("Waiting for printer",timeout=8000)
                expect(page.locator("#message")).to_contain_text("retry automatically")
                self.assertFalse(output)
                demo.store.printer_ready = lambda name: True
                with page.expect_response(lambda r: r.request.method == "POST" and
                                          r.request.post_data_json.get("action") == "retry") as retry:
                    page.get_by_role("button",name="Retry now").click()
                self.assertTrue(retry.value.ok)
                # A Sharp job still waiting on a later day needs a fresh decision.
                with demo.store.connect() as db:
                    db.execute("UPDATE jobs SET processed='2000-01-01T17:00:00+08:00' WHERE state='waiting'")
                demo.store.step(records.append,lambda *args:output.append(args[2]))
                expect(page.locator("#status")).to_have_text("Confirm before printing",timeout=8000)
                expect(page.locator("#message")).to_contain_text("Check the printer")
                expect(page.locator("#retry")).to_be_hidden()
                expect(page.locator("#notes")).to_have_value("Office copy")
                self.assertFalse(output)
                page.get_by_role("button",name="Confirm and print").click()
                expect(page.locator("#status")).to_have_text("Waiting for Google Sheets")
                demo.store.step(records.append,lambda *args:output.append(args[2]))
                expect(page.locator("#status")).to_have_text("Sent to printer",timeout=8000)
                self.assertEqual((records[0]["requester"],records[0]["classification"]),("Ben Cruz","Office"))
                self.assertEqual(len(output),1)
                page.get_by_role("button",name="Office expense summary.pdf").click()
                self.assertTrue(page.locator("#pages").is_editable())
                self.assertTrue(page.locator("#copies").evaluate("(e)=>e.readOnly"))
                page.locator("#cancel").click()
                page.locator("#discard").click()
                expect(page.locator("#status")).to_have_text("Canceled")
                # The Epson stream has 175 impressions, but Windows lost the
                # selected-page and copy counts. Exercise confirmation through the UI.
                path=Path(demo.temp.name)/"range.part"
                path.write_bytes(b"rendered demo")
                demo.store.capture("range",demo.sid,dict(document="Selected pages",printer="EPSON",
                    owner="Demo",color="Colored",paper="A4",pages=None,copies=None,renderedImpressions=175),path)
                page.get_by_role("button",name="Selected pages").click()
                expect(page.locator("#copies")).to_be_editable()
                expect(page.locator("#copies")).to_have_value("")
                page.locator("#copies").fill("35")
                expect(page.locator("#pages")).to_have_value("5")
                clear_jobs.click()
                expect(page.get_by_role("status").filter(has_text="Cleared 2 jobs from the list.")).to_be_visible()
                expect(page.locator("#jobs").get_by_role("button")).to_have_count(1)
                expect(page.locator("#copies")).to_have_value("35")
                expect(clear_jobs).to_be_disabled()
                page.get_by_label("Administrative/Office/Billing",exact=True).check()
                page.get_by_role("button",name="Submit and print").click()
                expect(page.locator("#status")).to_have_text("Waiting for Google Sheets")
                while demo.store.step(records.append,lambda *args:output.append(args[2])):
                    pass
                self.assertEqual((records[-1]["pages"],records[-1]["copies"]),(5,35))
                expect(page.locator("#status")).to_have_text("Sent to printer")
                clear_jobs.click()
                expect(page.locator("#emptyVersion")).to_be_visible()
                expect(page.locator("#emptyVersion")).to_have_text("Version: 20261207-113000000 | 1.2.2")
                self.assertEqual(errors,[])
                browser.close()
        finally:
            server.shutdown();server.server_close();thread.join();demo.temp.cleanup()
