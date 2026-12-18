"""Shared M2 wrist settings for the practice surface, keyboard and mouse."""

import argparse
from dataclasses import asdict, dataclass, replace
import json

from settings_paths import settings_file

PATH = settings_file("motion-settings.json")
MIN_SPAN, MAX_SPAN = 12, 90
MIN_FILTER, MAX_FILTER = 0, 5


@dataclass(frozen=True)
class MotionProfile:
    mode: str = "m2"
    degrees: float = 36
    invert_y: bool = False
    filter_level: int = 3

    def __post_init__(self):
        if (self.mode != "m2" or type(self.invert_y) is not bool or type(self.degrees) not in (int, float)
                or type(self.filter_level) is not int or not MIN_FILTER <= self.filter_level <= MAX_FILTER
                or not MIN_SPAN <= self.degrees <= MAX_SPAN):
            raise ValueError("Invalid wrist settings")

    def toggle_y(self):
        return replace(self, invert_y=not self.invert_y)

    def tune(self, direction):
        return replace(self, degrees=min(MAX_SPAN, max(MIN_SPAN, self.degrees + direction * 2)))

    @classmethod
    def load(cls, path=PATH):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                return cls()
            # Only v2 used the opposite switch polarity. Preserve the physical direction.
            semantics = data.pop("invert_y_semantics", 1)
            if (type(semantics) is not int or semantics not in (1, 2, 3)
                    or type(data.get("invert_y", False)) is not bool):
                return cls()
            if data.get("mode") in ("m0", "m1"):
                data["mode"] = "m2"
            if semantics == 2 and "invert_y" in data:
                data["invert_y"] = not data["invert_y"]
            return cls(**data)
        except (OSError, ValueError, TypeError):
            return cls()

    def save(self, path=PATH):
        tmp = path.with_suffix(".tmp")
        try:
            data = asdict(self)
            data["invert_y_semantics"] = 3
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(path)
        except OSError as exc:
            print(f"Motion settings not saved: {exc}", flush=True)


def add_motion_options(parser):
    # Keep existing M2 launch scripts working without exposing a mode picker.
    parser.add_argument("--motion", "--motion-mode", type=str.lower, choices=("m2",),
                        help=argparse.SUPPRESS)
    parser.add_argument("--invert-y", action=argparse.BooleanOptionalAction, default=None,
                        help="Invert vertical wrist motion for keyboard and touchpad")
    parser.add_argument("--wrist-span", type=int, choices=range(MIN_SPAN, MAX_SPAN + 1),
                        metavar="12-90", help="Degrees across one panel or primary display")
    parser.add_argument("--filter-level", type=int, choices=range(MIN_FILTER, MAX_FILTER + 1),
                        metavar="0-5", help="Temporary wrist position smoothing level")


class MotionSettings:
    """CLI overrides are temporary. Persist only fields changed in VR."""

    def __init__(self, args):
        self.saved = MotionProfile.load()
        invert_y = getattr(args, "invert_y", None)
        wrist_span = getattr(args, "wrist_span", None)
        filter_level = getattr(args, "filter_level", None)
        self.active = replace(self.saved, degrees=wrist_span or self.saved.degrees,
                              invert_y=self.saved.invert_y if invert_y is None else invert_y,
                              filter_level=self.saved.filter_level if filter_level is None else filter_level)

    def update(self, profile):
        if self.active == profile:
            return
        old, self.active = self.active, profile
        changes = {k: getattr(profile, k) for k in ("invert_y", "degrees", "filter_level")
                   if getattr(old, k) != getattr(profile, k)}
        self.saved = replace(self.saved, **changes)
        self.saved.save()
        print(f"Wrist span: {profile.degrees} deg  invert Y: {profile.invert_y}  "
              f"filter: {profile.filter_level}", flush=True)
