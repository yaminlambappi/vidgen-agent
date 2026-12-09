"""Assembly: strict 16:9 conform, HUD captions, the master render, its gates, and cloud persistence."""
from __future__ import annotations

import subprocess
from pathlib import Path

from vidgen.config import settings
from vidgen.utils.media import (
    IntegrityError,
    QualityError,
    base,
    ffmpeg,
    filter_path,
    probe,
    run,
    volume_levels,
)

# Veo takes per shot length: 5 s is trimmed from a 6 s take, 10 s is retimed from an 8 s take.
VEO_TAKE = {5: 6, 10: 8}
CAPTION_COLORS = {"cyan": "&H00F0E89F", "yellow": "&H00A0E6F5"}
CAPTION_FONTS = (
    "JetBrains Mono", "IBM Plex Mono", "Share Tech Mono", "Roboto Mono",
    "Noto Sans Mono", "DejaVu Sans Mono", "Liberation Mono",
)
# Captions are laid out on a 1080p grid; libass scales them to the output canvas.
PLAY_W, PLAY_H = 1920, 1080
_PLATE_COLORS = ("0x0b1a2e", "0x1d0f2b", "0x2a1208", "0x061f22", "0x1a1a1f", "0x23070f")


def veo_seconds(shot_seconds: int) -> int:
    if shot_seconds not in VEO_TAKE:
        raise QualityError(f"no Veo take length for a {shot_seconds}s shot")
    return VEO_TAKE[shot_seconds]


def _x264(final: bool) -> list[str]:
    if not settings.is_production:
        return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "23"]
    if final:
        return [
            "-c:v", "libx264", "-preset", settings.SCIFI_X264_PRESET, "-crf", str(settings.SCIFI_X264_CRF),
            "-profile:v", "high", "-tune", "film",
        ]
    return ["-c:v", "libx264", "-preset", "fast", "-crf", "12"]


_BT709 = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]


def frame_filter() -> str:
    """Scale and crop any source onto the 16:9 canvas; 2.39:1 is cropped and letterboxed inside it."""
    width, height, picture = settings.WIDTH, settings.HEIGHT, settings.PICTURE_HEIGHT
    chain = (
        f"scale={width}:{picture}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={width}:{picture}"
    )
    if picture != height:
        chain += f",pad={width}:{height}:0:{(height - picture) // 2}:black"
    return chain + ",setsar=1,format=yuv420p"


