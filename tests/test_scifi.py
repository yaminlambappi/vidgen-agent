"""Sci-fi film path: one premise, one shot list, one strict 16:9 film that passed its gates."""
from __future__ import annotations

import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vidgen.cli import CostGuardTripped, Ledger, generate, job_id_for
from vidgen.config import settings
from vidgen.models import GenerationJob
from vidgen.scifi import scifi_engine as engine
from vidgen.scifi import scifi_render as render
from vidgen.scifi.scifi_planner import (
    MANDATORY_SUFFIX,
    PlanError,
    check_duration,
    classify_camera,
    offline_plan,
    parse_plan,
    sfx_layers,
)
from vidgen.utils.media import QualityError, base, probe, run, volume_levels

SCHEMA_KEYS = {"title", "logline", "soundscape_theme", "shots"}
SHOT_KEYS = {"shot_id", "duration_sec", "camera_angle", "narration_en", "veo_prompt", "sfx_cue"}


def _payload(duration: int = 30) -> dict:
    return copy.deepcopy(offline_plan("A ring wakes.", duration).schema_dict())


def _tone(path: str, seconds: float, hz: int = 220, amplitude: float = 0.5) -> str:
    run(base("-f", "lavfi", "-i", f"aevalsrc='{amplitude}*sin(2*PI*{hz}*t)':s=48000:d={seconds}:c=stereo",
             "-c:a", "pcm_s24le", path))
    return path


def _silence(path: str, seconds: float) -> str:
    run(base("-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
             "-t", str(seconds), "-c:a", "pcm_s24le", path))
    return path


def _video(path: str, source: str, seconds: float = 1) -> str:
    run(base("-f", "lavfi", "-i", f"{source}:d={seconds}:r=24", "-c:v", "libx264", "-preset", "ultrafast",
             "-pix_fmt", "yuv420p", path))
    return path


def _md5(path: str) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


