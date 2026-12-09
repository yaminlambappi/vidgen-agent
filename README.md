# Sci-Fi Film Agent

One premise in. One widescreen sci-fi short (30 to 60 seconds) out.

The pipeline follows one fixed path, used by both `cli.py` and `POST /generate`:

1. **Plan** (`vidgen/scifi/scifi_planner.py`): Gemini writes the film as a director would, in the enforced JSON schema (`title`, `logline`, `soundscape_theme`, `shots[]` with `shot_id`, `duration_sec`, `camera_angle`, `narration_en`, `veo_prompt`, `sfx_cue`). A plan is rejected, and rewritten once, if it breaks any of these rules:
   - shots are 5 or 10 seconds and add up to the film length;
   - shot 1 is an establishing wide, a push-in comes before the first close-up, and the last shot is a reveal;
   - narration fits inside its shot (at most 9 words for a 5 s shot, 20 for a 10 s shot);
   - prompts never ask for vertical framing or on-screen text.

   Every Veo prompt is locked to the widescreen frame and camera, the house lighting and composition, and the mandatory suffix. Any `--no ...` terms become Veo's `negative_prompt`. A director's review then checks continuity and the reveal before anything is generated.
2. **Voice** (`scifi_engine.py`): Cloud TTS (`en-US-Neural2-D`, rate 0.88, pitch -4 st) speaks each line. The narrator chain is EQ, heavy compression, and a subtle room. The comms chain is `highpass=f=150, lowpass=f=3800`, compression, and a helmet slap. Voice runs before any picture: a line that overruns its shot stops the job before Veo is paid.
3. **Pictures**: Veo 3.1 at 16:9. A 5 s shot is a 6 s take trimmed from its first frame; a 10 s shot is an 8 s take retimed to 10 s. Each shot is conformed to the 16:9 canvas at 24 fps (2.39:1 is cropped and letterboxed inside it). Local frame checks run, plus a Gemini vision review in production. A shot that fails is reshot once; a second failure stops the job.
4. **Sound** (`scifi_engine.py`):
   - OST: a seeded drone built from `soundscape_theme`, or `SCIFI_SCORE_PATH` if that is set.
   - SFX: procedural layers named by each `sfx_cue` (impact, horn, wind, hiss, hum, signal, static, heartbeat, rumble, alarm, shimmer), each starting on its shot's cut.
   - Mix: every stem is peak-normalized, then voice is set to -3 dB, the score to -10 dB (ducked to exactly -16 dB under each spoken line), and SFX to -9 dB. The master is limited to -1.5 dBFS.
5. **Render** (`scifi_render.py`): hard cuts, HUD captions (monospace caps, soft cyan or yellow, faint shadow) in the lower third of the picture, and one final x264 encode. The master is refused unless it is exactly 16:9 at the configured resolution, 24 fps, square pixels, the right length, with every line heard, no black frames, no clipping, and captions timed to the voice.

## Determinism

The job id is a hash of the premise, length, seed, frame, resolution, and models. One seed (`SCIFI_SEED` or `--seed`) drives Gemini, Veo, and every procedural sound, so the same inputs give the same film. In simulation the rerun is byte-identical. Change the seed to get a new take.

## Run

```bash
python cli.py --premise "A buried alien ring wakes and calls its finders by name." --duration 40 --seed 2049
```

```bash
curl -X POST http://localhost:8000/generate \
  -H 'content-type: application/json' \
  -d '{"premise":"A buried alien ring wakes and calls its finders by name.","duration_seconds":40}'
```

Without `FILM_MODE=production` and `ALLOW_REAL_GENERATION=true`, the plan is a built-in film, the pictures are moving plates, and the voice is a tone. That way the whole path, including every gate, can be checked without spending credits.

## Output

Locally the files are under `$VIDGEN_WORK_ROOT/scifi/{job_id}/`. In GCS:

- `gs://<BUCKET>/scifi/{job_id}/plan.json`
- `gs://<BUCKET>/scifi/{job_id}/shots/shot_{index}.mp4` (shot cache)
- `gs://<BUCKET>/scifi/{job_id}/audio/master_mix.wav` (plus `voice.wav`, `score.wav`, `sfx.wav`)
- `gs://<BUCKET>/scifi/{job_id}/final_film.mp4`

Shots and the plan are uploaded as they are made. A production rerun of the same job reuses the cached plan and any cached shots, so a failure in shot 5 does not pay again for shots 1 to 4.

## Settings

| Variable | Default | |
|---|---|---|
| `SCIFI_FRAME` | `2.39:1` | or `16:9` |
| `SCIFI_RESOLUTION` | `1080p` | or `4k` (3840x2160) |
| `SCIFI_DURATION` | `30` | 30 to 60 in 5 s steps |
| `SCIFI_SEED` | `2049` | |
| `SCIFI_VOICE_FX` | `narrator` | or `comms` |
| `SCIFI_CAPTION_COLOR` | `cyan` | or `yellow` |
| `SCIFI_SCORE_PATH` | | optional OST file, looped to length |
| `TTS_VOICE` | `en-US-Neural2-D` | |
| `VEO_RESOLUTION` | `1080p` | Veo take resolution; 4K output is upscaled from it |

Cost ceilings per job: `MAX_VEO_CALLS` (18), `MAX_TTS_CALLS` (14), `MAX_GEMINI_CALLS` (6). The job stops before a call that would pass a ceiling.
