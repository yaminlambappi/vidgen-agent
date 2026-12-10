#!/bin/bash
set -e
cd /home/yamin/Documents/agent/vidgen-agent
export FILM_MODE=production
export ALLOW_REAL_GENERATION=true
exec python3 -m vidgen promo --brief examples/lamlab.json --out out/lamlab-live-final 2>&1 | tee out/lamlab-live-final.log
