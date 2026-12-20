import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from vidgen.config import settings
from vidgen.cinematic import pipeline
from vidgen.cinematic.schema import validate_request, CinematicRequest
from vidgen.cinematic.intelligence.models import AssetRecord
from vidgen.cinematic.budget import Budget, BudgetExhausted
from vidgen.utils.gemini_schema import parse_gemini_response


def fixture():
    return validate_request(dict(story="A glassworker shapes one vessel at dawn.", duration=30, tone="warm"))


def test_no_asset_guess_or_truncated_json():
    data = dict(asset_type="take", path="take.mp4", asset_id="")
    with pytest.raises(ValidationError):
        parse_gemini_response(json.dumps(data), AssetRecord)
    with pytest.raises(json.JSONDecodeError):
        parse_gemini_response('{"shots":[{', AssetRecord)


def test_story_only():
    from vidgen.cinematic.schema import validate_request
    request = validate_request(dict(story="A glassworker shapes one vessel at dawn.", duration=30, tone="warm"))
    assert request.company == request.cta == ""


def test_api_options_survive_storage():
    brief = fixture().model_copy(update={"voiceover": True, "budget_usd": 0.0})
    assert CinematicRequest.model_validate_json(brief.model_dump_json()) == brief


def test_short_music_has_distinct_profile():
    from vidgen.utils.audio import audio_faults
    assert not audio_faults(-14.43, -1.68, 5.5, 15, False)
    assert audio_faults(-14, 0, 5.5, 15, False)
    assert audio_faults(float("-inf"), float("-inf"), 0, 15, False)
    assert audio_faults(-14, -2, 0, 30, True)


def test_concurrent_reservations(tmp_path):
    def submit(n):
        ledger = Budget(True, journal=tmp_path / "cost.json", max_veo_clips=1)
        try:
            ledger.reserve("veo", f"take-{n}", 4)
            return True
        except BudgetExhausted:
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(submit, range(2))) == 1
    resumed = Budget(True, journal=tmp_path / "cost.json", max_veo_clips=1)
    assert resumed.calls["veo"] == 1
    assert not submit(3)


def test_explicit_simulation_rejects_remote_input_before_client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILM_MODE", "production")
    monkeypatch.setattr(settings, "ALLOW_REAL_GENERATION", True)
    cloud = Mock(side_effect=AssertionError)
    monkeypatch.setattr("vidgen.providers.storage.CloudStorageProvider", cloud)
    with pytest.raises(ValueError, match="local"):
        pipeline.generate(fixture().model_copy(update={"logo": "gs://demo/logo.png"}), out=tmp_path, simulation=True)
    cloud.assert_not_called()
