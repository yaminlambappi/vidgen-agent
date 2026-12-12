#!/bin/bash
# Wrapper to run production mode and capture actual success/failure
set -e
set -o pipefail

cd /home/yamin/Documents/agent/vidgen-agent

export FILM_MODE=production
export ALLOW_REAL_GENERATION=true

OUT_DIR="out/lamlab-production-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$OUT_DIR"

echo "Starting production render to $OUT_DIR"
echo "Budget: \$25 remaining"

# Run and capture output, check for actual success markers
python3 -m vidgen promo \
  --brief examples/lamlab.json \
  --out "$OUT_DIR" \
  > "$OUT_DIR/stdout.log" 2> "$OUT_DIR/stderr.log" || true

# Check if output was actually produced (ignore spurious exit code)
if [ -f "$OUT_DIR/final_16x9.mp4" ]; then
  echo "SUCCESS: Video generated at $OUT_DIR/final_16x9.mp4"
  exit 0
elif [ -f "$OUT_DIR/cost_report.json" ]; then
  echo "PARTIAL: Cost report exists, checking for errors..."
  tail -50 "$OUT_DIR/stderr.log"
  exit 1
else
  echo "FAILED: No output generated"
  tail -100 "$OUT_DIR/stderr.log"
  exit 1
fi