class TestPlanner(unittest.TestCase):
    def test_offline_plan_matches_the_schema_for_every_length(self):
        for duration in (30, 45, 60):
            plan = offline_plan("A ring wakes.", duration)
            schema = plan.schema_dict()
            self.assertEqual(set(schema), SCHEMA_KEYS)
            for shot in schema["shots"]:
                self.assertEqual(set(shot), SHOT_KEYS)
                self.assertIn(shot["duration_sec"], (5, 10))
            self.assertEqual(sum(shot.duration_sec for shot in plan.shots), duration)
            self.assertEqual([shot.start_sec for shot in plan.shots][0], 0.0)

    def test_every_prompt_is_widescreen_and_carries_the_mandatory_suffix(self):
        for frame in ("16:9", "2.39:1"):
            plan = offline_plan("A ring wakes.", 30, frame)
            for shot in plan.shots:
                self.assertTrue(shot.veo_prompt.endswith(MANDATORY_SUFFIX))
                self.assertIn(f"Cinematic {frame}", shot.veo_prompt)
                self.assertIn(f"Camera: {shot.camera_angle}", shot.veo_prompt)
                self.assertIn("volumetric haze", shot.veo_prompt)
                self.assertNotIn("--no", shot.veo_prompt)
                self.assertIn("watermark", shot.negative_prompt)
                self.assertIn("vertical framing", shot.negative_prompt)

    def test_the_schema_form_parses_back_to_the_same_plan(self):
        plan = offline_plan("A ring wakes.", 45)
        again = parse_plan(plan.schema_dict(), 45)
        self.assertEqual(again.model_dump(), plan.model_dump())

    def test_film_grammar_is_enforced(self):
        self.assertEqual(classify_camera("Ultra-wide low angle, slow forward tracking"), ["establishing", "push_in"])

        closer = _payload()
        closer["shots"][0]["camera_angle"] = "Intense close-up, slow handheld drift"
        with self.assertRaisesRegex(PlanError, "establishing"):
            parse_plan(closer, 30)

        no_reveal = _payload()
        no_reveal["shots"][-1]["camera_angle"] = "Slow dolly in, low angle"
        with self.assertRaisesRegex(PlanError, "reveal"):
            parse_plan(no_reveal, 30)

        no_close = _payload()
        for index in (2, 3):
            no_close["shots"][index]["camera_angle"] = "Slow dolly in, low angle"
        with self.assertRaisesRegex(PlanError, "close-up"):
            parse_plan(no_close, 30)

        cold = _payload()
        cold["shots"][0]["camera_angle"] = "Ultra-wide establishing shot, slow pan"
        cold["shots"][1]["camera_angle"] = "Intense close-up, slow handheld drift"
        with self.assertRaisesRegex(PlanError, "push-in"):
            parse_plan(cold, 30)

    def test_lengths_must_be_five_or_ten_and_sum_to_the_film(self):
        for bad in (25, 33, 65):
            with self.assertRaises(PlanError):
                check_duration(bad)
        seven = _payload()
        seven["shots"][0]["duration_sec"] = 7
        with self.assertRaisesRegex(PlanError, "5 or 10"):
            parse_plan(seven, 30)
        with self.assertRaisesRegex(PlanError, "sum"):
            parse_plan(_payload(30), 35)

    def test_vertical_text_and_overlong_narration_are_rejected(self):
        vertical = _payload()
        vertical["shots"][1]["veo_prompt"] = "Shot as vertical video 9:16. " + vertical["shots"][1]["veo_prompt"]
        with self.assertRaisesRegex(PlanError, "widescreen"):
            parse_plan(vertical, 30)

        sign = _payload()
        sign["shots"][1]["veo_prompt"] = "A title card with text reading THE REPLY " + sign["shots"][1]["veo_prompt"]
        with self.assertRaisesRegex(PlanError, "on-screen text"):
            parse_plan(sign, 30)

        talky = _payload()
        talky["shots"][0]["narration_en"] = "In the shadow of the fallen ring, the signal finally woke up for us."
        with self.assertRaisesRegex(PlanError, "narration"):
            parse_plan(talky, 30)

        mute = _payload()
        for shot in mute["shots"]:
            shot["narration_en"] = ""
        with self.assertRaisesRegex(PlanError, "narrated"):
            parse_plan(mute, 30)

    def test_sfx_cues_map_to_playable_layers(self):
        self.assertEqual(sfx_layers("distant_deep_horn_and_wind_howl"), ["horn", "wind"])
        self.assertEqual(sfx_layers("hydraulic_hiss_and_sub_bass_impact"), ["impact", "hiss"])
        self.assertEqual(sfx_layers("something_unnamed"), ["rumble"])


