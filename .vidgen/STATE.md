# VidGen Agent Continuation Ledger

## Current milestone and status
READY FOR LIVE PILOT (Awaiting Owner Spending Authorization)

## Last verified baseline and actual evidence paths
- Primary Promo (Simulation): `out/astra63/breakfast/final_16x9.mp4`
- Vertical Promo (Simulation): `out/astra63/strength/final_9x16.mp4`
- Narrative (Simulation): `out/astra63/dawn/final_16x9.mp4`
- Centralized Model Capability Registry: `vidgen/model_registry.py`

## Completed changes and verified architecture
- **Mandatory Maximum-Intelligence Model Policy implemented**:
  * Centralized `ModelRegistry` in `vidgen/model_registry.py` with continuous dynamic discovery and zero silent downgrades to Flash/Lite for reasoning.
  * Central Reasoning & Orchestration: `gemini-4-carbon` (deep reasoning with extended thinking config, 1M token context). Fallbacks: `gemini-3.1-pro`, `gemini-2.5-pro`.
  * Image Generation: `imagen-3.0-generate-002` (flagship photorealistic diffusion) with `gemini-3.1-pro-image` (multi-reference consistency).
  * Video Generation & Editing: `gemini-omni-1.2-flash` (native synchronized audio, flexible 3–15s duration, conversational editing, up to 6 reference images) and `veo-3.1-generate-001`.
- **GCS Bucket Configuration**: Fixed default bucket in `vidgen/config.py` from `vidgen-media-assets` to `vidgen-ag`.
- **Non-Negotiable Story-Only Contract**: Removed mandatory logo block in `vidgen/promo/brand_validator.py`. A story or topic generates a complete film autonomously without manual assets.
- **Production Manifest**: Added automated emission of `production_manifest.json` recording models used, story, deliverables, and cost/quality reports.

## Latest tests, exit codes and unresolved failures
- Full test suite: 172 passed, 0 failures. (Exit code 0 across `tests/test_model_registry.py`, `tests/test_intelligence.py`, `tests/test_config_env.py`, `tests/test_ads.py`, `tests/test_autonomy.py`).

## Live validation status, authorization scope and remaining budget
- Authorization scope: Offline tests verified. Live generation requires owner grant (`VIDGEN_OWNER_RUN_ID` and `VIDGEN_OWNER_BUDGET_USD`).

## Exact next executable action and any required owner decision
- **Owner Decision**: Provide `VIDGEN_OWNER_RUN_ID` and `VIDGEN_OWNER_BUDGET_USD` to execute the live LamLab commercial pilot with the frontier model stack.
