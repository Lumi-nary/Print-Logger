"""Isolated demo with fake paper output and a fake Sheets acknowledgement."""
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from .core import Store, MONO, COLOR


class DemoDirectory:
    def __init__(self):
        self.people = [dict(name=name,email=email) for name,email in [
            ("Ana Reyes","ana@example.org"),("Ben Cruz","ben@example.org"),("Mia Santos","mia@example.org")]]
        self.assignment = {"state": "unassigned"}

    def workstation(self):
        assignment = self.assignment
        if assignment.get("email") and not any(p["email"] == assignment["email"] for p in self.people):
            assignment = {"state": "inactive", "email": assignment["email"]}
        return {"members": self.people, "assignment": assignment}

    def assign(self, email, admin_account):
        person = next((p for p in self.people if p["email"] == email), None)
        if not person:
            raise ValueError("Employee does not exist or is inactive.")
        if self.assignment.get("email") != email:
            self.assignment = dict(person, state="active", assignmentId=str(uuid4()))


class Demo:
    def __init__(self):
        self.temp = TemporaryDirectory(prefix="print-logger-demo-")
        self.store = Store(self.temp.name, DemoDirectory())
        self.store.assign("ana@example.org", "DEMO\\admin")
        self.sid = "demo"
        for i, (title, printer, mode, pages, copies) in enumerate([
            ("Office expense summary.pdf", "EPSON L1250 Series", COLOR, None, 1),
            ("Client engagement letter.pdf", "SHARP MX-M356NV PCL6", MONO, 3, 2)
        ]):
            path = Path(self.temp.name) / "sample.part"
            path.write_bytes(b"Demo only")
            self.store.capture(str(i), self.sid, dict(document=title, printer=printer, owner="Ana Reyes",
                               color=mode,paper="A4",pages=pages,copies=copies), path)

    def __call__(self, body):
        if body["action"] == "list":
            return self.store.listing(self.sid)
        if body["action"] == "clearFinished":
            return self.store.clear_finished(self.sid)
        self.store.act(self.sid, body["action"], body.get("id"), body.get("form"))
        return {}
