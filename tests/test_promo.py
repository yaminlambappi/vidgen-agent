"""Paid-editor promo pipeline tests: quality bar, approval gate, motion QA, voice options, and simulation."""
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
from vidgen.promo.pipeline import Cache, _initial_pictures, _populate_clips, _select_veo_targets, generate
from vidgen.promo.qa import DIMENSIONS, QualityBarError, Rubric, measure_frozen_frames, motion_quality_check, valid_scores
from vidgen.promo.storyboard import Storyboard, offline_plan
from vidgen.promo.voice import FPS, Line, Word, captions, loudness, schedule, timed_words
from vidgen.utils.media import base, probe, run
from vidgen.utils.retry import call_with_retry

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def brief():
    return Brief.model_validate_json((EXAMPLES / "coffee_shop.json").read_text())


def grade(index, score=5, **overrides):
    return {"index": index, **{name: {"score": overrides.get(name, score), "reason": "visual review"}
                               for name in DIMENSIONS}}


def test_valid_storyboard_and_paid_editor_constraints(brief):
    plan = offline_plan(brief)
    assert len(plan.shots) - 1 >= 12
    assert plan.shots[0].duration < 1.5
    assert max(s.duration for s in plan.shots) <= 3.0
    assert plan.shots[-1].source == "end_card"
    assert sum(shot.duration for shot in plan.shots) == pytest.approx(brief.duration, abs=0.05)

    for i, change, error in [
        (0, {"duration": 1.6}, "1.5s"),
        (0, {"headline": "Morrow Finch for breakfast", "text_layer": "headline"}, "brand name"),
        (0, {"headline": "this list is longer than six words", "text_layer": "headline"}, "1–6"),
        (1, {"asset_index": 8}, "missing"),
        (4, {"source": "ken_burns_accent", "duration": 1.5}, "Ken Burns accent"),
        (2, {"source": "image_to_video", "visual": "display a logo"}, "render brand"),
        (len(plan.shots) - 1, {"duration": 1.0}, "1.5s"),
    ]:
        bad = plan.model_dump()
        bad["shots"][i].update(change)
        with pytest.raises(ValueError, match=error):
            Storyboard.model_validate(bad).for_brief(brief)


def test_brief_requires_usable_client_media_and_15s_defaults_to_music_only(brief):
    with pytest.raises(ValidationError, match="cta_url or cta_phone"):
        Brief.model_validate({**brief.model_dump(), "cta_url": None})
    with pytest.raises(ValidationError, match="No usable client photos or video footage"):
        Brief.model_validate({**brief.model_dump(), "images": [], "clips": []})
    with pytest.raises(ValidationError, match="hex|pattern"):
        Brief.model_validate({**brief.model_dump(), "brand_colors": {"primary": "red", "secondary": "#ffffff", "accent": "#333333"}})

    ad15 = Brief.model_validate_json((EXAMPLES / "fitness_studio.json").read_text())
    assert ad15.duration == 15
    assert ad15.uses_voiceover is False
    assert brief.duration == 30
    assert brief.uses_voiceover is True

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
        assert (x2 - x1) / (y2 - y1) == pytest.approx(size[0] / size[1], abs=.005)
        assert 0 <= x1 < x2 <= source[0] and 0 <= y1 < y2 <= source[1]


def test_beat_grid_schedule_and_single_layer_captions(brief, tmp_path):
    plan = offline_plan(brief)
    lines = [
        Line(tmp_path / f"v-{i}.wav", 1.2, [Word("First", 0.0, 0.4), Word("word", 0.4, 1.0)], "test")
        if shot.voiceover else None
        for i, shot in enumerate(plan.shots)
    ]
    windows = schedule(plan, lines, 30, 92)
    assert windows[0].end < 1.5
    assert max(w.frames / FPS for w in windows) <= 3.0
    assert sum(w.frames for w in windows) == 30 * FPS

    result = captions(plan, lines, windows)
    assert result
    path = tmp_path / "caption.ass"
    write_ass(result, CANVASES["9:16"], path)
    assert path.read_text().count("Dialogue:") == len(result)
    with pytest.raises(ValueError, match="out of order"):
        timed_words(["one", "two"], [.6, .1], 1)


