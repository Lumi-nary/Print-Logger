"""Deliver recent job transitions independently of billing and printer dispatch."""
import json
import logging
import re
import time
import uuid
from datetime import datetime


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS device_events (
        event_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, at INTEGER NOT NULL,
        state TEXT NOT NULL, message TEXT NOT NULL)""")
    for name, transition in (
        ("capture", "AFTER INSERT ON jobs"),
        ("change", "AFTER UPDATE OF state,error ON jobs WHEN NEW.state != OLD.state OR NEW.error != OLD.error"),
    ):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS device_event_{name}
            {transition} BEGIN
            INSERT INTO device_events VALUES(lower(hex(randomblob(16))),NEW.id,
                unixepoch(),NEW.state,coalesce(NEW.error,''));
            END""")


def flush_events(store, gateway, release):
    with store.connect() as db:
        db.execute("DELETE FROM device_events WHERE at <= ?", (int(time.time()) - 86400,))
        rows = db.execute("""SELECT e.*,j.meta,j.form FROM device_events e JOIN jobs j ON j.id=e.job_id
                          ORDER BY e.rowid LIMIT 8""").fetchall()
    if not rows:
        return False
    events = []
    for row in rows:
        meta = json.loads(row["meta"])
        form = json.loads(row["form"] or "{}")
        events.append(dict(id=row["event_id"], job=row["job_id"], at=row["at"], state=row["state"],
                           message=row["message"][:300], user=meta["owner"][:160], employee=form.get("owner","")[:160],
                           printer=meta["printer"][:200], driver=meta.get("driver","")[:200],
                           pages=form.get("pages",meta.get("pages")), copies=form.get("copies",meta.get("copies"))))
    ack = gateway._post(dict(action="deviceEvents", release=release, events=events))
    if ack.get("ok") is not True or ack.get("accepted") != [e["id"] for e in events]:
        raise ValueError("Device log did not acknowledge this batch.")
    with store.connect() as db:
        db.executemany("DELETE FROM device_events WHERE event_id=?", [(e["id"],) for e in events])
    return True


def queue_recent_reviews(store, log):
    """Recover just the spooler operation and error code from pre-upgrade tracebacks."""
    with log.open("rb") as stream:
        stream.seek(0, 2)
        stream.seek(max(0, stream.tell()-1024*1024))
        lines = stream.read().decode("utf-8",errors="replace").splitlines()
    job = None
    cutoff = time.time() - 86400
    header = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d{3} \w+ (.*)")
    error = re.compile(r"""^pywintypes\.error: \((\d+), ['"](OpenPrinter|StartDocPrinter|WritePrinter|EndDocPrinter|ClosePrinter)['"],""")
    with store.connect() as db:
        for line in lines:
            match = header.match(line)
            if match:
                job = re.fullmatch(r"Printer dispatch needs review for ([a-f0-9-]{36})",match[2])
                if job:
                    when = int(datetime.strptime(match[1],"%Y-%m-%d %H:%M:%S").timestamp())
                    if when <= cutoff:
                        job = None
                continue
            detail = error.match(line) if job else None
            if detail:
                jid = job[1]
                event_id = uuid.uuid5(uuid.NAMESPACE_OID,"printlogger/review/"+jid).hex
                # The old broker saved this generic text. New failures already include the operation.
                db.execute("""INSERT OR IGNORE INTO device_events SELECT ?,id,?,'review',? FROM jobs
                              WHERE id=? AND state='review' AND error LIKE 'Check the destination queue%'""",
                           (event_id,when,f"{detail[2]} failed (Windows error {detail[1]})",jid))
                job = None


def monitor(store, gateway, release):
    try:
        queue_recent_reviews(store, store.root.parent / "broker.log")
    except (OSError, ValueError):
        logging.info("Previous broker diagnostics were unavailable.")
    delay = 0
    while True:
        time.sleep(delay)
        try:
            delay = 2 if flush_events(store, gateway, release) else 60
        except Exception as exc:
            logging.warning("Device log unavailable (%s). Will retry.", type(exc).__name__)
            delay = min(max(60, delay * 2), 600)
