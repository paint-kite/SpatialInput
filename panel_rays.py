"""Use the same tracked tip ray for all of our interactive surfaces."""

from dataclasses import dataclass
from math import dist, isfinite

import openvr
from openvr.error_code import OpenVRError

from focus_gesture import valid_tip_ray


def ray_params(sample):
    params = openvr.VROverlayIntersectionParams_t()
    params.eOrigin = openvr.TrackingUniverseStanding
    params.vSource.v[:] = sample["tip"]
    params.vDirection.v[:] = sample["aim"]
    return params


def intersect_overlay(api, handle, params):
    found, hit = api.computeOverlayIntersection(handle, params)
    if (found and 0 < hit.fDistance < float("inf")
            and all(isfinite(value) for value in hit.vUVs.v)):
        return hit.fDistance, tuple(hit.vUVs.v)
    return None


def panel_outline(api, handle):
    """Sample both edges in standing space, including the middle of curved screens."""
    def sample(width, height):
        points = []
        for v in (0., height):
            for u in (0., width * .5, width):
                pose = api.getTransformForOverlayCoordinates(
                    handle, openvr.TrackingUniverseStanding, openvr.HmdVector2_t(u, v))
                point = tuple(pose.m[i][3] for i in range(3))
                if not all(isfinite(value) for value in point):
                    return ()
                points.append(point)
        if dist(points[0], points[2]) < .02 or dist(points[1], points[4]) < .02:
            return ()
        return tuple(points)

    try:
        points = sample(1., 1.)
        if not points:
            # Some panels use pixel-sized mouse coordinates instead of unit UVs.
            width, height = api.getOverlayMouseScale(handle).v
            if width > 1 and height > 1 and isfinite(width) and isfinite(height):
                points = sample(width, height)
        return points
    except (OpenVRError, AttributeError, TypeError, ValueError):
        # A window can disappear between visibility checking and keyboard pinning.
        return ()


@dataclass(frozen=True)
class PanelHit:
    """A registered overlay key, or None for our built-in keyboard."""

    key: str | None
    distance: float
    uv: tuple[float, float]


class PanelRays:
    """Resolve visible, explicitly registered local panels in standing space."""

    def __init__(self, api, keys=()):
        self.api = api
        self.keys = tuple(dict.fromkeys(keys))
        self.handles = {}
        self.visible = {}
        self.refresh_at = 0

    def refresh(self, t):
        if not self.keys:
            return
        if t >= self.refresh_at:
            self.handles.clear()
            for key in self.keys:
                try:
                    handle = self.api.findOverlay(key)
                    if handle:
                        self.handles[key] = handle
                except OpenVRError:
                    pass
            self.refresh_at = t + .5
        self.visible.clear()
        for key, handle in self.handles.items():
            try:
                if self.api.isOverlayVisible(handle) and self.api.getOverlayAlpha(handle) > .01:
                    self.visible[key] = handle
            except OpenVRError:
                self.refresh_at = 0

    def hits(self, hands, keyboard=None):
        """Return the nearest panel per hand. The keyboard keeps its own cutouts."""
        hits = {}
        if not self.visible and keyboard is None:
            return hits
        for hand, sample in hands.items():
            if not valid_tip_ray(sample):
                continue
            if keyboard is not None and keyboard.pose is not None:
                hit = keyboard.hit(sample)
                if hit:
                    x, y, distance = hit
                    hits[hand] = PanelHit(None, distance,
                                          (.5 + x / keyboard.width, .5 - y / keyboard.height))
            if not self.visible:
                continue
            params = ray_params(sample)
            for key, handle in self.visible.items():
                try:
                    hit = intersect_overlay(self.api, handle, params)
                except OpenVRError:
                    self.refresh_at = 0
                    continue
                if hit and (hand not in hits or hit[0] < hits[hand].distance):
                    hits[hand] = PanelHit(key, *hit)
        return hits
