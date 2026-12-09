"""Audio engine: narrator voice, ambient score, layered SFX, and the three-track master mix."""
from __future__ import annotations

from functools import reduce
from pathlib import Path
from xml.sax.saxutils import escape

from vidgen.config import settings
from vidgen.scifi.scifi_planner import NARRATION_LEAD, FilmPlan, sfx_layers
from vidgen.utils.media import QualityError, base, duration, run, volume_levels

SAMPLE_RATE = 48000
# Mix gains, each applied to a stem whose peak sits at STEM_PEAK_DB.
VOICE_DB = -3.0
SCORE_DB = -10.0
SCORE_DUCK_DB = -16.0
SFX_DB = -9.0
STEM_PEAK_DB = -0.5
MASTER_LIMIT = 0.841  # -1.5 dBFS, leaves headroom for AAC overshoot
DUCK_ATTACK = 0.25
DUCK_RELEASE = 0.5
# Speech must end this long before the next cut.
NARRATION_CLEARANCE = 0.2

VOICE_FX = {
    "narrator": (
        "highpass=f=60,"
        "equalizer=f=110:width_type=q:width=0.9:g=4,"
        "equalizer=f=3200:width_type=q:width=1.2:g=2,"
        "acompressor=threshold=-26dB:ratio=6:attack=4:release=140:makeup=4:knee=4,"
        "aecho=0.85:0.6:28|61:0.16|0.09"
    ),
    "comms": (
        "highpass=f=150,lowpass=f=3800,"
        "acompressor=threshold=-30dB:ratio=10:attack=2:release=90:makeup=6:knee=2,"
        "asoftclip=type=tanh,"
        "aecho=0.8:0.5:12|23:0.2|0.1"
    ),
}
_STEREO = f"aformat=sample_fmts=fltp:sample_rates={SAMPLE_RATE}:channel_layouts=stereo"
_WAV = ["-ar", str(SAMPLE_RATE), "-ac", "2", "-c:a", "pcm_s24le"]


def build_tts_request(text: str, voice_name: str | None = None) -> dict:
    rate = settings.TTS_SPEAKING_RATE
    pitch = settings.TTS_PITCH
    percent = max(1, int(round(rate * 100)))
    ssml = f'<speak><prosody rate="{percent}%" pitch="{pitch:g}st">{escape(text)}</prosody></speak>'
    return {
        "voice": voice_name or settings.TTS_VOICE,
        "language": settings.TTS_LANGUAGE,
        "speaking_rate": rate,
        "pitch": pitch,
        "ssml": ssml,
    }


def cloud_tts(text: str, path: str, voice_name: str | None = None) -> dict:
    from google.cloud import texttospeech

    request = build_tts_request(text, voice_name)
    client = texttospeech.TextToSpeechClient()
    # Prosody in the SSML carries rate and pitch; AudioConfig stays at unity so they apply once.
    resp = client.synthesize_speech(
        input=texttospeech.SynthesisInput(ssml=request["ssml"]),
        voice=texttospeech.VoiceSelectionParams(language_code=request["language"], name=request["voice"]),
        audio_config=texttospeech.AudioConfig(
            audio_encoding=texttospeech.AudioEncoding.LINEAR16,
            sample_rate_hertz=SAMPLE_RATE,
            speaking_rate=1.0,
            pitch=0.0,
        ),
    )
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(resp.audio_content)
    return request


