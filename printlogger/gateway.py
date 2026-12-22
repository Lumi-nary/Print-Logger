"""Signed, idempotent requests to the office-owned Apps Script deployment."""
import base64
import hashlib
import hmac
import json
import logging
import socket
import ssl
import threading
import time
import urllib.request
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit


class FormRejected(ValueError):
    """The roster or form changed while the job was waiting for Sheets."""


class DirectoryUnavailable(ValueError):
    """The live roster could not be fetched."""


class OfficeConnectionError(ValueError):
    """A safe diagnostic for the workstation making the request."""


def post_json(url, body):
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            if urlsplit(response.geturl()).hostname == "accounts.google.com":
                raise OfficeConnectionError("Google requires sign-in. IT must check anonymous access on the office Apps Script deployment.")
            try:
                reply = json.loads(response.read(2 * 1024 * 1024))
            except (ValueError, UnicodeError) as exc:
                raise OfficeConnectionError("Google returned a page instead of an Apps Script response. Check the deployed /exec URL and its access settings.") from exc
    except HTTPError as exc:
        if exc.code in (401, 403):
            action = "Check the Apps Script deployment access and this PC's web filter."
        elif exc.code in (404, 405, 410):
            action = "Check that the installer points to the active /exec deployment."
        elif exc.code in (407, 511):
            action = "Check this PC's proxy or network sign-in."
        else:
            action = "Check this PC's connection or retry after a Google service error."
        raise OfficeConnectionError(f"Office Apps Script returned HTTP {exc.code}. {action}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        reason = exc.reason if isinstance(exc, URLError) else exc
        if isinstance(reason, socket.gaierror):
            message = "This PC could not resolve Google. Check its DNS and proxy settings."
        elif isinstance(reason, ssl.SSLError):
            message = "This PC could not establish a secure connection to Google. Check its Windows date, time and proxy certificate."
        elif isinstance(reason, TimeoutError):
            message = "The connection to Google timed out on this PC. Check its internet connection and proxy."
        else:
            message = "This PC could not connect to Google. Check its internet connection, proxy and firewall."
        raise OfficeConnectionError(message) from exc
    if not isinstance(reply, dict):
        raise OfficeConnectionError("The office deployment returned an unexpected Apps Script response.")
    return reply


class Sheets:
    def __init__(self, url, secret, device):
        if not url.startswith("https://script.google.com/macros/s/") or not url.endswith("/exec"):
            raise ValueError("Set the Google Apps Script deployment URL ending in /exec.")
        if len(secret) < 32:
            raise ValueError("Configure a workstation signing key of at least 32 characters.")
        self.url, self.key, self.device = url, secret.encode("utf-8"), device.upper()
        self._lock = threading.Lock()
        self._directory = None
        self._next_refresh = 0
        self._directory_error = "Could not reach the employee directory."

    def _post(self, record, *, scope=None):
        data = base64.b64encode(json.dumps(record, ensure_ascii=False).encode()).decode()
        timestamp = str(int(time.time()))
        sig = hmac.new(self.key, (timestamp + "." + data).encode(), hashlib.sha256).hexdigest()
        body = dict(device=self.device, time=timestamp, data=data, signature=sig)
        if scope:
            body["scope"] = scope
        return post_json(self.url, body)

    def sync_sharp_tally(self, snapshot):
        reply = self._post(snapshot, scope="sharp-tally")
        if reply.get("code") == "CLOCK_MISMATCH":
            raise OfficeConnectionError("Sync the Windows clock and try again.")
        if reply.get("ok") is not True or reply.get("id") != snapshot["id"]:
            raise OfficeConnectionError(reply.get("message") or
                                        "Google did not accept the tally. Check that the Sharp tally update is deployed.")
        return reply

    def workstation(self):
        with self._lock:
            if time.monotonic() >= self._next_refresh:
                try:
                    self._directory = self.read_workstation()
                    self._next_refresh = time.monotonic() + 60
                except Exception as exc:
                    self._directory_error = str(exc) if isinstance(exc, (DirectoryUnavailable, OfficeConnectionError)) else (
                        "Could not read the employee directory from Google. Check this PC’s internet connection and the Apps Script deployment access.")
                    logging.warning("Employee directory refresh failed on %s (%s): %s",
                                    self.device, type(exc).__name__, self._directory_error)
                    self._directory = None
                    self._next_refresh = time.monotonic() + 10
            if self._directory is None:
                raise DirectoryUnavailable(self._directory_error)
            return self._directory

    def read_workstation(self):
        reply = self._post({"action":"workstationDirectory"})
        if reply.get("code") == "DIRECTORY_SETUP":
            raise DirectoryUnavailable("Apps Script could not open the office roster (DIRECTORY_SETUP). Check the Employees and Device Accounts tabs and deployment owner's access.")
        if reply.get("code") == "CLOCK_MISMATCH":
            raise DirectoryUnavailable("This PC's clock differs from Google's by more than five minutes. Sync Windows date and time, then retry setup.")
        if reply.get("ok") is not True or reply.get("protocol") != 3 or not isinstance(reply.get("members"), list) or not isinstance(reply.get("assignment"), dict):
            raise DirectoryUnavailable("Apps Script rejected the directory check. Verify the workstation key, Windows date and time, and the deployed Apps Script version.")
        return {"members": reply["members"], "assignment": reply["assignment"], "device": self.device}

    def assign(self, email, admin_account):
        with self._lock:
            try:
                ack = self._post(dict(action="assignEmployee", email=email, adminAccount=admin_account))
            except Exception as exc:
                raise ValueError("Could not reach Google Sheets to save the employee assignment.") from exc
            finally:
                self._next_refresh = 0
            if ack.get("ok") is not True or ack.get("assignment", {}).get("email") != email:
                raise ValueError(ack.get("message", "Google Sheets could not confirm the employee assignment."))

    def __call__(self, record):
        ack = self._post(record)
        if ack.get("code") == "EDIT_FORM":
            with self._lock:
                self._next_refresh = 0
            raise FormRejected(ack.get("message", "Review the employee and client details."))
        if ack.get("ok") is not True or ack.get("jobId") != record["jobId"] or ack.get("status") != record["status"]:
            raise RuntimeError("Google Sheets did not confirm this job and status.")
