"""Windows spooler metadata and byte-preserving delivery through the installed driver."""
from contextlib import contextmanager
from functools import lru_cache
import ctypes
from ctypes import wintypes
import ipaddress
import json
import logging
import re
import socket
import struct
import pywintypes
import win32print
import win32security
import win32timezone  # Required by pywin32 when it materializes spooler timestamps.
import winreg

from .core import MONO, COLOR, is_sharp, positive, PrinterHandoffError


def select_managed_default(defaults):
    """Use the local managed queue when the previous default was its physical printer."""
    if not defaults:
        return
    try:
        current = win32print.GetDefaultPrinter()
    except pywintypes.error:
        current = None
    target = defaults.get(current)
    if current is None or current in ("Microsoft Print to PDF", "Microsoft XPS Document Writer"):
        target = next(iter(defaults.values()))
    if target:
        try:
            if current:
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Office Print Logger") as key:
                    winreg.SetValueEx(key, "PreviousDefaultPrinter", 0, winreg.REG_SZ, current)
            win32print.SetDefaultPrinter(target)
        except (OSError, pywintypes.error):
            logging.warning("Could not save or change the default printer.")


@contextmanager
def printer(name):
    handle = win32print.OpenPrinter(name)
    try:
        yield handle
    finally:
        win32print.ClosePrinter(handle)


def tcp_destination(name):
    """Resolve the current Windows Standard TCP/IP port, never the loopback capture queue."""
    with printer(name) as handle:
        port = win32print.GetPrinter(handle, 2)["pPortName"]
    return port_destination(port)


def port_destination(port, *, raw_only=False):
    if not port or "\\" in port or "," in port:
        return None
    ports = r"SYSTEM\CurrentControlSet\Control\Print\Monitors\Standard TCP/IP Port\Ports"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, ports + "\\" + port) as key:
            protocol = winreg.QueryValueEx(key, "Protocol")[0]
            if protocol not in (1, 2) or (raw_only and protocol != 1):  # RAW or LPR
                return None
            number = winreg.QueryValueEx(key, "PortNumber")[0]
            for field in ("HostName", "IPAddress"):
                try:
                    host = winreg.QueryValueEx(key, field)[0]
                except FileNotFoundError:
                    continue
                if host:
                    break
            else:
                return None
        # Leave DNS names and nonstandard ports to the Windows port monitor.
        address = ipaddress.ip_address(host)
        if address.is_loopback or address.is_unspecified or address.is_multicast or not 0 < number <= 65535:
            return None
        return str(address), number
    except (OSError, ValueError, TypeError):
        return None


def printer_ready(name):
    try:
        destination = tcp_destination(name)
    except pywintypes.error:
        # Keep the existing detailed handoff diagnostics for spooler failures.
        return True
    if destination is None:
        return True
    try:
        with socket.create_connection(destination, timeout=2):
            return True
    except OSError:
        return False


def saved_user_devmode(queue):
    # The physical queue can already be locked down. Read the current user's
    # saved settings without requesting permission to open that queue.
    for subkey in (r"Printers\DevModePerUser", r"Printers\DevModes2"):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
                value, kind = winreg.QueryValueEx(key, queue)
        except FileNotFoundError:
            continue
        if kind == winreg.REG_BINARY and len(value) >= 76:
            # dmSize and dmDriverExtra in the Unicode DEVMODE header.
            public_size, private_size = struct.unpack_from("<HH", value, 68)
            if public_size >= 76 and public_size + private_size == len(value):
                return value
    return None


def set_user_devmode(queue, devmode):
    spooler = ctypes.WinDLL("winspool.drv", use_last_error=True)
    properties = spooler.DocumentPropertiesW
    properties.argtypes = (wintypes.HWND, wintypes.HANDLE, wintypes.LPWSTR,
                           ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD)
    properties.restype = wintypes.LONG
    set_printer = spooler.SetPrinterW
    set_printer.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    set_printer.restype = wintypes.BOOL
    with printer(queue) as handle:
        size = properties(None, int(handle), queue, None, None, 0)
        if size != len(devmode):
            raise OSError("The Sharp driver expects a different settings size.")
        target = ctypes.create_string_buffer(size)
        dm_out_buffer = 2
        if properties(None, int(handle), queue, target, None, dm_out_buffer) != 1:
            raise OSError("The Sharp driver did not provide its defaults.")
        if target.raw[64:72] != devmode[64:72]:
            raise OSError("The saved settings use a different driver format.")
        # The paired queues use the same driver. Keep its private settings intact,
        # including job handling, and take only dmDeviceName from the new queue.
        preserved = ctypes.create_string_buffer(target.raw[:64] + devmode[64:])
        # PRINTER_INFO_9 is a single pointer and applies only to this Windows user.
        info = ctypes.c_void_p(ctypes.addressof(preserved))
        if not set_printer(int(handle), 9, ctypes.byref(info), 0):
            raise ctypes.WinError(ctypes.get_last_error())


