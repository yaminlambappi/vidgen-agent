# 003 Recover narration and music before mixing

## Problem

At `810dad4`, `vidgen/cinematic/pipeline.py` lines 886–898 treated every music exception as permission to switch to library music. Lines 928–936 wrote speech bytes directly to the destination. In `vidgen/cinematic/providers.py` lines 189–196, the score had a reservation and a file write with no completion record. A mocked speech response containing invalid bytes left a file and a reserved charge. Retrying the same request could neither validate the file nor finish the mix.

## Decision

Keep the existing production lease, SQLite snapshot and conditional allowance writes. The soundtrack records its dependencies before requesting either source. Each request has a separate operation key covering tenant, production, provider, project, region, model or voice, prompt version, input hash and units. The allowance stores its fingerprint, attempt, reserved exposure and timestamps. A score can also return an interaction ID. The allowance contains no narration or score prompt text.

Preflight checks the selected speech voice, language, registered family, license, reservation rate and current project evidence. The optional score uses its configured region. A fresh listing supersedes stale positive evidence if a voice or model disappears. A listing alone cannot verify successful generation, sound quality or billing. When no eligible score is configured, the existing CC0 library remains available before submission. An ambiguous request or a previous paid score prevents silent fallback. The score adapter disables [the SDK's separate interactions retry loop](../model_limits.md) and requests an inline WAV.

| Allowance status | Local handling |
|---|---|
| `reserved` | Persist the intent before a single synchronous submission. An interrupted worker leaves uncertain exposure. |
| `unknown` | Preserve exposure after a provider exception or unconfirmed result. Retain any receipt ID and block new work until reconciled. |
| `received` | Record the response hash and any operation ID. Write and sync a new `.pending` file. On resume, verify the staged or renamed file. Missing or changed bytes block the job. |
| `completed` | Reuse the matching PCM WAV under `audio/` after checking its hash, stream and metadata. A crash after the allowance update can recover the local record. |
| `failed` | Keep the invalid response out of the mix and retain financial exposure. |

The validation gate checks the RIFF length, PCM audio stream, duration, full decode and detectable signal. It cannot assess intelligibility, performance, music suitability or consent. The codec restriction is deliberate until other formats have tested adapters. A failure before the response bytes have been persisted cannot be repaired from a checksum alone. Never infer an unbilled request from a missing file.

The next checkpoint is the [decoded AAC and stem verification](002-soundtrack.md). A changed audio configuration for the same creative revision blocks before another submission. The production report shows scoped audio operations and withholds deliverables when the job is blocked or failed. Reserved and committed estimates are separate from external billing.

## Compatibility and rollback

No database schema migration is required. Existing simulation jobs use their local soundtracks. Older unscoped `score` or `cinematic/voice` entries in a shared allowance cannot establish ownership. Reconcile those grants before continuing. Preserve the original grant, production journal, response files and prior revisions for investigation. Never reset a grant to clear a blocked status. There is no automated billing reconciliation for these synchronous calls.

Rollback is safe for a separate copy of a simulation directory. A worker that does not understand `received` must not resume these production grants. The recovery tests use local WAVs, SQLite, mock SDK clients and a conditional in-memory storage object. They do not validate a live service.
