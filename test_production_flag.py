#!/usr/bin/env python3
"""Minimal test of production flag impact."""
import os
import sys

print("Step 1: Script started", file=sys.stderr)

os.environ['FILM_MODE'] = 'production'
os.environ['ALLOW_REAL_GENERATION'] = 'true'

print(f"Step 2: Env set: FILM_MODE={os.getenv('FILM_MODE')}", file=sys.stderr)

sys.path.insert(0, '/home/yamin/Documents/agent/vidgen-agent')

print("Step 3: Path set", file=sys.stderr)

try:
    from vidgen.config import settings
    print(f"Step 4: Config loaded: is_production={settings.is_production}", file=sys.stderr)
except Exception as e:
    print(f"Step 4 FAILED: {e}", file=sys.stderr)
    raise

try:
    from vidgen.promo.pipeline import generate
    print("Step 5: Pipeline imported", file=sys.stderr)
except Exception as e:
    print(f"Step 5 FAILED: {e}", file=sys.stderr)
    raise

print("SUCCESS: All imports completed", file=sys.stderr)
sys.exit(0)
