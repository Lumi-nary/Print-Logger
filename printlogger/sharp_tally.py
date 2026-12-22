"""Read the office Sharp's account snapshot without clearing its counters."""
import csv
import datetime as dt
import hmac
import io
import json
import os
import re
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPCookieProcessor, ProxyHandler, Request, build_opener

PRINTER = os.environ.get("PRINTLOGGER_SHARP_HOST", "192.0.2.14")
LOGIN_PAGE = "/login.html"
EXPORT_PAGE = "/account_usercountlist_save.html"
COUNT_COLUMN = "Printer:Black & White:Pages used"
COPY_SCAN_GROUPS = ("Copy:", "Scan:", "Scan to HDD:")
MAX_EXPORT_BYTES = 2 * 1024 * 1024


class TallyError(ValueError):
    pass


class PrinterRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme not in {"http", "https"} or target.netloc != PRINTER:
            raise TallyError("The Sharp redirected away from its office address.")
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def _read_accounts(raw, mode):
    rows = csv.DictReader(io.StringIO(raw.decode("utf-8-sig", errors="strict"), newline=""))
    fields = rows.fieldnames or []
    if mode in ("copy-scan", "all"):
        groups = {
            prefix: [field for field in fields if field.startswith(prefix) and field.endswith(":Pages used")]
            for prefix in COPY_SCAN_GROUPS
        }
        if not groups["Copy:"] or not groups["Scan:"]:
            raise TallyError("The Sharp export does not contain the expected copy and scan counters.")
        columns = [groups["Copy:"], groups["Scan:"] + groups["Scan to HDD:"]]
        if mode == "all":
            columns.insert(0, [COUNT_COLUMN])
    else:
        columns = [[COUNT_COLUMN]]
    if fields.count("User Name") != 1 or any(fields.count(column) != 1 for group in columns for column in group):
        raise TallyError("The Sharp export does not contain unique counters for this sync.")
    accounts, names = [], set()
    for row in rows:
        name = (row.get("User Name") or "").strip()
        values = [[(row.get(column) or "").strip() for column in group] for group in columns]
        key = " ".join(name.casefold().split())
        if not name or len(name) > 255 or key in names or any(
            not re.fullmatch(r"[0-9]{1,12}", count) for group in values for count in group
        ):
            raise TallyError("The Sharp export contains an invalid or duplicate account.")
        names.add(key)
        accounts.append([name, *(sum(map(int, group)) for group in values)])
    if not accounts:
        raise TallyError("The Sharp returned an empty printer tally.")
    return accounts


def read_accounts(raw):
    return _read_accounts(raw, "print")


def split_snapshot(snapshot):
    """Send a single meter reading through the two existing Apps Script endpoints."""
    if snapshot["mode"] != "all":
        raise TallyError("Expected a combined Sharp export.")
    rows = snapshot["accounts"]
    return (
        {**snapshot, "mode": "print", "accounts": [[name, pages] for name, pages, _, _ in rows]},
        {**snapshot, "mode": "copy-scan", "id": str(uuid.uuid4()),
         "accounts": [[name, copies, scans] for name, _, copies, scans in rows]},
    )


def take_snapshot(username, password, *, mode="print"):
    opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(), PrinterRedirect())

    def open_page(path, fields=None):
        data = urlencode(fields).encode("utf-8") if fields else None
        return opener.open(Request("http://" + PRINTER + path, data=data), timeout=12)

    try:
        with open_page(LOGIN_PAGE):
            pass
        with open_page(LOGIN_PAGE, {
            "ggt_textbox(10002)": username,
            "ggt_textbox(10003)": password,
            "ggt_select(10004)": "0",
            "ggt_hidden(10008)": "0",
            "action": "loginbtn",
        }) as response:
            if urlsplit(response.url).path == LOGIN_PAGE:
                raise TallyError("The Sharp rejected the login. Use Change printer login to enter the current password.")
        with open_page(EXPORT_PAGE) as response:
            form = response.read(128 * 1024)
            if urlsplit(response.url).path != EXPORT_PAGE or b'countsavebtn' not in form:
                raise TallyError("The Sharp login does not have access to Save User Count.")
        # The firmware treats the omitted Save and Delete checkbox as false.
        with open_page(EXPORT_PAGE, {"action": "countsavebtn"}) as response:
            name = response.headers.get("Content-Disposition", "")
            serial = re.search(r"filename=\"?uc_MX-M356NV_([A-Z0-9]{5,32})_\d{8}\.csv", name, re.I)
            if response.headers.get_content_type() != "application/octet-stream" or not serial:
                raise TallyError("The Sharp did not return an MX-M356NV account export.")
            raw = response.read(MAX_EXPORT_BYTES + 1)
    except HTTPError as exc:
        raise TallyError(f"The Sharp at {PRINTER} returned HTTP {exc.code}.") from exc
    except (OSError, URLError) as exc:
        raise TallyError(f"Could not read the Sharp at {PRINTER}. Connect this PC to the office network and try again.") from exc
    if len(raw) > MAX_EXPORT_BYTES:
        raise TallyError("The Sharp export is too large.")
    try:
        accounts = _read_accounts(raw, mode)
    except (UnicodeError, csv.Error) as exc:
        raise TallyError("The Sharp returned an unreadable account export.") from exc
    return {
        "id": str(uuid.uuid4()),
        "mode": mode,
        "serial": serial[1].upper(),
        "capturedAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "accounts": accounts,
    }


def office_tally_profile(broker_file):
    try:
        profile = json.loads(Path(broker_file).read_text(encoding="utf-8-sig"))
        key = hmac.digest(profile["secret"].encode("utf-8"), b"printlogger/sharp-tally/v1", "sha256").hex()
        return {"url": profile["sheetsUrl"], "key": key, "device": profile["device"]}
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
        raise TallyError("Open Sharp Tally Sync as a Windows administrator on a PC set up with Office Print Logger.") from exc
