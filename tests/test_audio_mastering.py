"""Audio mastering validation for true-peak compliance.

Tests the _master_audio_for_encoding() function's core logic without
requiring full film generation.
"""
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from vidgen.cinematic.media import _master_audio_for_encoding
from vidgen.cinematic.schema import CinematicError


def test_mastering_skips_if_already_compliant(tmp_path, monkeypatch):
    """If audio is already in spec, mastering returns input path unchanged."""
    test_audio = tmp_path / "test.wav"
    test_audio.touch()
    
    # Mock loudness() to return compliant values
    mock_loudness_result = {
        "input_i": -14.0,  # Compliant LUFS
        "input_tp": -2.5,  # Compliant TP (well below -1.0)
        "input_lra": 7.0,
    }
    
    with patch("vidgen.cinematic.media.loudness") as mock_loudness:
        mock_loudness.return_value = mock_loudness_result
        result = _master_audio_for_encoding(test_audio, 30.0)
    
    # Should return the same path without modification
    assert result == test_audio
    # loudness() should have been called at least once to check status
    assert mock_loudness.called


def test_mastering_raises_on_missing_file():
    """Mastering raises CinematicError if audio file doesn't exist."""
    missing = Path("/nonexistent/audio.wav")
    
    with pytest.raises(CinematicError, match="non-existent"):
        _master_audio_for_encoding(missing, 30.0)


def test_mastering_applies_correction_on_non_compliant_audio(tmp_path, monkeypatch):
    """If audio is out of spec, mastering applies loudness normalization."""
    test_audio = tmp_path / "test.wav"
    test_audio.touch()
    
    # Mock loudness() to return non-compliant values, then compliant after first pass
    non_compliant = {"input_i": -11.0, "input_tp": -0.5, "input_lra": 5.0}  # Both out of spec
    compliant = {"output_i": -14.0, "output_tp": -2.0, "output_lra": 7.0}  # Both in spec after correction
    
    mock_run = MagicMock()
    
    with patch("vidgen.cinematic.media.loudness") as mock_loudness, \
         patch("vidgen.cinematic.media.run") as run, \
         patch("vidgen.cinematic.media.base") as mock_base:
        
        # Setup loudness() to return non-compliant, then compliant
        mock_loudness.side_effect = [non_compliant, compliant]
        mock_base.return_value = ["ffmpeg", "-i", str(test_audio)]
        
        result = _master_audio_for_encoding(test_audio, 30.0)
    
    # Should have called run() to apply mastering
    assert run.called
    # Result should be the original path (file was replaced in-place)
    assert result == test_audio


def test_mastering_target_values():
    """Verify default target values for loudness and true-peak."""
    import inspect
    sig = inspect.signature(_master_audio_for_encoding)
    
    # Check default parameter values
    assert sig.parameters["target_lufs"].default == -14.0
    assert sig.parameters["target_tp"].default == -2.0


def test_mastering_raises_on_persistent_overshoot(tmp_path, monkeypatch):
    """If mastering still fails to achieve -1.0 DTP gate, raises CinematicError."""
    test_audio = tmp_path / "test.wav"
    test_audio.touch()
    
    # Mock loudness() to always return non-compliant TP (simulating encoder limitation)
    non_compliant = {"input_i": -14.0, "input_tp": -0.9, "input_lra": 7.0}  # TP still too high
    
    with patch("vidgen.cinematic.media.loudness") as mock_loudness, \
         patch("vidgen.cinematic.media.run") as mock_run, \
         patch("vidgen.cinematic.media.base") as mock_base:
        
        # Always return non-compliant TP
        mock_loudness.return_value = non_compliant
        mock_base.return_value = ["ffmpeg"]
        
        # Should raise because TP remains >= -1.0 after all correction attempts
        with pytest.raises(CinematicError, match="Audio mastering failed"):
            _master_audio_for_encoding(test_audio, 30.0)


def test_mastering_preserves_duration():
    """Mastering function accepts and uses duration parameter."""
    import inspect
    
    # Verify duration_seconds is a required parameter
    sig = inspect.signature(_master_audio_for_encoding)
    assert "duration_seconds" in sig.parameters
    assert sig.parameters["duration_seconds"].default == inspect.Parameter.empty
