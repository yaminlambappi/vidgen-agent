"""Anonymous strategy outcomes. Unverified runs are diagnostic only."""
from __future__ import annotations

from contextlib import closing
import sqlite3
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Outcome(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    production: str = Field(pattern=r"^[0-9a-f]{32}$")
    shot: int = Field(gt=0)
    attempt: int = Field(gt=0)
    genre: str = Field(pattern=r"^[a-z_]+$")
    model: str = Field(pattern=r"^[\w.-]+$")
    rubric: str = Field(pattern=r"^[\w.-]+$")
    mode: Literal["image_to_video","first_last","extend"]
    approved: bool
    evidence: Literal["simulation","unverified","calibrated"]
    observed: float = Field(gt=0)


class Label(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    human: bool
    critic: bool


def calibration(labels: list[Label], threshold: float = .85) -> dict[str, float | int | bool | None]:
    if len({v.sha256 for v in labels}) != len(labels):
        raise ValueError("duplicate calibration clip")
    bad = sum(not v.human for v in labels)
    false_accepted = sum(v.critic and not v.human for v in labels)
    agreement = sum(v.human == v.critic for v in labels)/len(labels) if labels else None
    return dict(n=len(labels), agreement=agreement, false_acceptances=false_accepted,
                false_accept_rate=false_accepted/bad if bad else None,
                alert=agreement is None or agreement<threshold or bad in (0,len(labels)) or false_accepted>0)


class Experience:
    """One local ledger per trusted tenant directory. No scripts, speech, images or prompts."""
    def __init__(self, path: Path) -> None:
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS outcomes(
                production TEXT, shot INTEGER, attempt INTEGER, genre TEXT, model TEXT,
                rubric TEXT, mode TEXT, approved INTEGER, evidence TEXT, observed REAL,
                PRIMARY KEY(production,shot,attempt))""")

    def save(self, outcomes: list[Outcome]) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("""INSERT OR IGNORE INTO outcomes VALUES
                (:production,:shot,:attempt,:genre,:model,:rubric,:mode,:approved,:evidence,:observed)""",
                [r.model_dump() for r in outcomes])

    def forget(self, production: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM outcomes WHERE production=?",(production,))

    def estimate(self, genre: str, model: str, rubric: str, mode: str) -> tuple[float,int]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("""SELECT approved,observed FROM outcomes WHERE genre=? AND model=?
                 AND rubric=? AND mode=? AND evidence='calibrated'""",(genre,model,rubric,mode))
            positive = total = 0.
            now = time.time()
            for approved, observed in rows:
                if observed > now:
                    continue
                weight = 2.**(-(now-observed)/(90*86400))
                positive += approved * weight
                total += weight
        # Shrink weak evidence toward an uninformative prior.
        return (positive+1)/(total+2), int(total)


def local_ledger(out: Path, live: bool) -> Experience:
    from vidgen.config import settings
    import hashlib

    tenant = hashlib.sha256(settings.TENANT_ID.encode()).hexdigest()
    root = settings.VIDGEN_WORK_ROOT / "experience" / tenant
    if not live:
        root = out
    root.mkdir(parents=True,exist_ok=True)
    return Experience(root / "outcomes.sqlite3")
