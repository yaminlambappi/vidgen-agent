"""Bounded local queue and durable Cloud Run Job submission using GCS state."""
from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from threading import Lock

from vidgen.config import settings
from vidgen.providers.storage import CloudStorageProvider

from .brief import Brief, BriefError
from .pipeline import generate

logger = logging.getLogger(__name__)


def _error(exc: Exception) -> str:
    if isinstance(exc, BriefError):
        return str(exc)[:400]
    logger.warning("Promo job failed (%s)", type(exc).__name__)
    return "Generation could not complete. See worker logs."


class LocalJobs:
    def __init__(self):
        self.lock = Lock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="promo")
        self.states = {}
        self.minute = 0
        self.count = 0
        self.out = settings.VIDGEN_WORK_ROOT / "api-delivery"

    def admit(self):
        with self.lock:
            minute = int(time.time() // 60)
            if self.minute != minute:
                self.minute, self.count = minute, 0
            queued = sum(s["status"] in ("queued", "running") for s in self.states.values())
            if self.count >= settings.VIDGEN_RATE_LIMIT or queued >= 8:
                return False
            self.count += 1
            return True

    def status(self, job_id):
        with self.lock:
            return self.states.get(job_id)

    def submit(self, job_id, brief):
        with self.lock:
            self.states[job_id] = {"status": "queued"}
        self.pool.submit(self._run, job_id, brief)

    def _run(self, job_id, brief):
        with self.lock:
            self.states[job_id] = {"status": "running"}
        try:
            result = generate(brief, out=self.out / job_id)
            state = {**result, "files": {name: f"/jobs/{job_id}/files/{name}" for name in result["files"]}}
        except Exception as exc:
            state = {"status": "failed", "error": _error(exc)}
        with self.lock:
            self.states[job_id] = state

    def local_file(self, job_id, name, state):
        if state and name in state.get("files", {}):
            return self.out / job_id / name
        return None


class CloudJobs:
    def __init__(self):
        import google.auth
        from google.auth.transport.requests import AuthorizedSession

        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        self.session = AuthorizedSession(credentials)
        self.storage = CloudStorageProvider()
        project, region = settings.GOOGLE_CLOUD_PROJECT, settings.GOOGLE_CLOUD_LOCATION
        self.run_url = f"https://run.googleapis.com/v2/projects/{project}/locations/{region}"

    @staticmethod
    def key(job_id):
        return f"promo/jobs/{job_id}/state.json"

    def _state(self, key):
        loaded = self.storage.read_state(key)
        return (json.loads(loaded[0]), loaded[1]) if loaded else ({}, 0)

    def _write(self, key, value, version=0):
        return self.storage.write_state(key, json.dumps(value, ensure_ascii=False).encode(), version)

    def admit(self):
        # One counter per service deployment, including concurrent API instances.
        key = "promo/api/rate-limit.json"
        for _ in range(6):
            value, generation = self._state(key)
            window = int(time.time() // 60)
            count = value.get("count", 0) if value.get("minute") == window else 0
            if count >= settings.VIDGEN_RATE_LIMIT:
                return False
            if self._write(key, {"minute": window, "count": count + 1}, generation):
                return True
        return False

    def submit(self, job_id, brief):
        state_key = self.key(job_id)
        state = {"status": "queued", "submitted": time.time()}
        if not self._write(f"promo/jobs/{job_id}/brief.json", brief.model_dump()):
            raise RuntimeError("job ID collision")
        if not self._write(state_key, state):
            raise RuntimeError("job ID collision")
        try:
            response = self.session.post(
                f"{self.run_url}/jobs/{settings.PROMO_WORKER_JOB}:run",
                json={"overrides": {"containerOverrides": [{"env": [{"name": "PROMO_JOB_ID", "value": job_id}]}]}},
                timeout=15,
            )
        except OSError:
            # A timed-out response may still have launched the worker.
            logger.warning("Cloud Run dispatch response unavailable for job %s", job_id)
            return
        if not response.ok:
            current, generation = self._state(state_key)
            if current.get("status") == "queued":
                self._write(state_key, {"status": "failed", "error": "Cloud Run rejected the job"}, generation)
            response.raise_for_status()
        operation = response.json().get("name")
        # Separate object so dispatch cannot overwrite a worker's running state.
        if operation:
            try:
                self._write(f"promo/jobs/{job_id}/operation.json", {"name": operation})
            except RuntimeError:
                logger.warning("Cloud Run operation state could not be saved for job %s", job_id)

    def status(self, job_id):
        value, generation = self._state(self.key(job_id))
        if value.get("status") in ("queued", "running"):
            operation, _ = self._state(f"promo/jobs/{job_id}/operation.json")
            if value.get("submitted", 0) and time.time() - value["submitted"] > 2 * 3600 + 900:
                failure = {"status": "failed", "error": "Cloud Run worker exceeded its dispatch and execution window"}
                if self._write(self.key(job_id), failure, generation):
                    return failure
                value, _ = self._state(self.key(job_id))
            elif operation.get("name"):
                try:
                    response = self.session.get(f"https://run.googleapis.com/v2/{operation['name']}", timeout=7)
                    reply = response.json() if response.ok else {}
                    if reply.get("done") and reply.get("error"):
                        failure = {"status": "failed", "error": "Cloud Run worker terminated"}
                        if self._write(self.key(job_id), failure, generation):
                            return failure
                        value, _ = self._state(self.key(job_id))
                except (ValueError, OSError):
                    pass
        return value or None

    def local_file(self, job_id, name, state):
        return None

    def run(self, job_id):
        key = self.key(job_id)
        state, generation = self._state(key)
        if state.get("status") != "queued" or not self._write(key, {**state, "status": "running"}, generation):
            return
        _, generation = self._state(key)
        try:
            brief, _ = self._state(f"promo/jobs/{job_id}/brief.json")
            with tempfile.TemporaryDirectory(prefix="delivery-", dir=settings.VIDGEN_WORK_ROOT) as out:
                result = generate(Brief.model_validate(brief), out=Path(out), publish_prefix=f"promo/jobs/{job_id}/files")
            state = {**result, "files": result["gcs"]}
        except Exception as exc:
            state = {"status": "failed", "error": _error(exc)}
        self._write(key, state, generation)


@lru_cache(maxsize=1)
def backend():
    return CloudJobs() if settings.PROMO_WORKER_JOB else LocalJobs()


if __name__ == "__main__":
    from uuid import UUID

    job_id = str(UUID(os.environ["PROMO_JOB_ID"]))
    CloudJobs().run(job_id)
    sys.exit(0)
