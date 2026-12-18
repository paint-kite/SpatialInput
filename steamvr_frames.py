"""SteamVR controller adapter for the public input frame."""

from math import isfinite
import openvr
from overlay_runtime import ControllerReader
from spatial_input import HandState, InputFrame


class SteamVRFrames:
    def __init__(self, source, mode="controller", *, reader=None):
        if mode != "controller":
            raise ValueError("Only controller input is available")
        self.source = source
        self.mode = mode
        self.reader = reader if reader is not None else ControllerReader(source)
        self.epoch = 0

    def reset_origin(self):
        self.epoch += 1

    def read(self, t):
        heading, controllers = self.reader.read(t)
        if heading is None:
            return InputFrame(t, None, (), self.epoch)
        head = self.source.poses[openvr.k_unTrackedDeviceIndex_Hmd]
        pose = tuple(tuple(row) for row in head.mDeviceToAbsoluteTracking.m)
        if not all(isfinite(value) for row in pose for value in row):
            return InputFrame(t, None, (), self.epoch)
        shortcuts = frozenset(side for side, down in self.source.chat_buttons().items() if down)
        hands = tuple(HandState("steamvr-controller", side, h["device"], h["pose"],
                                grip=h["grip"], select=h["trigger"], secondary=h.get("b"),
                                stick=h.get("stick"), tip=h.get("tip"), aim=h.get("aim"),
                                controls=h.get("controls", ()))
                      for side, h in controllers.items())
        return InputFrame(t, pose, hands, self.epoch, shortcuts)
