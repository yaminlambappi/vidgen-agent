"""Timed narration, frame-accurate editorial cuts, and deterministic audio mix."""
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
from .storyboard import Storyboard, words
from .local_speech import synthesize

FPS = 24
LEAD_IN = 0.3
CTA_PAUSE = 0.42
AUDIO = ("-ar", "48000", "-ac", "2", "-c:a", "pcm_s24le")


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
    """Obtain word offsets for Chirp audio and require a match to the approved script."""
    session = _speech_session()
    payload = {
        "config": {
            "encoding": "LINEAR16", "sampleRateHertz": 48000, "languageCode": locale,
            "enableWordTimeOffsets": True, "speechContexts": [{"phrases": [text], "boost": 12}],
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
        raise ValueError("Chirp transcript did not match the approved copy")
    points = [float(word["startTime"].removesuffix("s")) for word in recognized]
    end = min(length, float(recognized[-1]["endTime"].removesuffix("s")) + .06)
    return timed_words(tokens, points, end)


def _cloud_line(text: str, path: Path, brief: Brief, budget: Budget, index: int, chirp: bool) -> Line:
    from google.cloud import texttospeech_v1beta1 as tts

    tokens = words(text)
    marked = " ".join(f'<mark name="w{i}"/>{escape(word)}' for i, word in enumerate(tokens))
    ssml = f'<speak>{marked}<mark name="end"/></speak>'
    locale = brief.language
    if chirp:
        name = settings.PROMO_CHIRP_VOICE or f"{locale}-Chirp3-HD-Aoede"
        synth_input, mark_types = tts.SynthesisInput(text=text), []
    else:
        name = settings.PROMO_TIMED_VOICE or ("en-US-Neural2-J" if locale == "en-US" else "")
        synth_input = tts.SynthesisInput(ssml=ssml)
        mark_types = [tts.SynthesizeSpeechRequest.TimepointType.SSML_MARK]

    client = tts.TextToSpeechClient()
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
        before_attempt=lambda: budget.reserve("tts", f"voice/{index}", len(text) if chirp else len(ssml)),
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
    return Line(path, length, timings, "chirp_hd_aligned" if chirp else "cloud_timed_tts")


def local_line(text: str, path: Path, locale: str) -> Line:
    language = locale.lower() if locale.lower() in ("en-us", "en-gb", "pt-br") else locale.split("-")[0]
    choices = tuple(dict.fromkeys((language, "en-us")))
    tokens = words(text)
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
    for choice in choices:
        proc = subprocess.run([executable, "-v", choice, "-s", "153", "-p", "45", "-w", str(path), "--stdin"],
                              input=text, capture_output=True, text=True, timeout=20, check=False)
        if proc.returncode == 0 and path.is_file():
            break
    else:
        raise RuntimeError("local speech synthesis failed")
    length = duration(str(path))
    weights = [max(2, len(re.sub(r"[^\w]", "", word))) for word in tokens]
    end = max(length * 0.75, length - 0.12)
    t = 0.02
    points = []
    for weight in weights:
        points.append(t)
        t += weight / sum(weights) * (end - 0.02)
    return Line(path, length, timed_words(tokens, points, end), "local_espeak_estimated_timing")


def plan_voice(plan: Storyboard, brief: Brief, budget: Budget, root: Path) -> list[Line]:
    if budget.enabled:
        for chirp in (True, False):
            try:
                return [_cloud_line(shot.voiceover, root / f"voice-{index}.wav", brief, budget, index, chirp)
                        for index, shot in enumerate(plan.shots, 1)]
            except Exception:
                continue
    return [local_line(shot.voiceover, root / f"voice-{index}.wav", brief.language)
            for index, shot in enumerate(plan.shots, 1)]


def schedule(plan: Storyboard, lines: list[Line], seconds: int, bpm: float) -> list[Window]:
    """Let measured reads weight scene lengths, with a fixed hook and protected CTA."""
    cta = min(max(2.5, lines[-1].words[-1].end + 0.28), 3.5 if seconds == 15 else 6.0)
    cta_start = round((seconds - cta) * FPS)
    available = cta_start - 2 * FPS
    weight = [line.duration + shot.duration * 0.35 for line, shot in zip(lines[1:4], plan.shots[1:4])]
    boundaries = [0, 2 * FPS]
    ideal = 2 * FPS
    beat = 60 / bpm if bpm > 0 else 1
    for i in range(2):
        ideal += available * weight[i] / sum(weight)
        snap = round(round(ideal / FPS / beat) * beat * FPS)
        target = snap if abs(snap - ideal) <= FPS * 0.19 else round(ideal)
        boundaries.append(min(cta_start - (2 - i) * FPS, max(boundaries[-1] + FPS, target)))
    boundaries += [cta_start, seconds * FPS]
    windows = []
    for index, (begin, end, line) in enumerate(zip(boundaries, boundaries[1:], lines)):
        start = begin / FPS + (LEAD_IN if index == 0 else 0.10)
        tail = CTA_PAUSE if index == 3 else 0.10
        available_voice = end / FPS - start - tail
        windows.append(Window(begin, end - begin, start, max(1, line.words[-1].end / available_voice)))
    return windows


def captions(lines: list[Line], windows: list[Window]) -> list[Word]:
    return [Word(word.text, window.voice_start + word.start / window.speed,
                 window.voice_start + word.end / window.speed)
            for line, window in zip(lines, windows) for word in line.words]


def _stamp(value: float) -> str:
    whole, ms = divmod(round(value * 1000), 1000)
    h, rem = divmod(whole, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def write_srt(cues: list[Word], target: Path) -> None:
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


def _tempo(speed: float) -> str:
    factors = []
    while speed > 2:
        factors.append("atempo=2")
        speed /= 2
    return ",".join([*factors, f"atempo={speed:.8f}"])


def loudness(path: Path) -> dict:
    proc = subprocess.run([ffmpeg(), "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af",
                           "loudnorm=I=-14:TP=-1.8:LRA=8:print_format=json", "-f", "null", "-"],
                          capture_output=True, text=True, check=True, timeout=100)
    return json.loads(proc.stderr[proc.stderr.rfind("{"):proc.stderr.rfind("}") + 1])


def mix(lines: list[Line], windows: list[Window], track: dict, seconds: int, root: Path) -> Path:
    inputs = [arg for line in lines for arg in ("-i", str(line.path))]
    filters = [f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,highpass=f=75,"
               f"atrim=duration={lines[i].words[-1].end + .045:.6f},"
               f"acompressor=threshold=-20dB:ratio=3:attack=5:release=75:makeup=1.6,{_tempo(w.speed)},"
               f"adelay={round(w.voice_start * 48000)}S:all=1[v{i}]" for i, w in enumerate(windows)]
    labels = "".join(f"[v{i}]" for i in range(len(windows)))
    envelope = "0"
    for line, w in zip(lines, windows):
        start = w.voice_start
        end = start + line.words[-1].end / w.speed
        term = f"clip((t-{start - 0.10:.4f})/0.10,0,1)*clip(({end + 0.2:.4f}-t)/0.2,0,1)"
        envelope = f"max({envelope},{term})"
    music_idx = len(lines)
    filters += [
        f"{labels}amix=inputs={music_idx}:normalize=0,apad,atrim=duration={seconds}[voice]",
        f"[{music_idx}:a]aresample=48000,aformat=channel_layouts=stereo,"
        f"volume='pow(10,(-12-12*{envelope})/20)':eval=frame,atrim=duration={seconds},"
        f"afade=t=out:st={seconds - 1.4}:d=1.4[music]",
        "[voice][music]amix=inputs=2:normalize=0:duration=first[m]",
    ]
    raw, master = root / "raw_mix.wav", root / "master_mix.wav"
    run(base(*inputs, "-stream_loop", "-1", "-i", str(track["path"]), "-filter_complex", ";".join(filters),
             "-map", "[m]", "-c:a", "pcm_f32le", str(raw)))
    scan = loudness(raw)
    normalizer = (
        f"loudnorm=I=-14:TP=-1.8:LRA=8:measured_I={scan['input_i']}:measured_LRA={scan['input_lra']}:"
        f"measured_TP={scan['input_tp']}:measured_thresh={scan['input_thresh']}:offset={scan['target_offset']}"
    )
    run(base("-i", str(raw), "-af", normalizer, *AUDIO, "-t", str(seconds), str(master)))
    measured = loudness(master)
    adjustment = min(-14 - float(measured["input_i"]), -1.55 - float(measured["input_tp"]))
    if abs(adjustment) >= 0.15:
        corrected = root / "loudness_corrected.wav"
        run(base("-i", str(master), "-af", f"volume={adjustment:.4f}dB", *AUDIO, str(corrected)))
        corrected.replace(master)
    return master
