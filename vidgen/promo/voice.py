"""Optional voiceover (Gemini TTS / Chirp 3 HD + 3 voice options), beat-grid timing, sidechain mix & cut SFX."""
from __future__ import annotations

import base64
import json
import math
import re
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from xml.sax.saxutils import escape

from vidgen.config import settings
from vidgen.utils.media import base, duration, ffmpeg, run, volume_levels
from vidgen.utils.retry import call_with_retry

from .brief import Brief
from .budget import Budget
from .local_speech import synthesize
from .storyboard import MAX_HOLD_SECONDS, MAX_HOOK_SECONDS, MAX_KEN_BURNS_ACCENT_SECONDS, Storyboard, words

FPS = 24
LEAD_IN = 0.08
AUDIO = ("-ar", "48000", "-ac", "2", "-c:a", "pcm_s24le")

LOCAL_VOICE_PROFILES = (
    {"id": 1, "name": "warm_alto", "espeak_suffix": "+f3", "speed": 150, "pitch": 52, "eq": "equalizer=f=220:width_type=q:width=1:g=3"},
    {"id": 2, "name": "grounded_baritone", "espeak_suffix": "+m3", "speed": 146, "pitch": 36, "eq": "equalizer=f=130:width_type=q:width=1:g=3"},
    {"id": 3, "name": "crisp_conversational", "espeak_suffix": "+f2", "speed": 158, "pitch": 46, "eq": "equalizer=f=2600:width_type=q:width=1:g=2"},
)


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float


@dataclass(frozen=True)
class Line:
    path: Path
    duration: float
    words: list[Word]
    source: str


@dataclass(frozen=True)
class Window:
    first: int
    frames: int
    voice_start: float
    speed: float

    @property
    def start(self) -> float:
        return self.first / FPS

    @property
    def end(self) -> float:
        return (self.first + self.frames) / FPS


def timed_words(tokens: list[str], points: list[float], end: float) -> list[Word]:
    if not tokens or len(tokens) != len(points) or points[0] < 0:
        raise ValueError("missing TTS timepoints")
    ends = [*points[1:], end]
    if any(not math.isfinite(start) or not math.isfinite(stop) or stop <= start
           for start, stop in zip(points, ends)):
        raise ValueError("TTS timepoints are out of order")
    return [Word(text, start, stop) for text, start, stop in zip(tokens, points, ends)]


@lru_cache(maxsize=1)
def _speech_session():
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    return AuthorizedSession(credentials)


def _align(audio: bytes, text: str, tokens: list[str], length: float,
           locale: str, budget: Budget, index: int) -> list[Word]:
    """Obtain word offsets for Chirp 3 HD / Gemini TTS audio and verify against the script."""
    session = _speech_session()
    clean_text = re.sub(r"\[pause\]|\.\.\.", " ", text, flags=re.I)
    payload = {
        "config": {
            "encoding": "LINEAR16", "sampleRateHertz": 48000, "languageCode": locale,
            "enableWordTimeOffsets": True, "speechContexts": [{"phrases": [clean_text], "boost": 12}],
        },
        "audio": {"content": base64.b64encode(audio).decode()},
    }

    def request():
        response = session.post("https://speech.googleapis.com/v1/speech:recognize",
                                json=payload, timeout=30)
        response.raise_for_status()
        return response.json()

    response = call_with_retry(request, "speech-to-text", "standard", f"alignment/{index}", max_attempts=2,
                               before_attempt=lambda: budget.reserve("alignment", f"voice/{index}", math.ceil(length)))
    recognized = [word for part in response.get("results", []) for word in part["alternatives"][0].get("words", [])]

    def normalized(token):
        return re.sub(r"[^\w]", "", token.casefold())

    if [normalized(item["word"]) for item in recognized] != [normalized(token) for token in tokens]:
        raise ValueError("TTS transcript did not match the approved copy")
    points = [float(word["startTime"].removesuffix("s")) for word in recognized]
    end = min(length, float(recognized[-1]["endTime"].removesuffix("s")) + .06)
    return timed_words(tokens, points, end)


def _voice_catalog(locale: str) -> list[str]:
    configured = list(settings.PROMO_VOICE_OPTIONS) or ["Chirp3-HD-Aoede", "Chirp3-HD-Fenrir", "Chirp3-HD-Kore"]
    names = []
    for item in configured[:3]:
        names.append(item if item.startswith(f"{locale}-") else f"{locale}-{item}")
    return names