def write_sim_voice(path: str, seconds: float) -> None:
    """A syllabic tone standing in for speech outside production."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    expr = (
        "0.35*sin(2*PI*140*t)*(0.55+0.45*sin(2*PI*4.3*t))"
        "+0.12*sin(2*PI*280*t)*(0.5+0.5*sin(2*PI*3.1*t))"
    )
    run(base(
        "-f", "lavfi", "-i", f"aevalsrc='{expr}':s={SAMPLE_RATE}:d={max(0.5, seconds):.3f}:c=stereo",
        *_WAV, path,
    ))


def trim_silence(src: str, dst: str) -> float:
    """Strip leading and trailing silence so the line can be timed. Returns its length."""
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    edge = "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05"
    run(base("-i", src, "-af", f"{_STEREO},{edge},areverse,{edge},areverse", *_WAV, dst))
    return duration(dst)


def normalize_peak(src: str, dst: str, target_db: float = STEM_PEAK_DB) -> None:
    _mean, peak = volume_levels(src)
    if peak <= -90:
        raise QualityError(f"{Path(src).name} is silent")
    run(base("-i", src, "-af", f"volume={target_db - peak:.2f}dB", *_WAV, dst))


def render_voice_stem(
    lines: list[tuple[float, float, str | None]],
    seconds: int,
    dst: str,
    fx: str | None = None,
) -> list[tuple[float, float]]:
    """Place each line just after its cut, run the voice chain, and return the spoken windows."""
    chain = VOICE_FX.get(fx or settings.SCIFI_VOICE_FX)
    if chain is None:
        raise QualityError(f"voice fx must be one of {sorted(VOICE_FX)}")
    windows: list[tuple[float, float]] = []
    inputs: list[str] = []
    branches: list[str] = []
    for index, (start, shot_seconds, path) in enumerate(lines, start=1):
        if not path:
            continue
        spoken = duration(path)
        if NARRATION_LEAD + spoken > shot_seconds - NARRATION_CLEARANCE:
            raise QualityError(f"shot {index} narration runs {spoken:.2f}s and overruns its {shot_seconds}s shot")
        begin = start + NARRATION_LEAD
        stream = len(windows)
        windows.append((round(begin, 3), round(begin + spoken, 3)))
        delay = int(round(begin * 1000))
        branches.append(f"[{stream}:a]{_STEREO},adelay={delay}|{delay}[l{stream}]")
        inputs += ["-i", path]
    if not windows:
        raise QualityError("the film has no narration")
    count = len(windows)
    labels = "".join(f"[l{i}]" for i in range(count))
    graph = ";".join(branches) + (
        f";{labels}amix=inputs={count}:duration=longest:normalize=0,"
        f"{chain},apad,atrim=0:{seconds},asetpts=PTS-STARTPTS[v]"
    )
    raw = str(Path(dst).with_suffix(".raw.wav"))
    run(base(*inputs, "-filter_complex", graph, "-map", "[v]", *_WAV, raw))
    normalize_peak(raw, dst)
    return windows


_ROOTS = {"noir": 43.65, "industrial": 41.20, "cosmic": 32.70}


def _score_expr(theme: str, detune: float) -> str:
    tokens = set(theme.split("_"))
    root = next((hz for name, hz in _ROOTS.items() if name in tokens), 36.71) * detune
    parts = [
        f"0.20*sin(2*PI*{root:.3f}*t)",
        f"0.16*sin(2*PI*{root * 1.004:.3f}*t)",
        f"0.11*sin(2*PI*{root * 2:.3f}*t)*(0.6+0.4*sin(2*PI*0.05*t))",
        f"0.07*sin(2*PI*{root * 3:.3f}*t)*(0.5+0.5*sin(2*PI*0.031*t))",
    ]
    if tokens & {"sub", "bass", "dread", "industrial"}:
        parts.append(f"0.22*sin(2*PI*{root / 2:.3f}*t)*(0.7+0.3*sin(2*PI*0.11*t))")
    if tokens & {"pulse", "industrial"}:
        parts.append("0.10*sin(2*PI*55*t)*exp(-9*mod(t,0.75))")
    if tokens & {"choir", "cosmic", "ethereal"}:
        parts.append(f"0.04*sin(2*PI*{root * 8:.3f}*t)*(0.5+0.5*sin(2*PI*0.07*t))")
        parts.append(f"0.03*sin(2*PI*{root * 12.02:.3f}*t)*(0.5+0.5*sin(2*PI*0.05*t+1))")
    return "+".join(parts)


def write_score(path: str, seconds: int, theme: str, seed: int) -> None:
    """The OST stem. A configured score file wins; otherwise a drone built from the theme."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    fade_out = max(0.0, seconds - 3.0)
    raw = str(Path(path).with_suffix(".raw.wav"))
    score_file = settings.SCIFI_SCORE_PATH
    if score_file and Path(score_file).exists():
        run(base(
            "-stream_loop", "-1", "-i", score_file,
            "-af", f"{_STEREO},atrim=0:{seconds},afade=t=in:d=2,afade=t=out:st={fade_out}:d=3",
            "-t", str(seconds), *_WAV, raw,
        ))
    else:
        left, right = _score_expr(theme, 1.0), _score_expr(theme, 1.0015)
        tokens = set(theme.split("_"))
        noise_color = "white" if tokens & {"industrial", "glitch"} else "pink"
        noise_shape = (
            "bandpass=f=1800:width_type=q:width=0.8,tremolo=f=0.4:d=0.5"
            if noise_color == "white" else "lowpass=f=700"
        )
        graph = (
            f"[0:a]lowpass=f=2400[d];"
            f"[1:a]aformat=channel_layouts=stereo,{noise_shape},volume=0.35[n];"
            f"[d][n]amix=inputs=2:duration=first:normalize=0,"
            f"afade=t=in:d=2.5,afade=t=out:st={fade_out}:d=3[s]"
        )
        run(base(
            "-f", "lavfi", "-i", f"aevalsrc='{left}|{right}':s={SAMPLE_RATE}:d={seconds}",
            "-f", "lavfi", "-i",
            f"anoisesrc=color={noise_color}:seed={seed}:amplitude=0.12:d={seconds}:r={SAMPLE_RATE}",
            "-filter_complex", graph, "-map", "[s]", *_WAV, raw,
        ))
    normalize_peak(raw, path)


