"""Enroll a new computer from the office installer."""
import json
import hashlib
import re
import secrets

from .gateway import DirectoryUnavailable, post_json, Sheets


def save_state(state_file, state):
    pending = state_file.with_suffix(f".{secrets.token_hex(8)}.tmp")
    try:
        pending.write_text(json.dumps(state), encoding="utf-8")
        pending.replace(state_file)
    finally:
        pending.unlink(missing_ok=True)


def enroll(office_file, state_file, hostname, legacy_file=None):
    office = json.loads(office_file.read_text(encoding="utf-8-sig"))
    url, code = office["sheetsUrl"], office["setupCode"]
    if not re.fullmatch(r"https://script\.google\.com/macros/s/[A-Za-z0-9_-]+/exec", url):
        raise ValueError("This installer has an invalid office web app URL.")
    if not re.fullmatch(r"[a-f0-9]{64}", code) or not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,62}", hostname):
        raise ValueError("This installer or Windows computer name is invalid.")
    # Save the proof before contacting Google. If setup is interrupted, only
    # this installation can retrieve the key again using that same proof.
    if not state_file.exists():
        initial = {"device": hostname, "sheetsUrl": url, "proof": secrets.token_hex(32)}
        if legacy_file and legacy_file.exists():
            previous = json.loads(legacy_file.read_text(encoding="utf-8-sig"))
            if previous["device"] == hostname:
                initial = previous
        try:
            with state_file.open("x", encoding="utf-8") as file:
                json.dump(initial, file)
        except FileExistsError:
            pass
    state = json.loads(state_file.read_text(encoding="utf-8-sig"))
    proof = state["proof"]
    if not re.fullmatch(r"[a-f0-9]{64}", proof):
        raise ValueError("The saved installation proof is invalid.")
    suffix = hashlib.sha256(bytes.fromhex(proof)).hexdigest()[:12].upper()
    alternate = hostname[:50] + "-" + suffix
    device = state["device"]
    if device not in (hostname, alternate):
        raise ValueError("The saved enrollment is for a different Windows computer.")
    new_url = state["sheetsUrl"] != url
    if "secret" in state:
        try:
            Sheets(url, state["secret"], device).workstation()
        except DirectoryUnavailable:
            if not new_url:
                raise
        else:
            if new_url:
                save_state(state_file, dict(state, sheetsUrl=url))
            return
    reply = post_json(url, dict(action="provisionWorkstation", device=device,
                               setupCode=code, proof=proof))
    if reply.get("code") == "DEVICE_REGISTERED" and device == hostname and "secret" not in state:
        # Persist the new name before contacting Google so a lost response
        # cannot create another account on retry.
        device = alternate
        state = dict(state, device=device)
        save_state(state_file, state)
        reply = post_json(url, dict(action="provisionWorkstation", device=device, setupCode=code, proof=proof))
    if reply.get("ok") is not True or reply.get("device") != device:
        messages = {
            "SETUP_DISABLED": "Office enrollment is disabled (SETUP_DISABLED). IT must set PRINT_LOG_SETUP_CODE_HASH in the office Apps Script project.",
            "SETUP_REJECTED": "Google rejected this setup code (SETUP_REJECTED). Use the matching office installer or check PRINT_LOG_SETUP_CODE_HASH.",
            "DEVICE_REGISTERED": f"{device} is already registered. Ask IT to restore its prior Print Logger configuration.",
            "DIRECTORY_SETUP": "Google could not open the employee directory. Ask IT to check the roster.",
        }
        raise ValueError(messages.get(reply.get("code"), "Google did not accept this installer. Ask IT to publish the office setup update."))
    secret = reply.get("secret", "")
    if not re.fullmatch(r"[a-f0-9]{64}", secret):
        raise ValueError("Google returned an invalid workstation key.")
    # Verify the new key before recording the deployment or changing printers.
    Sheets(url, secret, device).workstation()
    save_state(state_file, dict(state, sheetsUrl=url, secret=secret))
