"""Promotional brief, editing, cost, QA, and API contract."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image, ImageFilter
from pydantic import ValidationError

from vidgen.config import settings
from vidgen.promo.brief import CANVASES, Brief, image_quality
from vidgen.promo.budget import Budget, BudgetExhausted
from vidgen.promo.compositor import crop_box, write_ass
from vidgen.promo.pipeline import Cache, _picture_plan, generate
from vidgen.promo.qa import DIMENSIONS, Rubric, valid_scores
from vidgen.promo.storyboard import Storyboard, offline_plan
from vidgen.promo.voice import CTA_PAUSE, FPS, LEAD_IN, Line, Word, captions, loudness, schedule, timed_words
from vidgen.utils.media import probe
from vidgen.utils.retry import call_with_retry

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def brief():
    return Brief.model_validate_json((EXAMPLES / "coffee_shop.json").read_text())


def grade(index, score=5, **overrides):
    return {"index": index, **{name: {"score": overrides.get(name, score), "reason": "visual review"}
                               for name in DIMENSIONS}}


def test_valid_storyboard_and_critical_constraints(brief):
    plan = offline_plan(brief)
    assert plan.shots[0].duration == 2
    assert plan.shots[-1].source == "end_card"
    assert sum(shot.duration for shot in plan.shots) == brief.duration
    for i, change, error in [
        (0, {"duration": 3}, "first two seconds"),
        (0, {"headline": "Morrow Finch for breakfast"}, "brand name"),
        (0, {"headline": "this list is longer than six words"}, "six|1–6"),
        (1, {"asset_index": 8}, "missing"),
        (2, {"source": "b_roll", "asset_index": None, "visual": "coffee cup"}, "b-roll"),
        (2, {"source": "animate", "visual": "display a logo"}, "render brand"),
        (4, {"duration": 1}, "at least two seconds"),
    ]:
        bad = plan.model_dump()
        bad["shots"][i].update(change)
        with pytest.raises(ValueError, match=error):
            Storyboard.model_validate(bad).for_brief(brief)


def test_image_validation_and_brief_rules(brief):
    with pytest.raises(ValidationError, match="cta_url or cta_phone"):
        Brief.model_validate({**brief.model_dump(), "cta_url": None})
    with pytest.raises(ValidationError, match="hex|pattern"):
        Brief.model_validate({**brief.model_dump(), "brand_colors": {"primary": "red", "secondary": "#ffffff", "accent": "#333333"}})
    photo = Image.open(EXAMPLES / brief.images[0])
    assert image_quality(photo) is None
    assert "blurry" in image_quality(photo.filter(ImageFilter.GaussianBlur(12)))
    assert "small" in image_quality(photo.resize((200, 200)))


@pytest.mark.parametrize("ratio", list(CANVASES))
def test_center_crop_never_stretches(ratio):
    size = CANVASES[ratio]
    for source in ((1200, 800), (1200, 1200), (800, 1200)):
        x1, y1, x2, y2 = crop_box(source, size)
        assert (x1 + x2) == pytest.approx(source[0], abs=1)
        assert (y1 + y2) == pytest.approx(source[1], abs=1)
        assert (x2-x1)/(y2-y1) == pytest.approx(size[0]/size[1], abs=.004)
        assert 0 <= x1 < x2 <= source[0] and 0 <= y1 < y2 <= source[1]


def test_narration_sets_frame_accurate_timing_and_captions(brief, tmp_path):
    plan = offline_plan(brief)
    durations = [2.9, 6.9, 6.6, 6.7, 3.8]
    lines = [Line(tmp_path / "voice.wav", d, [Word("First", 0, .5), Word("word", .5, d - .1)], "test")
             for d in durations]
    windows = schedule(plan, lines, 30, 92)
    assert windows[0].voice_start == LEAD_IN
    assert windows[0].end == 2
    assert windows[-1].frames >= 2 * FPS
    assert sum(w.frames for w in windows) == 30 * FPS
    assert windows[3].end - (windows[3].voice_start + lines[3].words[-1].end/windows[3].speed) >= CTA_PAUSE - .001
    result = captions(lines, windows)
    assert result[1].start == pytest.approx(LEAD_IN + .5 / windows[0].speed)
    assert result[1].end <= windows[0].end
    path = tmp_path / "caption.ass"
    write_ass(result, CANVASES["9:16"], path)
    assert path.read_text().count("Dialogue:") == 10
    with pytest.raises(ValueError, match="out of order"):
        timed_words(["one", "two"], [.6, .1], 1)


def test_rubric_threshold_strict_indices_and_duplicates():
    payload = {"shots": [grade(0), grade(-1), grade(9), grade("1"), grade(1), grade(2, unwanted_text=2),
                         grade(3), grade(3), grade(4, score=3)]}
    scores = valid_scores(payload, {1, 2, 3, 4})
    assert set(scores) == {1, 2, 4}
    assert scores[1].passes(3.5)
    assert not scores[2].passes(3.5)
    assert not scores[4].passes(3.5)


def test_qa_retries_only_rejected_shots_and_falls_back(brief, tmp_path, monkeypatch):
    from vidgen.promo import pipeline
    from vidgen.promo.brief import Assets

    asset_paths = tuple(EXAMPLES / name for name in brief.images)
    assets = Assets(EXAMPLES / brief.logo, asset_paths, (), (), "test")
    raw = offline_plan(brief).model_dump()
    for i in (0, 2):
        raw["shots"][i]["source"] = "animate"
    plan = Storyboard.model_validate(raw).for_brief(brief)
    lines = [Line(tmp_path / "audio.wav", 1, [Word("word", 0, .9)], "test")] * 5
    windows = schedule(plan, lines, 30, 92)
    cloud = MagicMock()
    cloud.review.side_effect = lambda frames, _context, stage: {
        i: Rubric.model_validate(grade(i, unwanted_text=2 if i == 3 and stage.startswith("video") else 5))
        for i in frames
    }
    monkeypatch.setattr(pipeline, "_frames", lambda path, root, i: [asset_paths[0]])
    monkeypatch.setattr(pipeline, "footage_faults", lambda path: [])
    pictures, report = _picture_plan(plan, brief, assets, tmp_path, Cache(None, "key"), cloud, windows, allow_veo=True)
    assert [item.args[1] for item in cloud.take.call_args_list] == [1, 3, 3, 3]
    assert "unwanted_text" in cloud.take.call_args.args[-1]
    assert pictures[1].source == "ai_image_to_video"
    assert pictures[3].source == "client_photo_motion"
    assert any("fell back" in note for note in report[3].notes)


def test_budget_counts_all_attempts_and_checks_dollars_before_call(monkeypatch):
    monkeypatch.setattr(settings, "JOB_BUDGET_USD", "1.00")
    monkeypatch.setattr(settings, "PROMO_GEMINI_MAX_USD", ".40")
    ledger = Budget(True)
    request = MagicMock(side_effect=RuntimeError("429 exhausted"))
    with pytest.raises(BudgetExhausted, match="dollar"):
        call_with_retry(request, "test", "test", "retry", max_attempts=5,
                        sleep_fn=lambda _: None,
                        before_attempt=lambda: ledger.reserve("gemini", "retry"))
    assert request.call_count == 2
    assert ledger.report()["estimated_cost_usd"] == .80
    monkeypatch.setattr(settings, "MAX_GEMINI_CALLS", 0)
    with pytest.raises(BudgetExhausted, match="call ceiling"):
        Budget(True).reserve("gemini", "blocked")
    with pytest.raises(BudgetExhausted, match="disabled"):
        Budget(False).reserve("tts", "simulated")


def test_full_simulation_has_all_deliverables_and_zero_paid_calls(tmp_path, monkeypatch):
    from vidgen.promo import pipeline, voice

    fake_cloud = MagicMock(side_effect=AssertionError("cloud generation in simulation"))
    fake_storage = MagicMock(side_effect=AssertionError("cloud storage in local simulation"))
    fake_tts = MagicMock(side_effect=AssertionError("paid speech in simulation"))
    monkeypatch.setattr(pipeline, "Cloud", fake_cloud)
    monkeypatch.setattr(pipeline, "CloudStorageProvider", fake_storage)
    monkeypatch.setattr(voice, "_cloud_line", fake_tts)
    monkeypatch.setattr(settings, "FILM_MODE", "production")
    monkeypatch.setattr(settings, "ALLOW_REAL_GENERATION", True)
    brief = Brief.model_validate_json((EXAMPLES / "fitness_studio.json").read_text())
    result = generate(brief, out=tmp_path, base_dir=EXAMPLES, simulation=True)
    fake_cloud.assert_not_called()
    fake_storage.assert_not_called()
    fake_tts.assert_not_called()
    assert result["status"] == "completed"
    assert set(result["files"]) == {"final_9x16.mp4", "thumbnail.jpg", "contact_sheet.jpg", "captions.srt",
                                     "plan.json", "cost_report.json", "qa_report.md"}
    assert all(path.stat().st_size > 0 for path in tmp_path.iterdir())
    report = json.loads((tmp_path / "cost_report.json").read_text())
    assert report["estimated_cost_usd"] == 0 and not report["attempts"]
    plan = json.loads((tmp_path / "plan.json").read_text())
    assert len(plan["shots"]) == 5
    assert plan["shots"][-1]["end"] - plan["shots"][-1]["start"] >= 2
    info = probe(str(tmp_path / "final_9x16.mp4"))
    assert (info["width"], info["height"]) == CANVASES["9:16"]
    assert info["video_duration"] == pytest.approx(15, abs=.05)
    assert info["audio_duration"] == pytest.approx(15, abs=.07)
    stats = loudness(tmp_path / "final_9x16.mp4")
    assert float(stats["input_i"]) == pytest.approx(-14, abs=1)
    assert float(stats["input_tp"]) < -1


def test_veo_first_frame_uses_image_input_and_reserves_one_submission(brief, monkeypatch):
    from vidgen.providers.video import VeoVideoGenerator

    generator = VeoVideoGenerator.__new__(VeoVideoGenerator)
    generator.client = MagicMock()
    generator.model = "veo-3.1-generate-001"
    operation = MagicMock(done=True, error=None)
    operation.response.generated_videos[0].video.uri = "gs://bucket/take.mp4"
    generator.client.models.generate_videos.return_value = operation
    generator.client.operations.get.return_value = operation
    monkeypatch.setattr(generator, "_extract_uri", lambda *_: "gs://bucket/take.mp4")
    reserve = MagicMock()
    result = generator.generate_shot("Slow push-in", "gs://bucket/takes/", duration=4,
                                     first_frame=str(EXAMPLES / brief.images[0]),
                                     before_submit=reserve)
    assert result.status == "completed"
    call = generator.client.models.generate_videos.call_args.kwargs
    assert call["image"].mime_type == "image/jpeg"
    assert call["config"].duration_seconds == 4
    assert not call["config"].generate_audio
    reserve.assert_called_once()


def test_local_narration_recovers_word_onsets_after_sentence_breaks(brief, tmp_path):
    from ctypes.util import find_library

    from vidgen.promo.voice import local_line

    if not (find_library("espeak-ng") or find_library("espeak")):
        pytest.skip("requires the eSpeak shared library")
    line = local_line(brief.voiceover_lines[1], tmp_path / "spoken.wav", brief.language)
    assert line.source == "local_espeak_word_marks"
    assert [word.text for word in line.words] == brief.voiceover_lines[1].split()
    assert line.words[5].text == "You"
    assert line.words[5].start > line.words[4].start
