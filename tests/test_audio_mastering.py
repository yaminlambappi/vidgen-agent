"""Measure real PCM and decoded AAC. All fixtures are generated locally."""
from pathlib import Path
from unittest.mock import Mock

import pytest

from vidgen.cinematic import media
from vidgen.cinematic.schema import CinematicError
from vidgen.utils.audio import AUDIO
from vidgen.utils.media import base, probe, run


def scan(lufs: float, peak: float) -> dict[str, float]:
    # The hypothetical loudnorm output always passes, even when the input fails.
    return {"input_i": lufs, "input_tp": peak, "input_lra": 7.0, "output_i": -14.0, "output_tp": -3.0}


def test_mastering_skips_if_already_compliant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mix = tmp_path / "mix.wav"
    mix.touch()
    monkeypatch.setattr(media, "loudness", lambda _: scan(-14, -2.5))
    monkeypatch.setattr(media, "run", Mock(side_effect=AssertionError("unnecessary render")))
    assert media._master_audio_for_encoding(mix, 30) == mix


def test_mastering_raises_on_missing_file(tmp_path: Path) -> None:
    with pytest.raises(CinematicError, match="non-existent"):
        media._master_audio_for_encoding(tmp_path / "missing.wav", 30)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_audio_is_unverified(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: float) -> None:
    monkeypatch.setattr(media, "loudness", lambda _: scan(bad, -2.5))
    with pytest.raises(CinematicError, match="unverified"):
        media.measure_audio(tmp_path / "silent.wav")


def test_mastering_checks_input_and_preserves_original_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    mix = tmp_path / "mix.wav"
    mix.write_bytes(b"original")
    runner = Mock(side_effect=lambda cmd: Path(cmd[-1]).write_bytes(b"candidate"))
    monkeypatch.setattr(media, "run", runner)
    monkeypatch.setattr(media, "loudness", lambda _: scan(-12.57, -1.25))
    with pytest.raises(CinematicError, match="mastering failed"):
        media._master_audio_for_encoding(mix, 30)
    assert runner.call_count == 4
    assert mix.read_bytes() == b"original"


def test_encoded_peak_overshoot_corrects_from_pcm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mix = tmp_path / "mix.wav"
    mix.write_bytes(b"pcm")
    runner = Mock(side_effect=lambda cmd: Path(cmd[-1]).write_bytes(b"candidate"))
    monkeypatch.setattr(media, "run", runner)
    monkeypatch.setattr(media, "loudness", Mock(side_effect=[
        scan(-14, -.79), scan(-14, -2.3), scan(-14, -2.3), scan(-14, -4), scan(-14, -2.5),
    ]))
    encoded, checks = media.encode_soundtrack(mix, 5)
    assert encoded.is_file() and mix.read_bytes() == b"pcm"
    assert checks[0].failures() and not checks[1].failures()
    assert runner.call_count == 3
    assert str(mix) in runner.call_args_list[1].args[0]


def test_real_dynamic_mix_survives_aac(tmp_path: Path) -> None:
    raw = tmp_path / "raw.wav"
    run(base("-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=5",
             "-af", "volume='if(lt(t,4.8),0.4,10)':eval=frame", *AUDIO, str(raw)))
    mix = media._master_audio_for_encoding(raw, 5, dest=tmp_path / "mix.wav")
    encoded, checks = media.encode_soundtrack(mix, 5)
    info = probe(str(encoded))
    assert info["channels"] == 2 and info["audio_duration"] == pytest.approx(5, abs=.05)
    assert media.measure_audio(mix).audio_true_peak_dbtp < -2
    assert checks[-1] == media.measure_audio(encoded)
    assert not checks[-1].failures()
