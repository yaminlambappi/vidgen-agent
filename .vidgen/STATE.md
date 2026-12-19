# VidGen Agent Continuation Ledger

## Current milestone and status
BLOCKED ON OWNER AUTHORIZATION

## Last verified baseline and actual evidence paths
- Primary Promo (Simulation): `out/astra63/breakfast/final_16x9.mp4`
- Vertical Promo (Simulation): `out/astra63/strength/final_9x16.mp4`
- Narrative (Simulation): `out/astra63/dawn/final_16x9.mp4`
- LamLab Simulation (Story-only): `out/lamlab-pilot-sim/` (failed QA due to static dummy clips, expected in offline sim).

## Completed changes and remaining defects
- Completed: Spending constraints, offline workflow validation, model lifecycle updates.
- Completed: Removed mandatory asset dependencies (logo, images, clips). The pipeline now operates on a story-only basis and expands the brief using Gemini.
- Completed: Implemented automatic original asset generation (via Imagen/Gemini) if source images are missing.
- Remaining: Owner authorization (`VIDGEN_OWNER_RUN_ID`, `VIDGEN_OWNER_BUDGET_USD`) is absent for live run.

## Latest tests, exit codes and unresolved failures
- Full test suite: 169 passed, 0 failures. No unresolved failures.
- Offline LamLab pilot: Exited code 1 explicitly on QA block for 100% frozen frames (since dummy footage was used). Validates end-to-end routing.

## Live validation status, authorization scope and remaining budget
- Authorization scope: None. Live validation is blocked pending explicit owner opt-in and budget provision.

## Exact next executable action and any required owner decision
- **Owner Decision**: Provide `VIDGEN_OWNER_RUN_ID` and `VIDGEN_OWNER_BUDGET_USD` to authorize the live commercial pilot and run the command.
