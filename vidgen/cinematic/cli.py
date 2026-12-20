"""Single natural-language entry point with optional manual gates."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .pipeline import generate
from .schema import CinematicError, validate_request


def _picks(value: str | None) -> dict | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    path = Path(text)
    if path.is_file():
        text = path.read_text(encoding="utf-8")
    if text.startswith("{"):
        data = json.loads(text)
    else:
        data = {}
        for part in text.split(","):
            shot, choice = part.split("=")
            data[shot.strip()] = int(choice.strip())
    return {int(key): int(item) for key, item in data.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vidgen",
        description="Plan, simulate or explicitly request live production.",
    )
    parser.add_argument("prompt", nargs="?")
    modes = parser.add_mutually_exclusive_group()
    for mode in ("live", "simulation", "plan-only"):
        modes.add_argument("--" + mode, action="store_true")
    controls = parser.add_mutually_exclusive_group()
    for control in ("status", "inspect", "cancel", "resume"):
        controls.add_argument("--" + control, action="store_true")
    parser.add_argument("--company", help="Company or product name")
    parser.add_argument("--story", help="The story, in the client's words")
    parser.add_argument("--tone")
    parser.add_argument("--duration", type=int, help="At least five seconds")
    parser.add_argument("--url", default="", help="Optional http(s) page. Facts are used only when research verifies them")
    parser.add_argument("--cta", default="", help="Optional end-card line. Prices and awards are rejected")
    parser.add_argument("--logo", default="", help="Optional logo file. Otherwise the company name is the wordmark")
    parser.add_argument("--out", type=Path, default=Path("out/cinematic"))
    parser.add_argument("--autonomous", action=argparse.BooleanOptionalAction, default=True, help="Select eligible options, preserving explicit picks")
    parser.add_argument("--stop-after", choices=["concept", "keyframes", "takes"])
    parser.add_argument("--budget-usd", type=float, default=None, help="Hard cap. Default is CINEMATIC_JOB_BUDGET_USD (300)")
    parser.add_argument("--concept", type=int, help="Approved concept number")
    parser.add_argument("--keyframes", help="Approved stills, like 1=2,2=1 or a JSON object")
    parser.add_argument("--takes", help="Approved takes, like 1=3,2=1 or a JSON object")
    parser.add_argument("--stems",action="store_true",help="Export synchronized pre-master tracks")
    parser.add_argument("--square",action="store_true",help="Also reframe for 1:1")
    parser.add_argument("--burn-captions",action="store_true",help="Burn guide captions into an additional master")
    parser.add_argument("--voiceover", action="store_true", help="One short line from the story")
    parser.add_argument("--letterbox", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    from .journal import Journal
    journal = Journal(args.out)
    if args.status or args.inspect or args.cancel:
        if not journal.db.exists():
            parser.error("production not found")
        info = journal.inspect(cancel=args.cancel)
        if not args.inspect:
            info.pop("events")
        print(json.dumps(info, indent=2))
        return 0
    args.story = args.story or args.prompt
    state_path = args.out / "job_state.json"
    if args.resume and (args.story or not (journal.db.exists() or state_path.is_file())):
        parser.error("resume needs a saved production and no new story")
    if (state_path.is_file() or args.resume) and not args.company and not args.story:
        record = journal.load() if journal.db.exists() else None
        if not record and not state_path.exists():
            parser.error("no saved request")
        record = record or json.loads(state_path.read_text(encoding="utf-8"))
        request = {**record["request"], "budget_usd": args.budget_usd if args.budget_usd is not None else record.get("requested_budget")}
        if args.url:
            request["url"] = args.url
        if args.cta:
            request["cta"] = args.cta
        if args.logo:
            request["logo"] = args.logo
        request["voiceover"] = args.voiceover or request.get("voiceover", False)
        if args.letterbox is not None:
            request["letterbox"] = args.letterbox
    else:
        if not args.story:
            parser.error("--story is required on the first run")
        request = {
            "company": args.company or "", "story": args.story, "tone": args.tone or "natural, intimate", "duration": 30 if args.duration is None else args.duration,
            "url": args.url, "cta": args.cta, "logo": args.logo, "voiceover": args.voiceover, "square":args.square,
            "stems":args.stems, "burn_captions":args.burn_captions,
            "letterbox": args.letterbox is not False, "seed": args.seed, "budget_usd": args.budget_usd,
        }
    try:
        result = generate(
            request, args.out, simulation=args.simulation, live=args.live, plan_only=args.plan_only, concept=args.concept,
            autonomous=args.autonomous, stop_after=args.stop_after,
            keyframes=_picks(args.keyframes), takes=_picks(args.takes),
        )
    except (CinematicError, ValueError, OSError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result["production_status"] in ("FAILED","BLOCKED","CANCELLED") else 0
