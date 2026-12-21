"""Recover synchronous provider audio independently of picture and mix checkpoints."""
from __future__ import annotations

import hashlib
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from vidgen.utils.evidence import digest
from vidgen.utils.media import base, probe, run, volume_levels

from .budget import Budget, Event
from .journal import Data, Journal, fingerprint
from .schema import CinematicError


class AudioIntent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)
    provider: Literal["tts", "lyria"]
    model: str = Field(min_length=1)
    region: str = Field(min_length=1)
    project: str = Field(min_length=1)
    version: str = Field(min_length=1)
    input_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    units: int = Field(strict=True, gt=0)

    def operation(self, state: Data) -> str:
        identity = fingerprint([state["tenant"], state["production_id"], self.model_dump()])
        return f"audio/{state['production_id']}/{self.provider}/{identity}"


class AudioResponse(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    content: bytes = Field(repr=False)
    operation_id: str | None = None
    confirmed: bool = True


def _checkpoint(out: Path, state: Data, budget: Budget, provider: str, status: str) -> None:
    state["budget_events"] = list(budget.events)
    Journal(out).checkpoint(state, f"audio/{provider}/{status}")


def _source_path(out: Path, operation: str) -> Path:
    folder = out / "audio"
    if folder.is_symlink():
        raise CinematicError("untrusted audio directory")
    folder.mkdir(exist_ok=True)
    return folder / f"{fingerprint(operation)}.wav"


def _inspect(path: Path) -> Data:
    # The current score and narration inputs are WAV assets. Do not open arbitrary
    # response documents or playlists in the media tools.
    with path.open("rb") as stream:
        header = stream.read(12)
    if header[:4] != b"RIFF" or header[8:] != b"WAVE":
        raise CinematicError("expected WAV audio")
    if int.from_bytes(header[4:8], "little") + 8 > path.stat().st_size:
        raise CinematicError("incomplete WAV response")
    info = probe(str(path))
    if (not info["has_audio"] or info["video_codec"] or info["audio_duration"] <= 0
            or not info["audio_codec"].startswith("pcm_")):
        raise CinematicError("expected a nonempty PCM audio stream")
    run(base("-xerror", "-f", "wav", "-i", str(path), "-map", "0:a:0", "-f", "null", "-"))
    if volume_levels(str(path))[1] <= -90:
        raise CinematicError("silent or unmeasurable audio")
    return {k: info[k] for k in ("audio_duration", "audio_codec", "channels", "sample_rate", "bytes")}


def _publish(out: Path, state: Data, budget: Budget, event: Event) -> Path:
    """A recorded response may be staged or already renamed when the worker exits."""
    op, provider = event["operation"], event["provider"]
    dest = _source_path(out, op)
    staged = dest.with_suffix(".pending")
    source = staged if event["status"] == "received" and not dest.exists() else dest
    if (source.is_symlink() or dest.is_symlink() or not source.is_file()
            or digest(source) != event.get("sha256")):
        raise CinematicError(f"{provider} audio missing or changed, reconcile before resuming")
    try:
        info = _inspect(source)
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        # A missing decoder or a local timeout must not permanently reject paid bytes.
        raise CinematicError(f"{provider} audio inspection incomplete, retry local validation") from exc
    except CinematicError as exc:
        if event["status"] == "received":
            budget.checkpoint(op, status="failed", error="invalid_audio")
            _checkpoint(out, state, budget, provider, "failed")
        raise CinematicError(f"{provider} source failed audio validation") from exc
    if event["status"] == "received":
        if source == staged:
            staged.replace(dest)
        budget.checkpoint(op, status="completed", media=info)
    elif event["status"] != "completed" or info != event.get("media"):
        raise CinematicError(f"{provider} source lacks verified media evidence")
    state.setdefault("audio_sources", {})[provider] = {
        "operation": op, "attempt_id": event["attempt_id"], "model": event["model"],
        "sha256": event["sha256"], "src": str(dest.relative_to(out)), **info,
    }
    _checkpoint(out, state, budget, provider, "verified")
    return dest


def reconcile_audio(out: Path, state: Data, budget: Budget) -> None:
    """Check outstanding exposure before any new paid work, even after a settings change."""
    prefix = f"audio/{state['production_id']}/"
    legacy = {"score", "cinematic/voice"}
    current = {event["operation"]: event for event in budget.events}
    snapshot = {event["operation"]: event for event in state.get("budget_events", [])}
    for op, saved in snapshot.items():
        if op in legacy or (op.startswith(prefix) and
                            current.get(op, {}).get("attempt_id") != saved["attempt_id"]):
            raise CinematicError("audio reservation differs from saved grant, reconciliation required")
    for record in state.get("audio_sources", {}).values():
        op = record["operation"]
        prior = current.get(op)
        if (not op.startswith(prefix) or not prior or prior["status"] != "completed"
                or prior["attempt_id"] != record["attempt_id"] or prior.get("sha256") != record["sha256"]):
            raise CinematicError("audio source differs from saved grant, reconciliation required")
        source = _source_path(out, op)
        if source.is_symlink() or not source.is_file() or digest(source) != record["sha256"]:
            raise CinematicError("saved audio missing or changed, reconcile before resuming")
    for op, event in current.items():
        if op in legacy:
            raise CinematicError("unscoped legacy audio operation requires reconciliation")
        if not op.startswith(prefix):
            continue
        # A crash can leave the allowance committed just before the SQLite checkpoint.
        pending = op in snapshot and snapshot[op]["status"] != "completed"
        if event["status"] == "received" or (event["status"] == "completed" and pending):
            _publish(out, state, budget, event)
        elif event["status"] != "completed":
            _checkpoint(out, state, budget, event["provider"], event["status"])
            raise CinematicError(f"{event['provider']} operation requires reconciliation")


def acquire_audio(out: Path, state: Data, budget: Budget, intent: AudioIntent,
                  submit: Callable[[], AudioResponse]) -> Path:
    """Reserve once, checkpoint the response hash, then validate and publish local media."""
    if (state["mode"] != "production" or not budget.enabled
            or (budget.storage is None and budget.journal is None)):
        raise CinematicError("provider audio requires a durable production allowance")
    op = intent.operation(state)
    prior = budget.operation(op)
    if prior:
        if (prior["status"] not in ("received", "completed") or prior["provider"] != intent.provider
                or prior.get("model") != intent.model or prior.get("prompt_version") != intent.version):
            raise CinematicError(f"{intent.provider} operation requires reconciliation")
        return _publish(out, state, budget, prior)

    dest = _source_path(out, op)
    staged = dest.with_suffix(".pending")
    if any(p.exists() or p.is_symlink() for p in (dest, staged)):
        raise CinematicError("untracked provider audio requires reconciliation")
    budget.reserve(intent.provider, op, intent.units, model=intent.model, prompt_version=intent.version)
    _checkpoint(out, state, budget, intent.provider, "reserved")
    budget.check_active()
    try:
        response = submit()
    except Exception as exc:
        # A transport error can hide a successful, billable synchronous request.
        budget.checkpoint(op, status="unknown", error=type(exc).__name__)
        _checkpoint(out, state, budget, intent.provider, "unknown")
        raise CinematicError(f"{intent.provider} outcome unknown, reconcile before resuming") from exc

    if not response.confirmed:
        budget.checkpoint(op, status="unknown", operation_id=response.operation_id, error="unconfirmed_response")
        _checkpoint(out, state, budget, intent.provider, "unknown")
        raise CinematicError(f"{intent.provider} outcome unknown, reconcile before resuming")
    budget.checkpoint(op, status="received", sha256=hashlib.sha256(response.content).hexdigest(),
                      operation_id=response.operation_id)
    with staged.open("xb") as stream:
        stream.write(response.content)
        stream.flush()
        os.fsync(stream.fileno())
    _checkpoint(out, state, budget, intent.provider, "received")
    receipt = budget.operation(op)
    if not receipt or receipt["status"] != "received":
        raise CinematicError("missing audio receipt, reconcile before resuming")
    return _publish(out, state, budget, receipt)
