"""Local OSC transport for VRChat's chatbox."""

import socket
import time


CHATBOX_LIMIT = 144


def _osc_string(value: str) -> bytes:
    encoded = value.encode("utf-8") + b"\0"
    return encoded + (-(len(encoded)) % 4) * b"\0"


class VrchatDraft:
    """Write a native draft or explicitly submit a message to the local client."""

    def __init__(self, port: int = 9000):
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("port must be an integer from 1 through 65535")
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._destination = ("127.0.0.1", port)

    @staticmethod
    def _validate_text(text: str) -> None:
        if not isinstance(text, str):
            raise TypeError("text must be str")
        if "\0" in text:
            raise ValueError("VRChat chatbox text cannot contain a NUL character")
        if len(text.encode("utf-16-le")) > CHATBOX_LIMIT * 2:
            raise ValueError("VRChat chatbox text is limited to 144 characters")

    def _send(self, text: str, flags: str) -> None:
        self._validate_text(text)
        packet = (
            _osc_string("/chatbox/input")
            + _osc_string(flags)
            + _osc_string(text)
        )
        self._socket.sendto(packet, self._destination)

    def write_draft(self, text: str) -> None:
        self._send(text, ",sFF")

    def send_message(self, text: str) -> None:
        """Send a chatbox message immediately without a notification sound."""
        self._send(text, ",sTF")

    def typing(self, active: bool) -> None:
        """Set VRChat's typing indicator without touching chatbox text."""
        if not isinstance(active, bool):
            raise TypeError("active must be bool")
        packet = _osc_string("/chatbox/typing") + _osc_string(",T" if active else ",F")
        self._socket.sendto(packet, self._destination)

    def close(self) -> None:
        self._socket.close()


class VrchatTyping:
    """Track typing activity and maintain VRChat's transient indicator."""

    IDLE_TIMEOUT = 3.0
    KEEPALIVE_INTERVAL = 2.0

    def __init__(self, chat):
        self._chat = chat
        self._active = False
        self._last_activity = None
        self._last_sent = None

    def _send(self, active: bool, now: float) -> None:
        method = getattr(self._chat, "typing", None)
        if method is None:
            return
        try:
            method(active)
        except OSError:
            # Do not retry a failed keepalive or cancellation at the frame rate.
            self._active = False
            return
        self._active = active
        self._last_sent = now

    def activity(self, now=None) -> None:
        now = time.monotonic() if now is None else now
        self._last_activity = now
        if not self._active:
            self._send(True, now)

    def tick(self, now=None) -> None:
        now = time.monotonic() if now is None else now
        if not self._active:
            return
        if self._last_activity is not None and now - self._last_activity >= self.IDLE_TIMEOUT:
            self._send(False, now)
        elif self._last_sent is None or now - self._last_sent >= self.KEEPALIVE_INTERVAL:
            self._send(True, now)

    def stop(self) -> None:
        if self._active:
            self._send(False, time.monotonic())