def _sfx_source(layer: str, seconds: float, seed: int) -> tuple[str, str]:
    """A lavfi source and its shaping chain for one vocabulary layer."""
    d = f"{seconds:.3f}"

    def tone(expr: str, length: str = d) -> str:
        return f"aevalsrc='{expr}':s={SAMPLE_RATE}:d={length}:c=stereo"

    def noise(color: str, amplitude: float, length: str = d) -> str:
        return f"anoisesrc=color={color}:seed={seed}:amplitude={amplitude}:d={length}:r={SAMPLE_RATE}"

    recipes = {
        "impact": (tone("0.9*exp(-2.5*t)*sin(2*PI*(30*t+(40/6)*(1-exp(-6*t))))", f"{min(3.0, seconds):.3f}"),
                   "lowpass=f=220"),
        "horn": (tone(
            "0.32*(sin(2*PI*55*t)+0.6*sin(2*PI*110.4*t)+0.4*sin(2*PI*165*t)+0.25*sin(2*PI*220.7*t))"
            "*min(t/0.8,1)*exp(-0.7*max(t-1.6,0))", f"{min(4.5, seconds):.3f}"),
            "lowpass=f=900"),
        "wind": (noise("pink", 0.6),
                 "bandpass=f=420:width_type=q:width=0.6,tremolo=f=0.23:d=0.7,afade=t=in:d=0.6"),
        "hiss": (noise("white", 0.5, f"{min(1.8, seconds):.3f}"),
                 "highpass=f=2500,afade=t=in:d=0.03,afade=t=out:st=0.25:d=1.5"),
        "hum": (tone("(0.3*sin(2*PI*50*t)+0.15*sin(2*PI*100*t)+0.1*sin(2*PI*150*t))*(0.8+0.2*sin(2*PI*4*t))"),
                "lowpass=f=600"),
        "signal": (tone("0.4*sin(2*PI*1250*t)*lt(mod(t,0.9),0.07)+0.3*sin(2*PI*880*t)*exp(-5*mod(t+0.45,1.8))"),
                   "highpass=f=400"),
        "static": (noise("white", 0.4),
                   "bandpass=f=2200:width_type=q:width=1.2,"
                   "volume='0.25+0.75*gt(sin(2*PI*5.3*t)+sin(2*PI*1.7*t),1.2)':eval=frame"),
        "heartbeat": (tone("0.9*exp(-22*mod(t,1.05))*sin(2*PI*52*t)+0.6*exp(-22*mod(t+0.78,1.05))*sin(2*PI*46*t)"),
                      "lowpass=f=180"),
        "rumble": (noise("brown", 0.9), "lowpass=f=140,afade=t=in:d=0.8"),
        "alarm": (tone("0.35*sin(2*PI*(620*t-(180/PI)*cos(PI*t)))"), "highpass=f=300,lowpass=f=2400"),
        "shimmer": (tone("0.15*sin(2*PI*1320*t)*(0.5+0.5*sin(2*PI*0.21*t))"
                         "+0.1*sin(2*PI*1980.6*t)*(0.5+0.5*sin(2*PI*0.13*t+1))"),
                    "afade=t=in:d=1"),
    }
    if layer not in recipes:
        raise QualityError(f"no sound for sfx layer {layer}")
    return recipes[layer]


