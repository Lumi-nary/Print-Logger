"""Verify the distributed ZIP without configuring a printer or contacting an office broker."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

root = Path(__file__).resolve().parents[1]
archive = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else root / "dist" / "PrintLogger-Windows-x64.zip"
with tempfile.TemporaryDirectory(prefix="printlogger-package-") as temp:
    folder = Path(temp)
    with zipfile.ZipFile(archive) as bundle:
        assert bundle.testzip() is None
        bundle.extractall(folder)
    product = folder / "PrintLogger"
    for target, source in [("Code.gs","google-sheets/Code.gs"),("Install.ps1","windows/Install.ps1"),
                           ("New-WorkstationProfiles.ps1","windows/New-WorkstationProfiles.ps1"),
                           ("LICENSE","LICENSE"),("NOTICE","NOTICE"),
                           ("_internal/printlogger/web/app.js","printlogger/web/app.js"),
                           ("_internal/printlogger/web/update.js","printlogger/web/update.js")]:
        assert (product/target).read_bytes() == (root/source).read_bytes()
    local = folder / "profile"
    session = folder / "demo-url.txt"
    browser = folder / "capture_url.py"
    browser.write_text("from pathlib import Path\nimport sys\nPath(__file__).with_name('demo-url.txt').write_text(sys.argv[1])\n")
    env = dict(os.environ, LOCALAPPDATA=str(local), BROWSER=f'"{Path(sys.executable).as_posix()}" "{browser.as_posix()}" %s')
    proc = subprocess.Popen([str(product/"PrintLogger.exe"),"--demo"],env=env,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(150):
            if session.is_file() or proc.poll() is not None:
                break
            time.sleep(.1)
        assert session.is_file(), "Packaged employee client did not start"
        url, key = session.read_text().split("#")
        with urllib.request.urlopen(url,timeout=5) as res:
            assert b"Print Logger" in res.read()
        req = urllib.request.Request(url+"api",b'{"action":"list"}',
                                    {"Authorization":"Bearer "+key,"Content-Type":"application/json"})
        with urllib.request.urlopen(req,timeout=5) as res:
            view = json.load(res)
        assert view["demo"] is True and len(view["jobs"]) == 2
        notes = json.loads((product/"release-notes.json").read_text(encoding="utf-8-sig"))
        assert view["buildInfo"] == {"build": (product/"release.txt").read_text().strip(),
                                     "version": notes["displayVersion"].removeprefix("v")}
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(10)
print(f"Verified packaged Windows client, installer and Sheets script ({archive.stat().st_size/1024**2:.1f} MiB).")
