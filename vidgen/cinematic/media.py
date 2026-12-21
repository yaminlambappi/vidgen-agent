"""Simulation pictures, motion windows, finishing, and the measured soundtrack."""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageStat
from pydantic import BaseModel, ConfigDict

from vidgen.config import settings
from vidgen.utils.audio import AUDIO, choose_music, load_sfx_library, loudness
from vidgen.utils.media import (
    ENCODE,
    _signalstats_series,
    base,
    measure_frozen_frames,
    probe,
    run,
)

from .schema import (
    MAX_WINDOW,
    MIN_WINDOW,
    CinematicError,
    CinematicRequest,
    ShotPlan,
    SoundPlan,
    Treatment,
    frame_geometry,
)

FPS = 24
SIM_SIZE = (320, 180)


def paint_swatch(path: Path, hue: int) -> None:
    image = Image.new("RGB", (320, 180))
    draw = ImageDraw.Draw(image)
    base_color = _hsl(hue, 0.35, 0.22)
    accent = _hsl(hue, 0.45, 0.55)
    draw.rectangle((0, 0, 320, 180), fill=base_color)
    draw.ellipse((40, 30, 200, 150), fill=accent)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, quality=90)


def paint_still(path: Path, shot: int, candidate: int, focal: tuple[float, float]) -> None:
    """Abstract stills with different measured contrast. No lettering."""
    width, height = 640, 360
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    hue = (shot * 37 + candidate * 19) % 360
    dark = _hsl(hue, 0.25, 0.08 + 0.03 * candidate)
    mid = _hsl(hue, 0.30, 0.16 + 0.05 * candidate)
    draw.rectangle((0, 0, width, height), fill=dark)
    if candidate == 1:
        draw.rectangle((0, 0, width, height), fill=mid)
    elif candidate == 2:
        draw.rectangle((0, 0, width, height // 2), fill=_hsl(hue, 0.4, 0.72))
        draw.rectangle((0, height // 2, width, height), fill=_hsl(hue, 0.3, 0.05))
    elif candidate == 3:
        draw.ellipse((80, 40, 560, 320), fill=mid)
    else:
        cx, cy = int(focal[0] * width), int(focal[1] * height)
        draw.rectangle((0, 0, width, height), fill=_hsl(hue, 0.2, 0.12))
        draw.ellipse((cx - 70, cy - 50, cx + 90, cy + 60), fill=_hsl(hue, 0.45, 0.62))
        draw.rectangle((0, int(height * 0.72), width, height), fill=_hsl(hue, 0.2, 0.04))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, quality=92)


def measure_still(path: Path) -> dict[str, float]:
    with Image.open(path) as image:
        stat = ImageStat.Stat(image.convert("L"))
    return {"contrast": round(float(stat.stddev[0]), 3), "mean_luma": round(float(stat.mean[0]), 3)}


def rank_stills(measured: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(measured, key=lambda item: (-item["contrast"], item["index"]))
    ranks = {item["index"]: rank for rank, item in enumerate(ordered, 1)}
    top = ordered[0]["index"]
    for item in measured:
        item["rank"] = ranks[item["index"]]
        item["top"] = item["index"] == top
    return measured


def simulate_take(path: Path, seed: int, seconds: float = 8.0) -> None:
    """Moving calibration bars remain visible in narrow reframes."""
    hue = int(seed % 360)
    color = _hsl(hue, 0.28, 0.16)
    hex_color = "0x{:02x}{:02x}{:02x}".format(*color)
    speed = 52 + int(seed % 9) * 12
    path.parent.mkdir(parents=True, exist_ok=True)
    run(base(
        "-f", "lavfi", "-i", f"color=c={hex_color}:s=400x{SIM_SIZE[1]}:r={FPS}:d={seconds:.3f}",
        "-filter_complex", f"[0]drawgrid=w=64:h=0:t=6:c=white,crop=320:180:x=mod(t*{speed}\\,64):y=0[v]",
        "-map", "[v]", "-frames:v", str(round(seconds * FPS)),
        *ENCODE, "-preset", "ultrafast", "-crf", "28", str(path),
    ))


def best_window(path: Path, length: float) -> dict[str, float]:
    """Pick a motion window of the planned length inside the clip. Never return the whole clip."""
    if not MIN_WINDOW - 0.02 <= length <= MAX_WINDOW + 0.02:
        raise CinematicError(f"window length {length} is outside {MIN_WINDOW}-{MAX_WINDOW}s")
    info = probe(str(path))
    source = float(info["video_duration"] or info["duration"])
    fps = float(info["fps"] or FPS)
    ydifs, yavgs, black, rc = _signalstats_series(path)
    if rc != 0 or len(ydifs) < 8:
        raise CinematicError(f"could not measure motion in {path.name}")
    if not yavgs or abs(len(ydifs) - source * fps) > 1 or min(yavgs) <= 16.1 or black:
        raise CinematicError("black frames or missing frames in source")
    deltas = ydifs[1:]
    frames = len(deltas)
    need = max(1, int(round(length * fps)))
    if need >= frames - 2:
        raise CinematicError("the clip is too short to cut a window inside it")
    step = max(1, int(round(fps * 0.2)))
    best: tuple[float, int] | None = None
    for start in range(0, frames - need + 1, step):
        chunk = deltas[start:start + need]
        if max(chunk) < .10 or "1" * max(3, round(fps * .5)) in "".join("1" if d < .05 else "0" for d in chunk):
            continue
        mean = sum(chunk) / len(chunk)
        frozen = sum(1 for value in chunk if value < 0.5) / len(chunk)
        edge = 0.15 if start <= 1 or start + need >= frames - 1 else 0.0
        score = mean * (1.0 - frozen) - edge
        if best is None or score > best[0]:
            best = (score, start)
    if best is None:
        raise CinematicError("no moving window in take")
    start_sec = best[1] / fps
    end_sec = start_sec + length
    if end_sec > source - 0.04:
        start_sec = max(0.0, source - length - 0.08)
        end_sec = start_sec + length
    if source - (end_sec - start_sec) < 0.5:
        raise CinematicError("refusing to use the full clip as a shot")
    return {
        "start": round(start_sec, 3),
        "end": round(end_sec, 3),
        "score": round(best[0], 4),
        "source_duration": round(source, 3),
        "used_full_clip": False,
    }


def render_title_card(request: CinematicRequest, size: tuple[int, int], dest: Path) -> None:
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    font_path = settings.PROMO_ASSETS / "fonts" / "Inter-Bold.otf"
    title_px = max(32, size[1] // 16)
    title_font = ImageFont.truetype(str(font_path), title_px)
    sub_font = ImageFont.truetype(str(font_path), max(18, title_px // 2))
    portrait = size[0] < size[1]
    anchor = .5 if portrait else (.17 if size[0] == size[1] else .22)
    y = int(size[1] * (.06 if portrait and not request.logo else .63))
    safe_width = size[0] * (.86 if portrait else .27)
    while title_font.getlength(request.company) > safe_width and title_px > 14:
        title_px -= 2
        title_font = ImageFont.truetype(str(font_path), title_px)
    while sub_font.getlength(request.cta) > safe_width and sub_font.size > 14:
        sub_font = ImageFont.truetype(str(font_path), sub_font.size - 2)
    if max(sub_font.getlength(request.cta), title_font.getlength(request.company)) > safe_width:
        raise CinematicError("end-card text does not fit")
    cx = int(size[0] * anchor)
    if request.company or request.cta:
        box = max(title_font.getlength(request.company), sub_font.getlength(request.cta)) / 2 + 30
        draw.rounded_rectangle((cx-box, y-18, cx+box, y + title_px + (sub_font.size+32 if request.cta else 24)),
                               radius=10, fill=(15,10,20,190))
    if request.logo and Path(request.logo).is_file():
        with Image.open(request.logo) as logo:
            mark = logo.convert("RGBA")
            mark.thumbnail((size[0] // 8, size[1] // 8))
            x = cx - mark.width // 2
            image.alpha_composite(mark, (x, y - mark.height - 16))
    _centered(draw, request.company, title_font, 2*cx, y, (255, 248, 236, 230))
    if request.cta:
        _centered(draw, request.cta, sub_font, 2*cx, y + title_px + 12, (255, 248, 236, 200))
    dest.parent.mkdir(parents=True, exist_ok=True)
    image.save(dest)


def render_piece(src: Path, dest: Path, shot: ShotPlan, window: dict[str, float], *,
                 canvas: tuple[int, int], focal_zoom: float, letterbox: bool,
                 title: Path | None) -> None:
    info = probe(str(src))
    src_w, src_h = int(info["width"]), int(info["height"])
    if letterbox:
        active_h = int(round(canvas[0] / 2.39 / 2) * 2)
        crop_size = (canvas[0], active_h)
        pad = canvas
    else:
        crop_size = canvas
        pad = None
    scale_w, scale_h, left, top = frame_geometry(src_w, src_h, crop_size[0], crop_size[1], shot.focal_x, shot.focal_y, focal_zoom)
    start = float(window["start"])
    dur = float(shot.duration)
    end = start + dur
    dest.parent.mkdir(parents=True, exist_ok=True)
    attempts = (True, False) if shot.speed_ramp else (False,)
    last_duration = None
    for ramp in attempts:
        try:
            _encode_piece(src, dest, start, end, dur, ramp, scale_w, scale_h, left, top, crop_size, pad, title)
        except RuntimeError:
            if not ramp:
                raise
            continue
        last_duration = probe(str(dest))["video_duration"]
        if abs(last_duration - dur) <= 0.08:
            return
    raise CinematicError(f"shot {shot.index} rendered {last_duration}s, planned {dur:.3f}s")


def assemble(pieces: list[Path], mix: Path, dest: Path, seconds: float) -> None:
    listing = pieces[0].parent / "concat.txt"
    listing.write_text("\n".join(f"file '{path.name}'" for path in pieces) + "\n", encoding="utf-8")
    run(base("-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(mix),
             "-map", "0:v:0", "-map", "1:a:0", "-t", f"{seconds:.3f}",
             *ENCODE, "-preset", "ultrafast", "-crf", "18",
             "-c:a", "copy", "-movflags", "+faststart", str(dest)))


def build_soundtrack(plan: SoundPlan, tone: str, seconds: float, root: Path,
                     score_path: Path | None = None, voice_path: Path | None = None, *, stems: bool = False, cuts: list[float] | None = None) -> tuple[Path, dict[str, Any]]:
    track: dict[str, Any] = {"path": score_path, "title": "lyria", "license": "generated", "source": "lyria"} if score_path else choose_music(tone)
    sfx = load_sfx_library()
    voice = None
    if voice_path:
        voice_length = probe(str(voice_path))["audio_duration"]
        if not 0 < voice_length < seconds - .2:
            raise CinematicError("voice cannot fit this cut without truncation")
        end = seconds - .15
        start = end - voice_length
        if start < plan.silence["end"] and voice_length < plan.silence["start"] - .2:
            end = plan.silence["start"] - .1
            start = end - voice_length
        voice = {"start":round(start, 3), "end":round(end, 3)}
    inputs: list[str] = ["-f", "lavfi", "-t", f"{seconds:.3f}", "-i", "anoisesrc=color=brown:r=48000:a=0.2:seed=1"]
    filters: list[str] = []
    music_expr = _section_expr(plan, {"sparse": "0.18", "build": "ramp", "silence": "0", "drop": "1.05", "resolve": "0.32"})
    amb_expr = _section_expr(plan, {"sparse": "0.22", "build": "0.28", "silence": "0", "drop": "0.18", "resolve": "0.16"})
    filters.append(
        f"[0:a]aformat=channel_layouts=stereo,lowpass=f=380,volume='{amb_expr}':eval=frame,"
        f"atrim=duration={seconds:.3f},asetpts=PTS-STARTPTS[amb]"
    )
    # Align the score's strongest accent with the reveal, then shape the bed under narration.
    offset = max(0.0, float(track.get("drop_at_sec", 0)) - plan.silence["end"])
    inputs += ["-stream_loop", "-1", "-ss", f"{offset:.3f}", "-i", str(track["path"])]
    if voice:
        a, b = voice["start"], voice["end"]
        music_expr = f"({music_expr})*(1-0.78*clip(min((t-{a-.15})/0.15,({b+.30}-t)/0.30),0,1))"
    filters.append(
        f"[1:a]aresample=48000,aformat=channel_layouts=stereo,volume='{music_expr}':eval=frame,"
        f"afade=t=in:d=0.4,afade=t=out:st={max(0.0, seconds - 1.2):.3f}:d=1.1,"
        f"atrim=duration={seconds:.3f},asetpts=PTS-STARTPTS[music]"
    )
    labels = ["[amb]", "[music]"]
    placements = []
    next_index = 2
    silence_start = float(plan.silence["start"])
    drop = float(plan.silence["end"])
    placements.append(_place(sfx["riser"], max(0.0, silence_start - float(sfx["riser"]["duration"])), -8.0, inputs, filters, "riser", next_index, labels))
    next_index += 1
    placements.append(_place(sfx["hit"], drop, -6.0, inputs, filters, "hit", next_index, labels))
    next_index += 1
    if len(plan.impact_points) > 1:
        placements.append(_place(sfx["whoosh"], float(plan.impact_points[1]), -14.0, inputs, filters, "foley", next_index, labels))
        next_index += 1
    for at in cuts or []:
        placements.append(_place(sfx["whoosh"], at, -14, inputs, filters, "cut", next_index, labels))
        next_index += 1
    if voice_path is not None:
        assert voice is not None
        inputs += ["-i", str(voice_path)]
        filters.append(
            f"[{next_index}:a]aresample=48000,aformat=channel_layouts=stereo,highpass=f=75,acompressor=threshold=0.15:ratio=2:attack=10:release=100,volume=2dB,"
            f"adelay={int(round(voice['start'] * 48000))}S:all=1,atrim=duration={seconds:.3f}[voice]"
        )
        labels.append("[voice]")
    stem_outputs: list[str] = []
    stem_names = []
    if stems:
        for label in labels:
            name = label[1:-1]
            filters.append(f"{label}asplit=2{label[:-1]}_mix][{name}_split];[{name}_split]apad,atrim=duration={seconds:.3f}[{name}_stem]")
            stem = root / f"stem-{name}.wav"
            stem_outputs.extend(["-map",f"[{name}_stem]",*AUDIO,str(stem)])
            stem_names.append(stem.name)
        labels = [label[:-1] + "_mix]" for label in labels]
    filters.append(
        f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:duration=first,"
        f"atrim=duration={seconds:.3f},asetpts=PTS-STARTPTS[m]"
    )
    raw = root / "mix-raw.wav"
    master = root / "mix.wav"
    run(base(*inputs, "-filter_complex", ";".join(filters), "-map", "[m]", *AUDIO, str(raw), *stem_outputs))
    _master_audio_for_encoding(raw, seconds, dest=master)
    return master, {
        "voice_window": voice, "stems":stem_names,
        "music_in": offset,
        "music_envelope": music_expr,
        "ambience_envelope": amb_expr,
        "music_title": track.get("title"),
        "music_license": track.get("license"),
        "music_source": "lyria" if score_path else track.get("source", "licensed_library"),
        "placements": placements,
    }


def measure_master(path: Path) -> dict[str, float]:
    info = probe(str(path))
    levels = measure_audio(path)
    frozen = measure_frozen_frames(path)
    return {
        "channels": info["channels"],
        "duration_sec": round(float(info["video_duration"]), 3),
        "audio_duration_sec": round(float(info["audio_duration"]), 3),
        "width": info["width"],
        "height": info["height"],
        "fps": round(float(info["fps"]), 3),
        **levels.model_dump(),
        "frozen_frame_pct": frozen["frozen_frame_pct"],
        "mean_ydif": frozen["mean_ydif"],
    }


def span_measurement(path: Path, start: float, length: float, dest: Path) -> dict[str, float]:
    run(base("-ss", f"{start:.3f}", "-i", str(path), "-t", f"{length:.3f}", "-an",
             *ENCODE, "-preset", "ultrafast", str(dest)))
    frozen = measure_frozen_frames(dest)
    return {
        "start": round(start, 3),
        "end": round(start + length, 3),
        "mean_ydif": frozen["mean_ydif"],
        "frozen_frame_pct": frozen["frozen_frame_pct"],
    }


def whoosh_cuts(treatment: Treatment) -> list[float]:
    return [shot.start for shot in treatment.shots if shot.section == "build"
            and shot.continuity != "cut" and 0 < shot.start < treatment.sound_plan.silence["start"] - .45][-2:]


def add_whooshes(plan: SoundPlan, treatment: Treatment, base_mix: Path, root: Path) -> Path:
    """Layer whooshes on build cuts. The base mix already holds ambience, music, riser, impact, and silence."""
    cuts = whoosh_cuts(treatment)
    if not cuts:
        return base_mix
    sfx = load_sfx_library()["whoosh"]
    inputs = ["-i", str(base_mix)]
    filters = ["[0:a]aformat=channel_layouts=stereo[base]"]
    labels = ["[base]"]
    for index, at in enumerate(cuts):
        inputs += ["-i", str(sfx["path"])]
        filters.append(
            f"[{index + 1}:a]aresample=48000,aformat=channel_layouts=stereo,volume=-12dB,"
            f"adelay={int(round(at * 48000))}S:all=1[w{index}]"
        )
        labels.append(f"[w{index}]")
    seconds = treatment.shots[-1].start + treatment.shots[-1].duration
    filters.append(
        f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:duration=first,"
        f"atrim=duration={seconds:.3f}[m]"
    )
    dest = root / "mix-whoosh.wav"
    run(base(*inputs, "-filter_complex", ";".join(filters), "-map", "[m]", *AUDIO, str(dest)))
    mastered = root / "mix.wav"
    _master_audio_for_encoding(dest, seconds, dest=mastered)
    return mastered


def _encode_piece(src: Path, dest: Path, start: float, end: float, dur: float, hero: bool,
                  scale_w: int, scale_h: int, left: int, top: int, crop_size: tuple[int, int],
                  pad: tuple[int, int] | None, title: Path | None) -> None:
    if hero:
        slow_out = dur * 0.45
        slow_speed = 0.8
        slow_src = slow_out * slow_speed
        fast_src = dur - slow_src
        fast_speed = fast_src / max(0.05, dur - slow_out)
        head = (
            f"[0:v]trim=start={start:.3f}:end={start + slow_src:.3f},setpts=(PTS-STARTPTS)/{slow_speed:.6f}[a];"
            f"[0:v]trim=start={start + slow_src:.3f}:end={end:.3f},setpts=(PTS-STARTPTS)/{fast_speed:.6f}[b];"
            f"[a][b]concat=n=2:v=1:a=0[cut];"
        )
    else:
        head = f"[0:v]trim=start={start:.3f}:end={end:.3f},setpts=PTS-STARTPTS[cut];"
    geometry = (
        f"[cut]scale={scale_w}:{scale_h}:flags=lanczos,crop={crop_size[0]}:{crop_size[1]}:{left}:{top},"
        "setsar=1,format=yuv420p"
    )
    if pad:
        geometry += f",pad={pad[0]}:{pad[1]}:(ow-iw)/2:(oh-ih)/2:black"
    frames = max(1, int(round(dur * FPS)))
    inputs = ["-i", str(src)]
    if title is not None:
        title_at = max(0.0, dur - 2.4)
        inputs += ["-loop", "1", "-framerate", str(FPS), "-i", str(title)]
        graph = (
            f"{head}{geometry}[graded];"
            f"[1:v]format=rgba,fade=t=in:st={title_at:.3f}:d=0.45:alpha=1[ttl];"
            f"[graded][ttl]overlay=0:0:enable='gte(t,{title_at:.3f})',fps={FPS},"
            f"tpad=stop_mode=clone:stop_duration=0.2,format=yuv420p[v]"
        )
    else:
        graph = f"{head}{geometry},fps={FPS},tpad=stop_mode=clone:stop_duration=0.2[v]"
    run(base(*inputs, "-filter_complex_threads", "2", "-filter_complex", graph, "-map", "[v]", "-an", "-frames:v", str(frames),
             *ENCODE, "-preset", "ultrafast", "-crf", "18", str(dest)))


class AudioLevels(BaseModel):
    """Levels of a decoded file, using the input side of FFmpeg's loudnorm scan."""

    model_config = ConfigDict(allow_inf_nan=False)
    audio_loudness_lufs: float
    audio_true_peak_dbtp: float
    audio_lra_lu: float

    def failures(self) -> list[str]:
        issues = []
        if abs(self.audio_loudness_lufs + 14) > 1:
            issues.append(f"integrated loudness {self.audio_loudness_lufs} LUFS is outside -14 +/- 1")
        if self.audio_true_peak_dbtp >= -1:
            issues.append(f"true peak {self.audio_true_peak_dbtp} dBTP is not below -1")
        return issues


def measure_audio(path: Path) -> AudioLevels:
    try:
        stats = loudness(path)
        return AudioLevels(
            audio_loudness_lufs=float(stats["input_i"]),
            audio_true_peak_dbtp=float(stats["input_tp"]),
            audio_lra_lu=float(stats["input_lra"]),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise CinematicError(f"unverified audio measurements for {path.name}") from exc


def _master_audio_for_encoding(audio_path: Path, duration_seconds: float, target_lufs: float = -14.0,
                               target_tp: float = -2.0, *, dest: Path | None = None) -> Path:
    """Correct gain from the original PCM on every pass so limiting never compounds."""
    if not audio_path.exists():
        raise CinematicError(f"Cannot master non-existent audio {audio_path}")
    dest = dest or audio_path
    current = measure_audio(audio_path)
    if (abs(current.audio_loudness_lufs - target_lufs) <= .5
            and current.audio_true_peak_dbtp < target_tp):
        if dest != audio_path:
            shutil.copyfile(audio_path, dest)
        return dest

    gain = target_lufs - current.audio_loudness_lufs
    ceiling = target_tp - 1.0
    with TemporaryDirectory(dir=dest.parent) as folder:
        candidate = Path(folder) / "mix.wav"
        for _ in range(4):
            # Limit between samples, then check the actual downsampled waveform.
            limit = 10 ** (ceiling / 20)
            run(base("-i", str(audio_path), "-af",
                     f"volume={gain:.4f}dB,aresample=192000,"
                     f"alimiter=limit={limit:.6f}:attack=2:release=50:level=0,aresample=48000",
                     *AUDIO, "-t", f"{duration_seconds:.3f}", str(candidate)))
            measured = measure_audio(candidate)
            error = target_lufs - measured.audio_loudness_lufs
            if abs(error) <= .5 and measured.audio_true_peak_dbtp < target_tp:
                candidate.replace(dest)
                return dest
            gain += error
            if measured.audio_true_peak_dbtp >= target_tp:
                ceiling -= measured.audio_true_peak_dbtp - target_tp + .25
    raise CinematicError(f"Audio mastering failed after four passes ({measured})")


def encode_soundtrack(mix: Path, seconds: float) -> tuple[Path, list[AudioLevels]]:
    """Audition the actual AAC once for all canvases. Retry from PCM on encoder overshoot."""
    dest = mix.with_suffix(".m4a")
    measurements: list[AudioLevels] = []
    with TemporaryDirectory(dir=mix.parent) as folder:
        candidate = Path(folder) / dest.name
        source = mix
        for attempt in range(2):
            run(base("-i", str(source), "-t", f"{seconds:.3f}", "-c:a", "aac", "-b:a", "256k", str(candidate)))
            levels = measure_audio(candidate)
            measurements.append(levels)
            if not levels.failures():
                candidate.replace(dest)
                return dest, measurements
            if attempt == 0:
                # Compensate for the measured encoder shift without re-encoding lossy audio.
                pcm = measure_audio(mix)
                shift = levels.audio_loudness_lufs - pcm.audio_loudness_lufs
                overshoot = max(0.0, levels.audio_true_peak_dbtp + 1.5)
                source = _master_audio_for_encoding(
                    mix, seconds, target_lufs=-14.0 - shift,
                    target_tp=min(-2.0, pcm.audio_true_peak_dbtp - overshoot),
                    dest=Path(folder) / "corrected.wav",
                )
    raise CinematicError("Encoded soundtrack failed verification: " + ", ".join(levels.failures()))


def _section_expr(plan: SoundPlan, gains: dict[str, str]) -> str:
    expr = "0"
    for section in reversed(plan.sections):
        gain = gains[section.name]
        if gain == "ramp":
            span = max(0.1, section.end - section.start)
            gain = f"0.22+0.8*(t-{section.start:.3f})/{span:.3f}"
        expr = f"if(between(t\\,{section.start:.3f}\\,{section.end:.3f})\\,{gain}\\,{expr})"
    return expr


def _place(item: dict[str, Any], at: float, gain_db: float, inputs: list[str], filters: list[str],
           name: str, index: int, labels: list[str]) -> dict[str, Any]:
    inputs += ["-i", str(item["path"])]
    filters.append(
        f"[{index}:a]aresample=48000,aformat=channel_layouts=stereo,volume={gain_db:.1f}dB,"
        f"adelay={max(0, int(round(at * 48000)))}S:all=1[s{index}]"
    )
    labels.append(f"[s{index}]")
    return {"layer": name, "at_sec": round(at, 3), "license": item.get("license")}


def _centered(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, width: int, y: int,
              fill: tuple[int, int, int, int]) -> None:
    box = draw.textbbox((0, 0), text, font=font)
    x = (width - (box[2] - box[0])) // 2
    draw.text((x, y), text, font=font, fill=fill)


def _hsl(hue: int, saturation: float, lightness: float) -> tuple[int, int, int]:
    hue = hue % 360
    c = (1 - abs(2 * lightness - 1)) * saturation
    x = c * (1 - abs((hue / 60) % 2 - 1))
    m = lightness - c / 2
    region = (
        (c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x),
    )[int(hue // 60) % 6]
    red, green, blue = (round((channel + m) * 255) for channel in region)
    return red, green, blue


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def glass_study(path: Path, seed: int, shot: ShotPlan, total: int, concept: int) -> None:
    """Offline geometric proxy for the changing silhouette of a blown vessel. No people."""
    import subprocess

    w, h = 768, 432
    count = round((shot.duration + 1) * FPS)
    focus = (shot.index + concept) % 3
    with subprocess.Popen(base("-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", "24",
                               "-i", "-", "-an", *ENCODE, "-preset", "ultrafast", "-crf", "15", str(path)),
                          stdin=subprocess.PIPE) as proc:
        if proc.stdin is None:
            raise CinematicError("missing encoder input")
        for frame in range(count):
            t = max(0, min(1, (frame - 12) / (count - 25)))
            phase = (shot.index - 1 + t) / total
            angle = math.tau * (phase * total + seed % 4 / 4)
            dawn = min(1, max(0, (phase - .5) * 2))
            im = Image.new("RGB", (w, h))
            d = ImageDraw.Draw(im)
            y: float
            for y in range(h):
                light = y / h
                d.line((0, y, w, y), (int(17+76*light+80*dawn), int(18+52*dawn+12*light), int(35+52*dawn)))
            # The rising disk and sliding banks of cloud share a continuous clock across cuts.
            sun = 319 - 215*dawn
            for j in range(8):
                y = 36 + j * 31
                xc = ((j*223 + phase*1320) % 1280)-256
                band = (int(48+120*dawn),int(29+75*dawn),int(42+62*dawn))
                d.ellipse((xc-210,y-7,xc+210,y+7),band)
            d.ellipse((313,sun-71,455,sun+71), "#ffe3a6")
            for i in range(3):
                d.polygon([(0, h)] + [(x, 296+24*i+27*math.sin(x/90+i*5+phase)) for x in range(0,w+4,3)]
                          + [(w,h)], ["#874847","#553346","#271f33"][i])
            d.rectangle((0,366,w,h), "#160f20")
            # Rolling heat at the bench gives way to the dawn reflection.
            for j in range(15):
                v = j / 15
                a = 14 * math.sin(phase*total*6.28+j)
                d.polygon([(u, 342+33*v+a+11*math.sin(u/42+phase*total*7+j*.25))
                           for u in range(0,w+8,6)] + [(w, h),(0,h)],
                          (int((128-105*v)*(1-dawn)+46), int(35+25*dawn), int(38+46*dawn)))
            for j in range(74):
                x=(479*j+70*t+seed%43)%w
                y=(j*127-84*t*(1+j%3))%h
                d.ellipse((x,y,x+1+j%2,y+1+j%2),"#fbac66")
            # Build a rotational profile with a held base, a gathered belly and a flared lip.
            inflate=min(1, phase*2.4)
            neck=max(0, min(1,(phase-.37)*4))
            lip=max(0, min(1,(phase-.62)*5))
            zoom = (1,1.14,1.34)[focus] if shot.index / total < .8 else 1
            height=(64+182*min(1,phase*1.6))*zoom
            bottom=246.0+87*min(1,phase*1.8)
            if phase < .78:
                bottom+=14*math.sin(t*math.tau)
            else:
                bottom -= 28
            x=384+round(36*math.sin(phase*math.tau*total)*max(0,1-phase*1.3))
            def radius(z: float) -> float:
                belly = math.pow(max(.12, math.sin(.48 + z * 2.57)), .54)
                return zoom * (12 + inflate * 82) * (belly * (1 - neck * .68 * z**3) + lip * .42 * z**14)
            if phase < .72 and bottom > height:
                d.rectangle((x-6,0,x+6,bottom-height+7),"#2a1f29")
                d.rectangle((x+1,0,x+3,bottom-height+5),"#d59777")
            for j in range(int(height)):
                z=j/height
                r=radius(z)
                y=bottom-j
                glow=1-dawn*.82
                d.line((x-r,y,x+r,y),(int(108+124*glow),int(44+98*z),int(52+83*dawn)))
                for s in [-1,1]:
                    d.line((x+s*r,y,x+s*r*.93,y),"#ffd68a",2)
                for side in (-1, 1):
                    swirl=math.sin(angle*1.5+z*5+side*1.3)
                    d.line((x+r*swirl*.72,y,x+r*(swirl*.72+.16),y),
                           (int(166+glow*76),int(108+87*z),int(88+82*dawn)),2)
                k=math.sin(angle+z*2)
                d.line((x+r*k*.75,y,x+r*(k*.75+.08),y),"#ffbc64",2)
                d.line((x-r*.73,y,x-r*.64,y),"#fff0c8",2)
            r=radius(1)
            d.ellipse((x-r,bottom-height-4,x+r,bottom-height+4),"#642930","#ffda91",2)
            if phase>.85:
                r=2+22*(phase-.85)*6
                for k in range(4):
                    a=math.pi*k/4+phase
                    dx,dy=r*math.cos(a),r*math.sin(a)
                    d.line((417-dx,143-dy,417+dx,143+dy),"#fff9ce",2)
            proc.stdin.write(im.tobytes())
        proc.stdin.close()
        if proc.wait():
            raise CinematicError("could not encode glass motion study")


def captions(out: Path, line: str, window: dict[str, float]) -> None:
    """A single line timed to the actual rendered voice, without invented word marks."""
    import html
    import textwrap

    def stamp(t: float) -> str:
        seconds, ms = divmod(round(t*1000), 1000)
        hours, seconds = divmod(seconds, 3600)
        minutes, seconds = divmod(seconds, 60)
        return f"{hours:02}:{minutes:02}:{seconds:02}.{ms:03}"

    timing = f"{stamp(window['start'])} --> {stamp(window['end'])}"
    text = html.escape(textwrap.fill(" ".join(line.split()), width=40), quote=False)
    (out/"captions.srt").write_text(f"1\n{timing.replace('.', ',')}\n{text}\n\n")
    (out/"captions.vtt").write_text(f"WEBVTT\n\n{timing}\n{text}\n\n")


def burn_captions(out: Path) -> None:
    import subprocess
    subprocess.run(base("-i","master.mp4","-vf","subtitles=captions.srt",*ENCODE,
                        "-preset","veryfast","-c:a","copy","captioned.mp4"),
                   cwd=out,check=True,timeout=3600)