def test_motion_quality_check_rejects_frozen_clip(tmp_path):
    frozen_clip = tmp_path / "frozen.mp4"
    run(base(
        "-f", "lavfi", "-i", "color=c=0x446688:s=320x180:d=1.5:r=24",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(frozen_clip),
    ))
    stats = measure_frozen_frames(frozen_clip)
    assert stats["frozen_frame_pct"] > 90.0
    check = motion_quality_check(frozen_clip)
    assert not check["passed"]
    assert any("frozen" in f for f in check["faults"])


def test_rubric_threshold_strict_indices_and_duplicates():
    payload = {"shots": [grade(0), grade(-1), grade(9), grade("1"), grade(1), grade(2, unwanted_text=2),
                         grade(3), grade(3), grade(4, score=3)]}
    scores = valid_scores(payload, {1, 2, 4, 3})
    assert set(scores) == {1, 2, 4}
    assert scores[1].passes(3.5)
    assert not scores[2].passes(3.5)
    assert not scores[4].passes(3.5)


def test_approval_gate_stops_before_any_veo_call(brief, tmp_path, monkeypatch):
    from vidgen.promo import pipeline, voice

    fake_cloud = MagicMock()
    fake_cloud.plan.return_value = offline_plan(brief)
    fake_storage = MagicMock()
    fake_storage.exists.return_value = False
    monkeypatch.setattr(pipeline, "Cloud", lambda *a, **kw: fake_cloud)
    monkeypatch.setattr(pipeline, "CloudStorageProvider", lambda *a, **kw: fake_storage)
    monkeypatch.setattr(voice, "_cloud_line", MagicMock(side_effect=RuntimeError("skip cloud tts in unit test")))
    monkeypatch.setattr(settings, "FILM_MODE", "production")
    monkeypatch.setattr(settings, "ALLOW_REAL_GENERATION", True)

    result = generate(brief, out=tmp_path, base_dir=EXAMPLES, simulation=False, approved=False)
    assert result["status"] == "awaiting_approval"
    fake_cloud.take.assert_not_called()
    assert (tmp_path / "animatic.mp4").is_file()
    assert (tmp_path / "contact_sheet.jpg").is_file()
    assert (tmp_path / "voice_options" / "manifest.json").is_file()
    cost_report = json.loads((tmp_path / "cost_report.json").read_text())
    assert cost_report["veo_rate_usd_per_second"] == pytest.approx(float(settings.PROMO_VEO_USD_PER_SECOND))
    assert f"${float(settings.PROMO_VEO_USD_PER_SECOND):.2f}/sec" in cost_report["billing_note"]
    assert result["veo_plan"]["planned_veo_clips"] == 8
    assert result["veo_plan"]["max_appearances_per_veo_clip"] <= 2


def test_veo_plan_two_distinct_motion_clips_per_photo_and_budget_guard(brief):
    plan = offline_plan(brief)
    targets, reuse_map, target_motions = _select_veo_targets(plan, max_veo_clips=8)
    assert len(targets) == 8
    # Exactly 2 clips per distinct photo with strictly different motion prompts.
    by_photo: dict[int, list[int]] = {}
    for shot_idx in targets:
        asset = plan.shots[shot_idx - 1].asset_index
        by_photo.setdefault(asset, []).append(shot_idx)
    assert len(by_photo) == 4
    for asset, shot_ids in by_photo.items():
        assert len(shot_ids) == 2
        assert target_motions[shot_ids[0]] != target_motions[shot_ids[1]]
    # No Veo source clip appears more than twice in the final edit.
    uses = {t: 1 for t in targets}
    for donor in reuse_map.values():
        uses[donor] += 1
    assert max(uses.values()) <= 2

    # Even if a storyboard assigns identical motions to every shot of a photo, target_motions forces contrast.
    same_motion_plan = Storyboard.model_validate({
        "shots": [{**s.model_dump(), "motion": "push_in"} for s in plan.shots]
    }).for_brief(brief)
    t2, _, m2 = _select_veo_targets(same_motion_plan, max_veo_clips=8)
    by_photo2: dict[int, list[str]] = {}
    for shot_idx in t2:
        asset = same_motion_plan.shots[shot_idx - 1].asset_index
        by_photo2.setdefault(asset, []).append(m2[shot_idx])
    for motions in by_photo2.values():
        assert len(motions) == 2 and len(set(motions)) == 2

    # Budget guard accepts 8 (== MAX_VEO_CLIPS) and rejects values above MAX_VEO_CLIPS.
    assert Budget(True, max_veo_clips=8).limits["veo"] == 8
    with pytest.raises(ValueError, match="MAX_VEO_CLIPS"):
        Budget(True, max_veo_clips=settings.MAX_VEO_CLIPS + 1)


