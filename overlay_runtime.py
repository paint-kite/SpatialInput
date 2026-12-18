"""Controller snapshots and texture operations shared by SteamVR overlays."""

from ctypes import create_string_buffer
from time import sleep

import openvr
from openvr.error_code import InputError, OverlayError_RequestFailed


class ControllerReader:
    def __init__(self, source):
        self.source = source
        self.paths = {}
        self.actions = {}
        for hand in source.hands:
            self.paths[hand] = source.actions.getInputSourceHandle(f"/user/hand/{hand}")
            for button in ("grip", "trigger"):
                self.actions[hand, button] = source.actions.getActionHandle(
                    f"/actions/controller/in/{hand}_{button}"
                )
        if getattr(source, "touchpad_enabled", False):
            try:
                self.actions["right", "b"] = source.actions.getActionHandle(
                    "/actions/touchpad/in/right_b"
                )
            except InputError:
                # Keep the reader usable with an older manifest or an unbound action.
                pass

    def button(self, hand, name):
        action = self.actions.get((hand, name))
        if action is None:
            action = getattr(self.source, "control_actions", {}).get((hand, name))
        if action is None:
            return None
        try:
            data = self.source.actions.getDigitalActionData(
                action, self.paths[hand]
            )
            # Queries are hand-restricted. A released action can have no
            # origin, but it still arms the next physical press.
            return bool(data.bState) if data.bActive else None
        except InputError:
            return None

    def read(self, t):
        samples = self.source.read_hands(t)
        head = self.source.poses[openvr.k_unTrackedDeviceIndex_Hmd]
        if not head.bPoseIsValid or not head.bDeviceIsConnected:
            return None, {}
        matrix = head.mDeviceToAbsoluteTracking.m
        heading = (-matrix[0][2], -matrix[2][2])
        hands = {}
        requested = sorted(getattr(self.source, "requested_controls", ()))
        for hand, sample in samples.items():
            grip = self.button(hand, "grip")
            if sample.pose is None or grip is None:
                continue
            controls = {name: self.button(hand, name) for side, name in requested if side == hand}
            hands[hand] = dict(device=sample.device, grip=grip,
                               trigger=self.button(hand, "trigger"), stick=sample.stick,
                               position=tuple(row[3] for row in sample.pose), pose=sample.pose,
                               controls=tuple(controls.items()))
            if hand == "right" and getattr(self.source, "touchpad_active", False):
                hands[hand]["b"] = controls["b"] if "b" in controls else self.button(hand, "b")
            if self.source.pointer_actions:
                hands[hand]["aim"] = sample.aim
                hands[hand]["tip"] = self.source.tip_positions.get(hand)
        return heading, hands


def upload(api, handle, image):
    rgba = create_string_buffer(image.tobytes())
    upload_buffer(api, handle, rgba, image.width, image.height)


def upload_buffer(api, handle, rgba, width, height):
    for retry_delay in (0.02, 0.05, 0.1, None):
        try:
            api.setOverlayRaw(handle, rgba, width, height, 4)
            return
        except OverlayError_RequestFailed:
            if retry_delay is None:
                raise
            sleep(retry_delay)


def place(api, handle, x, y, depth):
    pose = openvr.HmdMatrix34_t()
    for i, offset in enumerate((x, y, depth)):
        pose.m[i][i] = 1
        pose.m[i][3] = offset
    api.setOverlayTransformTrackedDeviceRelative(handle, openvr.k_unTrackedDeviceIndex_Hmd, pose)
