"""Validate the brief and turn caller-supplied assets into trusted local media."""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from PIL import Image, ImageFilter, ImageOps, ImageStat
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from vidgen.config import settings
from vidgen.utils.media import base, probe, run

Aspect = Literal["9:16", "16:9", "1:1"]
CANVASES = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080)}
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
_IMAGE_MAX = 8 * 1024 * 1024
_VIDEO_MAX = 40 * 1024 * 1024
_DATA_URI = re.compile(r"data:(?:image/(?:png|jpeg|webp)|video/(?:mp4|quicktime|webm));base64,")


class BriefError(ValueError):
    """An input needs to be corrected before generation."""


class BrandColors(BaseModel):
    model_config = ConfigDict(extra="forbid")
    primary: Color
    secondary: Color
    accent: Color


class Brief(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    story: str = ""
    business_name: Annotated[Text, Field(max_length=64)] = ""
    product_or_service: Annotated[Text, Field(max_length=100)] = ""
    offer: Text = ""
    target_audience: Text = ""
    tone: Annotated[Text, Field(max_length=48)] = ""
    cta_text: Annotated[Text, Field(max_length=50)] = ""
    cta_url: Annotated[Text, Field(max_length=96)] | None = None
    cta_phone: Annotated[Text, Field(max_length=32)] | None = None
    brand_colors: BrandColors | None = None
    logo: str = ""
    images: list[str] = Field(default_factory=list, max_length=8)
    clips: list[str] = Field(default_factory=list, max_length=8)
    language: str = Field(default="en-US", pattern=r"^[a-z]{2,3}-[A-Z]{2}$")
    aspect_ratios: list[Aspect] = Field(default_factory=lambda: ["9:16"], min_length=1, max_length=3)
    duration: Literal[15, 30] = 15
    autonomous: bool = False
    simulation: bool = False
    stop_for_approval: bool = False
    camera_style: str = Field(default="", max_length=160)
    concept_id: int | None = Field(default=None, ge=1, le=3)
    budget_usd: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    clip_actions: list[str] = Field(default_factory=list, max_length=8)
    voiceover_mode: Literal["auto", "voice", "music_only"] = "auto"
    voice_choice: int = Field(default=1, ge=1, le=3)
    voice_style: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = (
        "Warm, conversational, natural pace with brief pauses; never announcer-like."
    )
    voiceover_lines: list[Text] | None = Field(default=None, min_length=1, max_length=24)
    headlines: list[Annotated[Text, Field(max_length=80)]] | None = Field(default=None, min_length=1, max_length=24)

    @field_validator("offer", "business_name", "product_or_service", "cta_text", "target_audience", "tone")
    @classmethod
    def single_line(cls, value: str) -> str:
        if value and len(value.splitlines()) > 1:
            raise ValueError("must be a single line")
        return value

    @field_validator("cta_url")
    @classmethod
    def web_url(cls, value: str | None) -> str | None:
        if value is not None:
            parsed = urlsplit(value)
            if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or re.search(r"\s", value):
                raise ValueError("use a complete http(s) URL")
        return value

    @field_validator("cta_phone")
    @classmethod
    def phone(cls, value: str | None) -> str | None:
        if value is not None and (not re.fullmatch(r"[+0-9(). -]+", value) or not 7 <= sum(c.isdigit() for c in value) <= 15):
            raise ValueError("use a phone number with 7–15 digits")
        return value

    @field_validator("aspect_ratios")
    @classmethod
    def unique_ratios(cls, value: list[Aspect]) -> list[Aspect]:
        if len(set(value)) != len(value):
            raise ValueError("aspect ratios must be unique")
        return value

    @field_validator("headlines")
    @classmethod
    def compact_headlines(cls, value: list[str] | None):
        if value and any(len(line.split()) > 6 or len(line.splitlines()) != 1 for line in value):
            raise ValueError("each headline must fit on one line and use at most six words")
        return value

    def model_post_init(self, context) -> None:
        if self.clip_actions and (len(self.clip_actions) != len(self.clips)
                                  or any(not line.strip() or len(line) > 200 for line in self.clip_actions)):
            raise ValueError("provide one short action per supplied clip")
    @property
    def uses_voiceover(self) -> bool:
        """15s ads default to music + kinetic text; 30s ads default to voiceover."""
        if self.voiceover_mode == "music_only":
            return False
        if self.voiceover_mode == "voice":
            return True
        return self.duration >= 30


@dataclass(frozen=True)
class Assets:
    logo: Path | None
    images: tuple[Path, ...]
    clips: tuple[Path, ...]
    posters: tuple[Path, ...]
    digest: str


def api_asset_reference(value: str) -> bool:
    match = _DATA_URI.match(value)
    if match:
        return len(value) <= (_VIDEO_MAX * 4 // 3) + 150
    prefix = f"gs://{settings.GCS_BUCKET}/inputs/"
    # Allow regular object names beneath the configured bucket and prefix only.
    if not value.startswith(prefix):
        return False
    parts = value.removeprefix(prefix).split("/")
    return all(part not in (".", "..") and re.fullmatch(r"[\w.-]+", part) for part in parts)


def _materialize(value: str, dest: Path, base_dir: Path | None, storage, limit: int) -> None:
    match = _DATA_URI.match(value)
    if match:
        encoded = value[match.end():]
        if len(encoded) > (limit + 2) // 3 * 4:
            raise BriefError("asset exceeds its byte limit")
        try:
            dest.write_bytes(base64.b64decode(encoded, validate=True))
        except (ValueError, binascii.Error) as exc:
            raise BriefError("invalid base64 media") from exc
    elif value.startswith("gs://"):
        if not api_asset_reference(value) or storage is None:
            raise BriefError("use an asset under gs://<configured-bucket>/inputs/")
        storage.download(value, str(dest), max_bytes=limit)
    else:
        if base_dir is None:
            raise BriefError("use a data URL or a configured GCS input URI")
        source = base_dir / value
        if not source.is_file():
            raise BriefError(f"media file does not exist ({value})")
        if source.stat().st_size > limit:
            raise BriefError("asset exceeds its byte limit")
        shutil.copyfile(source, dest)
    if not 0 < dest.stat().st_size <= limit:
        raise BriefError("asset is empty or exceeds its byte limit")


def image_quality(image: Image.Image) -> str | None:
    if min(image.size) < 480 or max(image.size) < 720:
        return "too small (short edge ≥480 px and long edge ≥720 px required)"
    gray = image.copy()
    gray.thumbnail((640, 640))
    gray = gray.convert("L")
    edges = gray.filter(ImageFilter.Kernel((3, 3), (0, 1, 0, 1, -4, 1, 0, 1, 0), scale=1, offset=128))
    edges = edges.crop((2, 2, edges.width - 2, edges.height - 2))
    if ImageStat.Stat(edges).var[0] < 12:
        return "too blurry or flat to use. Supply a sharp, well-lit original"
    return None


def normalize_image(source: Path, dest: Path, *, logo: bool = False) -> None:
    with Image.open(source) as file:
        if file.width * file.height > 40_000_000:
            raise BriefError("image exceeds 40 megapixels")
        image = ImageOps.exif_transpose(file)
        if logo:
            image = image.convert("RGBA")
            if min(image.size) < 48 or max(image.size) < 96 or image.getchannel("A").getbbox() is None:
                raise BriefError("logo must be visible and at least 48 × 96 pixels (either orientation)")
            image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            image.save(dest)
            return
        image = image.convert("RGB")
        if fault := image_quality(image):
            raise BriefError(fault)
        image.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
        image.save(dest, quality=94, subsampling=0)


def prepare_assets(brief: Brief, root: Path, base_dir: Path | None, storage=None) -> Assets:
    raw = root / "input.download"
    logo = root / "logo.png"
    digest = hashlib.sha256()

    def prepare(value: str, name: str, kind: str):
        if not value:
            return None
        dest = root / name
        try:
            _materialize(value, raw, base_dir, storage, _VIDEO_MAX if kind == "clip" else _IMAGE_MAX)
            with raw.open("rb") as media:
                for chunk in iter(lambda: media.read(1024 * 1024), b""):
                    digest.update(chunk)
            digest.update(b"\0" + name.encode() + b"\0")
            if kind == "clip":
                with raw.open("rb") as media:
                    header = media.read(16)
                if header[4:8] not in (b"ftyp", b"moov", b"mdat", b"wide") and not header.startswith(b"\x1a\x45\xdf\xa3"):
                    raise BriefError("use a self-contained MP4, MOV, or WebM video")
                raw.replace(dest)
                info = probe(str(dest))
                if min(info["width"], info["height"]) < 480 or max(info["width"], info["height"]) < 720 or info["duration"] < 1:
                    raise BriefError("video must be at least 1 second and at least 480 × 720 px (either orientation)")
            else:
                normalize_image(raw, dest, logo=kind == "logo")
        except (OSError, ValueError, RuntimeError) as exc:
            raise BriefError(f"{name}: {exc}") from exc
        return dest

    logo_path = prepare(brief.logo, logo.name, "logo")
    images = tuple(p for p in (prepare(value, f"image-{i}.jpg", "photo") for i, value in enumerate(brief.images, 1)) if p)
    clips = tuple(p for p in (prepare(value, f"clip-{i}.mp4", "clip") for i, value in enumerate(brief.clips, 1)) if p)
    posters = []
    for i, clip in enumerate(clips, 1):
        poster = root / f"poster-{i}.jpg"
        try:
            run(base("-ss", "0.4", "-i", str(clip), "-frames:v", "1", "-threads", "1", str(poster)))
            with Image.open(poster) as frame:
                if fault := image_quality(frame.convert("RGB")):
                    raise BriefError(fault)
        except (OSError, ValueError, RuntimeError) as exc:
            raise BriefError(f"{clip.name}: cannot use opening footage ({exc})") from exc
        posters.append(poster)
    return Assets(logo_path, images, clips, tuple(posters), digest.hexdigest())
