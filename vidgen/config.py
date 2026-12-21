import os
from pathlib import Path
from dotenv import load_dotenv
from vidgen.model_registry import MODELS, PLANNING, ModelRegistry

load_dotenv(override=False)  # Never override real deployment env vars (e.g. Cloud Run)


# Output canvases are always 16:9. 2.39:1 is a letterbox inside that canvas.
RESOLUTIONS = {"1080p": (1920, 1080), "4k": (3840, 2160)}
FRAMES = ("16:9", "2.39:1")


class Settings:
    FILM_MODE = os.getenv("FILM_MODE", "simulation")
    ALLOW_REAL_GENERATION = os.getenv("ALLOW_REAL_GENERATION", "false").lower() == "true"

    GOOGLE_CLOUD_PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "")
    GOOGLE_CLOUD_LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    GCS_BUCKET = os.getenv("GCS_BUCKET", "vidgen-ag")

    GEMINI_MODEL = os.getenv("GEMINI_MODEL") or os.getenv("DIRECTOR_MODEL", ModelRegistry.resolve_model("reasoning"))
    VEO_MODEL = os.getenv("VEO_MODEL", PLANNING["reference_video"])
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
    VEO_VALID_DURATIONS = tuple(MODELS[PLANNING["reference_video"]]["constraints"]["durations"])
    VEO_TIMEOUT_SECONDS = int(os.getenv("VEO_TIMEOUT_SECONDS", "1800"))

    FPS = 24

    # Up to twelve takes for a 60 s film, plus reshoots. Plan, fix, critic,
    # regen, and two vision passes share the Gemini ceiling.
    MAX_VEO_CALLS = int(os.getenv("MAX_VEO_CALLS", "18"))
    MAX_TTS_CALLS = int(os.getenv("MAX_TTS_CALLS", "14"))
    MAX_GEMINI_CALLS = int(os.getenv("MAX_GEMINI_CALLS", "12"))
    MAX_VEO_CLIPS = int(os.getenv("MAX_VEO_CLIPS", "8"))
    MAX_IMAGE_CALLS = int(os.getenv("MAX_IMAGE_CALLS", "16"))
    TENANT_ID = os.getenv("VIDGEN_TENANT_ID", "local")
    OWNER_RUN_ID = os.getenv("VIDGEN_OWNER_RUN_ID", "")
    OWNER_BUDGET_USD = os.getenv("VIDGEN_OWNER_BUDGET_USD", "")
    JOB_BUDGET_USD = os.getenv("JOB_BUDGET_USD", "15")
    # Cinematic mode has its own hard cap. It does not change the promo/ads default above.
    CINEMATIC_JOB_BUDGET_USD = os.getenv("CINEMATIC_JOB_BUDGET_USD", "300")
    CINEMATIC_IMAGE_MODEL = os.getenv("CINEMATIC_IMAGE_MODEL", "")
    CINEMATIC_IMAGE_SIZE = os.getenv("CINEMATIC_IMAGE_SIZE", "2K")
    CINEMATIC_VEO_RESOLUTION = os.getenv("CINEMATIC_VEO_RESOLUTION", "1080p")
    CINEMATIC_VEO_COMPRESSION = os.getenv("CINEMATIC_VEO_COMPRESSION", "LOSSLESS")
    CINEMATIC_GEMINI_TIMEOUT_SECONDS = int(os.getenv("CINEMATIC_GEMINI_TIMEOUT_SECONDS", "600"))
    CINEMATIC_MUSIC_MODEL = os.getenv("CINEMATIC_MUSIC_MODEL", "")
    CINEMATIC_UPSCALE_MODEL = os.getenv("CINEMATIC_UPSCALE_MODEL", "")
    CINEMATIC_MAX_VEO_CLIPS = int(os.getenv("CINEMATIC_MAX_VEO_CLIPS", "128"))
    CINEMATIC_MAX_IMAGE_CALLS = int(os.getenv("CINEMATIC_MAX_IMAGE_CALLS", "160"))
    CINEMATIC_MAX_GEMINI_CALLS = int(os.getenv("CINEMATIC_MAX_GEMINI_CALLS", "40"))
    CINEMATIC_IMAGE_GAP_SECONDS = float(os.getenv("CINEMATIC_IMAGE_GAP_SECONDS", "32"))
    CINEMATIC_LYRIA_USD = os.getenv("CINEMATIC_LYRIA_USD", PLANNING["score"])
    CINEMATIC_UPSCALE_USD = os.getenv("CINEMATIC_UPSCALE_USD", "0.15")
    # Defaults checked against the official lifecycle table in docs/autonomous.md.
    PROMO_GEMINI_MODEL = os.getenv("GEMINI_MODEL", ModelRegistry.resolve_model("reasoning"))
    PROMO_GEMINI_LOCATION = os.getenv("PROMO_GEMINI_LOCATION", "global")
    PROMO_IMAGE_MODEL = os.getenv("PROMO_IMAGE_MODEL", ModelRegistry.resolve_model("image_generation"))
    PROMO_VEO_MODEL = os.getenv("PROMO_VEO_MODEL") or os.getenv("VEO_MODEL", PLANNING["reference_video"])
    # PROMO_GEMINI_TTS_MODEL is not used for generation; Cloud TTS uses the google-cloud-texttospeech SDK.
    PROMO_GEMINI_TTS_MODEL = os.getenv("PROMO_GEMINI_TTS_MODEL", "")
    PROMO_CHIRP_VOICE = os.getenv("PROMO_CHIRP_VOICE", "")
    PROMO_VOICE_OPTIONS = tuple(
        v.strip() for v in os.getenv(
            "PROMO_VOICE_OPTIONS",
            "Chirp3-HD-Aoede,Chirp3-HD-Fenrir,Chirp3-HD-Kore",
        ).split(",") if v.strip()
    )
    PROMO_STYLE_DIRECTION = os.getenv(
        "PROMO_STYLE_DIRECTION",
        "Speak naturally and conversationally with subtle breath pauses, grounded warmth, and zero announcer cliché.",
    )
    PROMO_TIMED_VOICE = os.getenv("PROMO_TIMED_VOICE", "")
    PROMO_VEO_TIMEOUT_SECONDS = int(os.getenv("PROMO_VEO_TIMEOUT_SECONDS", "360"))
    PROMO_QA_THRESHOLD = float(os.getenv("PROMO_QA_THRESHOLD", "3.5"))
    PROMO_ASSETS = Path(__file__).resolve().parents[1] / "assets"
    PROMO_GEMINI_MAX_USD = os.getenv("PROMO_GEMINI_MAX_USD", PLANNING["reasoning"])
    PROMO_IMAGE_USD = os.getenv("PROMO_IMAGE_USD", PLANNING["image"])
    PROMO_VEO_USD_PER_SECOND = os.getenv("PROMO_VEO_USD_PER_SECOND", PLANNING["veo_second"])
    PROMO_TTS_USD_PER_CHAR = os.getenv("PROMO_TTS_USD_PER_CHAR", PLANNING["tts_char"])
    VIDGEN_API_KEY = os.getenv("VIDGEN_API_KEY", "")
    VIDGEN_RATE_LIMIT = int(os.getenv("VIDGEN_RATE_LIMIT", "4"))
    PROMO_WORKER_JOB = os.getenv("PROMO_WORKER_JOB", "")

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


settings = Settings()
settings.VIDGEN_WORK_ROOT.mkdir(parents=True, exist_ok=True)
