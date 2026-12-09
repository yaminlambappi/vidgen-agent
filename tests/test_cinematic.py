"""Cinematic mode: ranks, gates, windows, budget, and a simulated finish."""
from __future__ import annotations

import json
import subprocess
from unittest.mock import MagicMock

import pytest
from PIL import Image

from vidgen.cinematic.pipeline import generate
from vidgen.cinematic.schema import (
    CinematicError,
    allocate_shots,
    assert_no_invented_claims,
    build_treatment,
    fits_budget,
    frame_geometry,
    image_prompt,
    job_budget,
    offline_concepts,
    plan_cost,
    validate_request,
)
from vidgen.config import settings
from vidgen.promo.budget import Budget, BudgetExhausted
from vidgen.utils.media import probe


STORY = (
    "A small furnace opens before the city wakes. Heat, breath, and one vessel hold the morning light. "
    "The room goes still."
)
REQUEST = {
    "company": "Northline Glass",
    "story": STORY,
    "tone": "quiet, precise, reverent",
    "duration": 30,
}


def test_duration_and_claims_are_rejected():
    with pytest.raises(CinematicError, match="duration"):
        validate_request({**REQUEST, "duration": 15})
    with pytest.raises(CinematicError, match="invented claim"):
        assert_no_invented_claims("Winner of the best award", STORY)
    with pytest.raises(CinematicError, match="url"):
        validate_request({**REQUEST, "url": "northline.example"})


def test_five_concepts_are_ranked_and_not_selected():
    concepts = offline_concepts(validate_request(REQUEST))
    assert len(concepts) == 5
    assert len({item.device for item in concepts}) == 5
    assert len({item.scores.total for item in concepts}) >= 3
    assert [item.rank for item in sorted(concepts, key=lambda item: item.rank)] == [1, 2, 3, 4, 5]


def test_sound_plan_precedes_shots_and_subject_text_is_verbatim():
    request = validate_request(REQUEST)
    concepts = offline_concepts(request)
    treatment = build_treatment(request, next(item for item in concepts if item.device == "match_cut"))
    dumped = list(treatment.model_dump())
    assert dumped.index("sound_plan") < dumped.index("shots")
    assert sum(1 for shot in treatment.shots if shot.hero) == 1
    assert any(shot.continuity == "first_last" for shot in treatment.shots)
    for shot in treatment.shots:
        assert 1.5 - 0.001 <= shot.duration <= 4.0 + 0.001
        prompt = image_prompt(treatment, shot, 1)
        for subject in treatment.subjects:
            assert subject.text in prompt
    assert abs(sum(shot.duration for shot in treatment.shots) - 30) < 0.001
    camera = build_treatment(request, next(item for item in concepts if item.device == "impossible_camera"))
    assert any(shot.continuity == "extend" for shot in camera.shots)


def test_shot_lengths_cover_30_to_60_seconds():
    for duration in (30, 45, 60):
        shots = allocate_shots(duration, 72)
        assert abs(sum(shot["duration"] for shot in shots) - duration) < 0.001
        assert all(1.5 <= shot["duration"] <= 4 for shot in shots)
        estimate = plan_cost(len(shots))
        assert fits_budget(estimate, 300)
        assert estimate["veo_seconds_if_submitted"] == estimate["veo_takes"] * 8


def test_vertical_reframe_is_not_locked_to_center():
    left = frame_geometry(320, 180, 1080, 1920, 0.2, 0.4, 1.0)[2]
    center = frame_geometry(320, 180, 1080, 1920, 0.5, 0.4, 1.0)[2]
    right = frame_geometry(320, 180, 1080, 1920, 0.8, 0.4, 1.0)[2]
    assert left < center < right


