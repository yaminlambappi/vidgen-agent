"""Offline production contracts. No provider credentials or network needed."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from vidgen.cinematic import media, pipeline
from vidgen.cinematic.budget import Budget, BudgetExhausted
from vidgen.cinematic.cli import main
from vidgen.cinematic.intelligence.review import Critique, FILM, SHOT, inspect_video
from vidgen.cinematic.journal import Journal, Cancelled
from vidgen.cinematic.schema import CinematicError
from vidgen.config import settings
from vidgen.model_registry import live_checks
from vidgen.providers.video import VeoVideoGenerator
from vidgen.utils.media import base, run, probe
from vidgen.utils.retry import AttemptBlocked

BRIEF = dict(story="A blue cup catches the light.", duration=5, tone="quiet")


def test_cli_plan_resume_and_cancel(tmp_path, monkeypatch):
    monkeypatch.setattr(settings,"FILM_MODE","production")
    monkeypatch.setattr(settings,"ALLOW_REAL_GENERATION",True)
    monkeypatch.setattr("google.genai.Client", MagicMock(side_effect=AssertionError))
    assert main(["A documentary about clay", "--plan-only", "--duration","600","--out",str(tmp_path)]) == 0
    job = Journal(tmp_path)
    state = job.load()
    assert state["direction"]["genre"] == "documentary"
    assert len(state["scenes"]) == 20
    shots = state["treatment"]["shots"]
    assert sum(round(s["duration"] * 24) for s in shots) == 14400
    assert all(s["bible_refs"] and s["intent"] for s in shots)
    assert main(["--resume","--plan-only","--out",str(tmp_path)]) == 0
    assert job.load()["treatment"] == state["treatment"]
    assert main(["--cancel","--out",str(tmp_path)]) == 0
    with pytest.raises(Cancelled):
        with job.lease("simulation"):
            pytest.fail("cancelled production ran")


@pytest.mark.usefixtures("offline_project")
def test_live_fails_before_clients(tmp_path, monkeypatch):
    for name, val in dict(FILM_MODE="production", ALLOW_REAL_GENERATION=True,
                          OWNER_RUN_ID=f"offline-{tmp_path.name}", OWNER_BUDGET_USD="300").items():
        monkeypatch.setattr(settings, name, val)
    monkeypatch.setattr("google.genai.Client", MagicMock(side_effect=AssertionError("no network")))
    store = MagicMock()
    store.read_state.return_value = None
    monkeypatch.setattr("vidgen.providers.storage.CloudStorageProvider", MagicMock(return_value=store))
    # Registry evidence makes preflight clean; generation must still fail before paid work.
    assert live_checks() == []
    with pytest.raises(AssertionError, match="no network"):
        pipeline.generate(BRIEF, tmp_path, live=True)
    assert Journal(tmp_path).inspect()["status"] == "FAILED"


@pytest.mark.usefixtures("offline_project")
def test_live_preflight_blocks_without_probe_evidence(tmp_path, monkeypatch):
    for name, val in dict(FILM_MODE="production", ALLOW_REAL_GENERATION=True,
                          OWNER_RUN_ID=f"offline-{tmp_path.name}", OWNER_BUDGET_USD="300").items():
        monkeypatch.setattr(settings, name, val)
    monkeypatch.setattr("google.genai.Client", MagicMock(side_effect=AssertionError("no network")))
    import vidgen.model_registry as registry
    monkeypatch.setitem(registry.MODELS[settings.PROMO_VEO_MODEL], "probe", {})
    assert any("lacks current project evidence" in item for item in live_checks())
    with pytest.raises(CinematicError, match="preflight"):
        pipeline.generate(BRIEF, tmp_path, live=True)
    assert Journal(tmp_path).inspect()["status"] == "BLOCKED"


def test_mode_and_lease(tmp_path):
    job=Journal(tmp_path)
    with job.lease("simulation"):
        with pytest.raises(CinematicError,match="worker"), job.lease("simulation"):
            pass
    with pytest.raises(CinematicError,match="mode"), job.lease("production"):
        pass


def test_veo_ambiguous_and_fetch_resume(tmp_path):
    gen=VeoVideoGenerator.__new__(VeoVideoGenerator)
    gen.model="veo-3.1-generate-001"
    gen.client=MagicMock()
    submit=gen.client.models.generate_videos
    submit.side_effect=TimeoutError("transport failed after POST")
    path=tmp_path/"grants.json"
    def invoke():
        return gen.generate_shot("blue cup","gs://bucket/out/",ledger=Budget(True,journal=path))
    for _ in range(2):
        with pytest.raises(AttemptBlocked):
            invoke()
    assert submit.call_count==1
    assert Budget(True,journal=path).report()["exposure_usd"]["uncertain"] > 0
    submit.side_effect=None
    submit.return_value=SimpleNamespace(name="operations/1")
    def poll(*args):
        raise KeyboardInterrupt()
    gen._poll=poll
    path=tmp_path/"new-grant.json"
    with pytest.raises(KeyboardInterrupt):
        invoke()
    assert json.loads(path.read_text())[0]["operation_id"]=="operations/1"
    gen._poll=lambda *args:SimpleNamespace(done=True,error=None)
    gen._extract_uri=lambda *args:"gs://bucket/out/shot.mp4"
    assert invoke().artifact_uri==invoke().artifact_uri=="gs://bucket/out/shot.mp4"
    assert submit.call_count==2


def test_all_failed_then_resume_does_not_loop(tmp_path,monkeypatch):
    def corrupt(dest,*args):
        dest.write_bytes(b"broken")
    monkeypatch.setattr(media,"simulate_take",corrupt)
    for _ in range(2):
        with pytest.raises(pipeline.NoAcceptedTake) as error:
            pipeline.generate(BRIEF,tmp_path,simulation=True,autonomous=True)
        assert error.value.attempts==5
        assert not (tmp_path/"master.mp4").exists()
    row=Journal(tmp_path).load()["takes"][0]
    assert [a["strategy"] for a in row["attempts"]]==["candidate","rewrite","reference","reframe","redesign"]
    assert not row["takes"]


def test_frozen_take_is_rejected_and_repaired(tmp_path,monkeypatch):
    original=media.simulate_take
    def inject(dest,seed):
        if dest.name=="shot-01-t1.mp4":
            run(base("-f","lavfi","-i","color=gray:s=160x90:r=24:d=5",str(dest)))
        else:
            original(dest,seed,seconds=5)
    monkeypatch.setattr(media,"simulate_take",inject)
    pipeline.generate(BRIEF,tmp_path,simulation=True,autonomous=True,stop_after="takes")
    job=Journal(tmp_path)
    row=job.load()["takes"][0]
    assert not row["attempts"][0]["eligible"]
    assert row["attempts"][1]["strategy"]=="rewrite"
    assert all(t["index"]!=1 for t in row["takes"])
    top=next(t for t in row["takes"] if t["top"])
    (tmp_path/top["src"]).write_bytes(b"corruption")
    with pytest.raises(CinematicError,match="changed"):
        pipeline.generate(BRIEF,tmp_path,simulation=True,autonomous=True)


def review(dimensions):
    return dict(scores={d:dict(status="observed",score=9,seconds=.2,evidence="hand crosses cup") for d in dimensions},
                defects=[],verdict="accept",confidence=.92,corrective_directive="")


def test_no_score_overrides_critical_or_unknown():
    data=review(SHOT)
    def passes():
        return Critique.model_validate(data).passes(1,6,True,False,False)
    assert passes()
    data["scores"]["identity"]["score"]=7
    assert not passes()
    data["scores"]["identity"]["score"]=10
    data["defects"]=[dict(seconds=.1,severity="critical",type="drift",evidence="cup changes color")]
    assert not passes()
    data["defects"]=[]
    data["scores"]["motion"]["seconds"]=2
    with pytest.raises(ValueError,match="timecode"):
        passes()


def test_video_critic_receives_picture_audio_repairs_and_reconciles(tmp_path):
    clip=tmp_path/"clip.mp4"
    run(base("-f","lavfi","-i","testsrc2=s=320x180:r=24:d=1","-f","lavfi","-i","sine=d=1", str(clip)))
    client=MagicMock()
    approved=review(FILM)
    rejected={**approved,"verdict":"regenerate","corrective_directive":"Hold the axis"}
    client.models.generate_content.side_effect=[SimpleNamespace(text=t) for t in ["{}",json.dumps(approved),json.dumps(rejected)]]
    budget=Budget(True,journal=tmp_path/"grant.json")
    report=inspect_video(clip,{"intent":"test"},[],client,budget,hero=True,threshold=6,film=True)
    assert not report["approval_decision"]
    assert len(report["reviews"])==2 and budget.calls["gemini"]==3
    for call in client.models.generate_content.call_args_list:
        part=call.kwargs["contents"][-1]
        assert part.video_metadata.fps==12
        proxy=tmp_path/"proxy.mp4"
        proxy.write_bytes(part.inline_data.data)
        assert probe(str(proxy))["has_audio"]


@pytest.mark.parametrize("brief",json.loads((Path(__file__).with_name("golden.json")).read_text()))
def test_golden_plans_are_unpaid(brief,tmp_path):
    result=pipeline.generate(brief,tmp_path,plan_only=True)
    assert result["production_status"]=="planned"
    assert not result["paid_calls"]
    plan=Journal(tmp_path).load()
    assert plan["estimate"]["shots"] == len(plan["treatment"]["shots"])
    assert not any(tmp_path.glob("*.mp4"))


def test_calibration_and_learning_are_scoped(tmp_path):
    import time
    from vidgen.cinematic.intelligence.experience import Experience, Label, Outcome, calibration
    ledger=Experience(tmp_path/"experience.db")
    row=Outcome(production="f"*32,shot=1,attempt=1,genre="short",model="test",rubric="v1",
                mode="extend",approved=True,evidence="simulation",observed=time.time())
    ledger.save([row])
    def estimate():
        return ledger.estimate("short","test","v1","extend")
    assert estimate()==(.5,0)
    ledger.save([row.model_copy(update={"shot":i,"evidence":"calibrated","approved":False}) for i in range(2,15)])
    assert estimate()[0]<.2 and estimate()[1]>=10
    assert ledger.estimate("short","test","v2","extend")==(.5,0)
    ledger.forget(row.production)
    assert estimate()==(.5,0)
    report=calibration([Label(sha256="a"*64,human=False,critic=True),Label(sha256="b"*64,human=True,critic=True)])
    assert report["alert"] and report["false_accept_rate"]==1
    assert calibration([])["agreement"] is None


def test_revisions_preserve_originals(tmp_path):
    from vidgen.utils.evidence import digest
    pipeline.generate(BRIEF,tmp_path,simulation=True,concept=1)
    state=Journal(tmp_path).load()
    frame=state["keyframes"][0]["candidates"][0]
    pipeline.generate(BRIEF,tmp_path,simulation=True,concept=2)
    next_state=Journal(tmp_path).load()
    assert next_state["production_bible"]["version"]>state["production_bible"]["version"]
    assert next_state["dependency_hash"]!=state["dependency_hash"]
    assert digest(next((tmp_path/"revisions").glob("*/"+frame["src"])))==frame["sha256"]


def test_request_bounded_budget_and_nonfinite(tmp_path):
    for amount in ("nan","-1","inf"):
        with pytest.raises(ValueError):
            Budget(True,budget_usd=amount)
    journal=tmp_path/"intent.json"
    ledger=Budget(True,journal=journal)
    ledger.reserve("gemini","test/1")
    with pytest.raises(BudgetExhausted):
        Budget(True,journal=journal).reserve("gemini","test/1")
    with pytest.raises(BudgetExhausted):
        ledger.checkpoint("test/1",status="invalid")


def test_final_black_and_frozen_detection(tmp_path):
    from vidgen.utils.media import temporal_faults
    clip=tmp_path/"freeze.mp4"
    run(base("-f","lavfi","-i","color=black:s=160x90:r=24:d=1",str(clip)))
    faults=temporal_faults(clip)
    assert any("black_start" in f for f in faults)
    assert any("freeze_start" in f for f in faults)


def test_treatment_schema_repair_keeps_timing_and_budget(tmp_path):
    from vidgen.cinematic.intelligence.roles import TreatmentWriter
    from vidgen.cinematic.intelligence.models import ProductionBible
    pipeline.generate(BRIEF,tmp_path,plan_only=True)
    state=Journal(tmp_path).load()
    bible=ProductionBible.model_validate(state["production_bible"])
    writer=TreatmentWriter()
    expected=writer(bible,bible.selected_concept,duration=5)
    client=MagicMock()
    client.models.generate_content.side_effect=[
        SimpleNamespace(text='{"shots":[]}'),SimpleNamespace(text=expected.model_dump_json())]
    budget=Budget(True,journal=tmp_path/"grant.json")
    result=writer(bible,bible.selected_concept,duration=5,client=client,budget=budget)
    assert result.source=="gemini" and result.shots==expected.shots
    assert budget.calls["gemini"]==2
    assert all(e["prompt_version"]=="treatment-v2.txt" and e["status"]=="completed" for e in budget.events)


def test_cinematic_gemini_timeout_is_configurable(monkeypatch):
    from vidgen.cinematic.providers import client

    captured = {}

    def fake_client(**kwargs):
        captured.update(kwargs)
        return MagicMock()

    monkeypatch.setattr(settings, "CINEMATIC_GEMINI_TIMEOUT_SECONDS", 600)
    monkeypatch.setattr("google.genai.Client", fake_client)
    client("global")

    http_options = captured["http_options"]
    assert http_options.timeout == 600_000
    assert http_options.retry_options.attempts == 1


def test_release_eligible_requires_observed_review(tmp_path, monkeypatch):
    """Simulation stays draft; live acceptance needs observed critic approval and clean gates."""
    pipeline.generate(BRIEF, tmp_path, simulation=True, autonomous=True)
    quality = json.loads((tmp_path / "quality_report.json").read_text())
    assert quality["creative_review"] == "unverified"
    assert quality["release_eligible"] is False
    assert "multimodal final review" in quality["unverified_gates"]
    assert Journal(tmp_path).inspect()["status"] == "REVIEW_DRAFT"


def test_no_live_simulation_contamination(tmp_path, monkeypatch):
    pipeline.generate(BRIEF,tmp_path,simulation=True)
    monkeypatch.setattr(settings,"FILM_MODE","production")
    monkeypatch.setattr(settings,"ALLOW_REAL_GENERATION",True)
    monkeypatch.setattr("google.genai.Client", MagicMock(side_effect=AssertionError))
    with pytest.raises(CinematicError,match="mode changed"):
        pipeline.generate(BRIEF,tmp_path,live=True)
    assert Journal(tmp_path).inspect()["mode"]=="simulation"