def _cloud_line(text: str, path: Path, brief: Brief, budget: Budget, index: int,
                *, voice_name: str = "", chirp: bool = True) -> Line:
    from google.cloud import texttospeech_v1beta1 as tts

    tokens = words(text)
    clean_text = re.sub(r"\[pause\]", "...", text, flags=re.I)
    locale = brief.language
    client = tts.TextToSpeechClient()

    if chirp:
        name = voice_name or settings.PROMO_CHIRP_VOICE or f"{locale}-Chirp3-HD-Aoede"
        # Pass style direction when supported by Gemini TTS / Chirp 3 HD.
        input_kwargs = {"text": clean_text}
        if hasattr(tts.SynthesisInput, "prompt") and brief.voice_style:
            input_kwargs["prompt"] = brief.voice_style
        synth_input = tts.SynthesisInput(**input_kwargs)
        mark_types = []
        source_label = "chirp3_hd_aligned"
    else:
        parts = []
        for i, word in enumerate(tokens):
            parts.append(f'<mark name="w{i}"/>{escape(word)}')
            if word.endswith("..."):
                parts.append('<break time="280ms"/>')
        ssml = f'<speak>{" ".join(parts)}<mark name="end"/></speak>'
        name = voice_name or settings.PROMO_TIMED_VOICE or ("en-US-Neural2-J" if locale == "en-US" else "")
        synth_input = tts.SynthesisInput(ssml=ssml)
        mark_types = [tts.SynthesizeSpeechRequest.TimepointType.SSML_MARK]
        source_label = "cloud_timed_tts"

    response = call_with_retry(
        lambda: client.synthesize_speech(
            request=tts.SynthesizeSpeechRequest(
                input=synth_input,
                voice=tts.VoiceSelectionParams(language_code=locale, name=name),
                audio_config=tts.AudioConfig(audio_encoding=tts.AudioEncoding.LINEAR16, sample_rate_hertz=48000),
                enable_time_pointing=mark_types,
            ),
            retry=None, timeout=35,
        ),
        "tts", name or locale, f"voice/{index}", max_attempts=2,
        before_attempt=lambda: budget.reserve("tts", f"voice/{index}", len(clean_text)),
    )
    path.write_bytes(response.audio_content)
    length = duration(str(path))
    mean, _ = volume_levels(str(path))
    if mean <= -50:
        raise ValueError("TTS produced silent audio")
    if chirp:
        timings = _align(response.audio_content, text, tokens, length, locale, budget, index)
    else:
        marks = {mark.mark_name: mark.time_seconds for mark in response.timepoints}
        end = min(length, marks.get("end", length))
        timings = timed_words(tokens, [marks.get(f"w{i}", -1) for i in range(len(tokens))], end)
    return Line(path, length, timings, source_label)


def local_line(text: str, path: Path, locale: str, *, profile_id: int = 1) -> Line:
    profile = LOCAL_VOICE_PROFILES[(profile_id - 1) % len(LOCAL_VOICE_PROFILES)]
    language = locale.lower() if locale.lower() in ("en-us", "en-gb", "pt-br") else locale.split("-")[0]
    choices = tuple(dict.fromkeys((language, "en-us")))
    tokens = words(text)
    if profile_id == 1:
        try:
            length, marks = synthesize(tokens, path, choices)
            timings = timed_words(tokens, [marks.get(f"w{i}", -1) for i in range(len(tokens))],
                                  min(length, marks.get("end", length)))
            return Line(path, length, timings, "local_espeak_word_marks")
        except (ValueError, RuntimeError, OSError):
            pass
    executable = shutil.which("espeak-ng") or shutil.which("espeak")
    if executable is None:
        raise RuntimeError("Install espeak-ng for simulation and offline voice fallback")
    raw = path.with_suffix(".raw.wav")
    clean_text = re.sub(r"\[pause\]", ", ", text, flags=re.I)
    for choice in choices:
        proc = subprocess.run(
            [executable, "-v", f"{choice}{profile['espeak_suffix']}",
             "-s", str(profile["speed"]), "-p", str(profile["pitch"]),
             "-w", str(raw), "--stdin"],
            input=clean_text, capture_output=True, text=True, timeout=20, check=False,
        )
        if proc.returncode == 0 and raw.is_file():
            break
    else:
        raise RuntimeError("local speech synthesis failed")
    run(base("-i", str(raw), "-af", f"aresample=48000,aformat=channel_layouts=stereo,{profile['eq']}", *AUDIO, str(path)))
    raw.unlink(missing_ok=True)
    length = duration(str(path))
    weights = [max(2, len(re.sub(r"[^\w]", "", word))) for word in tokens]
    end = max(length * 0.78, length - 0.10)
    t = 0.02
    points = []
    for weight in weights:
        points.append(t)
        t += weight / sum(weights) * (end - 0.02)
    return Line(path, length, timed_words(tokens, points, end), f"local_{profile['name']}")