def test_cinematic_cap_defaults_to_300_and_stops_at_the_cap(monkeypatch):
    monkeypatch.setattr(settings, "JOB_BUDGET_USD", "15")
    monkeypatch.setattr(settings, "PROMO_GEMINI_MAX_USD", "0.50")
    assert job_budget(None) == 300
    exact = Budget(True, budget_usd=1, inclusive_cap=True)
    exact.reserve("gemini", "a", 1)
    exact.reserve("gemini", "b", 1)
    assert float(exact.total) == 1
    with pytest.raises(BudgetExhausted, match="dollar"):
        exact.reserve("gemini", "c", 1)
    strict = Budget(True, budget_usd=1)
    strict.reserve("gemini", "a", 1)
    with pytest.raises(BudgetExhausted, match="dollar"):
        strict.reserve("gemini", "b", 1)


def test_first_last_and_extend_are_passed_to_veo(tmp_path, monkeypatch):
    from vidgen.providers.video import VeoVideoGenerator

    photo = tmp_path / "frame.jpg"
    Image.new("RGB", (64, 36), (20, 20, 20)).save(photo)
    generator = VeoVideoGenerator.__new__(VeoVideoGenerator)
    generator.client = MagicMock()
    generator.model = "veo-3.1-generate-001"
    operation = MagicMock(done=True, error=None)
    operation.response.generated_videos[0].video.uri = "gs://bucket/take.mp4"
    generator.client.models.generate_videos.return_value = operation
    generator.client.operations.get.return_value = operation
    monkeypatch.setattr(generator, "_extract_uri", lambda *_: "gs://bucket/take.mp4")
    monkeypatch.setattr("time.sleep", lambda *_: None)

    generator.generate_shot(
        "move", "gs://bucket/out/", duration=8, first_frame=str(photo), last_frame=str(photo),
        compression_quality="LOSSLESS", fps=24, resolution="1080p",
    )
    call = generator.client.models.generate_videos.call_args.kwargs
    assert "LOSSLESS" in str(call["config"].compression_quality)
    assert call["config"].last_frame is not None
    assert call["image"] is not None

    generator.client.models.generate_videos.reset_mock()
    generator.generate_shot("continue", "gs://bucket/out/", duration=8, extend_video="gs://bucket/prev.mp4")
    extended = generator.client.models.generate_videos.call_args.kwargs
    assert extended["video"].uri == "gs://bucket/prev.mp4"
    assert "image" not in extended
    assert extended["config"].last_frame is None


def test_keyframe_waits_through_a_rate_limit(monkeypatch):
    from vidgen.cinematic import pipeline
    from vidgen.utils.retry import RateLimitExhausted

    waits = []
    calls = {"n": 0}

    def fake_generate(*_args, **_kwargs):
        calls["n"] += 1
        if calls["n"] < 2:
            raise RateLimitExhausted("gemini_image", "image", "keyframe/1/4", 4, "429")

    monkeypatch.setattr("vidgen.cinematic.providers.generate_keyframe", fake_generate)
    pipeline._paid_keyframe(None, None, "image", "prompt", None, "keyframe/1/4", sleep_fn=waits.append)
    assert calls["n"] == 2
    assert waits == [30, float(settings.CINEMATIC_IMAGE_GAP_SECONDS)]


def test_paid_keyframe_creates_the_output_directory(tmp_path):
    from vidgen.cinematic.providers import generate_keyframe

    class _Image:
        image_bytes = b"not-a-real-jpeg"

    class _Generated:
        image = _Image()

    class _Response:
        generated_images = [_Generated()]

    class _Models:
        def generate_images(self, **_kwargs):
            return _Response()

    class _Client:
        models = _Models()

    dest = tmp_path / "keyframes" / "shot-01-c1.jpg"
    generate_keyframe(_Client(), MagicMock(), "imagen-test", "a still", dest, "keyframe/1/1")
    assert dest.is_file()
    assert dest.read_bytes() == b"not-a-real-jpeg"