class TestAudioEngine(unittest.TestCase):
    def test_tts_request_is_deep_and_escaped(self):
        with patch.object(settings, "TTS_VOICE", "en-US-Neural2-D"), \
             patch.object(settings, "TTS_SPEAKING_RATE", 0.88), \
             patch.object(settings, "TTS_PITCH", -4.0):
            request = engine.build_tts_request("Signal & noise <now>")
        self.assertEqual(request["voice"], "en-US-Neural2-D")
        self.assertIn('rate="88%"', request["ssml"])
        self.assertIn('pitch="-4st"', request["ssml"])
        self.assertIn("Signal &amp; noise &lt;now&gt;", request["ssml"])

    def test_a_line_that_overruns_its_shot_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            line = _tone(f"{tmp}/line.wav", 4.8)
            with self.assertRaisesRegex(QualityError, "overruns"):
                engine.render_voice_stem([(0.0, 5, line)], 5, f"{tmp}/voice.wav")

    def test_score_ducks_exactly_from_minus_10_to_minus_16_under_speech(self):
        with tempfile.TemporaryDirectory() as tmp:
            score = _tone(f"{tmp}/score.wav", 8)
            silent = _silence(f"{tmp}/silent.wav", 8)
            master = f"{tmp}/master.wav"
            engine.mix_master(silent, score, silent, master, 8, [(2.0, 4.0)])
            _m, free_peak = volume_levels(master, start=5.5, length=1.0)
            _m, ducked_peak = volume_levels(master, start=2.5, length=1.0)
            _m, source_peak = volume_levels(score)
        self.assertAlmostEqual(free_peak - source_peak, engine.SCORE_DB, delta=0.3)
        self.assertAlmostEqual(ducked_peak - source_peak, engine.SCORE_DUCK_DB, delta=0.3)

    def test_voice_sits_at_minus_3_and_the_master_never_clips(self):
        with tempfile.TemporaryDirectory() as tmp:
            loud = _tone(f"{tmp}/loud.wav", 4, amplitude=1.0)
            voice = f"{tmp}/voice.wav"
            engine.normalize_peak(loud, voice)
            silent = _silence(f"{tmp}/silent.wav", 4)
            master = f"{tmp}/master.wav"
            engine.mix_master(voice, silent, silent, master, 4, [])
            _m, voice_peak = volume_levels(voice)
            _m, master_peak = volume_levels(master)
            engine.mix_master(voice, loud, loud, f"{tmp}/hot.wav", 4, [])
            _m, hot_peak = volume_levels(f"{tmp}/hot.wav")
        self.assertAlmostEqual(voice_peak, engine.STEM_PEAK_DB, delta=0.2)
        self.assertAlmostEqual(master_peak - voice_peak, engine.VOICE_DB, delta=0.3)
        self.assertLessEqual(hot_peak, -1.2)

    def test_score_and_sfx_are_bit_identical_for_a_seed(self):
        plan = offline_plan("A ring wakes.", 30)
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("a", "b"):
                engine.write_score(f"{tmp}/score_{name}.wav", 30, plan.soundscape_theme, 7)
                engine.write_sfx(f"{tmp}/sfx_{name}.wav", plan, 7)
            engine.write_sfx(f"{tmp}/sfx_c.wav", plan, 8)
            self.assertEqual(_md5(f"{tmp}/score_a.wav"), _md5(f"{tmp}/score_b.wav"))
            self.assertEqual(_md5(f"{tmp}/sfx_a.wav"), _md5(f"{tmp}/sfx_b.wav"))
            self.assertNotEqual(_md5(f"{tmp}/sfx_a.wav"), _md5(f"{tmp}/sfx_c.wav"))

    def test_sfx_hits_land_on_the_cuts(self):
        plan = offline_plan("A ring wakes.", 30)
        with tempfile.TemporaryDirectory() as tmp:
            sheet = engine.write_sfx(f"{tmp}/sfx.wav", plan, 7)
            self.assertEqual([cue["at"] for cue in sheet], [shot.start_sec for shot in plan.shots])
            impact_cut = next(cue["at"] for cue in sheet if "impact" in cue["layers"])
            before, _ = volume_levels(f"{tmp}/sfx.wav", start=impact_cut - 0.6, length=0.5)
            after, _ = volume_levels(f"{tmp}/sfx.wav", start=impact_cut, length=0.5)
        self.assertGreater(after, before)


