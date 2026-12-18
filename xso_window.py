"""Read XSOverlay's layout state without running IPC on the VR frame loop."""

import json
import threading
from time import monotonic

import websocket
from openvr.error_code import OpenVRError


CLIENT = "VRKeyboardWindowState"
URL = "ws://127.0.0.1:42070/?client=" + CLIENT
_SURFACE_GRACE = 0.4


class XsoWindow:
    def __init__(self, api):
        self.api = api
        self._stop = threading.Event()
        self._layout = False
        self._key = None
        self._reported = False
        self._empty = False
        self._expires = 0
        self._handle = None
        self._handle_key = None
        self._visible_handle = None
        self._verified_key = None
        self._last_live = None

    def __enter__(self):
        self._thread = threading.Thread(target=self._listen, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *args):
        self._stop.set()
        self._thread.join(timeout=1.5)

    def _receive(self, message):
        if not isinstance(message, dict):
            return
        cmd = message.get("command")
        if cmd == "UpdateLayoutModeState":
            self._layout = str(message.get("rawData")).lower() == "true"
            self._expires = monotonic() + 3
            if not self._layout:
                self._last_live = self._verified_key = None
        elif cmd == "UpdateActiveOverlayInformation":
            self._reported = True
            try:
                data = json.loads(message.get("jsonData"))
            except (TypeError, ValueError):
                data = False
            # A cleared toolbar selection is different from a locked surface.
            unlocked = isinstance(data, dict) and not data.get("isInputBlocked", False)
            self._empty = data is None or (unlocked and "key" in data and data["key"] in (None, ""))
            self._key = data.get("key") if unlocked else None
            if not self._empty and not self._key:
                self._last_live = self._verified_key = None
            elif self._key and self._key != self._verified_key:
                self._verified_key = None

    def _listen(self):
        while not self._stop.is_set():
            ws = None
            try:
                ws = websocket.create_connection(URL, timeout=1, suppress_origin=True,
                                                 http_no_proxy=["127.0.0.1"])
                self._expires = monotonic() + 3

                def send(cmd, data=None):
                    ws.send(json.dumps(dict(sender=CLIENT, target="xsoverlay", command=cmd,
                                            jsonData=json.dumps(data) if data else None, rawData=None)))

                send("SubscribeToEvents", ["LayoutMode", "ActiveOverlay"])
                next_poll = monotonic() + 1
                while not self._stop.is_set():
                    if monotonic() >= next_poll:
                        send("RequestLayoutModeState")
                        next_poll = monotonic() + 1
                    try:
                        self._receive(json.loads(ws.recv()))
                    except websocket.WebSocketTimeoutException:
                        pass
                    if monotonic() > self._expires:
                        break
            except (OSError, websocket.WebSocketException, TypeError, ValueError, AttributeError):
                pass
            finally:
                self._layout = False
                self._key = None
                self._reported = False
                self._empty = False
                self._last_live = self._verified_key = None
                self._expires = 0
                self._handle_key = None
                if ws is not None:
                    try:
                        ws.shutdown()
                    except (OSError, websocket.WebSocketException):
                        pass
            self._stop.wait(1)

    def layout_open(self):
        return self._layout and monotonic() < self._expires

    @property
    def active_handle(self):
        """Only expose the visible, interactive surface verified in this frame."""
        if (self._handle_key and self._handle_key == (self._key or (self._empty and self._verified_key))
                and self.layout_open()):
            return self._visible_handle
        return None

    def recovering(self):
        """Keep ownership briefly without permitting output to a missing surface."""
        last = self._last_live
        return (last is not None and self.layout_open() and bool(self._key or self._empty)
                and monotonic() - last < _SURFACE_GRACE)

    def active(self, *, ray=False, engaged=False):
        # ActiveOverlay describes the last toolbar selection. A live native
        # cursor can identify a different window before the first IPC event.
        self._visible_handle = None
        if not self.layout_open():
            self._handle_key = self._verified_key = self._last_live = None
            return False
        key = self._key
        if engaged and self._empty:
            # Windows focus can change without closing the XSO desktop.
            # Revalidate its actual OpenVR surface on every frame.
            key = self._verified_key
        live = bool(ray or (engaged and not self._reported))
        if key and self._visible(key):
            self._verified_key = key
            self._visible_handle = self._handle
            live = True
        if live:
            self._last_live = monotonic()
        return live

    def _visible(self, key):
        try:
            if self._handle_key != key:
                self._handle = self.api.findOverlay(str(key))
                self._handle_key = key
            return (self.api.isOverlayVisible(self._handle)
                    and self.api.getOverlayAlpha(self._handle) > 0.01)
        except OpenVRError:
            self._handle_key = None
            return False
