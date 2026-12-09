"""Render brand-safe typography, per-format shot crops, and the final cut."""
from __future__ import annotations

import math
import re
import subprocess
import unicodedata
from functools import lru_cache
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps

from vidgen.config import settings
from vidgen.utils.media import base, probe, run, volume_levels

from .brief import Assets, Brief
from .qa import footage_faults
from .storyboard import Shot
from .voice import FPS, Window, Word, loudness


@dataclass
class Picture:
    still: Path
    source: str
    video: Path | None = None
    reason: str = ""


def crop_box(size: tuple[int, int], target: tuple[int, int]) -> tuple[int, int, int, int]:
    width, height = size
    tw, th = target
    crop_width = min(width, round(height * tw / th))
    crop_height = min(height, round(width * th / tw))
    left, top = (width - crop_width) // 2, (height - crop_height) // 2
    return left, top, left + crop_width, top + crop_height


def safe_margins(size: tuple[int, int]) -> tuple[int, int, int, int]:
    w, h = size
    if h > w:
        return round(w * .085), round(h * .14), round(w * .18), round(h * .23)
    return round(w * .075), round(h * .09), round(w * .075), round(h * .12)


@lru_cache(maxsize=64)
def _script_font(char: str) -> str:
    try:
        result = subprocess.run(["fc-match", "-f", "%{file}", f":charset={ord(char):x}:weight=bold"],
                                capture_output=True, timeout=4, check=True, text=True)
        return result.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _font(size: int, text: str = ""):
    path = settings.PROMO_ASSETS / "fonts" / "Inter-Bold.otf"
    for char in text:
        if char.isalpha() and not unicodedata.name(char, "").startswith(("LATIN", "GREEK", "CYRILLIC")):
            if font := _script_font(char):
                path = font
            break
    return ImageFont.truetype(str(path), size)


def _wrap(text: str, font, width: int) -> list[str]:
    rows, current = [], ""
    for word in text.split():
        joined = f"{current} {word}" if current else word
        if font.getlength(joined) <= width:
            current = joined
            continue
        if current:
            rows.append(current)
        current = ""
        # URLs and long unbroken words must remain legible inside the safe width.
        for char in word:
            if current and font.getlength(current + char) > width:
                rows.append(current)
                current = ""
            current += char
    return [*rows, current] if current else rows


def _fit(text: str, width: int, height: int, desired: int):
    for points in range(desired, 9, -2):
        font = _font(points, text)
        rows = _wrap(text, font, width)
        step = round(points * 1.17)
        if step * len(rows) <= height and all(font.getlength(row) <= width for row in rows):
            return font, rows, step
    raise ValueError("text cannot fit in the requested safe area")


def _label(draw, text: str, xy, width: int, height: int, points: int, color, *, center=False) -> int:
    font, rows, step = _fit(text, width, height, points)
    anchor = "mt" if center else "lt"
    for index, row in enumerate(rows):
        draw.text((xy[0], xy[1] + step * index), row, font=font, fill=color, anchor=anchor)
    return step * len(rows)


def ink(color: str) -> str:
    srgb = [v / 255 for v in ImageColor.getrgb(color)]
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in srgb]
    brightness = sum(v * weight for v, weight in zip(linear, (.2126, .7152, .0722)))
    return "#08090d" if brightness >= .179 else "#ffffff"


