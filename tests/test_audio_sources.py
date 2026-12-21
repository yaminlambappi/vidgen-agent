"""Paid audio contracts with local fixtures, fake clients and a file-backed allowance."""
from __future__ import annotations

import base64
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from google.auth.credentials import Credentials
from google.genai import Client as SDKClient

from vidgen import model_registry as registry
from vidgen.cinematic import audio_sources, media, pipeline, providers
from vidgen.cinematic.audio_sources import (
    AudioIntent,
    AudioResponse,
    acquire_audio,
    reconcile_audio,
)
from vidgen.cinematic.budget import Budget, BudgetExhausted
from vidgen.cinematic.journal import Data, Journal, fingerprint
from vidgen.cinematic.schema import (
    CinematicError,
    build_treatment,
    offline_concepts,
    validate_request,
)
from vidgen.config import settings
from vidgen.utils.evidence import digest
from vidgen.utils.media import base, run

BRIEF = {"story": "Rain on clay.", "duration": 5, "tone": "quiet", "voiceover": True}


@pytest.fixture
def wav(tmp_path: Path) -> bytes:
    path = tmp_path / "tone.wav"
    run(base("-f", "lavfi", "-i", "sine=frequency=660:sample_rate=48000:duration=1", str(path)))
    return path.read_bytes()


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch, offline_project: None) -> None:
    deny = MagicMock(side_effect=AssertionError("unexpected client"))
    monkeypatch.setattr("google.genai.Client", deny)
    monkeypatch.setattr("google.cloud.texttospeech.TextToSpeechClient", deny)
    monkeypatch.setattr("vidgen.providers.storage.CloudStorageProvider", deny)
    monkeypatch.setattr(settings, "TTS_VOICE", "en-US-FixtureSpeech-Test")
    monkeypatch.setattr(settings, "TTS_LANGUAGE", "en-US")
    monkeypatch.setattr(settings, "CINEMATIC_MUSIC_MODEL", "fixture-score")
    for name, task, price, region in (
        ("FixtureSpeech", "speech", settings.PROMO_TTS_USD_PER_CHAR, "global"),
        ("fixture-score", "audio_music", settings.CINEMATIC_LYRIA_USD, settings.GOOGLE_CLOUD_LOCATION),
    ):
        monkeypatch.setitem(registry.MODELS, name, {
            "model_id": name, "tasks": [task], "provider": "google", "status": "active",
            "license": "fixture", "price_usd": price,
            "probe": {"project": settings.GOOGLE_CLOUD_PROJECT, "region": region, "successful": True,
                      "expires": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
                      "voices": [settings.TTS_VOICE] if task == "speech" else []},
        })


def allowance(root: Path) -> Budget:
    return Budget(True, journal=root / "allowance.json", budget_usd=5,
                  extra_providers={"lyria": (2, settings.CINEMATIC_LYRIA_USD)})


def start(job: Journal) -> Data:
    state: Data = {"tenant": fingerprint("fixture"), "mode": "production", "music": {},
                   "direction": {"sound": "quiet"}, "dependency_hash": fingerprint("clay")}
    job.checkpoint(state, "test_fixture")
    return state


def speech_intent() -> AudioIntent:
    return AudioIntent(provider="tts", model=settings.TTS_VOICE, region="global",
                       project=settings.GOOGLE_CLOUD_PROJECT, version="speech-v1",
                       input_hash=fingerprint("Rain on clay."), units=13)


