"""VidGen unified command-line interface.

Usage:
    python -m vidgen "Create a cinematic commercial for LamLab"
    python -m vidgen generate "Story prompt" --duration 30 --budget-usd 25
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from vidgen.pipeline import generate_film


def main(argv: list[str] | None = None) -> int:
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        prog="vidgen",
        description="VidGen - Autonomous Cinematic Video Generation",
    )
    
    # Support both explicit 'generate' command and implicit prompt
    subparsers = parser.add_subparsers(dest="command")
    
    # Generate command
    gen = subparsers.add_parser("generate", help="Generate cinematic video")
    gen.add_argument("prompt", help="Story, topic or creative intent")
    gen.add_argument("--duration", type=int, default=30, choices=[15, 30, 60],
                     help="Duration in seconds (default: 30)")
    gen.add_argument("--budget-usd", type=float, default=25.0,
                     help="Maximum budget in USD (default: 25.00)")
    gen.add_argument("--out", type=Path, help="Output directory")
    gen.add_argument("--simulation", action="store_true",
                     help="Simulation mode (no paid generation)")
    gen.add_argument("--aspect-ratio", choices=["16:9", "9:16", "1:1"], 
                     default="16:9", help="Aspect ratio")
    
    # Parse args
    if argv is None:
        argv = sys.argv[1:]
    
    # If first arg doesn't start with - and isn't a command, treat as implicit prompt
    if argv and not argv[0].startswith("-") and argv[0] not in ("generate",):
        argv = ["generate"] + argv
    
    args = parser.parse_args(argv)
    
    # Execute generation
    if args.command == "generate":
        try:
            video_path = generate_film(
                prompt=args.prompt,
                duration=args.duration,
                budget_usd=args.budget_usd,
                out_dir=args.out,
                simulation=args.simulation,
            )
            
            result = {
                "status": "success",
                "video": str(video_path),
                "prompt": args.prompt,
                "duration": args.duration,
            }
            
            print(json.dumps(result, indent=2))
            return 0
            
        except Exception as e:
            print(f"Generation failed: {e}", file=sys.stderr)
            return 1
    
    # No command - show help
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