class TestRender(unittest.TestCase):
    def test_conform_lands_on_a_strict_16_9_canvas(self):
        with tempfile.TemporaryDirectory() as tmp:
            square = _video(f"{tmp}/square.mp4", "color=c=white:s=640x640", 6)
            for frame, top_bar_black in (("16:9", False), ("2.39:1", True)):
                with patch.object(settings, "SCIFI_FRAME", frame):
                    out = f"{tmp}/shot_{frame.replace(':', '')}.mp4"
                    render.conform_shot(square, out, 5)
                    info = render.assert_shot(out, 5)
                    pixel = render.frame_rgb(out, 0)
                self.assertEqual((info["width"], info["height"], info["fps"]), (1920, 1080, 24.0))
                self.assertEqual(pixel[0] < 16, top_bar_black, frame)

    def test_ten_second_shots_are_retimed_not_looped(self):
        with tempfile.TemporaryDirectory() as tmp:
            take = f"{tmp}/take.mp4"
            render.write_plate(take, 8)
            timing = render.conform_shot(take, f"{tmp}/shot.mp4", 10)
            info = render.assert_shot(f"{tmp}/shot.mp4", 10)
        self.assertAlmostEqual(timing["retime"], 1.25, places=2)
        self.assertAlmostEqual(info["duration"], 10.0, delta=0.05)

    def test_4k_canvas(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(settings, "SCIFI_RESOLUTION", "4k"):
            render.write_plate(f"{tmp}/take.mp4", 1)
            render.conform_shot(f"{tmp}/take.mp4", f"{tmp}/shot.mp4", 1)
            info = probe(f"{tmp}/shot.mp4")
        self.assertEqual((info["width"], info["height"]), (3840, 2160))

    def test_hud_captions_sit_inside_the_picture_and_are_checked(self):
        cues = [(0.35, 3.2, "The ring fell."), (5.35, 7.0, "We were the reply.")]
        with patch.object(settings, "SCIFI_FRAME", "2.39:1"):
            bar = (settings.HEIGHT - settings.PICTURE_HEIGHT) // 2
            self.assertGreater(render.caption_margin(), bar)
        with tempfile.TemporaryDirectory() as tmp:
            path = f"{tmp}/captions.ass"
            render.write_captions(cues, path)
            text = Path(path).read_text(encoding="utf-8")
            self.assertIn("THE RING FELL.", text)
            self.assertIn("Mono", text)
            self.assertEqual(render.caption_faults(path, cues), [])
            Path(path).write_text(text.replace("0:00:05.35", "0:00:06.35"), encoding="utf-8")
            self.assertTrue(any("mistimed" in fault for fault in render.caption_faults(path, cues)))

    def test_local_checks_catch_a_still_a_black_frame_and_flicker(self):
        expr = "if(eq(mod(N\\,2)\\,0)\\,16\\,240)"
        with tempfile.TemporaryDirectory() as tmp:
            still = _video(f"{tmp}/still.mp4", "color=c=0x334455:s=320x180", 2)
            black = _video(f"{tmp}/black.mp4", "color=c=black:s=320x180", 1)
            flicker = f"{tmp}/flicker.mp4"
            run(base("-f", "lavfi", "-i", f"color=c=black:s=160x160:d=1:r=8,format=rgb24,"
                     f"geq=r='{expr}':g='{expr}':b='{expr}'", "-c:v", "libx264", "-preset", "ultrafast",
                     "-pix_fmt", "yuv420p", flicker))
            moving = f"{tmp}/moving.mp4"
            render.write_plate(moving, 2)
            letterboxed = f"{tmp}/letterboxed.mp4"
            with patch.object(settings, "SCIFI_FRAME", "2.39:1"):
                render.conform_shot(moving, letterboxed, 1)
            findings = {item["index"]: item["codes"] for item in render.inspect_shots([still, black, flicker])}
            self.assertFalse(render.opening_is_static(moving))
            self.assertFalse(render.is_flicker(moving))
            self.assertEqual(render.blackframe_count(letterboxed), 0)
        self.assertIn("static_opening", findings[0])
        self.assertIn("black_frame", findings[1])
        self.assertIn("flicker", findings[2])

    def test_gcs_layout(self):
        paths = render.gcs_paths("job", 2)
        self.assertEqual(paths["shots"], ["scifi/job/shots/shot_1.mp4", "scifi/job/shots/shot_2.mp4"])
        self.assertEqual(paths["master_mix"], "scifi/job/audio/master_mix.wav")
        self.assertEqual(paths["final_film"], "scifi/job/final_film.mp4")

    def test_shot_cache_is_read_only_in_production(self):
        class Storage:
            def __init__(self):
                self.downloads = []

            def exists(self, uri):
                return uri.endswith("shot_1.mp4")

            def download(self, uri, dest):
                self.downloads.append(uri)

        storage = Storage()
        self.assertFalse(render.fetch_cached(storage, "scifi/j/shots/shot_1.mp4", "/tmp/x.mp4"))
        with patch.object(settings, "FILM_MODE", "production"), \
             patch.object(settings, "ALLOW_REAL_GENERATION", True), \
             patch.object(settings, "GCS_BUCKET", "bucket"):
            self.assertTrue(render.fetch_cached(storage, "scifi/j/shots/shot_1.mp4", "/tmp/x.mp4"))
            self.assertFalse(render.fetch_cached(storage, "scifi/j/shots/shot_2.mp4", "/tmp/y.mp4"))
        self.assertEqual(storage.downloads, ["gs://bucket/scifi/j/shots/shot_1.mp4"])


def _simulation():
    return (
        patch.object(settings, "FILM_MODE", "simulation"),
        patch.object(settings, "ALLOW_REAL_GENERATION", False),
        patch.object(settings, "SCIFI_FRAME", "2.39:1"),
        patch.object(settings, "SCIFI_RESOLUTION", "1080p"),
    )


class TestFilm(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        patches = [
            *_simulation(),
            patch("vidgen.cli._gemini"),
            patch("vidgen.scifi.scifi_engine.cloud_tts"),
            patch("vidgen.providers.video.VeoVideoGenerator.generate_shot"),
        ]
        mocks = [p.start() for p in patches]
        try:
            cls.result = generate("A buried alien ring wakes and calls its finders by name.", duration=30, seed=11)
        finally:
            for p in reversed(patches):
                p.stop()
        cls.paid = mocks[4:]

    def test_simulation_renders_a_film_without_paid_providers(self):
        result = self.result
        for paid in self.paid:
            paid.assert_not_called()
        self.assertEqual(result.plan_source, "offline")
        self.assertEqual(result.visual_qa, "local_only")
        self.assertEqual(result.ledger["veo"], 6)
        self.assertEqual(result.ledger["tts"], 0)
        self.assertEqual(result.ledger["gemini"], 0)
        self.assertEqual(set(result.plan), SCHEMA_KEYS)

    def test_master_is_strict_16_9_24fps_and_the_right_length(self):
        probe_info = self.result.probe
        self.assertEqual((probe_info["width"], probe_info["height"]), (1920, 1080))
        self.assertEqual(probe_info["fps"], 24.0)
        self.assertEqual(probe_info["video_codec"], "h264")
        self.assertAlmostEqual(probe_info["duration"], 30, delta=0.1)
        self.assertEqual(self.result.resolution, "1920x1080")

    def test_everything_lands_at_the_gcs_paths(self):
        job = self.result.job_id
        gcs = self.result.gcs
        self.assertTrue(gcs["final_film"].endswith(f"scifi/{job}/final_film.mp4"))
        self.assertTrue(gcs["master_mix"].endswith(f"scifi/{job}/audio/master_mix.wav"))
        for index, uri in enumerate(gcs["shots"], start=1):
            self.assertTrue(uri.endswith(f"scifi/{job}/shots/shot_{index}.mp4"))

    def test_the_job_is_named_by_its_inputs(self):
        with patch.object(settings, "SCIFI_FRAME", "2.39:1"), patch.object(settings, "SCIFI_RESOLUTION", "1080p"):
            same = job_id_for(self.result.premise, 30, 11)
            other = job_id_for(self.result.premise, 30, 12)
        self.assertEqual(same, self.result.job_id)
        self.assertNotEqual(same, other)

    def test_master_gate_rejects_broken_films(self):
        root = Path(self.result.video_path).parent
        shots = [(str(root / f"shot_{i}.mp4"), 5) for i in range(1, 7)]
        windows = [tuple(window) for window in self.result.narration_windows]
        narrations = [shot["narration_en"] for shot in self.result.plan["shots"]]
        cues = render.caption_cues(narrations, windows)
        good = dict(
            seconds=30, shots=shots, voice_path=str(root / "voice.wav"), windows=windows,
            captions_path=str(root / "captions.ass"), cues=cues,
        )
        render.assert_master(self.result.video_path, **good)

        with self.assertRaisesRegex(QualityError, "30"):
            render.assert_master(shots[0][0], **good)
        silent = _silence(str(root / "silent_voice.wav"), 30)
        with self.assertRaisesRegex(QualityError, "not heard"):
            render.assert_master(self.result.video_path, **{**good, "voice_path": silent})
        vertical = str(root / "vertical.mp4")
        run(base("-i", self.result.video_path, "-vf", "scale=1080:1920,setsar=1", "-c:v", "libx264",
                 "-preset", "ultrafast", "-c:a", "copy", vertical))
        with self.assertRaisesRegex(QualityError, "16:9"):
            render.assert_master(vertical, **good)


class TestGuards(unittest.TestCase):
    def test_a_failed_review_reshoots_once_then_stops(self):
        class Gen:
            def __init__(self):
                self.calls = []

            def generate_shot(self, **kwargs):
                self.calls.append(kwargs)
                return GenerationJob(status="completed", artifact_uri="")

        gen = Gen()
        sim = _simulation()
        with sim[0], sim[1], sim[2], sim[3]:
            with self.assertRaisesRegex(QualityError, "continuity_break"):
                generate(
                    "A derelict ship drifts into a black hole.",
                    duration=30,
                    video_gen=gen,
                    reviewer=lambda _paths, _plan: [{"index": 0, "codes": ["continuity_break"]}],
                )
        self.assertEqual(len(gen.calls), 7)
        self.assertEqual({call["aspect_ratio"] for call in gen.calls}, {"16:9"})
        self.assertNotEqual(gen.calls[0]["seed"], gen.calls[6]["seed"])
        self.assertIn("continuity_break", gen.calls[6]["prompt"])
        self.assertEqual(gen.calls[0]["duration"], 6)

    def test_a_rejected_plan_is_rewritten_once_before_any_picture(self):
        notes = []

        def llm(premise, duration, note=""):
            notes.append(note)
            return _payload(duration) if not note else {"title": "still not a film"}

        class Gen:
            def generate_shot(self, **_kwargs):
                raise AssertionError("video generator was called")

        sim = _simulation()
        with sim[0], sim[1], sim[2], sim[3]:
            with self.assertRaises(PlanError):
                generate(
                    "A quantum echo repeats a dead crew's last hour.",
                    llm=llm,
                    critic=lambda _plan: {"pass": False, "reasons": ["no scale contrast"]},
                    video_gen=Gen(),
                )
        self.assertEqual(len(notes), 2)
        self.assertIn("no scale contrast", notes[1])

    def test_a_long_voice_stops_the_job_before_veo(self):
        class Gen:
            def generate_shot(self, **_kwargs):
                raise AssertionError("video generator was called")

        sim = _simulation()
        with sim[0], sim[1], sim[2], sim[3]:
            with self.assertRaisesRegex(QualityError, "overruns"):
                generate(
                    "A colony ship wakes the wrong crew.",
                    tts_fn=lambda _text, path: _tone(path, 4.9),
                    video_gen=Gen(),
                )

    def test_veo_ceiling_trips_before_the_call(self):
        ledger = Ledger()
        with patch.object(settings, "MAX_VEO_CALLS", 1):
            ledger.charge("veo")
            with self.assertRaises(CostGuardTripped):
                ledger.charge("veo")


class TestApi(unittest.TestCase):
    def test_generate_route_passes_premise_duration_and_seed(self):
        from fastapi.testclient import TestClient
        from vidgen.scifi import legacy_api as main

        class _Result:
            def model_dump(self):
                return {"job_id": "job", "duration_seconds": 45}

        with patch("vidgen.scifi.legacy_api.generate", return_value=_Result()) as run_film:
            client = TestClient(main.app)
            response = client.post("/generate", json={"premise": "A ring wakes.", "duration_seconds": 45, "seed": 3})
        self.assertEqual(response.status_code, 200)
        run_film.assert_called_once_with("A ring wakes.", duration=45, seed=3)

    def test_bad_requests_are_rejected(self):
        from fastapi.testclient import TestClient
        from vidgen.scifi import legacy_api as main

        client = TestClient(main.app)
        self.assertEqual(client.post("/generate", json={"premise": "no"}).status_code, 422)
        self.assertEqual(client.post("/generate", json={"premise": "A ring wakes.", "duration_seconds": 33}).status_code, 422)
        self.assertEqual(client.post("/generate", json={"premise": "A ring wakes.", "duration_seconds": 90}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