def write_sfx(path: str, plan: FilmPlan, seed: int) -> list[dict]:
    """Every shot's cue starts on its cut and rings a second past it. Returns the cue sheet."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    seconds = plan.duration_seconds
    inputs: list[str] = []
    branches: list[str] = []
    sheet = []
    for shot in plan.shots:
        start = shot.start_sec
        length = min(shot.duration_sec + 1.0, seconds - start)
        layers = sfx_layers(shot.sfx_cue)
        distant = "distant" in shot.sfx_cue.split("_")
        for layer_index, layer in enumerate(layers):
            source, shape = _sfx_source(layer, length, seed + shot.shot_id * 31 + layer_index)
            if distant:
                shape += ",lowpass=f=1400,aecho=0.8:0.7:180|420:0.35|0.2,volume=-4dB"
            delay = int(round(start * 1000))
            index = len(inputs) // 4
            branches.append(
                f"[{index}:a]{_STEREO},{shape},volume=0.7,"
                f"apad,atrim=0:{length:.3f},afade=t=out:st={max(0.0, length - 0.4):.3f}:d=0.4,"
                f"adelay={delay}|{delay}[x{index}]"
            )
            inputs += ["-f", "lavfi", "-i", source]
        sheet.append({"shot_id": shot.shot_id, "at": start, "cue": shot.sfx_cue, "layers": layers})
    count = len(inputs) // 4
    labels = "".join(f"[x{i}]" for i in range(count))
    graph = ";".join(branches) + (
        f";{labels}amix=inputs={count}:duration=longest:normalize=0,"
        f"apad,atrim=0:{seconds},asetpts=PTS-STARTPTS[s]"
    )
    raw = str(Path(path).with_suffix(".raw.wav"))
    run(base(*inputs, "-filter_complex", graph, "-map", "[s]", *_WAV, raw))
    normalize_peak(raw, path)
    return sheet


def duck_expression(windows: list[tuple[float, float]], free_db: float = SCORE_DB, duck_db: float = SCORE_DUCK_DB) -> str:
    """Score gain over time: free_db in the open, ramping to duck_db under every spoken window."""
    terms = [
        f"clip((t-{start - DUCK_ATTACK:.3f})/{DUCK_ATTACK},0,1)*clip(({end + DUCK_RELEASE:.3f}-t)/{DUCK_RELEASE},0,1)"
        for start, end in windows
    ] or ["0"]
    duck = reduce(lambda left, right: f"max({left},{right})", terms)
    return f"pow(10,({free_db:g}+({duck_db - free_db:g})*{duck})/20)"


def mix_master(voice: str, score: str, sfx: str, dst: str, seconds: int, windows: list[tuple[float, float]]) -> None:
    """Voice at -3 dB, score at -10 dB ducking to -16 dB under speech, SFX at -9 dB, then a limiter."""
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    graph = (
        f"[0:a]{_STEREO},volume={VOICE_DB:g}dB[v];"
        f"[1:a]{_STEREO},volume='{duck_expression(windows)}':eval=frame[s];"
        f"[2:a]{_STEREO},volume={SFX_DB:g}dB[x];"
        f"[v][s][x]amix=inputs=3:duration=longest:normalize=0,"
        f"atrim=0:{seconds},asetpts=PTS-STARTPTS,"
        f"alimiter=limit={MASTER_LIMIT}:attack=5:release=80:level=0[m]"
    )
    run(base("-i", voice, "-i", score, "-i", sfx, "-filter_complex", graph, "-map", "[m]", *_WAV, dst))


def speech_windows_heard(path: str, windows: list[tuple[float, float]], floor_db: float = -35.0) -> list[int]:
    """1-based indexes of windows where the stem is too quiet to be speech."""
    quiet = []
    for index, (start, end) in enumerate(windows, start=1):
        mean, _peak = volume_levels(path, start=start, length=max(0.2, min(1.2, end - start)))
        if mean <= floor_db:
            quiet.append(index)
    return quiet