def test_missing_image_is_retried(monkeypatch, tmp_path):
    from vidgen.cinematic import providers

    calls = {"n": 0}

    class _Blob:
        mime_type = "image/jpeg"
        data = b"jpeg-bytes"

    class _Text:
        thought = False
        text = "no picture this time"
        inline_data = None

    class _Picture:
        thought = False
        text = None
        inline_data = _Blob()

    class _Models:
        def generate_content(self, **_kwargs):
            calls["n"] += 1

            class _Response:
                candidates = []
                parts = [_Text()] if calls["n"] == 1 else [_Picture()]

            return _Response()

    class _Client:
        models = _Models()

    monkeypatch.setattr(providers.time, "sleep", lambda _seconds: None)
    dest = tmp_path / "shot.jpg"
    providers.generate_keyframe(_Client(), MagicMock(), "gemini-3.1-flash-image", "a still", dest, "keyframe/1/2")
    assert calls["n"] == 2
    assert dest.read_bytes() == b"jpeg-bytes"
    from vidgen.cinematic import providers

    calls = {"n": 0}

    class _Part:
        thought = False

        class _Inline:
            mime_type = "image/jpeg"
            data = b"jpeg"

        inline_data = _Inline()

    class _Models:
        def generate_content(self, **_kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("429 RESOURCE_EXHAUSTED")

            class _Response:
                parts = [_Part()]

            return _Response()

    class _Client:
        models = _Models()

    budget = MagicMock()
    monkeypatch.setattr(providers.time, "sleep", lambda _seconds: None)
    dest = tmp_path / "shot.jpg"
    providers.generate_keyframe(_Client(), budget, "gemini-3.1-flash-image", "a still", dest, "keyframe/1/1")
    assert calls["n"] == 2
    assert budget.reserve.call_count == 1
    assert dest.read_bytes() == b"jpeg"


def test_concept_gate_writes_a_board_and_makes_no_paid_call(tmp_path, monkeypatch):
    from vidgen.providers.video import VeoVideoGenerator

    monkeypatch.setattr(settings, "FILM_MODE", "production")
    monkeypatch.setattr(settings, "ALLOW_REAL_GENERATION", True)
    monkeypatch.setattr(VeoVideoGenerator, "__init__", MagicMock(side_effect=AssertionError("Veo constructed")))
    result = generate(REQUEST, tmp_path, simulation=True)
    assert result["status"] == "awaiting_concept"
    assert result["paid_calls"] is False
    assert result["budget_usd"] == 300
    assert result["mode"] == "simulation"
    html = (tmp_path / "review_board.html").read_text(encoding="utf-8")
    assert html.count('name="concept"') == 5
    assert " checked" not in html
    concepts = json.loads((tmp_path / "concepts.json").read_text(encoding="utf-8"))
    assert [item["rank"] for item in sorted(concepts, key=lambda item: item["rank"])] == [1, 2, 3, 4, 5]
    assert not (tmp_path / "master.mp4").exists()
    cost = json.loads((tmp_path / "cost_report.json").read_text(encoding="utf-8"))
    assert cost["veo_seconds_billed"] == 0
    assert cost["fits_in_budget"] is True


def test_over_budget_plan_stops_before_pictures(tmp_path, monkeypatch):
    from vidgen.providers.video import VeoVideoGenerator

    monkeypatch.setattr(VeoVideoGenerator, "__init__", MagicMock(side_effect=AssertionError("Veo constructed")))
    with pytest.raises(CinematicError, match="hard cap"):
        generate({**REQUEST, "budget_usd": 1}, tmp_path, simulation=True, concept=1)
    assert not (tmp_path / "keyframes").exists()


def test_flags_off_does_not_construct_veo_even_with_a_concept(tmp_path, monkeypatch):
    from vidgen.providers.video import VeoVideoGenerator

    monkeypatch.setattr(settings, "FILM_MODE", "simulation")
    monkeypatch.setattr(settings, "ALLOW_REAL_GENERATION", False)
    monkeypatch.setattr(VeoVideoGenerator, "__init__", MagicMock(side_effect=AssertionError("Veo constructed")))
    result = generate(REQUEST, tmp_path, simulation=False, concept=1)
    assert result["mode"] == "simulation"
    assert result["status"] == "awaiting_keyframes"
    assert result["paid_calls"] is False


def test_simulated_film_uses_windows_and_reports_measurements(tmp_path, monkeypatch):
    from vidgen.cinematic import pipeline
    from vidgen.providers.video import VeoVideoGenerator

    monkeypatch.setattr(settings, "FILM_MODE", "production")
    monkeypatch.setattr(settings, "ALLOW_REAL_GENERATION", True)
    monkeypatch.setattr(VeoVideoGenerator, "__init__", MagicMock(side_effect=AssertionError("Veo constructed")))
    monkeypatch.setattr(pipeline, "_research", MagicMock(side_effect=AssertionError("research in simulation")))

    assert generate(REQUEST, tmp_path, simulation=True)["status"] == "awaiting_concept"
    assert generate(REQUEST, tmp_path, simulation=True, concept=1)["status"] == "awaiting_keyframes"
    prose = (tmp_path / "treatment.md").read_text(encoding="utf-8")
    assert prose.index("# Sound plan") < prose.index("# Style bible") < prose.index("# Subject locks") < prose.index("# Shots")
    assert " checked" in (tmp_path / "review_board.html").read_text(encoding="utf-8")

    state = json.loads((tmp_path / "job_state.json").read_text(encoding="utf-8"))
    keyframes = {}
    for shot in state["keyframes"]:
        ranked = sorted(shot["candidates"], key=lambda item: item["rank"])
        keyframes[shot["index"]] = ranked[-1]["index"] if shot["index"] == state["keyframes"][0]["index"] else ranked[0]["index"]
    assert generate(REQUEST, tmp_path, simulation=True, concept=1, keyframes=keyframes)["status"] == "awaiting_takes"
    assert (tmp_path / "review_board.html").read_text(encoding="utf-8").count(" checked") == len(state["keyframes"])

    state = json.loads((tmp_path / "job_state.json").read_text(encoding="utf-8"))
    takes = {}
    disagreed = None
    for shot in state["takes"]:
        top = next(item for item in shot["takes"] if item["top"])
        other = next(item for item in shot["takes"] if not item["top"])
        chosen = other if disagreed is None else top
        if disagreed is None:
            disagreed = (shot["index"], other["index"])
        takes[shot["index"]] = chosen["index"]
        assert chosen["source_duration"] - (chosen["window_end"] - chosen["window_start"]) >= 0.5
        assert chosen["source"] == "simulation"

    result = generate(REQUEST, tmp_path, simulation=True, concept=1, takes=takes)
    assert result["status"] == "measurements_ready"
    assert result["paid_calls"] is False
    master = probe(str(tmp_path / "master.mp4"))
    wide = probe(str(tmp_path / "final_16x9.mp4"))
    tall = probe(str(tmp_path / "final_9x16.mp4"))
    assert (master["width"], master["height"]) == (1920, 1080)
    assert (wide["width"], wide["height"]) == (1920, 1080)
    assert (tall["width"], tall["height"]) == (1080, 1920)
    assert master["video_duration"] == pytest.approx(30, abs=0.25)
    quality = json.loads((tmp_path / "quality_report.json").read_text(encoding="utf-8"))
    assert quality["technical_failures"] == []
    assert quality["master"]["audio_loudness_lufs"] == pytest.approx(-14, abs=1)
    assert quality["master"]["audio_true_peak_dbtp"] < -1
    report = (tmp_path / "qa_report.md").read_text(encoding="utf-8").lower()
    assert "is good" not in report
    assert "excellent" not in report
    assert "simulation" in report
    assert f"selected take {disagreed[1]}" in report
    assert "weakest 3" in report
    assert "first 3 seconds" in report
    assert "last 3 seconds" in report
    cost = json.loads((tmp_path / "cost_report.json").read_text(encoding="utf-8"))
    assert cost["veo_seconds_billed"] == 0
    frame = tmp_path / "corner.jpg"
    subprocess.run(
        ["ffmpeg", "-y", "-ss", "1", "-i", str(tmp_path / "master.mp4"), "-frames:v", "1", str(frame)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    with Image.open(frame) as image:
        pixel = image.getpixel((4, 4))
    assert max(pixel[:3]) < 12
