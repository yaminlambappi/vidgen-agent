# VidGen - Autonomous Cinematic Video Generation

**One application. Exceptional cinema.**

VidGen generates original, high-quality cinematic videos from any natural-language prompt using Google Cloud AI services exclusively.

## Cinematic Quality Benchmark

The artistic benchmark is the cinematic language of Christopher Nolan's theatrical trailers:
- Grounded realism and physical authenticity
- Large-format cinematic composition
- Monumental environmental scale contrasted with intimate emotion
- Sophisticated visual storytelling and motivated camera movement  
- Naturalistic and dramatic lighting with spatial continuity
- Intelligent cross-cutting and escalating tension
- Purposeful silence and dynamic sound architecture
- Memorable visual imagery and emotional payoff

Applied dynamically and appropriately to any subject without copying existing films.

## Usage

```bash
# Simple story-only mode
python -m vidgen "Create a cinematic video about..."

# With options
python -m vidgen --story "Any creative prompt" \
  --duration 30 \
  --budget-usd 25 \
  --out out/my_film

# Simulation mode (no paid generation)
python -m vidgen "Test prompt" --simulation
```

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

- Python 3.10+
- Google Cloud Project with Vertex AI enabled
- FFmpeg for media processing

## Configuration

Create `.env`:

```bash
GOOGLE_CLOUD_PROJECT=your-project-id
GCS_BUCKET=your-bucket
```

## Development

```bash
# Install dependencies
pip install -r requirements.txt

# Run tests
pytest

# Generate a film
python -m vidgen "Your creative prompt" --simulation
```

## Constitutional Requirements

See `AGENTS.md` for the complete project constitution and requirements.

## License

Proprietary
