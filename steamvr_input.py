"""SteamVR adapter for one or both physical controllers."""

from os import getpid
from pathlib import Path

import openvr
from openvr.error_code import (
    InputError,
    InputError_InvalidDevice,
    InputError_NoData,
    TrackedPropertyError,
)

from controller_sample import Sample


ROOT = Path(__file__).resolve().parent
APP_KEY = "spatial.input.controller"
ROLES = {
    "left": openvr.TrackedControllerRole_LeftHand,
    "right": openvr.TrackedControllerRole_RightHand,
}


class SteamVRInput:
    def __init__(
        self, hand: str, *, overlay: bool = False, chatbox: bool = False,
        pointer: bool = False, touchpad: bool = False
    ):
        if hand != "both" and hand not in ROLES:
            raise ValueError("hand must be 'left', 'right', or 'both'")

        self.system = openvr.init(
            openvr.VRApplication_Overlay if overlay else openvr.VRApplication_Background
        )
        try:
            self.hands = tuple(ROLES) if hand == "both" else (hand,)
            self.touchpad_enabled = bool(chatbox and touchpad)
            self.touchpad_active = False
            self.roles = {name: ROLES[name] for name in self.hands}
            # Preserve the single-hand attributes used by existing callers.
            self.role = self.roles.get(hand)
            self.poses = (openvr.TrackedDevicePose_t * openvr.k_unMaxTrackedDeviceCount)()
            apps = openvr.VRApplications()
            apps.addApplicationManifest(str(ROOT / "spatial_input.vrmanifest"), True)
            apps.identifyApplication(getpid(), APP_KEY)
            self.overlay = openvr.VROverlay()
            self.actions = openvr.VRInput()
            self.actions.setActionManifestPath(str(ROOT / "actions.json"))
            set_count = 1 + int(chatbox) + int(self.touchpad_enabled)
            self.action_sets = (openvr.VRActiveActionSet_t * set_count)()
            self._action_sets_without_touchpad = (
                (openvr.VRActiveActionSet_t * (set_count - 1)).from_buffer(self.action_sets)
                if self.touchpad_enabled else None
            )
            self.action_sets[0].ulActionSet = self.actions.getActionSetHandle("/actions/controller")
            self.sticks = {
                name: self.actions.getActionHandle(f"/actions/controller/in/{name}_stick")
                for name in self.hands
            }
            self.stick = self.sticks.get(hand)
            self.haptic_actions = {}
            for name in self.hands:
                try:
                    self.haptic_actions[name] = self.actions.getActionHandle(
                        f"/actions/controller/out/{name}_haptic"
                    )
                except InputError:
                    # Haptics are optional for older manifests and bindings.
                    pass
            self.pointer_actions = {}
            if pointer:
                for name in self.hands:
                    try:
                        self.pointer_actions[name] = self.actions.getActionHandle(
                            f"/actions/controller/in/{name}_pointer_pose"
                        )
                    except InputError:
                        # Keep working with manifests that predate pointer poses.
                        pass
            self.chat_actions = {}
            if chatbox:
                self.action_sets[1].ulActionSet = self.actions.getActionSetHandle("/actions/shortcuts")
                for name in self.hands:
                    try:
                        self.chat_actions[name] = self.actions.getActionHandle(
                            f"/actions/shortcuts/in/{name}_chat_click"
                        )
                    except InputError:
                        # Older action manifests need not define chat clicks.
                        pass
            if self.touchpad_enabled:
                self.action_sets[2].ulActionSet = self.actions.getActionSetHandle("/actions/touchpad")
            self.requested_controls = frozenset()
            self.control_actions = {}
            self._control_sets = {}
            self._extra_sets = ()
            self._combined_action_sets = {}
            self.stick_origins = {name: None for name in self.hands}
            self.pointer_origins = {name: None for name in self.pointer_actions}
            self.tip_positions = {}
            self.stick_origin = None
        except BaseException:
            openvr.shutdown()
            raise

    def read(self, timestamp: float) -> Sample:
        """Read the selected hand; retained for the original probe interface."""
        if len(self.hands) != 1:
            raise RuntimeError("read() requires a single-hand adapter; use read_hands()")
        return self.read_hands(timestamp)[self.hands[0]]

    def read_hands(self, timestamp: float) -> dict[str, Sample]:
        """Read each configured hand from one shared SteamVR update and pose snapshot."""
        self.update_actions()
        self.system.getDeviceToAbsoluteTrackingPose(
            openvr.TrackingUniverseStanding, 0, self.poses
        )

        samples = {}
        self.tip_positions.clear()
        self._chat_button_states = {hand: False for hand in self.hands}
        for hand in self.hands:
            device = self.system.getTrackedDeviceIndexForControllerRole(self.roles[hand])
            if device == openvr.k_unTrackedDeviceIndexInvalid:
                self.stick_origins[hand] = None
                if hand in self.pointer_origins:
                    self.pointer_origins[hand] = None
                samples[hand] = Sample(timestamp, None, None, None, aim=None)
                continue

            tracked = self.poses[device]
            pose = None
            if tracked.bDeviceIsConnected and tracked.bPoseIsValid:
                pose = tuple(tuple(row) for row in tracked.mDeviceToAbsoluteTracking.m)

            stick = self._read_stick(hand, device)
            self._chat_button_states[hand] = self._read_chat_button(hand, device)
            aim = self._read_pointer(hand, device) if pose is not None and self.pointer_actions else None
            samples[hand] = Sample(timestamp, device, pose, stick, aim=aim)

        if len(self.hands) == 1:
            self.stick_origin = self.stick_origins[self.hands[0]]
        return samples

    def update_actions(self):
        """Commit the configured action sets, optionally excluding touchpad actions."""
        if not self.touchpad_enabled or self.touchpad_active:
            active_sets = self.action_sets
        else:
            active_sets = self._action_sets_without_touchpad
        extras = getattr(self, "_extra_sets", ())
        if not extras:
            return self.actions.updateActionState(active_sets)

        # Build each layout once per configuration. The regular B set may
        # already be active, e.g. while a shortcut also uses that button.
        count = len(active_sets)
        combined = self._combined_action_sets.get(count)
        if combined is None:
            base = {item.ulActionSet for item in active_sets}
            handles = [handle for handle in extras if handle not in base]
            combined = (openvr.VRActiveActionSet_t * (count + len(handles)))()
            for i, handle in enumerate(handles, count):
                combined[i].ulActionSet = handle
            self._combined_action_sets[count] = combined
        for i, item in enumerate(active_sets):
            combined[i] = item
        for i in range(count, len(combined)):
            combined[i].nPriority = active_sets[0].nPriority
        return self.actions.updateActionState(combined)

    @staticmethod
    def _control_set_name(side, name):
        if (side, name) == ("right", "b"):
            return "/actions/touchpad"
        if name in ("a", "b"):
            return f"/actions/controls_{side}_{name}"
        return "/actions/controls_touch"

    def configure_controls(self, requested):
        """Select the optional physical inputs needed by the active interaction."""
        requested = frozenset(requested)
        if requested == self.requested_controls:
            return
        allowed = {"a", "b", "a_touch", "b_touch", "trigger_touch", "stick_touch"}
        if any(side not in ROLES or name not in allowed for side, name in requested):
            raise ValueError("Unknown physical controller input")
        extras = set()
        for side, name in requested:
            key = side, name
            group = self._control_set_name(side, name)
            if key not in self.control_actions:
                try:
                    if group not in self._control_sets:
                        self._control_sets[group] = (
                            self.action_sets[2].ulActionSet if group == "/actions/touchpad" and self.touchpad_enabled
                            else self.actions.getActionSetHandle(group))
                    self.control_actions[key] = self.actions.getActionHandle(f"{group}/in/{side}_{name}")
                except InputError:
                    # A custom or older manifest may not expose this sensor.
                    self.control_actions[key] = None
            if self.control_actions[key] is not None:
                extras.add(self._control_sets[group])
        self.requested_controls = requested
        self._extra_sets = tuple(sorted(extras))
        self._combined_action_sets = {}

    def pulse(self, hand: str, duration: float, frequency: float, amplitude: float) -> bool:
        """Pulse one configured controller, returning False when haptics are unavailable."""
        action = self.haptic_actions.get(hand)
        if action is None:
            return False
        try:
            self.actions.triggerHapticVibrationAction(
                action, 0.0, duration, frequency, amplitude,
                openvr.k_ulInvalidInputValueHandle,
            )
            return True
        except InputError:
            return False

    def _read_pointer(self, hand: str, device: int):
        """Return the SteamVR /pose/tip world-space forward vector for this device."""
        action = self.pointer_actions.get(hand)
        if action is None:
            return None
        try:
            data = self.actions.getPoseActionDataRelativeToNow(
                action, openvr.TrackingUniverseStanding, 0.0,
                openvr.k_ulInvalidInputValueHandle,
            )
            if not data.bActive or not data.activeOrigin:
                self.pointer_origins[hand] = None
                return None
            origin = self.pointer_origins[hand]
            if origin != (data.activeOrigin, device):
                origin_info = self.actions.getOriginTrackedDeviceInfo(data.activeOrigin)
                origin = data.activeOrigin, origin_info.trackedDeviceIndex
                self.pointer_origins[hand] = origin
            if origin[1] != device:
                return None
            tracked = data.pose
            if not tracked.bDeviceIsConnected or not tracked.bPoseIsValid:
                return None
            matrix = tracked.mDeviceToAbsoluteTracking.m
            self.tip_positions[hand] = tuple(row[3] for row in matrix)
            # OpenVR poses are rigid transforms with local +Z backward.
            # SteamVR laser pointers point along local -Z, i.e. minus column 2.
            return (-matrix[0][2], -matrix[1][2], -matrix[2][2])
        except InputError:
            self.pointer_origins[hand] = None
            return None

    def _read_chat_button(self, hand: str, device: int) -> bool:
        """Return this hand's click state only if sourced by its controller."""
        action = self.chat_actions.get(hand)
        if action is None:
            return False
        try:
            data = self.actions.getDigitalActionData(
                action, openvr.k_ulInvalidInputValueHandle
            )
            if not data.bActive or not data.bState or not data.activeOrigin:
                return False
            origin = self.actions.getOriginTrackedDeviceInfo(data.activeOrigin)
            return origin.trackedDeviceIndex == device
        except InputError:
            return False

    def chat_buttons(self) -> dict[str, bool]:
        """Return latest per-hand chat button states from read_hands()."""
        return dict(getattr(self, "_chat_button_states", {hand: False for hand in self.hands}))

    def scene_app_key(self) -> str | None:
        """Return the key for OpenVR's current scene process, if available."""
        try:
            apps = openvr.VRApplications()
            process_id = apps.getCurrentSceneProcessId()
            if not process_id:
                return None
            return apps.getApplicationKeyByProcessId(process_id) or None
        except Exception:
            # Scene transitions and a temporarily unavailable applications
            # interface should not interrupt the input probe.
            return None

    def _read_stick(self, hand: str, device: int):
        """Return stick data only when its active action origin is this hand's device."""
        try:
            analog = self.actions.getAnalogActionData(
                self.sticks[hand], openvr.k_ulInvalidInputValueHandle
            )
            if not analog.bActive or not analog.activeOrigin:
                self.stick_origins[hand] = None
                return None

            cached = self.stick_origins[hand]
            if cached != (analog.activeOrigin, device):
                origin = self.actions.getOriginTrackedDeviceInfo(analog.activeOrigin)
                cached = analog.activeOrigin, origin.trackedDeviceIndex
                self.stick_origins[hand] = cached
            if cached[1] != device:
                return None
            return analog.x, analog.y
        except (InputError_InvalidDevice, InputError_NoData):
            self.stick_origins[hand] = None
            return None

    def describe(self, device: int) -> str:
        try:
            profile = self.system.getStringTrackedDeviceProperty(device, openvr.Prop_ControllerType_String)
            return profile or "unknown profile"
        except TrackedPropertyError:
            return "unknown profile"

    def head_up(self) -> tuple[float, float, float] | None:
        """Return the HMD's world-space +Y unit vector from the latest pose snapshot."""
        tracked = self.poses[openvr.k_unTrackedDeviceIndex_Hmd]
        if not tracked.bPoseIsValid:
            return None
        matrix = tracked.mDeviceToAbsoluteTracking.m
        return (float(matrix[0][1]), float(matrix[1][1]), float(matrix[2][1]))

    def dashboard_open(self) -> bool:
        return bool(self.overlay.isDashboardVisible())

    def close(self):
        openvr.shutdown()