def write_plate(path: str, seconds: float, index: int = 1) -> None:
    """A moving 16:9 stand-in for a Veo take outside production."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    color = _PLATE_COLORS[(index - 1) % len(_PLATE_COLORS)]
    length = max(1, seconds)
    run(base(
        "-f", "lavfi", "-i", f"color=c={color}:s=320x180:d={length}:r={settings.FPS}",
        "-f", "lavfi", "-i", f"color=c=0x7fe0ff:s=24x180:d={length}:r={settings.FPS}",
        "-filter_complex",
        "[0:v][1:v]overlay=x='8+50*t':y=0:shortest=1,scale=1280:720:flags=fast_bilinear,format=yuv420p",
        "-an", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path,
    ))


def conform_shot(src: str, dst: str, seconds: int) -> dict:
    """Trim a long take from its first frame, or retime a short one; never loop. Lands on the canvas."""
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    source = probe(src)["duration"]
    if source <= 0:
        raise IntegrityError(f"{src} has no duration")
    factor = 1.0 if source >= seconds - 0.05 else seconds / source
    frames = int(seconds * settings.FPS)
    chain = (
        f"setpts={factor:.6f}*PTS,fps={settings.FPS},"
        f"tpad=stop_mode=clone:stop_duration=1,{frame_filter()}"
    )
    run(base(
        "-i", src, "-vf", chain, "-frames:v", str(frames), "-r", str(settings.FPS),
        "-an", *_x264(final=False), "-pix_fmt", "yuv420p", *_BT709, dst,
    ))
    return {"source_seconds": round(source, 3), "retime": round(factor, 4)}


def _ass_time(seconds: float) -> str:
    cs = max(0, int(round(seconds * 100)))
    hours, cs = divmod(cs, 360_000)
    minutes, cs = divmod(cs, 6_000)
    secs, cs = divmod(cs, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def _parse_ass_time(value: str) -> float:
    hours, minutes, rest = value.split(":")
    secs, cs = rest.split(".")
    return int(hours) * 3600 + int(minutes) * 60 + int(secs) + int(cs) / 100


def caption_font() -> str:
    try:
        listed = subprocess.run(
            ["fc-list", ":family"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, timeout=10, check=False,
        ).stdout.lower()
    except Exception:
        listed = ""
    return next((name for name in CAPTION_FONTS if name.lower() in listed), "DejaVu Sans Mono")


def caption_margin() -> int:
    """Bottom margin on the 1080 grid: inside the lower third of the active picture."""
    bar = (settings.HEIGHT - settings.PICTURE_HEIGHT) / 2 * PLAY_H / settings.HEIGHT
    return int(round(bar + 0.07 * (PLAY_H - 2 * bar)))


def write_captions(cues: list[tuple[float, float, str]], path: str) -> str:
    """Minimal HUD lower-third: monospace caps, soft cyan or yellow, a faint drop shadow."""
    color = CAPTION_COLORS.get(settings.SCIFI_CAPTION_COLOR, CAPTION_COLORS["cyan"])
    events = []
    for start, end, text in cues:
        shown = (text or "").upper().replace("{", "(").replace("}", ")")
        events.append(
            f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},HUD,,0,0,0,,{{\\fad(220,320)}}{shown}"
        )
    body = "\n".join([
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {PLAY_W}",
        f"PlayResY: {PLAY_H}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: HUD,{caption_font()},34,{color},&H000000FF,&H00101418,&H96000000,"
        f"0,0,0,0,100,100,2.5,0,1,0.6,2,2,240,240,{caption_margin()},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        *events,
        "",
    ])
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(body, encoding="utf-8")
    return path


def caption_cues(narrations: list[str], windows: list[tuple[float, float]], hold: float = 0.4) -> list[tuple[float, float, str]]:
    """One cue per spoken line, on screen while it is heard plus a short hold."""
    spoken = [text for text in narrations if text]
    if len(spoken) != len(windows):
        raise QualityError(f"{len(spoken)} narrated shots but {len(windows)} spoken windows")
    return [(start, end + hold, text) for text, (start, end) in zip(spoken, windows)]


def caption_events(path: str) -> list[tuple[float, float, str]]:
    events = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.startswith("Dialogue:"):
            continue
        try:
            _prefix, start, end, _style, _name, _ml, _mr, _mv, _effect, body = line.split(",", 9)
        except ValueError:
            continue
        shown = body.split("}", 1)[1] if body.startswith("{") and "}" in body else body
        events.append((_parse_ass_time(start), _parse_ass_time(end), shown.strip()))
    return events


def caption_faults(path: str, cues: list[tuple[float, float, str]]) -> list[str]:
    events = caption_events(path)
    if len(events) != len(cues):
        return [f"expected {len(cues)} captions, found {len(events)}"]
    faults = []
    for index, ((start, end, text), (shown_start, shown_end, shown)) in enumerate(zip(cues, events), start=1):
        if abs(shown_start - start) > 0.05 or abs(shown_end - end) > 0.05:
            faults.append(f"caption {index} is mistimed")
        if text.upper() != shown:
            faults.append(f"caption {index} does not match its narration")
    return faults


def assemble(shots: list[str], master_mix: str, captions: str, dst: str, seconds: int) -> None:
    """Hard cuts, captions burned in, the master mix laid under: one final encode."""
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    inputs: list[str] = []
    for path in shots:
        inputs += ["-i", path]
    count = len(shots)
    graph = (
        "".join(f"[{i}:v]" for i in range(count))
        + f"concat=n={count}:v=1:a=0,ass='{filter_path(captions)}',setsar=1,format=yuv420p[v]"
    )
    run(base(
        *inputs, "-i", master_mix,
        "-filter_complex", graph, "-map", "[v]", "-map", f"{count}:a",
        "-t", str(seconds), "-r", str(settings.FPS),
        *_x264(final=True), "-pix_fmt", "yuv420p", *_BT709,
        "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart", dst,
    ))


def frame_rgb(path: str, index: int) -> bytes:
    proc = subprocess.run(
        [
            ffmpeg(), "-hide_banner", "-loglevel", "error", "-i", path,
            "-vf", f"select=eq(n\\,{int(index)}),scale=320:-2", "-vframes", "1",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=60,
    )
    if proc.returncode != 0:
        return b""
    return proc.stdout or b""


def mean_abs_diff(left: bytes, right: bytes) -> float:
    length = min(len(left), len(right))
    if length < 3:
        return 0.0
    samples = range(0, length - 2, 16)
    return sum(abs(left[i] - right[i]) for i in samples) / max(len(samples), 1)


def opening_is_static(path: str) -> bool:
    """The first shot must already be moving between ~0.1 s and ~0.4 s."""
    early, later = frame_rgb(path, 2), frame_rgb(path, 10)
    if not early or not later:
        return True
    return mean_abs_diff(early, later) < 1.0


def is_flicker(path: str) -> bool:
    previous = b""
    jumps = 0
    for index in range(8):
        raw = frame_rgb(path, index)
        if not raw:
            break
        if previous and mean_abs_diff(previous, raw) > 70:
            jumps += 1
        previous = raw
    return jumps >= 3


def blackframe_count(path: str, ceiling: int = 24) -> int:
    """Frames whose brightest pixel is still black. Letterbox bars and starfields do not count."""
    proc = subprocess.run(
        [
            ffmpeg(), "-hide_banner", "-loglevel", "error", "-i", path,
            "-vf", "scale=640:-2:flags=area,signalstats,metadata=mode=print:key=lavfi.signalstats.YMAX:file=-",
            "-f", "null", "-",
        ],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=900,
    )
    out = (proc.stdout or b"").decode("utf-8", "replace")
    return sum(
        1 for line in out.splitlines()
        if line.startswith("lavfi.signalstats.YMAX=") and float(line.split("=", 1)[1]) <= ceiling
    )


def extract_jpg(path: str, seconds: float, dest: str) -> str:
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    run(base("-ss", f"{seconds:.3f}", "-i", path, "-frames:v", "1", "-vf", "scale=960:-2", dest))
    return dest


def _merge_findings(*groups: list[dict]) -> list[dict]:
    by: dict[int, list[str]] = {}
    for group in groups:
        for item in group:
            index = int(item.get("index", -1))
            if index < 0:
                continue
            codes = by.setdefault(index, [])
            codes.extend(code for code in item.get("codes") or [] if code not in codes)
    return [{"index": index, "codes": codes} for index, codes in sorted(by.items()) if codes]


def inspect_shots(paths: list[str], reviewer=None, plan: dict | None = None) -> list[dict]:
    """Local frame checks, then an optional reviewer that sees continuity across shots."""
    local = []
    for index, path in enumerate(paths):
        codes = []
        if blackframe_count(path) > 0:
            codes.append("black_frame")
        if is_flicker(path):
            codes.append("flicker")
        if index == 0 and opening_is_static(path):
            codes.append("static_opening")
        if codes:
            local.append({"index": index, "codes": codes})
    extra = list(reviewer(paths, plan or {}) or []) if reviewer is not None else []
    return _merge_findings(local, extra)


def _canvas_faults(info: dict, label: str) -> list[str]:
    faults = []
    if (info["width"], info["height"]) != (settings.WIDTH, settings.HEIGHT):
        faults.append(f"{label} is {info['width']}x{info['height']}, not {settings.WIDTH}x{settings.HEIGHT}")
    if info["width"] * 9 != info["height"] * 16:
        faults.append(f"{label} is not 16:9")
    if info["sar"] not in ("1:1", "0:1", "N/A"):
        faults.append(f"{label} has non-square pixels ({info['sar']})")
    if abs(info["fps"] - settings.FPS) > 0.01:
        faults.append(f"{label} runs at {info['fps']:.3f} fps, not {settings.FPS}")
    return faults


def assert_shot(path: str, seconds: int) -> dict:
    info = probe(path)
    faults = _canvas_faults(info, Path(path).name)
    if abs(info["duration"] - seconds) > 0.05:
        faults.append(f"{Path(path).name} is {info['duration']:.2f}s, not {seconds}s")
    if faults:
        raise IntegrityError("; ".join(faults))
    return info


def assert_master(
    path: str,
    *,
    seconds: int,
    shots: list[tuple[str, int]],
    voice_path: str,
    windows: list[tuple[float, float]],
    captions_path: str,
    cues: list[tuple[float, float, str]],
) -> dict:
    """Refuse the film unless the canvas, the cut, the voice, the mix, and the captions agree."""
    info = probe(path)
    problems = _canvas_faults(info, "master")
    if info["video_codec"] != "h264":
        problems.append(f"master codec is {info['video_codec']}")
    if not info["has_audio"] or info["sample_rate"] != 48000 or info["channels"] != 2:
        problems.append("master needs 48 kHz stereo audio")
    if abs(info["duration"] - seconds) > 0.1:
        problems.append(f"master is {info['duration']:.2f}s, not {seconds}s")
    if abs(sum(length for _path, length in shots) - seconds) > 0.01:
        problems.append("shot lengths do not sum to the film")
    for shot_path, length in shots:
        try:
            assert_shot(shot_path, length)
        except IntegrityError as exc:
            problems.append(str(exc))
    for index, (start, end) in enumerate(windows, start=1):
        mean, _peak = volume_levels(voice_path, start=start, length=max(0.2, min(1.2, end - start)))
        if mean <= -35:
            problems.append(f"narration {index} is not heard")
    clock = 0.0
    for index, (_path, length) in enumerate(shots, start=1):
        mean, _peak = volume_levels(path, start=clock, length=length)
        if mean <= -55:
            problems.append(f"the master is silent in shot {index}")
        clock += length
    _mean, peak = volume_levels(path)
    if peak > -0.5:
        problems.append(f"audio peaks at {peak:.1f} dBFS")
    if blackframe_count(path) > 0:
        problems.append("black frames in the master")
    problems.extend(caption_faults(captions_path, cues))
    if problems:
        raise QualityError("; ".join(problems))
    return info


def gcs_paths(job_id: str, shot_count: int) -> dict:
    root = f"scifi/{job_id}"
    return {
        "plan": f"{root}/plan.json",
        "shots": [f"{root}/shots/shot_{index}.mp4" for index in range(1, shot_count + 1)],
        "takes": [f"{root}/takes/shot_{index}/" for index in range(1, shot_count + 1)],
        "master_mix": f"{root}/audio/master_mix.wav",
        "stems": {name: f"{root}/audio/{name}.wav" for name in ("voice", "score", "sfx")},
        "final_film": f"{root}/final_film.mp4",
    }


def gcs_uri(remote: str) -> str:
    return f"gs://{settings.GCS_BUCKET}/{remote}"


def fetch_cached(storage, remote: str, dest: str) -> bool:
    """Production only: reuse an object this job already wrote. Simulation storage always says yes."""
    if not settings.is_production:
        return False
    uri = gcs_uri(remote)
    if not storage.exists(uri):
        return False
    storage.download(uri, dest)
    return True


def persist(storage, job_id: str, *, stems: dict[str, str], master_mix: str, final: str, shot_count: int) -> dict:
    """Upload the audio and the film. The shots were cached as they were made."""
    paths = gcs_paths(job_id, shot_count)
    uris = {
        "stems": {name: storage.upload(local, paths["stems"][name]) for name, local in stems.items()},
        "master_mix": storage.upload(master_mix, paths["master_mix"]),
        "final_film": storage.upload(final, paths["final_film"]),
    }
    if settings.is_production:
        for uri in [*uris["stems"].values(), uris["master_mix"], uris["final_film"]]:
            if not storage.exists(uri):
                raise QualityError(f"missing object {uri}")
    return uris
