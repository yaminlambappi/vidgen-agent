"""VidGen unified CLI - Cinematic video generation from any prompt.

Usage:
    python -m vidgen "Create a cinematic video about..."
    python -m vidgen --story "Any creative prompt" --duration 30 --budget-usd 25
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    """Main CLI entry point."""
    if argv is None:
        argv = sys.argv[1:]
    
    parser = argparse.ArgumentParser(
        prog="vidgen",
        description="VidGen - Autonomous Cinematic Video Generation",
    )
    
    parser.add_argument("prompt", nargs="?", help="Story or creative prompt")
    parser.add_argument("--story", help="Story (alternative to positional arg)")
    parser.add_argument("--company", help="Company or brand name")
    parser.add_argument("--duration", type=int, default=30, help="Duration in seconds (default: 30)")
    parser.add_argument("--budget-usd", type=float, help="Maximum budget in USD")
    parser.add_argument("--out", type=Path, default=Path("out/cinematic"), help="Output directory")
    parser.add_argument("--simulation", action="store_true", help="Simulation mode (no paid generation)")
    parser.add_argument("--autonomous", action="store_true", default=True, help="Autonomous creative decisions")
    parser.add_argument("--voiceover", action="store_true", help="Include voiceover")
    parser.add_argument("--letterbox", action=argparse.BooleanOptionalAction, default=True, help="Cinematic letterbox")
    parser.add_argument("--seed", type=int, default=0, help="Random seed for reproducibility")
    
    # Advanced options
    parser.add_argument("--concept", type=int, help="[Advanced] Approved concept number")
    parser.add_argument("--keyframes", help="[Advanced] Approved keyframes")
    parser.add_argument("--takes", help="[Advanced] Approved takes")
    parser.add_argument("--stop-after", choices=["concept", "keyframes", "takes"], help="[Advanced] Stop after stage")
    parser.add_argument("--tone", help="[Advanced] Tone override")
    parser.add_argument("--url", help="[Advanced] Reference URL")
    parser.add_argument("--cta", help="[Advanced] Call to action text")
    parser.add_argument("--logo", help="[Advanced] Logo file path")
    
    args = parser.parse_args(argv)
    
    # Get story from positional or --story
    story = args.prompt or args.story
    if not story:
        parser.error("Story prompt is required")
    
    # Build cinematic CLI args
    cinematic_args = [
        "--story", story,
        "--duration", str(args.duration),
        "--out", str(args.out),
        "--seed", str(args.seed),
    ]
    
    if args.company:
        cinematic_args.extend(["--company", args.company])
    if args.simulation:
        cinematic_args.append("--simulation")
    if args.autonomous:
        cinematic_args.append("--autonomous")
    if args.voiceover:
        cinematic_args.append("--voiceover")
    if not args.letterbox:
        cinematic_args.append("--no-letterbox")
    if args.budget_usd:
        cinematic_args.extend(["--budget-usd", str(args.budget_usd)])
    if args.concept:
        cinematic_args.extend(["--concept", str(args.concept)])
    if args.keyframes:
        cinematic_args.extend(["--keyframes", args.keyframes])
    if args.takes:
        cinematic_args.extend(["--takes", args.takes])
    if args.stop_after:
        cinematic_args.extend(["--stop-after", args.stop_after])
    if args.tone:
        cinematic_args.extend(["--tone", args.tone])
    if args.url:
        cinematic_args.extend(["--url", args.url])
    if args.cta:
        cinematic_args.extend(["--cta", args.cta])
    if args.logo:
        cinematic_args.extend(["--logo", args.logo])
    
    # Route to cinematic application
    from vidgen.cinematic.cli import main as cinematic_main
    return cinematic_main(cinematic_args)


if __name__ == "__main__":
    sys.exit(main())
