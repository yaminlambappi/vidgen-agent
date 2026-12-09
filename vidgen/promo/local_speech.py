"""Capture word marks from local eSpeak NG synthesis without a cloud call."""
import ctypes as c
import ctypes.util
import wave
from functools import lru_cache
from threading import Lock
from xml.sax.saxutils import escape

_LOCK = Lock()
_AUDIO_SYNCHRONOUS = 2
_DONT_EXIT = 0x8000
_UTF8_SSML = 0x11
_WORD = 1
_MARK = 3


class _EventID(c.Union):
    _fields_ = [("number", c.c_int), ("name", c.c_char_p), ("phoneme", c.c_char * 8)]


class _Event(c.Structure):
    _fields_ = [
        ("kind", c.c_int), ("message", c.c_uint), ("position", c.c_int),
        ("length", c.c_int), ("milliseconds", c.c_int), ("sample", c.c_int),
        ("user_data", c.c_void_p), ("identifier", _EventID),
    ]


_Callback = c.CFUNCTYPE(c.c_int, c.POINTER(c.c_short), c.c_int, c.POINTER(_Event))


@lru_cache(maxsize=1)
def _engine():
    name = ctypes.util.find_library("espeak-ng") or ctypes.util.find_library("espeak")
    if name is None:
        raise RuntimeError("eSpeak shared library is unavailable")
    library = c.CDLL(name)
    library.espeak_SetSynthCallback.argtypes = [_Callback]
    library.espeak_Synth.argtypes = [c.c_char_p, c.c_size_t, c.c_uint, c.c_int, c.c_uint,
                                     c.c_uint, c.c_void_p, c.c_void_p]
    rate = library.espeak_Initialize(_AUDIO_SYNCHRONOUS, 0, None, _DONT_EXIT)
    if rate <= 0:
        raise RuntimeError("eSpeak initialization failed")
    return library, rate


def synthesize(tokens, path, choices):
    audio = bytearray()
    marks = {}
    onsets = {}

    @_Callback
    def collect(samples, count, events):
        if samples and count > 0:
            audio.extend(c.string_at(samples, count * 2))
        if events:
            index = 0
            while events[index].kind:
                event = events[index]
                if event.kind == _MARK:
                    marks[event.identifier.name.decode()] = event.milliseconds / 1000
                elif event.kind == _WORD:
                    onsets.setdefault(event.position - 1, event.milliseconds / 1000)
                index += 1
        return 0

    marked = "<speak>"
    spans = []
    for index, word in enumerate(tokens):
        marked += f'<mark name="w{index}"/>'
        start = len(marked)
        marked += escape(word)
        spans.append((start, len(marked)))
        if index < len(tokens) - 1:
            marked += " "
    script = (marked + '<mark name="end"/></speak>').encode("utf-8")
    with _LOCK:
        library, rate = _engine()
        if not any(library.espeak_SetVoiceByName(choice.encode()) == 0 for choice in choices):
            raise RuntimeError("eSpeak could not select a voice")
        library.espeak_SetParameter(1, 155, 0)  # Speech rate in words per minute.
        library.espeak_SetParameter(3, 45, 0)   # Pitch on eSpeak's 0–100 scale.
        library.espeak_SetSynthCallback(collect)
        try:
            if library.espeak_Synth(script, len(script) + 1, 0, 1, 0, _UTF8_SSML, None, None) or not audio:
                raise RuntimeError("eSpeak returned no speech")
        finally:
            library.espeak_SetSynthCallback(_Callback())
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(audio)
    for i, (start, end) in enumerate(spans):
        word_mark = f"w{i}"
        if word_mark not in marks:
            hits = [onset for pos, onset in onsets.items() if start <= pos < end]
            if hits:
                marks[word_mark] = min(hits)
    return len(audio) / (2 * rate), marks
