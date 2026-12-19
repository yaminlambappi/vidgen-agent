"""Render brand-safe single-layer typography, dynamic shot edits, animatic preview, and final master."""
from __future__ import annotations

import math
import re
import subprocess
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps

from vidgen.config import settings
from vidgen.utils.media import base, probe, run, volume_levels

from .brief import Assets, Brief
from .qa import motion_quality_check
from .storyboard import MAX_KEN_BURNS_ACCENT_SECONDS, Shot
from .voice import FPS, Window, Word, loudness


@dataclass
class Picture:
    still: Path
    source: str  # "client_video" | "image_to_video" | "fallback" | "ken_burns_accent" | "end_card"
    video: Path | None = None
    reason: str = ""
    crop_variant: int = 0


def crop_box(size: tuple[int, int], target: tuple[int, int], *, variant: int = 0, zoom: float = 1.0) -> tuple[int, int, int, int]:
    """Aspect-preserving crop with optional punch-in zoom and framing variant (for match cuts / fallback crops)."""
    width, height = size
    tw, th = target
    base_w = min(width, round(height * tw / th))
    base_h = min(height, round(width * th / tw))
    z = max(1.0, min(1.5, zoom))
    crop_w = max(64, round(base_w / z))
    crop_h = max(64, round(base_h / z))
    slack_x = max(0, width - crop_w)
    slack_y = max(0, height - crop_h)
    # Variant 0 = centered; variants 1..5 shift framing cleanly for match cuts & fallback crops.
    offsets = (
        (0.50, 0.50),
        (0.28, 0.35),
        (0.72, 0.38),
        (0.32, 0.65),
        (0.68, 0.62),
        (0.50, 0.25),
    )
    ox, oy = offsets[variant % len(offsets)]
    left = round(slack_x * ox)
    top = round(slack_y * oy)
    return left, top, left + crop_w, top + crop_h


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
    """Brand-safe end card: logo + CTA + contact. Never repeats the brand name as separate text."""
    w, h = size
    left, top, right, bottom = safe_margins(size)
    width, height = w - left - right, h - top - bottom
    unit, center = min(w, h), left + width // 2
    palette = brief.brand_colors if brief.brand_colors else None
    primary_color = palette.primary if palette else "#0a1628"
    secondary_color = palette.secondary if palette else "#1a4a8a"
    accent_color = palette.accent if palette else "#00d4ff"
    
    class FakePalette:
        primary = primary_color
        secondary = secondary_color
        accent = accent_color
    palette = FakePalette()

    image = Image.new("RGBA", size, palette.primary)
    draw = ImageDraw.Draw(image)
    draw.polygon([(int(w * .74), 0), (w, 0), (w, h), (int(w * .90), h)], fill=palette.secondary)
    draw.polygon([(0, int(h * .88)), (int(w * .38), h), (0, h)], fill=palette.secondary)
    draw.rectangle((left, int(top * .83), left + round(unit * .06), int(top * .83) + max(4, unit // 220)),
                   fill=palette.accent)
    if assets.logo:
        with Image.open(assets.logo) as source:
            logo = source.convert("RGBA")
            logo.thumbnail((round(width * .56), round(height * .24)), Image.Resampling.LANCZOS)
            tile_width = logo.width + round(unit * .09)
            tile_height = logo.height + round(unit * .05)
            y = top + round(height * .12)
            draw.rounded_rectangle((center - tile_width // 2, y, center + tile_width // 2, y + tile_height),
                                   radius=unit // 40, fill="white")
            image.alpha_composite(logo, (center - logo.width // 2, y + (tile_height - logo.height) // 2))
    else:
        y = top + round(height * .12)
        font_logo = ImageFont.truetype(str(settings.PROMO_ASSETS / "fonts" / "Inter-Bold.otf"), round(unit * .08))
        bbox = draw.textbbox((0, 0), brief.business_name, font=font_logo)
        tile_width = bbox[2] - bbox[0] + round(unit * .09)
        tile_height = bbox[3] - bbox[1] + round(unit * .05)
        draw.rounded_rectangle((center - tile_width // 2, y, center + tile_width // 2, y + tile_height),
                               radius=unit // 40, fill="white")
        draw.text((center - (bbox[2] - bbox[0]) // 2, y + round(unit * .025)), brief.business_name, fill=palette.primary, font=font_logo)
    
    draw = ImageDraw.Draw(image)
    y = top + round(height * .46)
    card_w = round(width * .90)
    card_h = round(height * .19)
    draw.rounded_rectangle((center - card_w // 2, y, center + card_w // 2, y + card_h),
                           radius=unit // 50, fill=palette.accent)
    _label(draw, brief.cta_text, (center, y + round(card_h * .23)), round(card_w * .89), round(card_h * .65),
           round(unit * .054), ink(palette.accent), center=True)
    _label(draw, brief.cta_url or brief.cta_phone or "", (center, y + round(card_h * .75)), round(card_w * .70), round(card_h * .40),
           round(unit * .036), ink(palette.accent), center=True)
    if not dest.parent.is_dir():
        dest.parent.mkdir(parents=True)
    image.convert("RGB").save(dest, quality=92, subsampling=1)

def headline_overlay(brief: Brief, shot: Shot, size: tuple[int, int], dest: Path) -> None:
    w, h = size
    left, top, right, bottom = safe_margins(size)
    unit = min(w, h)
    width = w - left - right
    palette = brief.brand_colors if brief.brand_colors else None
    primary_color = palette.primary if palette else "#0a1628"
    accent_color = palette.accent if palette else "#00d4ff"
    class FakePalette:
        primary = primary_color
        accent = accent_color
    palette = FakePalette()
    image = Image.new("RGBA", size)
    draw = ImageDraw.Draw(image)
    edge = round(unit * .007)
    inside = round(unit * .026)
    y = max(top, h - bottom - round(unit * .25))
    max_width = width - 2 * inside - edge
    font, rows, step = _fit(shot.headline, max_width, round(unit * .18),
                            round(unit * (.066 if shot.beat == "hook" else .052)))
    block_width = min(width, math.ceil(max(font.getlength(row) for row in rows)) + 2 * inside + edge)
    block_height = step * len(rows) + round(inside * 1.55)
    draw.rounded_rectangle((left, y, left + block_width, y + block_height),
                           radius=round(unit * .016), fill=ImageColor.getrgb(palette.primary) + (244,))
    draw.rounded_rectangle((left, y + 4, left + edge, y + block_height - 4), radius=3, fill=palette.accent)
    for index, row in enumerate(rows):
        draw.text((left + inside + edge, y + round(inside * .66) + step * index), row,
                  font=font, fill=ink(palette.primary), anchor="lt")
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
                     f"{{\\pos({center},{h - bottom})\\fs{font.size}}}{rendered}")
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")


GRADE = "eq=contrast=1.03:saturation=0.98:gamma=1.01,noise=alls=3:allf=u"
ENCODE = ("-c:v", "libx264", "-threads", "3", "-pix_fmt", "yuv420p",
          "-color_primaries", "bt709", "-colorspace", "bt709", "-color_trc", "bt709")


def _crop_filter(size: tuple[int, int], *, variant: int = 0, punch_in: bool = False) -> str:
    w, h = size
    scale_mult = 1.32 if punch_in else (1.18 if variant > 0 else 1.0)
    sw = max(w, round(w * scale_mult / 2) * 2)
    sh = max(h, round(h * scale_mult / 2) * 2)
    offsets = ((0.50, 0.50), (0.20, 0.30), (0.80, 0.35), (0.25, 0.72), (0.75, 0.68), (0.50, 0.18))
    ox, oy = offsets[variant % len(offsets)]
    return (
        f"scale={sw}:{sh}:force_original_aspect_ratio=increase:force_divisible_by=2,"
        f"crop={w}:{h}:(iw-{w})*{ox:.2f}:(ih-{h})*{oy:.2f},setsar=1"
    )


def simulate_i2v_clip(photo: Path, motion: str, size: tuple[int, int], seconds: float,
                      root: Path, dest: Path, *, variant: int = 0) -> Path:
    """Create a motion-rich placeholder clip from a client photo for simulation mode.

    Combines continuous camera motion, parallax pan/zoom, and an animated light sweep
    so frame-to-frame luma change is genuinely active and motion-quality checks are meaningful.
    """
    w, h = size
    # Work at 720p-equivalent short edge for fast simulation clip generation, scaled cleanly in render_shot.
    scale = 720 / min(w, h)
    cw, ch = round(w * scale / 2) * 2, round(h * scale / 2) * 2
    frames = max(24, round(seconds * FPS))
    prepped = root / f"sim-src-{dest.stem}.jpg"
    with Image.open(photo) as raw:
        image = ImageOps.exif_transpose(raw).convert("RGB")
        box = crop_box(image.size, (cw, ch), variant=variant, zoom=1.0)
        image.crop(box).resize((cw * 2, ch * 2), Image.Resampling.LANCZOS).save(prepped, quality=94)

    # Create a soft diagonal light-sweep strip to simulate dynamic lighting movement.
    sweep_img = root / f"sim-sweep-{dest.stem}.png"
    sw_w = max(120, cw // 3)
    band = Image.new("RGBA", (sw_w, ch), (0, 0, 0, 0))
    draw = ImageDraw.Draw(band)
    for x in range(sw_w):
        alpha = int(52 * math.sin(math.pi * x / sw_w) ** 2)
        draw.line([(x, 0), (x, ch)], fill=(255, 245, 225, alpha))
    band.save(sweep_img)

    t = f"on/{max(1, frames - 1)}"
    if motion == "pull_back":
        zoom, x, y = f"1.26-0.24*{t}", "(iw-iw/zoom)/2", "(ih-ih/zoom)/2"
    elif motion in ("pan_left", "whip_pan"):
        zoom, x, y = "1.22", f"(iw-iw/zoom)*(0.92-0.84*{t})", f"(ih-ih/zoom)*(0.45+0.10*{t})"
    elif motion == "pan_right":
        zoom, x, y = "1.22", f"(iw-iw/zoom)*(0.08+0.84*{t})", f"(ih-ih/zoom)*(0.55-0.10*{t})"
    elif motion == "steam":
        zoom, x, y = f"1.06+0.16*{t}", "(iw-iw/zoom)/2", f"(ih-ih/zoom)*(0.75-0.55*{t})"
    else:  # push_in, light_sweep, static
        zoom, x, y = f"1.02+0.24*{t}", f"(iw-iw/zoom)*(0.42+0.16*{t})", "(ih-ih/zoom)/2"

    graph = (
        f"[0:v]zoompan=z='{zoom}':x='{x}':y='{y}':d={frames}:s={cw}x{ch}:fps={FPS},setsar=1[cam];"
        f"[cam][1:v]overlay=x='-w+(W+w)*t/{seconds:.3f}':y=0:shortest=1,format=yuv420p[v]"
    )
    run(base(
        "-i", str(prepped), "-loop", "1", "-framerate", str(FPS), "-i", str(sweep_img),
        "-filter_complex_threads", "2", "-filter_complex", graph, "-map", "[v]", "-an",
        "-frames:v", str(frames), *ENCODE, "-preset", "ultrafast", "-crf", "20", str(dest),
    ))
    return dest


def _still_ken_burns_accent(src: Path, motion: str, size: tuple[int, int], frames: int, root: Path, variant: int = 0):
    """Short (<= 1.0s) high-energy Ken Burns accent on a client still."""
    w, h = size
    prepped = root / f"kb-accent-{variant}.jpg"
    with Image.open(src) as raw:
        image = ImageOps.exif_transpose(raw).convert("RGB")
        image.crop(crop_box(image.size, size, variant=variant)).resize((w * 2, h * 2), Image.Resampling.LANCZOS).save(prepped, quality=95)
    t = f"on/{max(1, frames - 1)}"
    zoom = f"1.02+0.22*{t}" if motion != "pull_back" else f"1.24-0.22*{t}"
    return ["-i", str(prepped)], f"zoompan=z='{zoom}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':d={frames}:s={w}x{h}:fps={FPS},setsar=1"


def source_window(picture, shot, window):
    if not picture.video:
        return None
    duration = probe(str(picture.video))["video_duration"]
    seconds = window.frames / FPS
    first = 0.0
    if shot.edit_technique in ("trim", "match_cut", "fallback_crop") and duration > seconds + .6:
        first = min(duration - seconds - .15, .30 * (((picture.crop_variant or shot.crop_variant) % 3) + 1))
    used = seconds
    if shot.edit_technique == "speed_ramp" and duration >= seconds * 1.25:
        used = seconds * (.45 + (1 - .45 * .75) / .96)
    return {"in": first, "out": min(duration, first + used)}


def render_shot(picture: Picture, shot: Shot, window: Window, brief: Brief, assets: Assets,
                size: tuple[int, int], root: Path, dest: Path, *, emergency: bool = False) -> None:
    """Render one shot with its edit technique and AT MOST ONE on-screen text layer."""
    seconds = window.frames / FPS
    w, h = size
    preset = "fast" if settings.is_production else "ultrafast"

    if shot.source == "end_card":
        card = root / "card.png"
        end_card(brief, assets, size, card)
        # Animate the end card with a smooth continuous zoom + diagonal light shimmer so it has real motion
        # and does not trip the < 5% near-frozen-frame gate.
        sw_w = max(180, w // 3)
        shimmer = root / "card-shimmer.png"
        band = Image.new("RGBA", (sw_w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(band)
        for x in range(sw_w):
            alpha = int(78 * math.sin(math.pi * x / sw_w) ** 2)
            draw.line([(x, 0), (x, h)], fill=(255, 255, 255, alpha))
        band.save(shimmer)
        t = f"on/{max(1, window.frames - 1)}"
        graph = (
            f"[0:v]scale={w * 2}:{h * 2}:flags=lanczos,"
            f"zoompan=z='1.0+0.10*{t}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':d={window.frames}:s={w}x{h}:fps={FPS},setsar=1[bg];"
            f"[bg][1:v]overlay=x='-w+(W+w)*t/{seconds:.3f}':y=0:shortest=1,{GRADE},format=yuv420p[v]"
        )
        run(base(
            "-i", str(card), "-loop", "1", "-framerate", str(FPS), "-i", str(shimmer),
            "-filter_complex_threads", "2", "-filter_complex", graph, "-map", "[v]", "-an",
            "-frames:v", str(window.frames), *ENCODE, "-preset", preset, "-crf", "18", str(dest),
        ))
    else:
        variant = picture.crop_variant if picture.crop_variant else shot.crop_variant
        punch_in = shot.edit_technique in ("punch_in", "fallback_crop")

        if picture.video is not None:
            info = probe(str(picture.video))
            src_dur = max(0.2, info["video_duration"])
            # Apply short trim + continuous speed ramp (piecewise-linear PTS with zero gap, no duplicated frames).
            if shot.edit_technique == "speed_ramp" and src_dur >= seconds * 1.25:
                t0 = round(seconds * 0.45, 3)
                pts_expr = f"'if(lt(T,{t0}),0.75*(PTS-STARTPTS),(0.75*{t0}/TB)+0.96*((PTS-STARTPTS)-{t0}/TB))'"
            elif src_dur >= seconds:
                pts_expr = "'PTS-STARTPTS'"
            else:
                speed = seconds / src_dur
                pts_expr = f"'{speed:.6f}*(PTS-STARTPTS)'"
            trim_start = 0.0
            if shot.edit_technique in ("trim", "match_cut", "fallback_crop") and src_dur > seconds + 0.6:
                trim_start = min(src_dur - seconds - 0.15, 0.30 * ((variant % 3) + 1))
            inputs = ["-threads", "2", "-ss", f"{trim_start:.3f}", "-i", str(picture.video)]
            vf = (
                f"setpts={pts_expr},fps={FPS},"
                f"{_crop_filter(size, variant=variant, punch_in=punch_in)}"
            )
        else:
            if seconds > MAX_KEN_BURNS_ACCENT_SECONDS + 0.05:
                raise ValueError(f"Ken Burns on a still is only allowed up to {MAX_KEN_BURNS_ACCENT_SECONDS}s (got {seconds:.2f}s)")
            inputs, vf = _still_ken_burns_accent(picture.still, shot.motion, size, window.frames, root, variant=variant)

        if shot.text_layer == "headline" and shot.headline:
            overlay = root / "headline.png"
            headline_overlay(brief, shot, size, overlay)
            inputs += ["-i", str(overlay)]
            anim = 0 if emergency else round(w * .036)
            graph = (
                f"[0:v]{vf},{GRADE}[bg];"
                f"[bg][1:v]overlay=x='{anim}*max(0,1-t/0.18)':y=0,format=yuv420p[v]"
            )
        else:
            graph = f"[0:v]{vf},{GRADE},format=yuv420p[v]"

        run(base(*inputs, "-filter_complex_threads", "2", "-filter_complex", graph, "-map", "[v]", "-an",
                 "-frames:v", str(window.frames), *ENCODE, "-preset", preset, "-crf", "18", str(dest)))

    measured = probe(str(dest))["video_duration"]
    if abs(measured - seconds) > .06:
        raise ValueError(f"shot has duration {measured:.3f}s, expected {seconds:.3f}s")


def render_animatic(plan, pictures: dict[int, Picture], windows: list[Window],
                    master_mix: Path, brief: Brief, assets: Assets,
                    size: tuple[int, int], root: Path, dest: Path) -> Path:
    """Render a fast low-res animatic (keyframes/stills + audio + exact cut timing) BEFORE any Veo call."""
    # Scale down to 540p short edge at 12fps for fast review.
    scale = 540 / min(size)
    aw, ah = round(size[0] * scale / 2) * 2, round(size[1] * scale / 2) * 2
    anim_dir = root / "animatic"
    anim_dir.mkdir(exist_ok=True)
    seg_paths: list[Path] = []
    font = _font(max(18, round(min(aw, ah) * 0.04)))

    for idx, (shot, w) in enumerate(zip(plan.shots, windows), 1):
        still_path = pictures[idx].still
        frame_img = anim_dir / f"kf-{idx}.jpg"
        with Image.open(still_path) as src:
            img = ImageOps.fit(ImageOps.exif_transpose(src).convert("RGB"), (aw, ah))
        draw = ImageDraw.Draw(img)
        badge = f"SHOT {idx}/{len(plan.shots)}  {shot.beat.upper()}  {w.frames / FPS:.2f}s  [{shot.source}]"
        draw.rectangle((12, 12, aw - 12, 52), fill=(12, 16, 24))
        draw.text((22, 20), badge, font=font, fill="#ffffff")
        if shot.text_layer == "headline" and shot.headline:
            draw.rectangle((12, ah - 86, aw - 12, ah - 18), fill=(12, 16, 24))
            draw.text((24, ah - 72), shot.headline, font=font, fill="#ffcc8d")
        elif shot.text_layer == "captions" and shot.voiceover:
            draw.rectangle((12, ah - 86, aw - 12, ah - 18), fill=(12, 16, 24))
            draw.text((24, ah - 72), shot.voiceover[:54], font=font, fill="#ffffff")
        img.save(frame_img, quality=85)

        seg = anim_dir / f"seg-{idx}.mp4"
        seg_sec = w.frames / FPS
        run(base(
            "-loop", "1", "-framerate", "12", "-i", str(frame_img),
            "-t", f"{seg_sec:.4f}", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
            "-pix_fmt", "yuv420p", "-an", str(seg),
        ))
        seg_paths.append(seg)

    listing = anim_dir / "concat.txt"
    listing.write_text("\n".join(f"file {p.name}" for p in seg_paths), encoding="utf-8")
    total_sec = sum(w.frames for w in windows) / FPS
    run(base(
        "-f", "concat", "-safe", "1", "-i", str(listing), "-i", str(master_mix),
        "-map", "0:v:0", "-map", "1:a:0", "-t", f"{total_sec:.3f}",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(dest),
    ))
    return dest


def master(paths: list[Path], mix: Path, cues: list[Word], size: tuple[int, int],
           seconds: int, root: Path, dest: Path) -> list[str]:
    """Assemble final 1080p 24fps master. Burns captions ONLY when cues are present."""
    listing = root / "concat.txt"
    listing.write_text("\n".join(f"file {p.name}" for p in paths), encoding="utf-8")

    def escape_filter(path: Path) -> str:
        first = re.sub(r"([\\':])", r"\\\1", str(path))
        return re.sub(r"([\\'\[\],;])", r"\\\1", first)

    vf_args: list[str] = []
    if cues:
        ass = root / "captions.ass"
        write_ass(cues, size, ass)
        vf = f"ass=filename={escape_filter(ass)}:fontsdir={escape_filter(settings.PROMO_ASSETS / 'fonts')}"
        vf_args = ["-vf", vf]

    run(base(
        "-f", "concat", "-safe", "1", "-i", str(listing), "-i", str(mix),
        "-filter_threads", "2", *vf_args, "-map", "0:v:0", "-map", "1:a:0",
        "-t", str(seconds), *ENCODE, "-preset", "fast" if settings.is_production else "ultrafast",
        "-crf", "18", "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", str(dest),
    ))
    info = probe(str(dest))
    motion = motion_quality_check(dest, final=True)
    faults = list(motion["faults"])
    if (info["width"], info["height"]) != size or info["sar"] != "1:1" or not (24 <= info["fps"] <= 30):
        faults.append("incorrect output dimensions, pixel aspect or frame rate")
    if not info["has_audio"] or max(abs(info["video_duration"] - seconds), abs(info["audio_duration"] - seconds)) > .12:
        faults.append("audio/video duration mismatch")
    if abs(info["audio_start"] - info["video_start"]) > .05:
        faults.append("audio/video start timestamps differ")
    if cues and cues[-1].end > info["audio_duration"] + .05:
        faults.append("captions run past the end of the audio")
    mean, peak = volume_levels(str(dest))
    stats = loudness(dest)
    if mean < -42 or peak > -.8 or float(stats["input_tp"]) >= -1.0:
        faults.append("audio is too quiet or clips the peak limit")
    if abs(float(stats["input_i"]) + 14) > 1.0:
        faults.append(f"measured loudness is {stats['input_i']} LUFS")
    return faults
