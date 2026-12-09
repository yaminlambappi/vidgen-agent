"""Text-to-video ad pipeline: duration plan, cost gate, approval gate (no Veo), and a simulated render."""
from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from vidgen.ads import pipeline
from vidgen.ads.pipeline import AdError, estimate, generate_ad
from vidgen.ads.story import AdStory, check_story, offline_story, segment_count, segment_seconds, validate_duration
from vidgen.ads.research import Dossier
from vidgen.config import settings
from vidgen.utils.media import probe


def test_duration_plan_segments_and_trim():
    assert segment_count(120) == 15
    assert segment_seconds(120) == [8] * 15
    assert segment_seconds(10) == [8, 2]
    assert sum(segment_seconds(45)) == 45
    for bad in (7, 181):
        with pytest.raises(ValueError, match="duration must be"):
            validate_duration(bad)


def test_estimate_matches_veo_rate_and_retry_worst_case():
    plan = estimate(120, 0.20)
    assert plan["segments"] == 15
    assert plan["planned_veo_usd"] == pytest.approx(24.00)
    assert plan["worst_case_veo_usd"] == pytest.approx(48.00)
    assert plan["max_veo_calls"] == 30


def test_budget_refuses_when_planned_cost_exceeds_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PROMO_VEO_USD_PER_SECOND", "0.20")
    with pytest.raises(AdError, match="exceeds --budget-usd"):
        generate_ad("BMW", "Launch film", 120, out=tmp_path, budget_usd=15, simulation=True)
    assert not (tmp_path / "story.json").exists()


def test_story_must_match_segment_count():
    dossier = Dossier(business="Acme", user_brief="A film about a bakery opening at dawn")
    story = offline_story(dossier, 16)
    assert len(story.segments) == 2
    assert check_story(story, 16) is story
    with pytest.raises(ValueError, match="expected 3"):
        check_story(story, 24)
    with pytest.raises(ValueError, match="1..N in order"):
        AdStory.model_validate({**story.model_dump(), "segments": [s.model_dump() for s in story.segments][::-1]})


def test_approval_gate_stops_before_any_veo_call(tmp_path, monkeypatch):
    fake_veo = MagicMock(side_effect=AssertionError("Veo must not be constructed before approval"))
    monkeypatch.setattr(pipeline, "VeoVideoGenerator", fake_veo)
    result = generate_ad("Acme Bakery", "Dawn at the bakery", 16, out=tmp_path, budget_usd=5, simulation=True)
    assert result["status"] == "awaiting_approval"
    assert result["estimate"]["max_veo_calls"] == 4
    for name in ("dossier.json", "story.json", "storyboard.md", "cost_report.json"):
        assert (tmp_path / name).is_file()
    assert not (tmp_path / "final_16x9.mp4").exists()
    fake_veo.assert_not_called()


def test_production_gate_uses_mocked_cloud_and_never_calls_veo(tmp_path, monkeypatch):
    story = offline_story(Dossier(business="Acme", user_brief="Dawn at the bakery"), 16).model_dump()
    fake_cloud = MagicMock()
    fake_cloud._json.return_value = story
    fake_cloud.client.models.generate_content.return_value = MagicMock(text="{}", candidates=[])
    fake_veo = MagicMock(side_effect=AssertionError("Veo must not run before approval"))
    monkeypatch.setattr(pipeline, "Cloud", lambda *a, **kw: fake_cloud)
    monkeypatch.setattr(pipeline, "CloudStorageProvider", lambda *a, **kw: MagicMock())
    monkeypatch.setattr(pipeline, "VeoVideoGenerator", fake_veo)
    monkeypatch.setattr(settings, "FILM_MODE", "production")
    monkeypatch.setattr(settings, "ALLOW_REAL_GENERATION", True)

    result = generate_ad("Acme Bakery", "Dawn at the bakery", 16, out=tmp_path, budget_usd=5)
    assert result["status"] == "awaiting_approval"
    assert result["research_status"] == "unverified"  # no grounding sources in the mocked response
    fake_veo.assert_not_called()
    dossier = json.loads((tmp_path / "dossier.json").read_text())
    assert dossier["sources"] == []


def test_simulated_render_assembles_master_to_target_duration(tmp_path):
    result = generate_ad("Acme Bakery", "Dawn at the bakery, warm bread, golden light", 10,
                         out=tmp_path, budget_usd=5, approved=True, simulation=True)
    assert result["mode"] == "simulation"
    info = probe(str(tmp_path / "final_16x9.mp4"))
    assert (info["width"], info["height"]) == (1920, 1080)
    assert info["video_duration"] == pytest.approx(10, abs=0.1)
    assert result["quality"]["passed"] is True
