"""Poll the office-approved production release and apply it between print operations."""
from contextlib import contextmanager
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit
import urllib.request

import pywintypes
import win32file
from .provision import save_state

VERSION = re.compile(r"[0-9]{8}-[0-9]{9}")
MAX_PACKAGE = 256 * 1024 * 1024


@contextmanager
def print_access(data, exclusive=False):
    # Windows releases the handle even if either process is stopped or crashes.
    try:
        handle = win32file.CreateFile(str(data / "print-access.lock"), win32file.GENERIC_READ,
                                      0 if exclusive else win32file.FILE_SHARE_READ, None,
                                      win32file.OPEN_ALWAYS, 0, None)
    except pywintypes.error as exc:
        if exc.winerror != 32:
            raise
        yield False
        return
    try:
        yield True
    finally:
        handle.Close()


def approved(gateway, current):
    return release_from_reply(gateway._post({"action":"productionUpdate", "supportsPrompt":True}), current)


def release_from_reply(ack, current):
    if ack.get("ok") is not True or "release" not in ack:
        raise ValueError("The office server did not confirm its production release.")
    item = ack["release"]
    if item is None:
        return None
    if not isinstance(item, dict) or not VERSION.fullmatch(str(item.get("version",""))):
        raise ValueError("Invalid production version.")
    if item["version"] <= current:
        return None
    url = urlsplit(item.get("url",""))
    if (url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None
            or not re.fullmatch("[a-f0-9]{64}", str(item.get("sha256","")))
            or type(item.get("size")) is not int or not 0 < item["size"] <= MAX_PACKAGE):
        raise ValueError("Invalid production package details.")
    return item


def installed_release(client_file):
    version = json.loads(client_file.read_text(encoding="utf-8-sig"))["release"]
    if not VERSION.fullmatch(version):
        raise ValueError("Invalid installed release.")
    return version


def offer_id(item):
    return item["version"] + ":" + item["sha256"]


def read_decision(data):
    try:
        return json.loads((data/"update-decision.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def start_update_task():
    command = Path(os.environ["SystemRoot"]) / "System32" / "schtasks.exe"
    subprocess.run([str(command), "/Run", "/TN", "Office Print Logger Update"],
                   check=True, capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)


class UpdateOffers:
    def __init__(self, data, client_file, gateway):
        self.data, self.client_file, self.gateway = data, client_file, gateway
        self.lock = threading.Lock()
        self.item = None
        self.notice = None
        self.next_check = 0

    def offer(self):
        with self.lock:
            if time.monotonic() >= self.next_check:
                self.next_check = time.monotonic() + 60
                self.item = None
                self.notice = None
                reply = self.gateway._post({"action":"productionUpdate","supportsPrompt":True,"supportsNotice":True})
                self.item = release_from_reply(reply, installed_release(self.client_file))
                notice = reply.get("notice")
                if isinstance(notice,dict) and isinstance(notice.get("id"),str) and isinstance(notice.get("message"),str):
                    self.notice = {"id":notice["id"],"message":notice["message"][:240]}
            if self.notice:
                return {"offer":None,"notice":self.notice}
            item = self.item
            if item:
                decision = read_decision(self.data)
                if decision.get("id") == offer_id(item) and (decision.get("accepted") or decision.get("until",0)>time.time()):
                    return {"offer":None}
                version = item.get("displayVersion")
                notes = item.get("changelog")
                return {"offer":{"id":offer_id(item), "build":item["version"],
                                 "version":version[:32] if isinstance(version,str) else item["version"],
                                 "changelog":[line[:240] for line in notes[:12] if isinstance(line,str)] if isinstance(notes,list) else []}}
            return {"offer":None}

    def acknowledge_notice(self, notice_id):
        with self.lock:
            if not self.notice or self.notice["id"] != notice_id:
                raise ValueError("This test has ended.")
            reply = self.gateway._post({"action":"acknowledgeOnlineTest","id":notice_id})
            if reply.get("ok") is not True:
                self.next_check = 0
                raise ValueError(reply.get("message","Apps Script could not confirm your response."))
            self.notice = None
            return {"acknowledged":True}

    def delivery_offers(self, id, receipts=None):
        from .deliveries import delivery_id

        request = {"action": "deliveryOffers", "supportsAutoSave": True}
        if id is not None:
            request["id"] = delivery_id(id)
        else:
            build = installed_release(self.client_file)
            request["build"] = build
            info = Path(__file__).resolve().parent.parent / "build-info.json"
            if info.is_file():
                metadata = json.loads(info.read_text(encoding="ascii"))
                if metadata.get("build") == build:
                    request["version"] = metadata.get("version")
            if isinstance(receipts, dict):
                request["receipts"] = {delivery_id(k): v for k, v in receipts.items()
                                       if v in ("Saved", "Launched", "Failed", "Postponed")}
        reply = self.gateway._post(request)
        # A deployment that predates file delivery can still serve Print Logger updates.
        if id is None and reply == {"ok": False}:
            return {"deliveries": []}
        if reply.get("ok") is not True or not isinstance(reply.get("deliveries"), list):
            raise ValueError("The office server could not confirm file delivery.")
        return {"deliveries": reply["deliveries"]}

    def choose(self, offered_id, choice):
        if choice not in ("update", "cancel"):
            raise ValueError("Choose Update or Cancel.")
        with self.lock:
            item = approved(self.gateway, installed_release(self.client_file)) if choice=="update" else self.item
            if not item or offer_id(item) != offered_id:
                if choice == "cancel":
                    return {"accepted":False}
                self.next_check = 0
                raise ValueError("This release is no longer available. Close this window and check again.")
            prev = read_decision(self.data)
            if prev.get("id") == offered_id and prev.get("accepted"):
                return {"accepted":True}
            accepted = choice=="update"
            save_state(self.data/"update-decision.json",
                       {"id":offered_id,"accepted":accepted,"until":0 if accepted else time.time()+86400})
        if accepted:
            try:
                start_update_task()
            except (OSError, subprocess.SubprocessError):
                logging.exception("Could not start the update task immediately. It will retry on schedule.")
        return {"accepted":accepted}


def fetch_package(item, target):
    digest = hashlib.sha256()
    size = 0
    with urllib.request.urlopen(item["url"], timeout=45) as response, target.open("xb") as dest:
        if urlsplit(response.geturl()).scheme != "https":
            raise ValueError("Production download requires HTTPS.")
        while chunk := response.read(1024 * 1024):
            size += len(chunk)
            if size > item["size"]:
                raise ValueError("Production package exceeds its approved size.")
            digest.update(chunk)
            dest.write(chunk)
    if size != item["size"] or digest.hexdigest() != item["sha256"]:
        raise ValueError("Production package failed verification.")


def check(data, client_file, gateway):
    decision = read_decision(data)
    if decision.get("accepted") is not True:
        return
    item = approved(gateway, installed_release(client_file))
    if item is None or decision.get("id") != offer_id(item):
        return
    with tempfile.TemporaryDirectory(prefix="update-", dir=data) as stage:
        target = Path(stage) / "PrintLogger-Employee-Setup.exe"
        fetch_package(item, target)
        if approved(gateway, installed_release(client_file)) != item or read_decision(data) != decision:
            return
        with print_access(data, exclusive=True) as idle:
            if not idle:
                logging.info("Deferring production update while printing.")
                return
            if installed_release(client_file) >= item["version"]:
                return
            subprocess.run([str(target), "--apply-update", item["version"]], check=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
            if installed_release(client_file) != item["version"]:
                raise RuntimeError("Setup did not install the approved release.")
    logging.info("Installed production release %s", item["version"])