def render_voice_options(sample_text: str, brief: Brief, budget: Budget, root: Path) -> list[dict]:
    """Render the same line in 3 distinct voices into voice_options/ so the user can pick by ear."""
    folder = root / "voice_options"
    folder.mkdir(parents=True, exist_ok=True)
    options: list[dict] = []
    if budget.enabled:
        names = _voice_catalog(brief.language)
        for idx, name in enumerate(names, 1):
            slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
            dest = folder / f"option_{idx}_{slug}.wav"
            try:
                line = _cloud_line(sample_text, dest, brief, budget, 100 + idx, voice_name=name, chirp=True)
                options.append({"option": idx, "voice": name, "file": f"voice_options/{dest.name}",
                                "source": line.source, "style_direction": brief.voice_style})
            except Exception:
                line = local_line(sample_text, dest, brief.language, profile_id=idx)
                options.append({"option": idx, "voice": LOCAL_VOICE_PROFILES[idx - 1]["name"],
                                "file": f"voice_options/{dest.name}", "source": line.source,
                                "style_direction": brief.voice_style})
    else:
        for profile in LOCAL_VOICE_PROFILES:
            idx = profile["id"]
            dest = folder / f"option_{idx}_{profile['name']}.wav"
            line = local_line(sample_text, dest, brief.language, profile_id=idx)
            options.append({"option": idx, "voice": profile["name"], "file": f"voice_options/{dest.name}",
                            "source": line.source, "style_direction": brief.voice_style})
    (folder / "manifest.json").write_text(
        json.dumps({"sample_line": sample_text, "selected_option": brief.voice_choice, "options": options},
                   ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return options


def plan_voice(plan: Storyboard, brief: Brief, budget: Budget, root: Path) -> tuple[list[Line | None], list[dict]]:
    """Synthesize voiceover for spoken shots when voiceover is enabled, plus 3 voice_options/ samples."""
    if not brief.uses_voiceover:
        return [None] * len(plan.shots), []

    spoken_indices = [i for i, shot in enumerate(plan.shots) if words(shot.voiceover)]
    if not spoken_indices:
        return [None] * len(plan.shots), []

    sample_text = plan.shots[spoken_indices[0]].voiceover
    options = render_voice_options(sample_text, brief, budget, root)

    selected_voice = ""
    if budget.enabled:
        catalog = _voice_catalog(brief.language)
        selected_voice = catalog[(brief.voice_choice - 1) % len(catalog)]

    lines: list[Line | None] = [None] * len(plan.shots)
    if budget.enabled:
        for chirp in (True, False):
            try:
                for idx in spoken_indices:
                    shot = plan.shots[idx]
                    lines[idx] = _cloud_line(
                        shot.voiceover, root / f"voice-{idx + 1}.wav", brief, budget, idx + 1,
                        voice_name=selected_voice if chirp else "", chirp=chirp,
                    )
                return lines, options
            except Exception:
                lines = [None] * len(plan.shots)
                continue

    if budget.enabled:
        raise ValueError("required Cloud TTS unavailable. Production narration is incomplete")
    for idx in spoken_indices:
        shot = plan.shots[idx]
        lines[idx] = local_line(shot.voiceover, root / f"voice-{idx + 1}.wav",
                                brief.language, profile_id=brief.voice_choice)
    return lines, options


def schedule(plan: Storyboard, lines: list[Line | None], seconds: int, bpm: float) -> list[Window]:
    """Drive cut timing from voiceover + music beat grid while enforcing hook < 1.5s and hold <= 3.0s."""
    total_frames = seconds * FPS
    beat_sec = 60.0 / bpm if bpm > 0 else 0.5
    half_beat_frames = max(6, round(beat_sec * 0.5 * FPS))

    max_hook_frames = int(MAX_HOOK_SECONDS * FPS) - 2  # strictly < 1.5s (max 34 frames at 24fps)
    max_hold_frames = int(MAX_HOLD_SECONDS * FPS)      # <= 3.0s (72 frames at 24fps)
    max_kb_frames = int(MAX_KEN_BURNS_ACCENT_SECONDS * FPS)  # <= 1.0s (24 frames)
    min_shot_frames = round(0.75 * FPS)                # >= 0.75s

    # Compute raw desired frames per shot, weighting by spoken duration when voiceover is present
    # and snapping to the music half-beat grid.
    raw_frames: list[int] = []
    for idx, (shot, line) in enumerate(zip(plan.shots, lines)):
        desired_sec = shot.duration
        if line is not None:
            # Let the natural voice read influence the shot duration without exceeding 3.0s.
            desired_sec = max(desired_sec, min(MAX_HOLD_SECONDS - 0.08, line.words[-1].end + 0.25))
        snapped = round((desired_sec * FPS) / half_beat_frames) * half_beat_frames
        if idx == 0:
            cap = max_hook_frames
        elif shot.source == "ken_burns_accent":
            cap = max_kb_frames
        else:
            cap = max_hold_frames
        floor = round(1.5 * FPS) if shot.source == "end_card" else min_shot_frames
        raw_frames.append(max(floor, min(cap, snapped)))

    # Preserve natural speech. Borrow frames from quiet beats before compressing a line.
    voice_min = [math.ceil((line.words[-1].end / 1.15 + .16) * FPS) if line and line.words else 0
                 for line in lines]
    # Adjust frame counts to sum to exactly total_frames without breaking any per-shot cap.
    diff = total_frames - sum(raw_frames)
    adjustable = [i for i in range(len(raw_frames)) if i != 0 and plan.shots[i].source != "ken_burns_accent"]
    guard = 0
    while diff != 0 and guard < 1000:
        guard += 1
        step = 1 if diff > 0 else -1
        progressed = False
        for i in adjustable:
            if diff == 0:
                break
            cap = max_hold_frames
            floor = round(1.5 * FPS) if plan.shots[i].source == "end_card" else min_shot_frames
            if step < 0:
                floor = max(floor, voice_min[i])
            candidate = raw_frames[i] + step
            if floor <= candidate <= cap:
                raw_frames[i] = candidate
                diff -= step
                progressed = True
        if not progressed:
            break
    if diff != 0:
        raise ValueError(f"Could not fit {len(plan.shots)} shots into {seconds}s within paid-editor hold caps")

    windows: list[Window] = []
    cursor = 0
    for idx, (frames, line) in enumerate(zip(raw_frames, lines)):
        begin = cursor
        cursor += frames
        shot_sec = frames / FPS
        v_start = begin / FPS + (LEAD_IN if idx == 0 else 0.08)
        if line is not None and line.words:
            available_voice = max(0.35, shot_sec - 0.16)
            speed = max(1.0, line.words[-1].end / available_voice)
        else:
            speed = 1.0
        windows.append(Window(begin, frames, v_start, speed))
    return windows


def captions(plan: Storyboard, lines: list[Line | None], windows: list[Window]) -> list[Word]:
    """Emit word captions ONLY for shots whose single text layer is 'captions'."""
    cues: list[Word] = []
    for shot, line, window in zip(plan.shots, lines, windows):
        if shot.text_layer != "captions" or line is None:
            continue
        for word in line.words:
            start = window.voice_start + word.start / window.speed
            end = min(window.end - 0.02, window.voice_start + word.end / window.speed)
            if end > start:
                cues.append(Word(word.text, start, end))
    return cues


def _stamp(value: float) -> str:
    whole, ms = divmod(round(value * 1000), 1000)
    h, rem = divmod(whole, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def write_srt(cues: list[Word], target: Path) -> None:
    if not cues:
        target.write_text("", encoding="utf-8")
        return
    target.write_text("\n".join(f"{i}\n{_stamp(w.start)} --> {_stamp(w.end)}\n{w.text}\n"
                                for i, w in enumerate(cues, 1)), encoding="utf-8")


def choose_music(tone: str) -> dict:
    music = settings.PROMO_ASSETS / "music"
    tracks = json.loads((music / "library.json").read_text())
    tokens = set(re.findall(r"\w+", tone.casefold()))
    ranked = sorted(tracks, key=lambda item: len(tokens.intersection(item["mood"])), reverse=True)
    for track in ranked:
        path = music / track["file"]
        if path.is_file() and track["license"] == "CC0-1.0":
            return {**track, "path": path}
    raise RuntimeError("No playable CC0 music in the bundled library")


def load_sfx_library() -> dict[str, dict]:
    sfx_dir = settings.PROMO_ASSETS / "sfx"
    lib_path = sfx_dir / "library.json"
    if not lib_path.is_file():
        raise RuntimeError("Bundled licensed SFX library missing at assets/sfx/library.json")
    entries = json.loads(lib_path.read_text())
    catalog: dict[str, dict] = {}
    for item in entries:
        path = sfx_dir / item["file"]
        if path.is_file() and item.get("license") == "CC0-1.0":
            catalog[item["name"]] = {**item, "path": path}
    return catalog


def _tempo(speed: float) -> str:
    factors = []
    while speed > 2:
        factors.append("atempo=2")
        speed /= 2
    return ",".join([*factors, f"atempo={speed:.8f}"])


def loudness(path: Path) -> dict:
    proc = subprocess.run([ffmpeg(), "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af",
                           "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                          capture_output=True, text=True, check=True, timeout=100)
    return json.loads(proc.stderr[proc.stderr.rfind("{"):proc.stderr.rfind("}") + 1])


def mix(plan: Storyboard, lines: list[Line | None], windows: list[Window],
        track: dict, seconds: int, root: Path) -> tuple[Path, list[dict]]:
    """Mix music (build+drop), sidechain-ducked under voice when present, plus licensed cut SFX.

    Preserves LRA >= 6 LU while mastering to -14 LUFS and true peak < -1.0 dBTP.
    """
    sfx_lib = load_sfx_library()
    inputs: list[str] = []
    filters: list[str] = []
    input_count = 0

    # 1. Voice bus (optional)
    spoken_pairs = [(i, line, w) for i, (line, w) in enumerate(zip(lines, windows)) if line is not None]
    has_voice = len(spoken_pairs) > 0
    voice_labels = []
    for slot, (_idx, line, w) in enumerate(spoken_pairs):
        in_idx = input_count
        input_count += 1
        inputs += ["-i", str(line.path)]
        trim_end = (line.words[-1].end + 0.05) if line.words else line.duration
        filters.append(
            f"[{in_idx}:a]aresample=48000,aformat=channel_layouts=stereo,highpass=f=75,"
            f"atrim=duration={trim_end:.6f},"
            f"acompressor=threshold=-20dB:ratio=3:attack=5:release=75:makeup=1.8,{_tempo(w.speed)},"
            f"adelay={round(w.voice_start * 48000)}S:all=1[v{slot}]"
        )
        voice_labels.append(f"[v{slot}]")

    if has_voice:
        filters.append(
            f"{''.join(voice_labels)}amix=inputs={len(voice_labels)}:normalize=0,"
            f"apad,atrim=duration={seconds},volume=-1.5dB,asplit=2[voice_out][voice_sc]"
        )

    # 2. Music bus (dynamic build + drop, sidechain-ducked under voice if voice present)
    music_in = input_count
    input_count += 1
    inputs += ["-stream_loop", "-1", "-i", str(track["path"])]
    # Add a clear build-and-drop dynamic arc so the mix achieves LRA >= 6 LU with distinct musical energy.
    if seconds <= 15:
        arc = "volume='if(lt(t,4.5),0.22,if(lt(t,7.0),0.22+0.98*(t-4.5)/2.5,if(lt(t,13.5),1.25,0.30)))':eval=frame,"
    else:
        arc = "volume='if(lt(t,7.5),0.16,if(lt(t,12.5),0.16+1.14*(t-7.5)/5.0,if(lt(t,26.5),1.45,0.22)))':eval=frame,"
    music_base = (
        f"[{music_in}:a]aresample=48000,aformat=channel_layouts=stereo,"
        f"atrim=duration={seconds},{arc}afade=t=in:d=0.4,afade=t=out:st={seconds - 1.4:.2f}:d=1.4"
    )
    if has_voice:
        filters.append(f"{music_base},volume=-1.5dB[music_raw]")
        filters.append(
            "[music_raw][voice_sc]sidechaincompress=threshold=0.03:ratio=4.5:attack=15:release=200:makeup=1[music_out]"
        )
    else:
        filters.append(f"{music_base},volume=-1.0dB[music_out]")

    # 3. Bundled licensed cut SFX (whoosh, hit, riser) placed on cuts
    sfx_events: list[dict] = []
    sfx_labels: list[str] = []
    for idx, (shot, w) in enumerate(zip(plan.shots, windows)):
        if shot.sfx == "none" or shot.sfx not in sfx_lib:
            continue
        item = sfx_lib[shot.sfx]
        if shot.sfx == "riser":
            # Riser builds INTO the cut at w.end
            at = max(0.0, w.end - float(item["duration"]))
            gain_db = -7.0
        elif shot.sfx == "hit":
            at = w.start
            gain_db = -5.0
        else:  # whoosh
            at = max(0.0, w.start - 0.08)
            gain_db = -9.0
        in_idx = input_count
        input_count += 1
        inputs += ["-i", str(item["path"])]
        lbl = f"sfx{len(sfx_labels)}"
        filters.append(
            f"[{in_idx}:a]aresample=48000,aformat=channel_layouts=stereo,"
            f"volume={gain_db:g}dB,adelay={round(at * 48000)}S:all=1[{lbl}]"
        )
        sfx_labels.append(f"[{lbl}]")
        sfx_events.append({"shot_index": idx + 1, "sfx": shot.sfx, "at_sec": round(at, 3), "license": item["license"]})

    # Match a diegetic clock tick with a slower resolving chime at the cut to the card.
    clock = next((w for shot, w in zip(plan.shots, windows) if "hands race" in shot.visual.lower()
                  or "ticking clock" in shot.visual.lower()), None)
    if clock:
        for n, at in enumerate([clock.start + k * .32 for k in range(int((clock.end-clock.start)/.32))]
                               + [windows[-1].start]):
            last = at == windows[-1].start
            pitch, decay = (660, 5) if last else (1320 if n % 2 else 990, 65)
            inputs += ["-f", "lavfi", "-i",
                       f"aevalsrc=0.11*sin(2*PI*{pitch}*t)*exp(-{decay}*t):s=48000:d=1"]
            lbl = f"tick{n}"
            filters.append(f"[{input_count}:a]aformat=channel_layouts=stereo,"
                           f"adelay={round(at*48000)}S:all=1[{lbl}]")
            input_count += 1
            sfx_labels.append(f"[{lbl}]")
            sfx_events.append({"sfx": "chime" if last else "tick", "at_sec": round(at, 3),
                               "license": "original synthesized audio"})
    if sfx_labels:
        filters.append(
            f"{''.join(sfx_labels)}amix=inputs={len(sfx_labels)}:normalize=0,"
            f"apad,atrim=duration={seconds}[sfx_out]"
        )

    # 4. Combine buses
    bus_labels = ["[music_out]"]
    if has_voice:
        bus_labels.insert(0, "[voice_out]")
    if sfx_labels:
        bus_labels.append("[sfx_out]")
    filters.append(
        f"{''.join(bus_labels)}amix=inputs={len(bus_labels)}:normalize=0:duration=first,"
        f"atrim=duration={seconds},asetpts=PTS-STARTPTS[m]"
    )

    raw, master = root / "raw_mix.wav", root / "master_mix.wav"
    run(base(*inputs, "-filter_complex", ";".join(filters),
             "-map", "[m]", "-c:a", "pcm_f32le", str(raw)))

    # 5. Master to -14 LUFS & true peak < -1.0 dBTP WITHOUT squashing LRA below 6 LU.
    # Use -2.6 dBFS limiter ceiling (0.74) so AAC encoding overshoot stays comfortably below -1.0 dBTP.
    scan = loudness(raw)
    gain_db = -14.0 - float(scan["input_i"])
    run(base(
        "-i", str(raw),
        "-af", f"volume={gain_db:.4f}dB,alimiter=limit=0.74:attack=2:release=60:level=0",
        *AUDIO, "-t", str(seconds), str(master),
    ))
    measured = loudness(master)
    residual = -14.0 - float(measured["input_i"])
    if abs(residual) >= 0.25:
        corrected = root / "loudness_corrected.wav"
        run(base(
            "-i", str(master),
            "-af", f"volume={residual:.4f}dB,alimiter=limit=0.74:attack=2:release=60:level=0",
            *AUDIO, "-t", str(seconds), str(corrected),
        ))
        corrected.replace(master)
    return master, sfx_events