def test_qa_retries_only_rejected_shots_and_falls_back_to_alternate_crop(brief, tmp_path, monkeypatch):
    from vidgen.promo import pipeline
    from vidgen.promo.brief import Assets

    asset_paths = tuple(EXAMPLES / name for name in brief.images)
    assets = Assets(EXAMPLES / brief.logo, asset_paths, (), (), "test")
    plan = offline_plan(brief)
    pictures, records = _initial_pictures(plan, brief, assets, tmp_path)
    lines = [None] * len(plan.shots)
    windows = schedule(plan, lines, 30, 92)

    cloud = MagicMock()
    cloud.review.side_effect = lambda frames, _context, stage: {
        i: Rubric.model_validate(grade(i, unwanted_text=2 if i == 2 and stage.startswith("video") else 5))
        for i in frames
    }
    monkeypatch.setattr(pipeline, "_frames", lambda path, root, i: [asset_paths[0]])
    monkeypatch.setattr(pipeline, "motion_quality_check", lambda path, **kw: {"passed": True, "faults": [], "frozen_frame_pct": 0.0, "mean_ydif": 2.5})

    def fake_take(shot, idx, keyframe, dest, *args, **kwargs):
        dest.write_bytes(b"fake-video")

    cloud.take.side_effect = fake_take
    pictures, report = _populate_clips(plan, pictures, records, brief, assets, tmp_path, Cache(None, "key"), cloud, windows, real=True, max_veo_clips=4)
    # Only 4 distinct source photos are targeted with max_veo_clips=4; shot 2 retried 3 times then fell back.
    targeted_shots = {c.args[1] for c in cloud.take.call_args_list}
    assert targeted_shots == {1, 2, 3, 4}
    assert [c.args[1] for c in cloud.take.call_args_list].count(2) == 3
    assert pictures[2].source == "fallback"
    assert pictures[2].crop_variant != plan.shots[1].crop_variant
    assert any("fallback" in note or "fell back" in note for note in report[2].notes)
    # Shot 9 shares photo 1 with shot 1 and reuses shot 1's Veo clip without an extra Veo call.
    assert pictures[9].source == "image_to_video"
    assert pictures[9].video == pictures[1].video
    assert any("reused Veo clip from shot 1" in note for note in report[9].notes)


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


def test_full_simulation_15s_music_kinetic_passes_quality_bar(tmp_path, monkeypatch):
    from vidgen.promo import pipeline, voice

    fake_cloud = MagicMock(side_effect=AssertionError("cloud generation in simulation"))
    fake_storage = MagicMock(side_effect=AssertionError("cloud storage in local simulation"))
    fake_tts = MagicMock(side_effect=AssertionError("paid speech in simulation"))
    monkeypatch.setattr(pipeline, "Cloud", fake_cloud)
    monkeypatch.setattr(pipeline, "CloudStorageProvider", fake_storage)
    monkeypatch.setattr(voice, "_cloud_line", fake_tts)
    monkeypatch.setattr(settings, "FILM_MODE", "production")
    monkeypatch.setattr(settings, "ALLOW_REAL_GENERATION", True)

    ad15 = Brief.model_validate_json((EXAMPLES / "fitness_studio.json").read_text())
    result = generate(ad15, out=tmp_path, base_dir=EXAMPLES, simulation=True)
    fake_cloud.assert_not_called()
    fake_storage.assert_not_called()
    fake_tts.assert_not_called()

    assert result["status"] == "completed"
    qr = json.loads((tmp_path / "quality_report.json").read_text())
    assert qr["passed"] is True
    assert qr["cut_count"] >= 6
    assert qr["longest_hold_sec"] <= 3.0
    assert qr["hook_duration_sec"] < 1.5
    assert qr["frozen_frame_pct"] < 5.0
    assert qr["audio_lra_lu"] >= 6.0
    assert qr["audio_loudness_lufs"] == pytest.approx(-14.0, abs=1.0)
    assert qr["audio_true_peak_dbtp"] < -1.0
    assert qr["single_text_layer_ok"] is True
    assert qr["end_card_no_brand_repeat_ok"] is True
    assert qr["sfx_count"] >= 1
    assert (tmp_path / "animatic.mp4").is_file()
    info = probe(str(tmp_path / "final_9x16.mp4"))
    assert (info["width"], info["height"]) == CANVASES["9:16"]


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
