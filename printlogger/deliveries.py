"""Receive IT file offers in the signed-in Windows session."""
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from urllib.parse import urlsplit

from .provision import save_state
from .updates import fetch_package

DELIVERY_ID = re.compile(r"[a-f0-9]{32}")
BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]')
RESERVED_NAME = re.compile(r"(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]|conin\$|conout\$) *(?:\.|$)", re.I)


def delivery_id(value):
    if not isinstance(value, str) or not DELIVERY_ID.fullmatch(value):
        raise ValueError("Invalid file delivery ID.")
    return value


def validate_delivery(item):
    name = item.get("name")
    if (not isinstance(name, str) or not 0 < len(name.encode("utf-16-le")) <= 510
            or name.endswith((" ", ".")) or BAD_NAME.search(name) or RESERVED_NAME.match(name)):
        raise ValueError("Invalid file delivery name.")
    if item.get("kind") not in ("file", "installer"):
        raise ValueError("Invalid file delivery type.")
    if "autoSave" in item and (item["autoSave"] is not True or item["kind"] != "file"):
        raise ValueError("Only file offers can be saved automatically.")
    delivery_id(item.get("id"))
    return item


def validate_download(item):
    validate_delivery(item)
    url = urlsplit(item.get("url", ""))
    if (url.scheme != "https" or not url.hostname or url.username is not None or url.fragment
            or not re.fullmatch("[a-f0-9]{64}", str(item.get("sha256", "")))
            or type(item.get("size")) is not int or item["size"] < 0
            or (item["kind"] == "installer" and
                (not item["name"].lower().endswith(".exe") or item["size"] == 0))):
        raise ValueError("Invalid file download details.")
    return item


class Deliveries:
    def __init__(self, directory, request):
        self.directory = directory
        self.request = request
        self.lock = threading.Lock()
        self.offer_lock = threading.Lock()
        self.offers = []
        self.next_check = 0

    def state(self, id):
        try:
            return json.loads((self.directory / id / "receipt.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def pending(self, automatic):
        with self.offer_lock:
            if time.monotonic() >= self.next_check:
                self.next_check = time.monotonic() + 60
                receipts = {}
                for item in self.offers:
                    state = self.state(item["id"])
                    if state.get("received"):
                        receipts[item["id"]] = "Launched" if state.get("launched") else "Saved"
                    elif state.get("failed"):
                        receipts[item["id"]] = "Failed"
                    elif state.get("until", 0) > time.time():
                        receipts[item["id"]] = "Postponed"
                result = self.request({"action": "deliveryOffers", "receipts": receipts})
                self.offers = [validate_delivery(item) for item in result.get("deliveries", [])]
            offers = self.offers
        for item in offers:
            if item.get("autoSave", False) != automatic:
                continue
            state = self.state(item["id"])
            if not state.get("received") and state.get("until", 0) <= time.time():
                yield item

    def offer(self):
        return next(self.pending(automatic=False), None)

    def save_pending(self):
        for item in self.pending(automatic=True):
            try:
                self.choose(item["id"], "auto_save")
            except (OSError, ValueError):
                logging.warning("Automatic delivery %s could not be saved. Will check again.", item["id"])

    def watch(self):
        while True:
            try:
                self.save_pending()
            except (OSError, ValueError):
                logging.warning("Could not check for automatic file deliveries. Will retry.")
            time.sleep(60)

    def approved(self, id):
        response = self.request({"action": "deliveryOffers", "id": id})
        offers = response.get("deliveries", [])
        if len(offers) != 1 or offers[0].get("id") != id:
            with self.offer_lock:
                self.next_check = 0
            raise ValueError("IT is no longer offering this file to this PC.")
        return validate_download(offers[0])

    def choose(self, id, choice):
        id = delivery_id(id)
        folder = self.directory / id
        receipt = folder / "receipt.json"
        files = folder / "files"
        if not self.lock.acquire(blocking=False):
            raise ValueError("A file delivery is already in progress.")
        transferring = False
        try:
            state = self.state(id)
            if state.get("received"):
                return state
            if choice == "postpone":
                folder.mkdir(parents=True, exist_ok=True)
                save_state(receipt, {"until": time.time() + 86400})
                return {"postponed": True}
            item = self.approved(id)
            expected = "auto_save" if item.get("autoSave") else "run" if item["kind"] == "installer" else "save"
            if choice != expected:
                raise ValueError("Choose the action shown for this file.")
            transferring = True
            files.mkdir(parents=True, exist_ok=True)
            path = files / item["name"]
            with tempfile.TemporaryDirectory(dir=folder) as stage:
                staged = Path(stage) / "download"
                fetch_package(item, staged)
                if self.approved(id) != item:
                    raise ValueError("IT changed this delivery. Reopen the offer and try again.")
                with open(str(staged) + ":Zone.Identifier", "w", encoding="ascii") as zone:
                    zone.write("[ZoneTransfer]\nZoneId=3\n")
                staged.replace(path)
            if choice == "run":
                os.startfile(path, operation="open", cwd=str(files))
            state = {"received": True, "path": str(path), "launched": choice == "run"}
            save_state(receipt, state)
            return state
        except (OSError, ValueError):
            if transferring and folder.is_dir():
                save_state(receipt, {"failed": True})
            raise
        finally:
            self.lock.release()

    def open_folder(self, id):
        id = delivery_id(id)
        if not self.state(id).get("received"):
            raise ValueError("Save the file before opening its folder.")
        os.startfile(self.directory / id / "files")
        return {}
