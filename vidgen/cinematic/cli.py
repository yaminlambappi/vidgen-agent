"""Premium cinematic mode.

The first run writes five concepts and review_board.html, then stops.
Pass --concept, then --keyframes, then --takes. Each flag is an approval.
Paid calls stay off unless FILM_MODE=production, ALLOW_REAL_GENERATION=true, and --simulation is absent.
"""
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


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="vidgen cinematic",
        description="Premium cinematic mode. Generate many options, then stop for a human pick at each gate.",
    )
    parser.add_argument("--company", help="Company or product name")
    parser.add_argument("--story", help="The story, in the client's words")
    parser.add_argument("--tone")
    parser.add_argument("--duration", type=int, help="30 to 60 seconds")
    parser.add_argument("--url", default="", help="Optional http(s) page. Facts are used only when research verifies them")
    parser.add_argument("--cta", default="", help="Optional end-card line. Prices and awards are rejected")
    parser.add_argument("--logo", default="", help="Optional logo file. Otherwise the company name is the wordmark")
    parser.add_argument("--out", type=Path, default=Path("out/cinematic"))
    parser.add_argument("--autonomous", action="store_true", help="Select eligible options, preserving explicit picks")
    parser.add_argument("--stop-after", choices=["concept", "keyframes", "takes"])
    parser.add_argument("--simulation", action="store_true", help="No paid calls, even if production flags are on")
    parser.add_argument("--budget-usd", type=float, default=None, help="Hard cap. Default is CINEMATIC_JOB_BUDGET_USD (300)")
    parser.add_argument("--concept", type=int, help="Approved concept number")
    parser.add_argument("--keyframes", help="Approved stills, like 1=2,2=1 or a JSON object")
    parser.add_argument("--takes", help="Approved takes, like 1=3,2=1 or a JSON object")
    parser.add_argument("--voiceover", action="store_true", help="One short line from the story")
    parser.add_argument("--letterbox", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    state_path = args.out / "job_state.json"
    if state_path.is_file() and not args.company and not args.story:
        saved = json.loads(state_path.read_text(encoding="utf-8"))["request"]
        request = {**saved, "budget_usd": args.budget_usd}
        if args.url:
            request["url"] = args.url
        if args.cta:
            request["cta"] = args.cta
        if args.logo:
            request["logo"] = args.logo
        request["voiceover"] = args.voiceover or saved.get("voiceover", False)
        request["letterbox"] = args.letterbox
    else:
        if not args.story:
            parser.error("--story is required on the first run")
        request = {
            "company": args.company or "", "story": args.story, "tone": args.tone or "natural, intimate", "duration": args.duration or 30,
            "url": args.url, "cta": args.cta, "logo": args.logo, "voiceover": args.voiceover,
            "letterbox": args.letterbox, "seed": args.seed, "budget_usd": args.budget_usd,
        }
    try:
        result = generate(
            validate_request(request), args.out, simulation=args.simulation, concept=args.concept,
            autonomous=args.autonomous, stop_after=args.stop_after,
            keyframes=_picks(args.keyframes), takes=_picks(args.takes),
        )
    except (CinematicError, ValueError, OSError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
