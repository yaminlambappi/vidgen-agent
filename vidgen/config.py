import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(override=False)  # Never override real deployment env vars (e.g. Cloud Run)

try:
    from google.auth import default as _gauth
except Exception:
    _gauth = None

# Output canvases are always 16:9. 2.39:1 is a letterbox inside that canvas.
RESOLUTIONS = {"1080p": (1920, 1080), "4k": (3840, 2160)}
FRAMES = ("16:9", "2.39:1")


class Settings:
    FILM_MODE = os.getenv("FILM_MODE", "simulation")
    ALLOW_REAL_GENERATION = os.getenv("ALLOW_REAL_GENERATION", "false").lower() == "true"

    GOOGLE_CLOUD_PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "")
    GOOGLE_CLOUD_LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    GCS_BUCKET = os.getenv("GCS_BUCKET", "vidgen-media-assets")

    GEMINI_MODEL = os.getenv("GEMINI_MODEL") or os.getenv("DIRECTOR_MODEL", "gemini-2.5-flash")
    VEO_MODEL = os.getenv("VEO_MODEL", "veo-3.1-generate-001")
    VEO_RESOLUTION = os.getenv("VEO_RESOLUTION", "1080p")

    # One seed drives Gemini, Veo, and every procedural sound. Change it for a new take.
    SCIFI_SEED = int(os.getenv("SCIFI_SEED", "2049"))
    SCIFI_DURATION = int(os.getenv("SCIFI_DURATION", "30"))
    SCIFI_FRAME = os.getenv("SCIFI_FRAME", "2.39:1")
    SCIFI_RESOLUTION = os.getenv("SCIFI_RESOLUTION", "1080p").lower()
    SCIFI_VOICE_FX = os.getenv("SCIFI_VOICE_FX", "narrator")  # narrator | comms
    SCIFI_CAPTION_COLOR = os.getenv("SCIFI_CAPTION_COLOR", "cyan")  # cyan | yellow
    SCIFI_SCORE_PATH = os.getenv("SCIFI_SCORE_PATH", "")
    SCIFI_X264_PRESET = os.getenv("SCIFI_X264_PRESET", "slow")
    SCIFI_X264_CRF = int(os.getenv("SCIFI_X264_CRF", "16"))

    TTS_VOICE = os.getenv("TTS_VOICE", "en-US-Neural2-D")
    TTS_LANGUAGE = os.getenv("TTS_LANGUAGE", "en-US")
    TTS_SPEAKING_RATE = float(os.getenv("TTS_SPEAKING_RATE", "0.88"))
    TTS_PITCH = float(os.getenv("TTS_PITCH", "-4.0"))

    VIDGEN_WORK_ROOT = Path(os.getenv("VIDGEN_WORK_ROOT", "/tmp/vidgen"))

    # Veo 3.1 text-to-video accepts only these lengths. A 5 s shot is a 6 s take
    # trimmed from the first frame; a 10 s shot is an 8 s take retimed to 10 s.
    VEO_VALID_DURATIONS = (4, 6, 8)
    VEO_TIMEOUT_SECONDS = int(os.getenv("VEO_TIMEOUT_SECONDS", "1800"))

    FPS = 24

    # Up to twelve takes for a 60 s film, plus reshoots. Plan, fix, critic,
    # regen, and two vision passes share the Gemini ceiling.
    MAX_VEO_CALLS = int(os.getenv("MAX_VEO_CALLS", "18"))
    MAX_TTS_CALLS = int(os.getenv("MAX_TTS_CALLS", "14"))
    MAX_GEMINI_CALLS = int(os.getenv("MAX_GEMINI_CALLS", "6"))

    VIDGEN_MAX_RETRIES = int(os.getenv("VIDGEN_MAX_RETRIES", "5"))
    VIDGEN_INITIAL_BACKOFF_SECONDS = float(os.getenv("VIDGEN_INITIAL_BACKOFF_SECONDS", "2.0"))
    VIDGEN_MAX_BACKOFF_SECONDS = float(os.getenv("VIDGEN_MAX_BACKOFF_SECONDS", "60.0"))
    VIDGEN_RETRY_JITTER = float(os.getenv("VIDGEN_RETRY_JITTER", "1.0"))

    @property
    def is_production(self) -> bool:
        return self.FILM_MODE == "production" and self.ALLOW_REAL_GENERATION

    @property
    def WIDTH(self) -> int:
        return RESOLUTIONS[self._resolution()][0]

    @property
    def HEIGHT(self) -> int:
        return RESOLUTIONS[self._resolution()][1]

    @property
    def PICTURE_HEIGHT(self) -> int:
        """Height of the active picture inside the 16:9 canvas."""
        if self._frame() == "16:9":
            return self.HEIGHT
        return int(round(self.WIDTH / 2.39 / 2)) * 2

    def _resolution(self) -> str:
        if self.SCIFI_RESOLUTION not in RESOLUTIONS:
            raise ValueError(f"SCIFI_RESOLUTION must be one of {sorted(RESOLUTIONS)}")
        return self.SCIFI_RESOLUTION

    def _frame(self) -> str:
        if self.SCIFI_FRAME not in FRAMES:
            raise ValueError(f"SCIFI_FRAME must be one of {FRAMES}")
        return self.SCIFI_FRAME

    def __init__(self):
        if not self.GOOGLE_CLOUD_PROJECT and _gauth:
            try:
                _, proj = _gauth()
                if proj:
                    self.GOOGLE_CLOUD_PROJECT = proj
            except Exception:
                pass


settings = Settings()
settings.VIDGEN_WORK_ROOT.mkdir(parents=True, exist_ok=True)