def test_both_sources_survive_interruption_before_mix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wav: bytes,
) -> None:
    request = validate_request(BRIEF)
    treatment = build_treatment(request, offline_concepts(request)[0])
    speech = MagicMock()
    speech.return_value.synthesize_speech.return_value = SimpleNamespace(audio_content=wav)
    music = MagicMock()
    music.return_value.__enter__.return_value = music.return_value
    music.return_value.interactions.create.return_value.model_dump.return_value = {
        "id": "fixture-interaction", "status": "completed",
        "outputs": [{"mime_type": "audio/wav", "data": base64.b64encode(wav).decode()}],
    }
    monkeypatch.setattr("google.cloud.texttospeech.TextToSpeechClient", speech)
    monkeypatch.setattr(providers, "client", music)
    job = Journal(tmp_path)
    (tmp_path / "finish").mkdir()
    with job.lease("production"), monkeypatch.context() as crash:
        state = start(job)
        crash.setattr(media, "build_soundtrack", MagicMock(side_effect=KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            pipeline._soundtrack(tmp_path, state, True, allowance(tmp_path), treatment, request)

    with job.lease("production"):
        saved = job.load()
        assert saved and set(saved["audio_sources"]) == {"lyria", "tts"}
        budget = allowance(tmp_path)
        with monkeypatch.context() as changed:
            changed.setattr(settings, "CINEMATIC_MUSIC_MODEL", "")
            with pytest.raises(CinematicError, match="settings changed"):
                pipeline._soundtrack(tmp_path, saved, True, budget, treatment, request)
        with monkeypatch.context() as expired:
            expired.setitem(registry.MODELS["fixture-score"], "probe", {})
            with pytest.raises(CinematicError, match="existing score"):
                pipeline._soundtrack(tmp_path, saved, True, budget, treatment, request)
        path = pipeline._soundtrack(tmp_path, saved, True, budget, treatment, request)
        assert not media.measure_audio(path).failures()
        assert "Rain on clay." in (tmp_path / "captions.srt").read_text()
        assert [e["status"] for e in budget.events] == ["completed", "completed"]
        assert budget.events[0]["operation_id"] == "fixture-interaction"
        assert budget.events[0]["prompt_version"] == "score-v1.txt"
        assert budget.events[1]["units"] == len(request.story)
        assert budget.report()["exposure_usd"]["uncertain"] == 0
        assert request.story not in (tmp_path / "allowance.json").read_text()
        for record in saved["audio_sources"].values():
            assert record["sha256"] == digest(tmp_path / record["src"])
    music.return_value.interactions.create.assert_called_once()
    speech.return_value.synthesize_speech.assert_called_once()
    assert speech.return_value.synthesize_speech.call_args.kwargs["retry"] is None


@pytest.mark.parametrize("response", ["completed", "in_progress", "unavailable"])
def test_score_sdk_submits_one_post_even_on_503(
    tmp_path: Path, wav: bytes, monkeypatch: pytest.MonkeyPatch, response: str,
) -> None:
    # Exercise the installed SDK serializer and its own retry loop without a network socket.
    monkeypatch.setattr("socket.socket.connect", MagicMock(side_effect=AssertionError("no network")))
    credentials = MagicMock(spec=Credentials, token="offline-fixture", valid=True, quota_project_id=None)
    monkeypatch.setattr("google.genai.Client", lambda **kwargs: SDKClient(credentials=credentials, **kwargs))
    posts: list[httpx.Request] = []

    def respond(request: httpx.Request, **kwargs: object) -> httpx.Response:
        posts.append(request)
        if response == "unavailable":
            return httpx.Response(503, request=request, json={"error": {"code": 503, "message": "fixture"}})
        content = {"type": "audio", "mime_type": "audio/wav", "data": base64.b64encode(wav).decode()}
        return httpx.Response(200, request=request, json={
            "id": "fixture-id", "status": response,
            "steps": [{"type": "model_output", "content": [content]}],
        })

    monkeypatch.setattr(httpx.Client, "send", MagicMock(side_effect=respond))
    job = Journal(tmp_path)
    request = validate_request(BRIEF)
    treatment = build_treatment(request, offline_concepts(request)[0])
    with job.lease("production"):
        state = start(job)
        budget = allowance(tmp_path)
        if response == "completed":
            path, _ = pipeline._music(tmp_path / "finish", state, True, budget, treatment)
            assert path and path.read_bytes() == wav
        else:
            with pytest.raises(CinematicError, match="outcome unknown"):
                pipeline._music(tmp_path / "finish", state, True, budget, treatment)
            assert budget.events[0]["status"] == "unknown"
            with pytest.raises(CinematicError, match="reconciliation"):
                reconcile_audio(tmp_path, state, allowance(tmp_path))
        if response != "unavailable":
            assert budget.events[0]["operation_id"] == "fixture-id"
        assert len(budget.events) == len(posts) == 1 and posts[0].method == "POST"
        assert json.loads(posts[0].content)["response_format"][0]["mime_type"] == "audio/wav"


@pytest.mark.parametrize("cut", ["staged", "renamed", "completed"])
def test_crash_around_publication_is_recoverable(
    tmp_path: Path, wav: bytes, monkeypatch: pytest.MonkeyPatch, cut: str,
) -> None:
    submit = MagicMock(return_value=AudioResponse(content=wav))
    job = Journal(tmp_path)
    budget = allowance(tmp_path)
    with job.lease("production"), monkeypatch.context() as crash:
        state = start(job)
        if cut == "staged":
            crash.setattr(audio_sources, "_publish", MagicMock(side_effect=KeyboardInterrupt))
        elif cut == "renamed":
            original = budget.checkpoint

            def checkpoint(name: str, **fields: object) -> None:
                if fields["status"] == "completed":
                    raise KeyboardInterrupt
                original(name, **fields)

            crash.setattr(budget, "checkpoint", checkpoint)
        else:
            original_save = audio_sources._checkpoint

            def save(out: Path, data: Data, ledger: Budget, provider: str, status: str) -> None:
                if status == "verified":
                    raise KeyboardInterrupt
                original_save(out, data, ledger, provider, status)

            crash.setattr(audio_sources, "_checkpoint", save)
        with pytest.raises(KeyboardInterrupt):
            acquire_audio(tmp_path, state, budget, speech_intent(), submit)
    with job.lease("production"):
        saved = job.load()
        assert saved
        recovered = allowance(tmp_path)
        reconcile_audio(tmp_path, saved, recovered)
        result = acquire_audio(tmp_path, saved, recovered, speech_intent(), submit)
        assert result.read_bytes() == wav
        assert recovered.events[0]["status"] == "completed"
        assert recovered.total == budget.total
    submit.assert_called_once()


def test_unknown_music_is_quarantined_before_voice_or_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = Journal(tmp_path)
    request = validate_request(BRIEF)
    treatment = build_treatment(request, offline_concepts(request)[0])
    music = MagicMock(side_effect=TimeoutError("private text"))
    voice = MagicMock(side_effect=AssertionError("additional paid work"))
    monkeypatch.setattr(providers, "generate_score", music)
    monkeypatch.setattr(providers, "generate_voice", voice)
    with job.lease("production"):
        state = start(job)
        with pytest.raises(CinematicError, match="outcome unknown"):
            pipeline._soundtrack(tmp_path, state, True, allowance(tmp_path), treatment, request)
        report = job.finish("BLOCKED", {})
        assert report["audio_operations"][0]["status"] == "unknown"
        assert report["reserved_usd"] > 0 and "private text" not in json.dumps(report)
    with job.lease("production"):
        saved = job.load()
        assert saved
        monkeypatch.setattr(settings, "CINEMATIC_MUSIC_MODEL", "")
        with pytest.raises(CinematicError, match="reconciliation"):
            pipeline._soundtrack(tmp_path, saved, True, allowance(tmp_path), treatment, request)
    assert allowance(tmp_path).report()["exposure_usd"]["uncertain"] > 0
    music.assert_called_once()
    voice.assert_not_called()


def test_abort_before_response_cannot_be_retried_under_a_new_grant(tmp_path: Path) -> None:
    job = Journal(tmp_path)
    submit = MagicMock(side_effect=KeyboardInterrupt)
    with job.lease("production"):
        state = start(job)
        with pytest.raises(KeyboardInterrupt):
            acquire_audio(tmp_path, state, allowance(tmp_path), speech_intent(), submit)
    with job.lease("production"):
        saved = job.load()
        assert saved
        with pytest.raises(CinematicError, match="reconciliation"):
            reconcile_audio(tmp_path, saved, allowance(tmp_path))
        with pytest.raises(CinematicError, match="saved grant"):
            reconcile_audio(tmp_path, saved, Budget(True, journal=tmp_path / "other.json"))
    submit.assert_called_once()


def test_damaged_source_cannot_trigger_resubmission(tmp_path: Path, wav: bytes) -> None:
    job = Journal(tmp_path)
    submit = MagicMock(return_value=AudioResponse(content=wav))
    with job.lease("production"):
        state = start(job)
        file = acquire_audio(tmp_path, state, allowance(tmp_path), speech_intent(), submit)
        file.write_bytes(b"changed")
        with pytest.raises(CinematicError, match="missing or changed"):
            reconcile_audio(tmp_path, state, allowance(tmp_path))
        with pytest.raises(CinematicError, match="missing or changed"):
            acquire_audio(tmp_path, state, allowance(tmp_path), speech_intent(), submit)
    submit.assert_called_once()


def test_unavailable_decoder_keeps_received_source_for_local_retry(
    tmp_path: Path, wav: bytes, monkeypatch: pytest.MonkeyPatch,
) -> None:
    submit = MagicMock(return_value=AudioResponse(content=wav))
    job = Journal(tmp_path)
    with job.lease("production"), monkeypatch.context() as missing:
        state = start(job)
        missing.setattr(audio_sources, "probe", MagicMock(side_effect=RuntimeError("no decoder")))
        with pytest.raises(CinematicError, match="inspection incomplete"):
            acquire_audio(tmp_path, state, allowance(tmp_path), speech_intent(), submit)
        assert allowance(tmp_path).events[0]["status"] == "received"
    with job.lease("production"):
        saved = job.load()
        assert saved
        budget = allowance(tmp_path)
        reconcile_audio(tmp_path, saved, budget)
        assert budget.events[0]["status"] == "completed"
        assert acquire_audio(tmp_path, saved, budget, speech_intent(), submit).read_bytes() == wav
    submit.assert_called_once()


@pytest.mark.parametrize("defect", ["invalid", "truncated", "silent"])
def test_invalid_audio_is_rejected_and_charged_to_exposure(tmp_path: Path, wav: bytes, defect: str) -> None:
    samples = wav.index(b"data") + 8
    content = {"invalid": b"invalid", "truncated": wav[:-512],
               "silent": wav[:samples] + bytes(len(wav) - samples)}[defect]
    job = Journal(tmp_path)
    with job.lease("production"):
        state = start(job)
        budget = allowance(tmp_path)
        with pytest.raises(CinematicError, match="validation"):
            acquire_audio(tmp_path, state, budget, speech_intent(), lambda: AudioResponse(content=content))
        assert budget.events[0]["status"] == "failed"
        assert budget.report()["exposure_usd"]["committed"] > 0
        assert not list((tmp_path / "audio").glob("*.wav"))
        assert "audio_sources" not in state


def test_budget_and_mode_block_before_submission(tmp_path: Path) -> None:
    job = Journal(tmp_path)
    submit = MagicMock(side_effect=AssertionError)
    with job.lease("production"):
        state = start(job)
        denied = Budget(True, budget_usd=0, journal=tmp_path / "allowance.json")
        with pytest.raises(BudgetExhausted):
            acquire_audio(tmp_path, state, denied, speech_intent(), submit)
        state["mode"] = "simulation"
        with pytest.raises(CinematicError, match="durable production"):
            acquire_audio(tmp_path, state, allowance(tmp_path), speech_intent(), submit)
    submit.assert_not_called()


def test_preflight_requires_selected_voice_and_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    assert registry.audio_issue("speech") is None
    monkeypatch.setattr(settings, "TTS_VOICE", "en-US-OtherFamily-Test")
    assert registry.audio_issue("speech")
    monkeypatch.setattr(settings, "TTS_VOICE", "en-US-FixtureSpeech-Other")
    assert "selected voice" in str(registry.audio_issue("speech"))
    monkeypatch.setattr(settings, "TTS_VOICE", "en-US-FixtureSpeech-Test")
    monkeypatch.setattr(settings, "PROMO_TTS_USD_PER_CHAR", "0")
    assert "rate" in str(registry.audio_issue("speech"))


def test_unverified_score_falls_back_before_any_reservation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CINEMATIC_MUSIC_MODEL", "unknown-model")
    request = validate_request(BRIEF)
    treatment = build_treatment(request, offline_concepts(request)[0])
    budget = allowance(tmp_path)
    file, note = pipeline._music(tmp_path, {}, True, budget, treatment)
    assert file is None and "CC0" in note["music_fallback"] and not budget.events


def test_offline_plan_includes_voice_and_infrastructure(tmp_path: Path) -> None:
    result = pipeline.generate(BRIEF, tmp_path, plan_only=True)
    estimate = result["estimate"]
    assert estimate["speech_characters"] == len(str(BRIEF["story"]))
    assert estimate["planned_speech_usd"] > 0
    assert estimate["infrastructure_reserve_usd"] == float(registry.CONFIG["infrastructure_max_usd"])
    assert not result["paid_calls"]


def test_narration_too_long_blocks_at_planning(tmp_path: Path) -> None:
    brief = {**BRIEF, "story": " ".join(["rain"] * 20)}
    with pytest.raises(CinematicError, match="speech window"):
        pipeline.generate(brief, tmp_path, plan_only=True)
    assert Journal(tmp_path).inspect()["status"] == "BLOCKED"


def test_access_probe_refreshes_exact_voice_and_regional_score(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "MODELS", deepcopy(registry.MODELS))
    monkeypatch.setattr(settings, "PROMO_GEMINI_LOCATION", "global")
    tts = MagicMock()
    regional, other = MagicMock(), MagicMock()
    regional.models.list.return_value = [SimpleNamespace(name="models/fixture-score")]
    clients = {"global": other, settings.GOOGLE_CLOUD_LOCATION: regional}
    monkeypatch.setattr("google.genai.Client", lambda **opts: clients[opts["location"]])
    monkeypatch.setattr("google.cloud.texttospeech.TextToSpeechClient", MagicMock(return_value=tts))
    tts.list_voices.return_value.voices = [SimpleNamespace(name=settings.TTS_VOICE)]
    registry.record_access_probe()
    assert registry.audio_issue("speech") is None and registry.audio_issue("audio_music") is None
    tts.list_voices.assert_called_once_with(language_code=settings.TTS_LANGUAGE, retry=None, timeout=30)
    tts.list_voices.return_value.voices = []
    regional.models.list.return_value = []
    registry.record_access_probe()
    assert registry.audio_issue("speech") and registry.audio_issue("audio_music")
    tts.synthesize_speech.assert_not_called()
    regional.interactions.create.assert_not_called()


class LocalStore:
    """Same generation precondition as the shared allowance object, entirely in memory."""
    def __init__(self) -> None:
        self.data: dict[str, tuple[bytes, int]] = {}

    def read_state(self, remote_path: str) -> tuple[bytes, int] | None:
        return self.data.get(remote_path)

    def write_state(self, remote_path: str, value: bytes, generation: int = 0) -> bool:
        if self.data.get(remote_path, (b"", 0))[1] != generation:
            return False
        self.data[remote_path] = (value, generation + 1)
        return True


@pytest.mark.parametrize("response_saved", [True, False])
def test_production_resume_reconciles_before_new_reservations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wav: bytes, response_saved: bool,
) -> None:
    store = LocalStore()
    monkeypatch.setattr("vidgen.providers.storage.CloudStorageProvider", MagicMock(return_value=store))
    for name, value in {"FILM_MODE": "production", "ALLOW_REAL_GENERATION": True, "OWNER_RUN_ID": "fixture",
                        "OWNER_BUDGET_USD": "300", "CINEMATIC_JOB_BUDGET_USD": "300"}.items():
        monkeypatch.setattr(settings, name, value)
    assert not registry.live_checks(voiceover=True)
    job = Journal(tmp_path)
    request = validate_request(BRIEF)
    submit = MagicMock(return_value=AudioResponse(content=wav))
    with job.lease("production"), monkeypatch.context() as crash:
        state = pipeline._load_state(tmp_path, request, 300)
        state.update(mode="production", concepts=[item.model_dump() for item in offline_concepts(request)],
                     concepts_source="fixture")
        job.checkpoint(state, "fixture")
        budget = pipeline._budget(True, 300, state["estimate"]["veo_takes"])
        budget.bind_owner(store)
        if response_saved:
            crash.setattr(audio_sources, "_publish", MagicMock(side_effect=KeyboardInterrupt))
        else:
            submit.side_effect = KeyboardInterrupt
        with pytest.raises(KeyboardInterrupt):
            acquire_audio(tmp_path, state, budget, speech_intent(), submit)

    if response_saved:
        result = pipeline.generate(request, tmp_path, live=True, stop_after="concept")
        assert result["production_status"] == "paused"
        resumed = job.load()
        assert resumed and (tmp_path / resumed["audio_sources"]["tts"]["src"]).read_bytes() == wav
    else:
        with pytest.raises(CinematicError, match="reconciliation"):
            pipeline.generate(request, tmp_path, live=True, autonomous=True)
    report = json.loads((tmp_path / "production_report.json").read_text())
    assert report["status"] == ("paused" if response_saved else "BLOCKED")
    assert report["audio_operations"][0]["status"] == ("completed" if response_saved else "reserved")
    assert report["reserved_usd"] > 0 and not report["artifacts"]
    events = json.loads(store.data[budget.remote][0])
    expected = ["tts", "infrastructure"] if response_saved else ["tts"]
    assert [item["provider"] for item in events] == expected
    submit.assert_called_once()
