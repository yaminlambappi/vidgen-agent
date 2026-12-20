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


def test_mastering_skips_if_already_compliant():
    """If audio is already in spec, mastering returns input path unchanged."""
    test_audio = Path("/tmp/test.wav")
    
    # Mock loudness() to return compliant values
    mock_loudness_result = {
        "input_i": -14.0,  # Compliant LUFS
        "input_tp": -2.5,  # Compliant TP (well below -1.0)
        "input_lra": 7.0,
    }
    
    with patch("vidgen.cinematic.media.loudness") as mock_loudness, \
         patch.object(Path, "exists", return_value=True):
        mock_loudness.return_value = mock_loudness_result
        result = _master_audio_for_encoding(test_audio, 30.0)
    
    # Should return the same path without modification
    assert result == test_audio


def test_mastering_raises_on_missing_file():
    """Mastering raises CinematicError if audio file doesn't exist."""
    missing = Path("/nonexistent/audio.wav")
    
    with patch.object(Path, "exists", return_value=False):
        with pytest.raises(CinematicError, match="non-existent"):
            _master_audio_for_encoding(missing, 30.0)


def test_mastering_target_values():
    """Verify default target values for loudness and true-peak."""
    import inspect
    sig = inspect.signature(_master_audio_for_encoding)
    
    # Check default parameter values
    assert sig.parameters["target_lufs"].default == -14.0
    assert sig.parameters["target_tp"].default == -2.0

