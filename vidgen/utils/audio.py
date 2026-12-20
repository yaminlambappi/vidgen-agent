"""Audio constants and utilities for voice, music, and sound design."""
from __future__ import annotations

import subprocess
import json, math, re
from vidgen.config import settings
from vidgen.utils.media import ffmpeg
from pathlib import Path

FPS = 24
AUDIO = ("-ar", "48000", "-ac", "2", "-c:a", "pcm_s24le")


def loudness(path: Path) -> dict:
    proc = subprocess.run([ffmpeg(), "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af",
                           "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                          capture_output=True, text=True, check=True, timeout=100)
    return json.loads(proc.stderr[proc.stderr.rfind("{"):proc.stderr.rfind("}") + 1])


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


def audio_faults(lufs, true_peak, lra, duration, narrated):
    """LRA is descriptive on a short music excerpt. Loudness and headroom still apply."""
    if not all(math.isfinite(x) for x in (lufs, true_peak, lra)):
        return ["silent or unreadable audio measurements"]
    issues = []
    if duration > 15 and lra < 6.0:
        issues.append(f"audio_lra_lu {lra:.2f} < {6.0} LU")
    if abs(lufs + 14.0) > 1.0:
        issues.append(f"audio_loudness_lufs {lufs:.2f} outside -14 +/- 1 LUFS")
    if true_peak >= -1.0:
        issues.append(f"audio_true_peak_dbtp {true_peak:.2f} >= -1.0 dBTP")
    return issues


def local_line(text: str, path: Path, locale: str, *, profile_id: int = 1) -> None:
    """Render a local guide voice for simulation."""
    import shutil
    
    executable = shutil.which("espeak-ng") or shutil.which("espeak")
    if executable is None:
        raise RuntimeError("speech requested but no local synthesizer available")
    # Simple espeak call without word marks
    import subprocess
    import tempfile
    
    with tempfile.TemporaryDirectory() as tmpdir:
        raw = Path(tmpdir) / "raw.wav"
        subprocess.run([executable, "-w", str(raw), "--stdin"], input=text.encode(), check=True, timeout=30)
        
        # Convert to standard audio format
        from vidgen.utils.media import base, run
        run(base("-i", str(raw), *AUDIO, str(path)))


def _voice_catalog(locale: str) -> list[str]:
    """Stub returning default voice names. TODO: Implement proper voice catalog."""
    return [f"{locale}-Chirp3-HD-Aoede", f"{locale}-Chirp3-HD-Fenrir", f"{locale}-Chirp3-HD-Kore"]
