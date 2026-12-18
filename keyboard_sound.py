"""Small synthesized keyboard click playback for Windows."""

import ctypes
import math
import random
import wave
from io import BytesIO


_SAMPLE_RATE = 22050
_DURATION = 0.044
_IS_WINDOWS = hasattr(ctypes, "WinDLL")
_SND_ASYNC = 0x0001
_SND_NODEFAULT = 0x0002
_SND_MEMORY = 0x0004


def click_wav():
    """Return a deterministic, short mono PCM click as a complete WAV file."""
    count = round(_SAMPLE_RATE * _DURATION)
    rng = random.Random(9527)
    samples = []
    body = 0.0
    for index in range(count):
        t = index / _SAMPLE_RATE
        # A short contact transient followed by the damped keycap resonance.
        grain = rng.uniform(-1., 1.)
        body += .38 * (grain - body)
        attack = .24 * grain * math.exp(-t * 730)
        ring = (.17 * math.sin(math.tau * 735 * t) + .09 * math.sin(math.tau * 1540 * t))
        sample = (attack + ring * math.exp(-t * 230) + .32 * body * math.exp(-t * 129))
        sample *= min(1., index / 5., (count-1-index)/60.)
        samples.append(round(sample * 32767))

    payload = BytesIO()
    with wave.open(payload, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(_SAMPLE_RATE)
        wav.writeframes(b"".join(int(value).to_bytes(2, "little", signed=True)
                                  for value in samples))
    return payload.getvalue()


def _load_playsound():
    if not _IS_WINDOWS:
        return None
    try:
        winmm = ctypes.WinDLL("winmm", use_last_error=True)
        play = winmm.PlaySoundW
        play.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint)
        play.restype = ctypes.c_int
        return play
    except (AttributeError, OSError):
        return None


class KeyboardSound:
    """Play the synthesized click asynchronously through the Windows default device."""

    def __init__(self):
        self._buffer = ctypes.create_string_buffer(click_wav())
        self._play_sound = _load_playsound()

    def play(self):
        """Start a click without waiting for playback to finish."""
        if self._buffer is None or self._play_sound is None:
            return False
        try:
            # The same immutable buffer outlives all asynchronous playback.
            flags = _SND_MEMORY | _SND_ASYNC | _SND_NODEFAULT
            return bool(self._play_sound(ctypes.cast(self._buffer, ctypes.c_void_p), None, flags))
        except (OSError, TypeError, ValueError):
            return False

    def close(self):
        """Stop playback and release the retained native buffer."""
        if self._buffer is None:
            return
        if self._play_sound is not None:
            try:
                self._play_sound(None, None, 0)
            except (OSError, TypeError, ValueError):
                pass
        self._buffer = None