def inherit_sharp_preferences(defaults):
    """Seed new managed Sharp queues from the same user's saved driver preferences."""
    if not defaults:
        return
    try:
        drivers = {item["pPrinterName"]: item["pDriverName"]
                   for item in win32print.EnumPrinters(win32print.PRINTER_ENUM_LOCAL, None, 2)}
    except pywintypes.error:
        logging.warning("Could not list printer drivers to carry over Sharp preferences.")
        return
    for physical, managed in defaults.items():
        driver = drivers.get(physical) or ""
        if "sharp" not in driver.casefold() or driver != drivers.get(managed):
            continue
        try:
            if saved_user_devmode(managed) is not None:
                continue
            devmode = saved_user_devmode(physical)
            if devmode is not None:
                set_user_devmode(managed, devmode)
        except (OSError, pywintypes.error):
            logging.warning("Could not carry over Sharp preferences to %s.", managed)


def metadata(route):
    with printer(route["queue"]) as handle:
        active = [j for j in win32print.EnumJobs(handle, 0, 4096, 2)
                  if j["Status"] & win32print.JOB_STATUS_PRINTING]
    if len(active) != 1:
        raise ValueError("Cannot identify a unique Windows job on the capture queue.")
    job = active[0]
    account = job["pUserName"]
    # Use the spooler's authenticated account. LPR control-file names are just labels.
    sid, domain, _ = win32security.LookupAccountName(None, account)
    name, _, _ = win32security.LookupAccountSid(None, sid)
    sid = win32security.ConvertSidToStringSid(sid)
    dm = job.get("pDevMode")
    fields = dm.Fields if dm else 0
    device = route["printer"]
    with printer(device) as h:
        physical = win32print.GetPrinter(h, 2)
    port = physical["pPortName"]
    def capability(code):
        try:
            return win32print.DeviceCapabilities(device, port, code)
        except Exception:
            return None
    monochrome = route.get("monochrome", False) or capability(32) == 0
    color = MONO if monochrome else None
    if not color and fields & 0x800:
        color = {1: MONO, 2: COLOR}.get(dm.Color)
    paper = None
    if fields & 2:
        ids, names = capability(2), capability(16)
        if isinstance(ids, (list, tuple)) and isinstance(names, (list, tuple)):
            paper = dict(zip(ids, names)).get(dm.PaperSize)
        if not paper:
            paper = {1:"Letter", 5:"Legal", 8:"A3", 9:"A4", 11:"A5", 14:"Folio"}.get(dm.PaperSize)
    if not paper and fields & 0x10000:
        paper = dm.FormName.strip() or None
    who = f"{domain}\\{name}" if domain else name
    meta = dict(owner=who, printer=device, document=job.get("pDocument") or "",
                pages=positive(job.get("TotalPages")), copies=positive(dm.Copies) if fields & 0x100 else None,
                color=color, paper=paper, driver=physical.get("pDriverName") or device, sourceQueue=route["queue"])
    key = json.dumps([route["queue"], job["JobId"], str(job["Submitted"]), sid])
    return key, sid, meta


@lru_cache(maxsize=64)
def v4_driver(name):
    try:
        return any(d["Name"] == name and d["Version"] == 4 for d in win32print.EnumPrinterDrivers(None,None,2))
    except pywintypes.error:
        return False


def start_rendered_job(handle, title):
    # Type 4 / XPSDrv queues use XPS_PASS for already rendered printer-language
    # data. Some vendor processors accept only RAW. Switch only if StartDoc
    # rejects the datatype, before Windows creates a job or receives any bytes.
    info = win32print.GetPrinter(handle, 2)
    try:
        types = win32print.EnumPrintProcessorDatatypes(None, info["pPrintProcessor"])
    except pywintypes.error:
        types = ()
    driver = info["pDriverName"]
    datatype = info.get("pDatatype")
    # The HP Smart Tank IPP queue reports RAW as its default even though the
    # class driver is Type 4. Try the queue's configured byte-stream format first.
    prefers_raw = driver.casefold() == "microsoft ipp class driver" and datatype == "RAW" and "RAW" in types
    uses_xps = "XPS_PASS" in types or datatype == "XPS_PASS" or v4_driver(driver)
    first = "XPS_PASS" if uses_xps and not prefers_raw else "RAW"
    try:
        return win32print.StartDocPrinter(handle, 1, (title, None, first))
    except pywintypes.error as exc:
        if exc.winerror != 1804:  # ERROR_INVALID_DATATYPE
            raise
        other = "RAW" if first == "XPS_PASS" else "XPS_PASS"
        return win32print.StartDocPrinter(handle, 1, (title, None, other))