def end_card(brief: Brief, assets: Assets, size: tuple[int, int], dest: Path) -> None:
    w, h = size
    left, top, right, bottom = safe_margins(size)
    width, height = w - left - right, h - top - bottom
    unit, center = min(w, h), left + width // 2
    palette = brief.brand_colors
    image = Image.new("RGBA", size, palette.primary)
    draw = ImageDraw.Draw(image)
    # The diagonal geometry frames the CTA while the type stays on a solid field.
    draw.polygon([(int(w*.76), 0), (w, 0), (w, h), (int(w*.91), h)], fill=palette.secondary)
    draw.polygon([(0, int(h*.90)), (int(w*.36), h), (0, h)], fill=palette.secondary)
    draw.rectangle((left, int(top*.83), left + round(unit*.047), int(top*.83)+max(4, unit//240)), fill=palette.accent)
    with Image.open(assets.logo) as source:
        logo = source.convert("RGBA")
        logo.thumbnail((round(width*.50), round(height*.21)), Image.Resampling.LANCZOS)
        tile_width = logo.width + round(unit*.08)
        tile_height = logo.height + round(unit*.045)
        y = top + round(height*.035)
        draw.rounded_rectangle((center - tile_width//2, y, center + tile_width//2, y + tile_height),
                               radius=unit//42, fill="white")
        image.alpha_composite(logo, (center - logo.width//2, y + (tile_height-logo.height)//2))
    draw = ImageDraw.Draw(image)
    _label(draw, brief.business_name, (center, top + round(height*.32)), width, round(height*.16),
           round(unit*.048), ink(palette.primary), center=True)
    y = top + round(height*.48)
    card_w = round(width*.90)
    card_h = round(height*.19)
    draw.rounded_rectangle((center-card_w//2, y, center+card_w//2, y+card_h),
                           radius=unit//50, fill=palette.accent)
    _label(draw, brief.cta_text, (center, y + round(card_h*.23)), round(card_w*.89), round(card_h*.65),
           round(unit*.052), ink(palette.accent), center=True)
    contact = "  •  ".join(filter(None, (brief.cta_url, brief.cta_phone)))
    _label(draw, contact, (center, top + round(height*.72)), width, round(height*.18),
           round(unit*.032), ink(palette.primary), center=True)
    image.convert("RGB").save(dest)


def headline_overlay(brief: Brief, assets: Assets, shot: Shot, size: tuple[int, int], dest: Path) -> None:
    w, h = size
    left, top, right, bottom = safe_margins(size)
    unit = min(w, h)
    width = w - left - right
    palette = brief.brand_colors
    image = Image.new("RGBA", size)
    draw = ImageDraw.Draw(image)
    edge = round(unit*.006)
    inside = round(unit*.024)
    y = max(top, h - bottom - round(unit*.27))
    max_width = width - 2*inside - edge
    font, rows, step = _fit(shot.headline, max_width, round(unit*.18),
                            round(unit * (.064 if shot.beat == "hook" else .049)))
    block_width = min(width, math.ceil(max(font.getlength(row) for row in rows)) + 2*inside + edge)
    block_height = step * len(rows) + round(inside * 1.55)
    draw.rounded_rectangle((left, y, left+block_width, y+block_height),
                           radius=round(unit*.015), fill=ImageColor.getrgb(palette.primary) + (248,))
    draw.rounded_rectangle((left, y+4, left+edge, y+block_height-4), radius=3, fill=palette.accent)
    for index, row in enumerate(rows):
        draw.text((left + inside + edge, y + round(inside*.66) + step*index), row,
                  font=font, fill=ink(palette.primary), anchor="lt")
    if shot.beat == "proof" and not brief.headlines and shot.headline.casefold() != brief.offer.casefold():
        only_offer = shot.headline == "See the offer"
        if only_offer:
            draw.rectangle((left, y, left + block_width, y + block_height), fill=(0, 0, 0, 0))
        offer_y = y if only_offer else y - round(unit * .12)
        offer_font, offer_rows, offer_step = _fit(brief.offer, max_width, round(unit*.095), round(unit*.032))
        offer_w = min(width, math.ceil(max(offer_font.getlength(row) for row in offer_rows)) + 2*inside)
        draw.rounded_rectangle((left, offer_y, left+offer_w, offer_y+offer_step*len(offer_rows)+inside),
                               radius=round(unit*.012), fill=palette.accent)
        for index, text in enumerate(offer_rows):
            draw.text((left+inside, offer_y+inside//2+offer_step*index), text,
                      font=offer_font, fill=ink(palette.accent), anchor="lt")
    image.save(dest)


def _ass_time(value: float) -> str:
    whole, ms = divmod(round(value * 100), 100)
    minutes, s = divmod(whole, 60)
    hours, m = divmod(minutes, 60)
    return f"{hours}:{m:02}:{s:02}.{ms:02}"


def _ass_text(text: str) -> str:
    return text.replace("\\", "＼").replace("{", "｛").replace("}", "｝").replace("\n", " ")


def write_ass(cues: list[Word], size: tuple[int, int], dest: Path) -> None:
    w, h = size
    l, _, r, bottom = safe_margins(size)
    points = round(min(w, h) * .049)
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}", "WrapStyle: 2",
        "ScaledBorderAndShadow: yes", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Caption,Inter,{points},&H00FFFFFF,&H00FFFFFF,&H15090909,&H85090909,"
        f"-1,0,0,0,100,100,0,0,3,9,0,2,{l},{r},{bottom},1",
        "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    last = 0.0
    for word in cues:
        if word.start < last - 1e-5 or word.end <= word.start:
            raise ValueError("caption times must increase without overlap")
        last = word.end
        safe_width = w - l - r - 32
        font, rows, _ = _fit(word.text, safe_width, points * 2, points)
        rendered = r"\N".join(_ass_text(row) for row in rows)
        center = (w + l - r) // 2
        lines.append(f"Dialogue: 0,{_ass_time(word.start)},{_ass_time(word.end)},Caption,,0,0,0,,"
                     f"{{\\pos({center},{h-bottom})\\fs{font.size}}}{rendered}")
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")


GRADE = "eq=contrast=1.025:saturation=0.97:gamma=1.014,noise=alls=2:allf=u"
ENCODE = ("-c:v", "libx264", "-threads", "3", "-pix_fmt", "yuv420p",
          "-color_primaries", "bt709", "-colorspace", "bt709", "-color_trc", "bt709")


def _crop_filter(size: tuple[int, int]) -> str:
    w, h = size
    return f"scale={w}:{h}:force_original_aspect_ratio=increase:force_divisible_by=2,crop={w}:{h},setsar=1"


def _still_input(src: Path, motion: str, size: tuple[int, int], frames: int, root: Path):
    w, h = size
    prepped = root / "framed.jpg"
    with Image.open(src) as raw:
        image = ImageOps.exif_transpose(raw).convert("RGB")
        image.crop(crop_box(image.size, size)).resize((w*2, h*2), Image.Resampling.LANCZOS).save(prepped, quality=96)
    t = f"on/{max(1,frames-1)}"
    if motion == "pull_back":
        zoom, x = f"1.13-0.12*{t}", "(iw-iw/zoom)/2"
    elif motion in ("pan_left", "pan_right"):
        travel = f"0.16+0.68*{t}" if motion == "pan_right" else f"0.84-0.68*{t}"
        zoom, x = "1.13", f"(iw-iw/zoom)*({travel})"
    else:
        zoom, x = f"1.008+0.12*{t}", "(iw-iw/zoom)/2"
    return ["-i", str(prepped)], f"zoompan=z='{zoom}':x='{x}':y='(ih-ih/zoom)/2':d={frames}:s={w}x{h}:fps={FPS},setsar=1"


def render_shot(picture: Picture, shot: Shot, window: Window, brief: Brief, assets: Assets,
                size: tuple[int, int], root: Path, dest: Path, *, emergency: bool = False) -> None:
    seconds = window.frames / FPS
    if shot.source == "end_card":
        card = root / "card.png"
        end_card(brief, assets, size, card)
        inputs, vf = ["-loop", "1", "-framerate", str(FPS), "-i", str(card)], "setsar=1"
        graph = f"[0:v]{vf},format=yuv420p[v]"
    else:
        overlay = root / "headline.png"
        headline_overlay(brief, assets, shot, size, overlay)
        if picture.video:
            info = probe(str(picture.video))
            speed = max(1.0, seconds / max(0.1, info["video_duration"]))
            inputs = ["-threads", "2", "-i", str(picture.video)]
            vf = f"setpts={speed:.6f}*(PTS-STARTPTS),fps={FPS},tpad=stop_mode=clone:stop_duration=0.15,{_crop_filter(size)}"
        else:
            inputs, vf = _still_input(picture.still, shot.motion, size, window.frames, root)
        inputs += ["-i", str(overlay)]
        anim = 0 if emergency else round(size[0] * .036)
        graph = (f"[0:v]{vf},{GRADE}[bg];"
                 f"[bg][1:v]overlay=x='{anim}*max(0,1-t/0.20)':y=0,"
                 "format=yuv420p[v]")
    preset = "fast" if settings.is_production else "ultrafast"
    run(base(*inputs, "-filter_complex_threads", "2", "-filter_complex", graph, "-map", "[v]", "-an",
             "-frames:v", str(window.frames), *ENCODE, "-preset", preset, "-crf", "18", str(dest)))
    measured = probe(str(dest))["video_duration"]
    if abs(measured - seconds) > .055:
        raise ValueError(f"shot has duration {measured:.3f}s, expected {seconds:.3f}s")


def master(paths: list[Path], mix: Path, cues: list[Word], size: tuple[int, int],
           seconds: int, root: Path, dest: Path) -> list[str]:
    ass = root / "captions.ass"
    write_ass(cues, size, ass)
    listing = root / "concat.txt"
    listing.write_text("\n".join(f"file {p.name}" for p in paths), encoding="utf-8")

    def escape_filter(path: Path) -> str:
        # Escape the filter option parser and the outer filter graph separately.
        first = re.sub(r"([\\':])", r"\\\1", str(path))
        return re.sub(r"([\\'\[\],;])", r"\\\1", first)

    vf = f"ass=filename={escape_filter(ass)}:fontsdir={escape_filter(settings.PROMO_ASSETS / 'fonts')}"
    run(base("-f", "concat", "-safe", "1", "-i", str(listing), "-i", str(mix),
             "-filter_threads", "2", "-vf", vf, "-map", "0:v:0", "-map", "1:a:0",
             "-t", str(seconds), *ENCODE, "-preset", "fast" if settings.is_production else "ultrafast",
             "-crf", "18", "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", str(dest)))
    info = probe(str(dest))
    faults = [fault for fault in footage_faults(dest, final=True) if fault != "frozen footage"]
    if (info["width"], info["height"]) != size or info["sar"] != "1:1" or abs(info["fps"] - FPS) > .01:
        faults.append("incorrect output dimensions, pixel aspect or frame rate")
    if not info["has_audio"] or max(abs(info["video_duration"] - seconds), abs(info["audio_duration"] - seconds)) > .10:
        faults.append("audio/video duration mismatch")
    if abs(info["audio_start"] - info["video_start"]) > .05:
        faults.append("audio/video start timestamps differ")
    if cues[-1].end > info["audio_duration"] + .02:
        faults.append("captions run past the end of the audio")
    mean, peak = volume_levels(str(dest))
    stats = loudness(dest)
    if mean < -42 or peak > -.8 or float(stats["input_tp"]) >= -1:
        faults.append("audio is too quiet or clips the peak limit")
    if abs(float(stats["input_i"]) + 14) > 1:
        faults.append(f"measured loudness is {stats['input_i']} LUFS")
    return faults
