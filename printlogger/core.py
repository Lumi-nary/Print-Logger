"""Durable held jobs, validation and release ordering. No Windows dependencies."""
import json
import logging
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from .gateway import DirectoryUnavailable, FormRejected
from .diagnostics import initialize as initialize_diagnostics

TYPES = ["Administrative/Office/Billing", "Corporate/Retainer", "Litigation", "SEC", "BIR", "Special Project", "Others"]
MONO, COLOR = "Black & White", "Colored"
PRINTER_OFFLINE = ("Cannot reach the printer. Check its power and your office network connection. "
                   "Print Logger will retry automatically. You can also retry now or cancel.")
SHARP_CONFIRM = ("This Sharp job was still waiting when the date changed. Check the printer and "
                 "Windows queue first. Cancel if it already printed or is still queued.")
ASSIGNMENT_WARNINGS = {
    "unassigned": "Ask an administrator to assign an employee to this workstation.",
    "inactive": "Employee does not exist or is inactive. Ask an administrator to assign an active employee.",
}


class PrinterHandoffError(OSError):
    """A printer diagnostic that can be shown in the job and device log."""


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def is_sharp(meta):
    return any("sharp" in (meta.get(key) or "").casefold() for key in ("driver", "printer"))


def release_date(meta, processed):
    return meta.get("releaseDate") or (processed or "")[:10]


def positive(value):
    if type(value) is int or (isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 7):
        number = int(value)
        if 0 < number <= 1000000:
            return number
    return None


def clean(value, label, required=True, limit=300):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"Check {label}.")
    value = value.strip()
    if required and not value:
        raise ValueError(f"Enter {label}.")
    return value


def form_values(meta, form, employees, profile):
    project = form.get("project")
    if project not in TYPES:
        raise ValueError("Select a project type.")
    requester = profile
    if form.get("requesterMode") == "another":
        email = clean(form.get("requester", ""), "the requesting employee").lower()
        requester = next((person for person in employees if person["email"] == email), None)
        if not requester:
            raise ValueError("Select an employee from the directory.")
    elif form.get("requesterMode") != "self":
        raise ValueError("Select who requested this job.")
    mode = meta.get("color") or form.get("color")
    if mode not in (MONO, COLOR):
        raise ValueError("Confirm the color mode selected for this job.")
    result = dict(owner=profile["name"], ownerEmail=profile["email"], assignmentId=profile["assignmentId"],
                  windowsAccount=meta["owner"], requester=requester["name"], requesterEmail=requester["email"],
                  clientName="Office" if project == TYPES[0] else clean(form.get("clientName", ""), "the client name"),
                  requesterMode=form["requesterMode"], project=project,
                  classification="Office" if project == TYPES[0] else "",
                  other="", caseTitle="", caseNo="", projectName="", color=mode,
                  printer=meta["printer"], document=clean(form.get("document", ""), "the document name"),
                  paper=clean(meta.get("paper") or form.get("paper", ""), "the paper size"),
                  notes=clean(form.get("notes", ""), "notes", False, 2000))
    if project == "Others":
        result["other"] = clean(form.get("other", ""), "the other project type")
    if project == "Litigation":
        for key, label in [("caseTitle", "the case title"), ("caseNo", "the case number")]:
            result[key] = clean(form.get(key, ""), label)
    elif project != TYPES[0]:
        result["projectName"] = clean(form.get("projectName", ""), "the project name")
    for key in ("copies", "pages"):
        detected = positive(meta.get(key))
        if key == "pages" and not detected and positive(meta.get("renderedImpressions")):
            impressions = meta["renderedImpressions"]
            if impressions % result["copies"] == 0:
                detected = impressions // result["copies"]
        result[key] = detected or positive(form.get(key))
        if not result[key]:
            raise ValueError(f"Enter a positive whole number for {key}.")
        if detected:
            result[key + "Source"] = "Detected"
        elif result[key] == meta.get("suggested" + key.capitalize()):
            result[key + "Source"] = "Employee confirmation"
        else:
            result[key + "Source"] = "Employee correction"
    return result


