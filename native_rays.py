"""Read hand-specific SteamVR cursors without drawing a second laser."""

from dataclasses import dataclass, replace

from openvr.error_code import OpenVRError

from focus_gesture import valid_tip_ray
from panel_rays import intersect_overlay, ray_params


@dataclass(frozen=True)
class NativeRays:
    xso: frozenset[str] = frozenset()
    other: frozenset[str] = frozenset()
    other_available: bool = False
    paused: bool = False
    ovrt: frozenset[str] = frozenset()
    ovrt_connected: bool = False

    def source_for(self, hand):
        if hand in self.xso:
            return "xso"
        if hand in self.ovrt:
            return "ovrt"
        if hand in self.other:
            return "other"
        return None


class DesktopPointer:
    """Sample visible native cursor overlays without depending on app modules."""

    _XSO_KEYS = (
        ("left", "xso.overlay.Raycaster.LeftTracker.VisualCursor"),
        ("right", "xso.overlay.Raycaster.RightTracker.VisualCursor"),
        ("hmd", "xso.overlay.Raycaster.HMD.VisualCursor"),
    )
    # OVR Toolkit also has head and physical-mouse cursors. Neither is a
    # controller hit, and the wrist/desktop surfaces themselves stay visible.
    _OVRT_KEYS = (
        ("left", "VL_SettingsCursorLeftOverlay"),
        ("right", "VL_SettingsCursorRightOverlay"),
    )
    _REFRESH_INTERVAL = 0.5
    _PAUSE_INTERVAL = 0.15

    def __init__(self, api, extra=()):
        self.api = api
        self.extra = tuple(extra)
        self._handles = {name: {} for name in ("xso", "ovrt", "other")}
        self._refresh_at = dict.fromkeys(self._handles, 0.)
        self._pause_until = dict.fromkeys(self._handles, 0.)

    def _refresh(self, t, source, entries):
        if t < self._refresh_at[source]:
            return
        handles = {}
        for hand, key in entries:
            try:
                handle = self.api.findOverlay(key)
            except OpenVRError:
                continue
            if handle:
                handles[hand, key] = handle
        # A quick restart can replace both handles between two lookups. Drop
        # ownership for a frame so a new process cannot inherit a held click.
        old = self._handles[source]
        if source == "ovrt" and old and handles and set(old.values()).isdisjoint(handles.values()):
            self._handles[source] = {}
            self._refresh_at[source] = t
            return
        self._handles[source] = handles
        self._refresh_at[source] = t + self._REFRESH_INTERVAL

    def _visible(self, t, source, entries):
        self._refresh(t, source, entries)
        visible_hands = set()
        handles = self._handles[source]
        for (hand, key), handle in tuple(handles.items()):
            try:
                if self.api.isOverlayVisible(handle) and self.api.getOverlayAlpha(handle) > 0.01:
                    visible_hands.add(hand)
            except OpenVRError:
                del handles[hand, key]
                self._refresh_at[source] = 0.
        if visible_hands:
            self._pause_until[source] = t + self._PAUSE_INTERVAL
        return frozenset(visible_hands)

    def with_xso_surface(self, t, rays, handle, hands, panels):
        """Some XSO builds report a desktop handle without separate cursor overlays."""
        if not handle or rays.xso or self._handles["xso"]:
            return rays
        aimed = set()
        for hand, sample in hands.items():
            if rays.source_for(hand) or not valid_tip_ray(sample):
                continue
            try:
                hit = intersect_overlay(self.api, handle, ray_params(sample))
            except OpenVRError:
                return rays
            if hit and (hand not in panels or hit[0] < panels[hand].distance):
                aimed.add(hand)
        if not aimed:
            return rays
        self._pause_until["xso"] = t + self._PAUSE_INTERVAL
        return replace(rays, xso=frozenset(aimed), paused=True)

    def sample(self, t, *, xso=True):
        if xso:
            xso_hands = self._visible(t, "xso", self._XSO_KEYS)
        else:
            xso_hands = frozenset()
            self._pause_until["xso"] = 0.
        ovrt_hands = self._visible(t, "ovrt", self._OVRT_KEYS)
        other_hands = self._visible(t, "other", self.extra) if self.extra else frozenset()
        # The pause outlives the visible cursor, but never constitutes a hit.
        return NativeRays(xso=xso_hands, ovrt=ovrt_hands, ovrt_connected=bool(self._handles["ovrt"]),
                          other=other_hands, other_available=bool(self._handles["other"]),
                          paused=t < max(self._pause_until.values()))
