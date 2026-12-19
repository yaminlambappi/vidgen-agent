"""Command-line arguments for the promo entry point."""
import argparse
import json
import os
from pathlib import Path

from pydantic import ValidationError

from .brief import Brief, BriefError
from .pipeline import generate


def main(argv: list[str]) -> int:
    # Enable hang debugging if requested
    if os.getenv("DEBUG_HANG") == "1":
        import faulthandler
        faulthandler.enable()
        faulthandler.dump_traceback_later(45, exit=True)
        print("[DEBUG_HANG] Faulthandler enabled, will dump stack after 45s", flush=True)
    
    parser = argparse.ArgumentParser(prog="vidgen promo", description="Render a promotional video from a brief")
    parser.add_argument("--brief", type=Path)
    parser.add_argument("--out", type=Path, default=Path("out"))
    parser.add_argument("--simulation", action="store_true", help="Disable all paid generation for this run")
    parser.add_argument("--autonomous", action="store_true", default=None,
                        help="Choose eligible media automatically. Does not authorize spend.")
    parser.add_argument("--camera-style")
    parser.add_argument("--concept-id", type=int)
    parser.add_argument("--budget-usd", type=float)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--approve", action="store_true", help="Approve keyframe/animatic preview and allow Veo generation")
    parser.add_argument("--stop-for-approval", action="store_true", help="Stop after generating keyframe/animatic preview")
    parser.add_argument("--no-cache", action="store_true", help="Disable cache (force fresh generation)")
    parser.add_argument("--max-veo-clips", type=int, default=None, help="Cap Veo I2V clip generations for this run (up to MAX_VEO_CLIPS, default 8; generates up to 2 distinct-motion clips per photo)")
    parser.add_argument("--voiceover-mode", choices=["auto", "voice", "music_only"])
    parser.add_argument("--voice-choice", type=int, choices=[1, 2, 3])
    parser.add_argument("--story", help="Generate brief from a story/topic")
    for field in ("business-name", "product-or-service", "offer", "target-audience", "tone",
                  "cta-text", "cta-url", "cta-phone", "logo", "language"):
        parser.add_argument(f"--{field}")
    parser.add_argument("--brand-colors", nargs=3, metavar=("PRIMARY", "SECONDARY", "ACCENT"))
    parser.add_argument("--image", dest="images", action="append")
    parser.add_argument("--clip", dest="clips", action="append")
    parser.add_argument("--aspect-ratio", dest="aspect_ratios", action="append", choices=["9:16", "16:9", "1:1"])
    parser.add_argument("--duration", type=int, choices=[15, 30])
    args = parser.parse_args(argv)
    data = {}
    base_dir = Path.cwd()
    if args.brief:
        try:
            data = json.loads(args.brief.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("brief JSON must be an object")
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        base_dir = args.brief.resolve().parent
    skip = ("resume", "brief", "out", "simulation", "approve", "stop_for_approval", "max_veo_clips", "no_cache")
    override = {k: v for k, v in vars(args).items() if k not in skip and v is not None}
    if args.brand_colors:
        override["brand_colors"] = dict(zip(("primary", "secondary", "accent"), args.brand_colors))
    # Resolve paths from JSON brief relative to brief file directory
    for field in ("logo", "images", "clips"):
        if field in data and not field in override:
            values = [data[field]] if field == "logo" else data.get(field, [])
            paths = [str((base_dir / v).resolve()) if not v.startswith(("gs://", "data:")) else v for v in values]
            data[field] = paths[0] if field == "logo" else paths
    # Resolve paths from CLI arguments relative to current directory
    for field in ("logo", "images", "clips"):
        if field not in override:
            continue
        values = [override[field]] if field == "logo" else override[field]
        paths = [str(Path(v).resolve()) if not v.startswith(("gs://", "data:")) else v for v in values]
        override[field] = paths[0] if field == "logo" else paths
    try:
        brief = Brief.model_validate({**data, **override})
        result = generate(
            brief, out=args.out, base_dir=base_dir,
            simulation=args.simulation, approved=args.approve,
            stop_for_approval=args.stop_for_approval,
            max_veo_clips=args.max_veo_clips,
            disable_cache=args.no_cache, resume=args.resume,
        )
    except ValidationError as exc:
        parser.error(exc.json(include_input=False))
    except (BriefError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
