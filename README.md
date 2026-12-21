# VidGen - Autonomous Cinematic Video Generation

**One application. Exceptional cinema.**

VidGen plans films from natural-language briefs and can run the production pipeline offline using simulated footage, local audio and FFmpeg. Live production uses Google Cloud services and requires separate authorization.

## Usage

Start with a fresh output directory for each example.

```bash
# Write a plan and cost estimate without generating footage
python -m vidgen "A potter shapes a cup at dawn." --duration 15 --plan-only --out out/clay-plan

# Exercise the full edit, narration, mix and delivery checks offline
python -m vidgen "A potter shapes a cup at dawn." --duration 15 --simulation \
  --voiceover --stems --burn-captions --square --out out/clay-draft

# Inspect the saved production or resume from its journal
python -m vidgen --inspect --out out/clay-draft
python -m vidgen --resume --simulation --out out/clay-draft
```

The default mode is simulation. Most simulation briefs produce moving calibration bars. A simulation can reach `REVIEW_DRAFT`. Only a live production can reach `ACCEPTED`. Use a separate directory for any explicitly authorized live run.

Check `production_report.json` for status, attempts and spending. `quality_report.json` records decoded AAC checks and the levels measured in each export. The delivery targets are −14 ± 1 LUFS and true peak below −1 dBTP. A verified `finish/mix.m4a` and requested WAV stems are checkpointed before picture assembly. See [soundtrack verification and recovery](docs/decisions/002-soundtrack.md).

Live narration requires current project evidence for the exact configured voice and a sufficient registered rate. Optional music uses the bundled CC0 library when no eligible score model is configured. VidGen saves provider responses separately in `audio/` and verifies the PCM WAVs before mixing. On a blocked resume, check `audio_operations` in the production report. Preserve the allowance and source files if a submission is uncertain. See [speech and score recovery](docs/decisions/003-audio-sources.md).

## Cinematic quality benchmark

Adapt the visual language to the subject and the audience. For theatrical trailers, the original benchmark emphasizes grounded realism, large-format composition, environmental scale, intimate emotion, motivated camera movement, spatial continuity, cross-cutting, dynamic sound and a clear emotional payoff. Evaluate those choices on the actual film.

## Architecture

**ONE unified cinematic application:**

```
vidgen/
├── cinematic/           # Cinematic filmmaking application
│   ├── pipeline.py      # Main production orchestrator
│   ├── intelligence/    # AI creative intelligence
│   │   ├── models.py    # BrandProfile, Concepts, etc.
│   │   └── roles.py     # Director, Cinematographer roles
│   ├── schema.py        # Data contracts
│   ├── media.py         # Video/audio processing
│   └── cli.py           # Command interface
├── providers/           # Google Cloud integration
│   ├── video.py         # Veo video generation
│   └── storage.py       # GCS storage
├── utils/               # Media utilities
├── config.py            # Settings
└── cli.py               # Unified CLI wrapper

NO separate promo, ads, or scifi applications.
NO archived legacy code.
```

## Requirements

- Python 3.11+
- FFmpeg and ffprobe, with libass support for burned captions
- eSpeak or eSpeak NG for offline narration
- Google Cloud project, storage, configured model access and spending authorization for live mode only

## Configuration

Offline simulations need no cloud credentials. For live configuration, start with these settings in `.env`. They do not authorize spending.

```bash
GOOGLE_CLOUD_PROJECT=your-project-id
GCS_BUCKET=your-bucket
CINEMATIC_GEMINI_TIMEOUT_SECONDS=600
```

The cinematic Gemini request timeout defaults to 600 seconds. A timeout does not prove a provider request was unaccepted; its reserved exposure remains recorded for reconciliation.

## Development

```bash
# Install dependencies
pip install -r requirements.txt

# Run tests
pytest

# Generate a film
python -m vidgen "Your creative prompt" --simulation --out out/example
```

## Constitutional Requirements

See `AGENTS.md` for the complete project constitution and requirements.

## License

Proprietary
