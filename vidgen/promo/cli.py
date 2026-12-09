"""Command-line arguments for the promo entry point."""
import argparse
import json
from pathlib import Path

from pydantic import ValidationError

from .brief import Brief, BriefError
from .pipeline import generate


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="vidgen promo", description="Render a promotional video from a brief")
    parser.add_argument("--brief", type=Path)
    parser.add_argument("--out", type=Path, default=Path("out"))
    parser.add_argument("--simulation", action="store_true", help="Disable all paid generation for this run")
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
    override = {k: v for k, v in vars(args).items() if k not in ("brief", "out", "simulation") and v is not None}
    if args.brand_colors:
        override["brand_colors"] = dict(zip(("primary", "secondary", "accent"), args.brand_colors))
    for field in ("logo", "images", "clips"):
        if field not in override:
            continue
        values = [override[field]] if field == "logo" else override[field]
        paths = [str(Path(v).resolve()) if not v.startswith(("gs://", "data:")) else v for v in values]
        override[field] = paths[0] if field == "logo" else paths
    try:
        brief = Brief.model_validate({**data, **override})
        result = generate(brief, out=args.out, base_dir=base_dir, simulation=args.simulation)
    except ValidationError as exc:
        parser.error(exc.json(include_input=False))
    except BriefError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
