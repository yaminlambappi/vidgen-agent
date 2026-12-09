"""Command line for text-to-video ads.

python -m vidgen.cli ad --business "BMW" --prompt "Launch film for the new M3" --duration 120 --budget-usd 30 --out out/bmw
Stage 1 stops at the approval gate. Add --approve to render Veo segments (costs money).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .pipeline import AdError, generate_ad


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="vidgen ad", description="Text-to-video cinematic ad from a company name and a prompt")
    parser.add_argument("--business", required=True, help="Company, product, or brand to research (e.g. 'BMW', 'Dubai real estate agency X')")
    parser.add_argument("--prompt", required=True, help="Creative brief: the story and angle you want")
    parser.add_argument("--duration", type=int, required=True, help="Film length in seconds, 8 to 180")
    parser.add_argument("--budget-usd", type=float, default=None, help="Hard dollar ceiling for this job (required for paid runs above JOB_BUDGET_USD)")
    parser.add_argument("--aspect-ratio", dest="aspect", default="16:9", choices=["16:9", "9:16", "1:1"])
    parser.add_argument("--out", type=Path, default=Path("out/ad"))
    parser.add_argument("--approve", action="store_true", help="Approve the storyboard and render Veo segments")
    parser.add_argument("--simulation", action="store_true", help="Force simulation: no paid calls, placeholder clips")
    args = parser.parse_args(argv)
    try:
        result = generate_ad(
            args.business, args.prompt, args.duration, out=args.out, aspect=args.aspect,
            budget_usd=args.budget_usd, approved=args.approve, simulation=args.simulation,
        )
    except (AdError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
