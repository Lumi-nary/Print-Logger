"""Windows-authenticated employee requests. The broker derives the SID from the pipe."""
import json
import logging
import struct
import threading
import pywintypes
import win32api
import win32file
import win32pipe
import win32security

PIPE = "OfficePrintLoggerLocalV1"


def read(handle, n):
    data = bytearray()
    while len(data) < n:
        _, part = win32file.ReadFile(handle, min(n - len(data), 65536))
        if not part:
            raise EOFError("Connection closed.")
        data.extend(part)
    return bytes(data)


def receive(handle, limit):
    size, = struct.unpack("<I", read(handle, 4))
    if size > limit:
        raise ValueError("Request too large.")
    return json.loads(read(handle, size))


def send(handle, obj):
    data = json.dumps(obj, ensure_ascii=False).encode()
    win32file.WriteFile(handle, struct.pack("<I", len(data)) + data)


def request(body, pipe_name=PIPE):
    path = rf"\\.\pipe\{pipe_name}"
    try:
        win32pipe.WaitNamedPipe(path, 2500)
        h = win32file.CreateFile(path, 0x80000000 | 2, 0, None, 3, 0x00110000, None)
    except pywintypes.error as exc:
        raise ConnectionError("The local print service is unavailable. Ask IT to install or start it on this PC.") from exc
    try:
        send(h, body)
        reply = receive(h, 16 * 1024 * 1024)
    finally:
        h.Close()
    if not reply.get("ok"):
        raise ValueError(reply.get("error", "Request failed."))
    return reply["result"]


def serve(store, pipe_name=PIPE, ready=None, updates=None):
    security = pywintypes.SECURITY_ATTRIBUTES()
    security.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;0x12008b;;;AU)(A;;GA;;;OW)", 1)
    # Authenticated clients get read + write-data, without create-pipe-instance rights.
    def instance(first=False):
        return win32pipe.CreateNamedPipe(rf"\\.\pipe\{pipe_name}", 3 | (0x80000 if first else 0),
                                         0x8, 64, 65536, 65536, 2500, security)  # PIPE_REJECT_REMOTE_CLIENTS
    def handle(h):
        try:
            body = receive(h, 32768)
            action = body.get("action")
            win32security.ImpersonateNamedPipeClient(h)
            try:
                token = win32security.OpenThreadToken(win32api.GetCurrentThread(), 8, True)
                try:
                    user_sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
                    sid = win32security.ConvertSidToStringSid(user_sid)
                    if action in ("adminDirectory", "adminAssign"):
                        administrators = win32security.CreateWellKnownSid(win32security.WinBuiltinAdministratorsSid, None)
                        if not win32security.CheckTokenMembership(token, administrators):
                            raise ValueError("Run Assign Employee with Windows administrator approval.")
                finally:
                    token.Close()
            finally:
                win32security.RevertToSelf()
            if action == "list":
                result = store.listing(sid)
            elif action == "updateOffer" and updates:
                result = updates.offer()
            elif action == "updateChoice" and updates:
                result = updates.choose(body.get("id"), body.get("choice"))
            elif action == "deliveryOffers" and updates:
                result = updates.delivery_offers(body.get("id"), body.get("receipts"))
            elif action == "acknowledgeNotice" and updates:
                result = updates.acknowledge_notice(body.get("id"))
            elif action == "clearFinished":
                result = store.clear_finished(sid)
            elif action == "activity":
                result = store.activity(sid)
            elif action == "assignmentStatus":
                result = store.assignment_status()
            elif action == "adminDirectory":
                result = store.directory.workstation()
            elif action == "adminAssign":
                name, domain, _ = win32security.LookupAccountSid(None, user_sid)
                store.assign(body.get("email", ""), domain + "\\" + name)
                result = {}
            elif action == "enroll":
                raise ValueError("An administrator must assign the employee for this workstation.")
                result = {}
            else:
                store.act(sid, action, body.get("id"), body.get("form"))
                result = {}
            send(h, {"ok":True, "result":result})
            win32file.FlushFileBuffers(h)
        except Exception as exc:
            if not isinstance(exc, ValueError):
                logging.exception("Windows pipe request failed")
            try:
                send(h, {"ok":False, "error":str(exc) if isinstance(exc, ValueError) else "Broker request failed."})
                win32file.FlushFileBuffers(h)
            except Exception:
                pass
        finally:
            win32pipe.DisconnectNamedPipe(h)
            h.Close()
    current = instance(True)
    if ready:
        ready.set()
    while True:
        try:
            win32pipe.ConnectNamedPipe(current, None)
        except pywintypes.error as exc:
            if exc.winerror != 535:
                raise
        connected = current
        current = instance()
        threading.Thread(target=handle, args=(connected,), daemon=True).start()
