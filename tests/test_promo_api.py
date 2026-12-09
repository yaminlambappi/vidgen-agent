"""Promotional API authentication, dispatch, and worker claims."""
import base64
import json
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

import main
from vidgen.config import settings
from vidgen.promo.brief import Brief
from vidgen.promo.jobs import CloudJobs

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_api_requires_bearer_and_schedules_an_async_job(monkeypatch):
    brief = Brief.model_validate_json((EXAMPLES / "coffee_shop.json").read_text())
    jobs = MagicMock()
    jobs.admit.side_effect = [True, False]
    jobs.status.return_value = {"status": "queued"}
    monkeypatch.setattr(settings, "VIDGEN_API_KEY", "test-key")
    monkeypatch.setattr(main, "backend", lambda: jobs)
    client = TestClient(main.app)
    body = brief.model_dump()
    header = {"Authorization": "Bearer test-key"}
    assert client.post("/generate", json=body).status_code == 401
    assert client.post("/generate", json=body, headers=header).status_code == 422
    logo = "data:image/png;base64," + base64.b64encode((EXAMPLES / brief.logo).read_bytes()).decode()
    body.update(logo=logo, images=[f"gs://{settings.GCS_BUCKET}/inputs/coffee.jpg"])
    response = client.post("/generate", json=body, headers=header)
    assert response.status_code == 202
    data = response.json()
    jobs.submit.assert_called_once()
    assert jobs.submit.call_args.args[0] == data["job_id"]
    assert response.headers["location"] == data["status_url"]
    assert client.get(data["status_url"]).status_code == 401
    assert client.get(data["status_url"], headers=header).json()["status"] == "queued"
    assert client.post("/generate", json=body, headers=header).status_code == 429


def test_duplicate_worker_dispatch_claims_once(monkeypatch, tmp_path):
    from vidgen.promo import jobs

    state = {}
    generation = 0

    def write(key, value, expected):
        nonlocal generation
        if state.get(key, (None, 0))[1] != expected:
            return False
        generation += 1
        state[key] = value, generation
        return True

    monkeypatch.setattr(settings, "VIDGEN_WORK_ROOT", tmp_path)
    mock_render = MagicMock(return_value={"status": "completed", "files": {"example": "local"},
                                          "gcs": {"example": "gs://bucket/final.mp4"}})
    monkeypatch.setattr(jobs, "generate", mock_render)
    backend = CloudJobs.__new__(CloudJobs)
    backend.storage = MagicMock()
    backend.storage.read_state.side_effect = state.get
    backend.storage.write_state.side_effect = write
    definition = (EXAMPLES / "coffee_shop.json").read_bytes()
    write("promo/jobs/job/brief.json", definition, 0)
    write("promo/jobs/job/state.json", b'{"status":"queued"}', 0)
    backend.run("job")
    backend.run("job")
    mock_render.assert_called_once()
    status = json.loads(state["promo/jobs/job/state.json"][0])
    assert status["status"] == "completed"
    assert status["files"] == {"example": "gs://bucket/final.mp4"}
