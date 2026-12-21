"""Single-writer production checkpoints. Media stays on disk, outside SQLite."""
from __future__ import annotations

import fcntl
import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Iterator

from vidgen.utils.evidence import write_json
from .schema import CinematicError

Data = dict[str, Any]


class Cancelled(CinematicError):
    pass


def fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


class Journal:
    def __init__(self, out: Path) -> None:
        self.out = out
        self.db = out / "production.sqlite3"

    @contextmanager
    def lease(self, mode: str) -> Iterator[None]:
        self.out.mkdir(parents=True, exist_ok=True)
        with (self.out / ".worker.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise CinematicError("production already has an active worker") from exc
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("PRAGMA journal_mode=WAL")
                db.executescript("""
                CREATE TABLE IF NOT EXISTS job(id TEXT PRIMARY KEY, mode TEXT, status TEXT,
                  cancelled INTEGER DEFAULT 0, snapshot TEXT);
                CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, at REAL, stage TEXT, detail TEXT);
                CREATE TABLE IF NOT EXISTS bibles(revision INTEGER PRIMARY KEY, hash TEXT UNIQUE, document TEXT);
                """)
                row = db.execute("SELECT mode,status,cancelled FROM job").fetchone()
                if row:
                    if row[0] != mode:
                        raise CinematicError("mode changed, use a fresh directory")
                    if row[2]:
                        raise Cancelled("production cancelled")
                    if row[1] == "ACCEPTED":
                        raise CinematicError("use a new directory for an accepted film revision")
                else:
                    db.execute("INSERT INTO job(id,mode,status) VALUES(?,?,'planned')", (uuid.uuid4().hex, mode))
                db.execute("UPDATE job SET status='running'")
                db.execute("INSERT INTO events(at,stage,detail) VALUES(?,'running','{}')", (time.time(),))
            yield

    def load(self) -> Data | None:
        with closing(sqlite3.connect(self.db)) as db:
            row = db.execute("SELECT snapshot FROM job").fetchone()
        return json.loads(row[0]) if row and row[0] else None

    def active(self) -> None:
        with closing(sqlite3.connect(self.db)) as db:
            if db.execute("SELECT cancelled FROM job").fetchone()[0]:
                raise Cancelled("production cancelled")

    def checkpoint(self, state: Data, stage: str) -> None:
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            production, status, cancelled = db.execute("SELECT id,status,cancelled FROM job").fetchone()
            if cancelled:
                raise Cancelled("production cancelled")
            if status != "running":
                raise CinematicError("checkpoint outside running production")
            state["production_id"] = production
            bible = state.get("production_bible")
            if bible and state.get("treatment"):
                identity = fingerprint({k:v for k,v in bible.items() if k != "version"})
                db.execute("INSERT OR IGNORE INTO bibles(hash,document) VALUES (?,?)", (identity, json.dumps(bible)))
                bible["version"] = db.execute("SELECT revision FROM bibles WHERE hash=?", (identity,)).fetchone()[0]
                db.execute("UPDATE bibles SET document=? WHERE hash=?", (json.dumps(bible),identity))
            db.execute("UPDATE job SET snapshot=?", (json.dumps(state, allow_nan=False),))
            db.execute("INSERT INTO events(at,stage,detail) VALUES(?,?,?)",
                       (time.time(), stage, json.dumps({"cost":sum(e["reserved_usd"] for e in state.get("budget_events", []))})))
        write_json(self.out / "job_state.json", state)

    def finish(self, status: str, details: Data) -> Data:
        allowed = ("planned","paused","BLOCKED","CANCELLED","FAILED","REVIEW_DRAFT","ACCEPTED")
        if status not in allowed:
            raise CinematicError("invalid production status")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current, cancelled = db.execute("SELECT status,cancelled FROM job").fetchone()
            if current != "running":
                raise CinematicError("invalid terminal transition")
            if cancelled:
                status, details = "CANCELLED", {"message":"Check existing reservations for unavoidable charges."}
            db.execute("UPDATE job SET status=?", (status,))
            db.execute("INSERT INTO events(at,stage,detail) VALUES(?,?,?)", (time.time(),status,json.dumps(details)))
        report = self.inspect()
        state = self.load() or {}
        rows = state.get("takes") or []
        attempts = [a for r in rows for a in r.get("attempts", [])]
        prefix = f"audio/{report['production_id']}/"
        report["audio_operations"] = [
            {key: event[key] for key in ("provider", "operation", "model", "status", "attempt_id",
                                         "reserved_usd", "operation_id", "sha256", "error") if key in event}
            for event in state.get("budget_events", []) if event["operation"].startswith(prefix)
        ]
        report.update(budget_usd=state.get("budget_usd"), estimate=state.get("estimate"),
                      reserved_usd=sum(r["reserved_usd"] for r in state.get("budget_events",[])),
                      direction=state.get("direction"),
                      artifacts=state.get("delivery", {}) if status in ("REVIEW_DRAFT", "ACCEPTED") else {},
                      attempts_per_shot={str(r["index"]):len(r.get("attempts",[])) for r in rows},
                      rejected_attempts=sum(not a["eligible"] for a in attempts),
                      eligible_fraction=sum(a["eligible"] for a in attempts)/len(attempts) if attempts else None,
                      billing="unreconciled" if report["mode"]=="production" else "offline",
                      quality_report="quality_report.json" if state.get("delivery") else None)
        write_json(self.out / "production_report.json", report)
        return report

    def inspect(self, cancel: bool = False) -> Data:
        if not self.db.exists():
            raise CinematicError("production not found")
        with closing(sqlite3.connect(self.db)) as db, db:
            if cancel:
                cursor = db.execute("""UPDATE job SET cancelled=1,
                       status=CASE WHEN status='running' THEN status ELSE 'CANCELLED' END
                       WHERE status IN ('running','planned','paused','BLOCKED')""")
                if cursor.rowcount:
                    db.execute("INSERT INTO events(at,stage,detail) VALUES(?,'cancel_requested','{}')",(time.time(),))
            production, mode, status, cancelled = db.execute("SELECT id,mode,status,cancelled FROM job").fetchone()
            events = [{"at":at, "stage":stage, **json.loads(data)}
                      for at,stage,data in db.execute("SELECT at,stage,detail FROM events ORDER BY seq")]
        return dict(production_id=production, mode=mode, status=status, cancel_requested=bool(cancelled), events=events)