class Store:
    def __init__(self, root, directory, printer_ready=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.directory = directory
        self.printer_ready = printer_ready
        self.db = self.root / "jobs.sqlite"
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, source TEXT UNIQUE NOT NULL, sid TEXT NOT NULL,
                meta TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL,
                form TEXT, processed TEXT, sent TEXT, error TEXT DEFAULT '',
                dirty INTEGER DEFAULT 0, due REAL DEFAULT 0, attempts INTEGER DEFAULT 0)""")
            db.execute("CREATE INDEX IF NOT EXISTS owner_jobs ON jobs(sid,created)")
            db.execute("CREATE INDEX IF NOT EXISTS work ON jobs(state,dirty,due)")
            db.execute("CREATE TABLE IF NOT EXISTS dismissed_jobs (job_id TEXT PRIMARY KEY)")
            initialize_diagnostics(db)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.db, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def capture(self, source, sid, meta, temp):
        """Commit the spool file before acknowledging its receipt. Retries reuse the job."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT id FROM jobs WHERE source=?", (source,)).fetchone()
            if old:
                Path(temp).unlink(missing_ok=True)
                return old["id"]
            job_id = str(uuid.uuid4())
            os.replace(temp, self.root / (job_id + ".spl"))
            db.execute("INSERT INTO jobs(id,source,sid,meta,state,created) VALUES(?,?,?,?,'held',?)",
                       (job_id, source, sid, json.dumps(meta), now()))
        return job_id

    def recover(self):
        with self.connect() as db:
            db.execute("""UPDATE jobs SET state='held', processed=NULL, due=0,
                error='Review the client and employee details before releasing this job.'
                WHERE state='waiting' AND (json_extract(form,'$.ownerEmail') IS NULL
                OR json_extract(form,'$.clientName') IS NULL)""")
            db.execute("""UPDATE jobs SET state='review',dirty=1,due=0,
                error='Dispatch was interrupted. Check the printer before reprinting.'
                WHERE state='sending'""")
            for row in db.execute("SELECT * FROM jobs WHERE state='waiting'").fetchall():
                self._hold_overnight(db, row)
            active = {r[0] for r in db.execute("SELECT id FROM jobs WHERE state IN ('held','waiting','review')")}
        for p in self.root.glob("*.spl"):
            if p.stem not in active:
                p.unlink(missing_ok=True)
        for p in self.root.glob("incoming-*.part"):
            p.unlink(missing_ok=True)

    def activity(self, sid):
        with self.connect() as db:
            return {"held": [r[0] for r in db.execute(
                "SELECT id FROM jobs WHERE sid=? AND state='held'", (sid,))]}

    def listing(self, sid):
        try:
            directory = self.directory.workstation()
            profile = directory["assignment"]
            warning = ASSIGNMENT_WARNINGS.get(profile["state"])
        except DirectoryUnavailable as exc:
            directory, profile, warning = None, None, str(exc)
        with self.connect() as db:
            rows = db.execute("""SELECT * FROM jobs WHERE sid=? AND
                id NOT IN (SELECT job_id FROM dismissed_jobs) AND
                (state IN ('held','waiting','sending','review') OR id IN
                (SELECT id FROM jobs WHERE sid=? AND id NOT IN (SELECT job_id FROM dismissed_jobs)
                 ORDER BY rowid DESC LIMIT 15))
                ORDER BY rowid DESC""", (sid, sid)).fetchall()
        jobs = [dict(json.loads(r["meta"]), id=r["id"], state=r["state"], error=r["error"],
                              created=r["created"], processed=r["processed"], saved=json.loads(r["form"]) if r["form"] else None)
                         for r in rows]
        for job in jobs:
            job["waitingForPrinter"] = job["state"] == "waiting" and job["error"] == PRINTER_OFFLINE
            if job["state"] == "held" and job["processed"] and is_sharp(job):
                job["confirmationFor"] = release_date(job, job["processed"])
            if job["saved"] and job["state"] != "held":
                job["owner"] = job["saved"]["owner"]
            elif profile and profile["state"] == "active":
                job["owner"] = profile["name"]
            else:
                job["owner"] = ""
        return {"jobs": jobs, "assignmentBlocked": bool(warning), "warnings": [warning] if warning else [],
                "employees": directory["members"] if not warning else []}

    def clear_finished(self, sid):
        with self.connect() as db:
            result = db.execute("""INSERT OR IGNORE INTO dismissed_jobs (job_id)
                                   SELECT id FROM jobs WHERE sid=? AND state IN ('sent','cancelled')""", (sid,))
            return {"cleared": result.rowcount}

    def assignment_status(self):
        return {"state": self.directory.workstation()["assignment"]["state"]}

    def assign(self, email, admin_account):
        email = clean(email, "the employee’s work email", limit=254).lower()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self.directory.workstation()["assignment"]
            if current.get("email") != email and db.execute(
                "SELECT 1 FROM jobs WHERE state IN ('held','waiting','sending') LIMIT 1"
            ).fetchone():
                raise ValueError("Cancel or finish the pending print jobs before assigning a different employee.")
            self.directory.assign(email, admin_account)

    def act(self, sid, action, job_id, form=None):
        remove_file = False
        directory = self.directory.workstation() if action == "submit" else None
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE id=? AND sid=?", (job_id, sid)).fetchone()
            if not row:
                raise ValueError("This job is unavailable.")
            state = row["state"]
            if action == "submit" and state == "held":
                profile = directory["assignment"]
                if profile["state"] != "active":
                    raise ValueError(ASSIGNMENT_WARNINGS[profile["state"]])
                meta = json.loads(row["meta"])
                submitted = now()
                if row["processed"] and is_sharp(meta):
                    # A delayed submit or confirmation from an earlier hold cannot approve this one.
                    if (form or {}).get("confirmPrevious") != release_date(meta, row["processed"]):
                        raise ValueError(SHARP_CONFIRM)
                    meta["releaseDate"] = submitted[:10]
                else:
                    meta.pop("releaseDate", None)
                result = form_values(meta, form or {}, directory["members"], profile)
                db.execute("""UPDATE jobs SET form=?,meta=?,processed=coalesce(processed,?),
                              state='waiting',error='',attempts=0,due=0 WHERE id=?""",
                           (json.dumps(result), json.dumps(meta), submitted, job_id))
            elif action == "cancel" and state in ("held", "waiting"):
                db.execute("UPDATE jobs SET state='cancelled',dirty=?,error='',due=0,attempts=0 WHERE id=?",
                           (int(state == "waiting" or bool(row["processed"])), job_id))
                remove_file = True
            elif action == "retry" and state == "waiting":
                db.execute("UPDATE jobs SET due=0 WHERE id=?", (job_id,))
            elif action == "submit" and row["form"]:
                return
            else:
                raise ValueError("The job status has changed. Refresh and check its status.")
        if remove_file:
            (self.root / (job_id + ".spl")).unlink(missing_ok=True)

    @staticmethod
    def _hold_overnight(db, row):
        # Only unsent Sharp jobs can return to the form. Keep the original Sheets
        # identity and processing time, including when the employee cancels.
        if row["state"] != "waiting":
            return False
        meta = json.loads(row["meta"])
        if not is_sharp(meta) or release_date(meta, row["processed"]) == now()[:10]:
            return False
        db.execute("""UPDATE jobs SET state='held',error=?,due=0,attempts=0,dirty=0
                      WHERE id=? AND state='waiting'""", (SHARP_CONFIRM, row["id"]))
        return True

    def _defer_offline(self, row):
        if self.printer_ready is None or self.printer_ready(json.loads(row["meta"])["printer"]):
            return False
        # No Windows job exists yet. A concurrent cancellation must win.
        delay = min(60, 5 * 2 ** min(4, row["attempts"]))
        with self.connect() as db:
            db.execute("""UPDATE jobs SET attempts=attempts+1,due=?,error=?
                          WHERE id=? AND state='waiting'""",
                       (time.time()+delay, PRINTER_OFFLINE, row["id"]))
        return True

    def step(self, gateway, dispatch):
        """One worker per broker. Claim dispatch atomically against cancellation and retries."""
        with self.connect() as db:
            row = db.execute("""SELECT * FROM jobs WHERE (state='waiting' OR dirty=1) AND due<=?
                ORDER BY due,rowid LIMIT 1""", (time.time(),)).fetchone()
            if row and self._hold_overnight(db, row):
                return True
        if not row:
            return False
        jid, state = row["id"], row["state"]
        # Log the initial submission promptly. While offline, avoid repeated Sheets
        # writes. Require a fresh acknowledgement before releasing on recovery.
        printer_retry = state == "waiting" and row["error"] == PRINTER_OFFLINE
        if printer_retry and self._defer_offline(row):
            return True
        statuses = {"waiting":"Logged", "sent":"Sent to printer", "cancelled":"Canceled", "review":"Needs review"}
        try:
            gateway(dict(json.loads(row["form"]), jobId=jid, processed=row["processed"],
                         sent=row["sent"] or "", status=statuses[state]))
        except FormRejected as exc:
            if state != "waiting":
                raise
            with self.connect() as db:
                db.execute("UPDATE jobs SET state='held',processed=NULL,error=? WHERE id=? AND state='waiting'",
                           (str(exc), jid))
            return True
        except Exception as exc:
            logging.warning("Sheets sync for %s failed (%s)", jid, type(exc).__name__)
            delay = min(300, 3 * 2 ** min(7, row["attempts"]))
            with self.connect() as db:
                # Keep the dispatch uncertainty message visible on a job under review.
                db.execute("""UPDATE jobs SET attempts=attempts+1,due=?,
                  error=CASE WHEN state='review' THEN error ELSE 'Waiting for Google Sheets. Retrying automatically.' END
                  WHERE id=? AND state=?""", (time.time()+delay, jid, state))
            return True
        if state == "waiting" and not printer_retry and self._defer_offline(row):
            return True
        with self.connect() as db:
            if state != "waiting":
                db.execute("UPDATE jobs SET dirty=0 WHERE id=? AND state=?", (jid, state))
                return True
            # The Sheets request or printer probe may have crossed local midnight.
            db.execute("BEGIN IMMEDIATE")
            if self._hold_overnight(db, row):
                return True
            claimed = db.execute("""UPDATE jobs SET state='sending',error='',attempts=0
                WHERE id=? AND state='waiting'""", (jid,)).rowcount
        if not claimed:
            return True
        try:
            dispatch(json.loads(row["meta"]), self.root / (jid + ".spl"), jid)
        except Exception as exc:
            logging.exception("Printer dispatch needs review for %s", jid)
            problem = str(exc) + ". " if isinstance(exc, PrinterHandoffError) else ""
            with self.connect() as db:
                db.execute("UPDATE jobs SET state='review',dirty=1,due=0,error=? WHERE id=?",
                           (problem + "Check the destination queue before reprinting. The handoff could not be confirmed.", jid))
            return True
        with self.connect() as db:
            db.execute("UPDATE jobs SET state='sent',sent=?,dirty=1,due=0 WHERE id=?", (now(),jid))
        (self.root / (jid + ".spl")).unlink(missing_ok=True)
        return True