def log_sharp_queues(routes):
    """Take a read-only startup snapshot. Never log user names or document titles."""
    for name in {route["printer"] for route in routes.values()}:
        try:
            with printer(name) as handle:
                info = win32print.GetPrinter(handle, 2)
                if not is_sharp(dict(printer=name, driver=info.get("pDriverName"))):
                    continue
                jobs = win32print.EnumJobs(handle, 0, 4096, 1)
            logging.info("Sharp queue at broker startup: %s, %d Windows jobs", name, len(jobs))
            for job in jobs:
                tag = re.fullmatch(r"Print Logger ([0-9a-f-]{36})", job.get("pDocument") or "")
                logging.info("Sharp %s Windows job %s submitted=%s status=%s PrintLogger=%s",
                             name, job["JobId"], job.get("Submitted"), job.get("Status"),
                             tag[1] if tag else "untagged")
        except (OSError, pywintypes.error):
            logging.warning("Queue snapshot unavailable for %s", name)


def send_sharp_stream(data, destination, job_id, transfers):
    """One connection per LPR print command. Never fall back after a socket error."""
    for index in range(transfers):
        data.seek(0)
        logging.info("Sharp RAW PrintLogger=%s transfer=%d/%d starting", job_id, index + 1, transfers)
        try:
            with socket.create_connection(destination, timeout=5) as connection:
                connection.settimeout(60)
                while chunk := data.read(1024 * 1024):
                    connection.sendall(chunk)
                connection.shutdown(socket.SHUT_WR)
        except OSError as exc:
            raise PrinterHandoffError(
                f"Sharp RAW transfer {index + 1}/{transfers} interrupted. Check the copier's completed jobs"
            ) from exc
        logging.info("Sharp RAW PrintLogger=%s transfer=%d/%d sent", job_id, index + 1, transfers)


def send_raw(meta, path, job_id):
    # The managed and physical queues use the same vendor driver. The LPR data has
    # already been rendered, including selected range, copies, color and media.
    stage = "Opening the destination queue"
    try:
        with path.open("rb") as data, printer(meta["printer"]) as handle:
            transfers = meta.get("transportCopies", 1)
            # The managed queue already rendered this model's PCL6 stream. Avoid
            # giving Windows a second durable copy it could replay after reboot.
            if (meta.get("driver") or "").casefold() == "sharp mx-m356nv pcl6":
                info = win32print.GetPrinter(handle, 2)
                if info["pDriverName"].casefold() != meta["driver"].casefold():
                    raise PrinterHandoffError("The Sharp driver changed after capture")
                destination = port_destination(info["pPortName"], raw_only=True)
                if destination and destination[1] == 9100:
                    if info["Status"] & win32print.PRINTER_STATUS_PAUSED:
                        raise PrinterHandoffError("The Sharp queue is paused")
                    return send_sharp_stream(data, destination, job_id, transfers)
            for index in range(transfers):
                data.seek(0)
                stage = "Starting the destination job"
                spool_id = start_rendered_job(handle, "Print Logger " + job_id)
                try:
                    if is_sharp(meta):
                        logging.info("Sharp %s Windows job %s started PrintLogger=%s transfer=%d/%d",
                                     meta["printer"], spool_id, job_id, index + 1, transfers)
                    stage = f"Writing Windows job {spool_id}"
                    while chunk := data.read(1024 * 1024):
                        while chunk:
                            written = win32print.WritePrinter(handle, chunk)
                            if not 0 < written <= len(chunk):
                                raise PrinterHandoffError(stage + " returned an incomplete write")
                            chunk = chunk[written:]
                    stage = f"Finishing Windows job {spool_id}"
                    win32print.EndDocPrinter(handle)
                    if is_sharp(meta):
                        logging.info("Sharp %s Windows job %s accepted PrintLogger=%s",
                                     meta["printer"], spool_id, job_id)
                except Exception:
                    try:
                        win32print.AbortPrinter(handle)
                    except pywintypes.error:
                        pass
                    raise
    except pywintypes.error as exc:
        raise PrinterHandoffError(f"{stage} failed in {exc.funcname} (Windows error {exc.winerror})") from exc
