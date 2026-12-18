"""World-pinned keyboard with a persistent head-local center (meters)."""

from dataclasses import dataclass
import json
from math import cos, dist, isfinite, radians

from settings_paths import settings_file


SETTINGS = settings_file("keyboard-position.json")
DEFAULT = (0.0, -0.235, -0.86)
DESKTOP_Y = -0.53
PANEL_GAP = 0.025
MAX_DOWN_SLOPE = 0.78  # About 38 degrees below the headset's forward direction.
RETURN_ANGLE = 45
RETURN_DISTANCE = 0.55
RETURN_DELAY = 1.5
DRAG_DELAY = 0.18
DRAG_DISTANCE = 0.025


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def delta(a, b):
    return tuple(x - y for x, y in zip(a, b))


def origin(pose):
    return tuple(row[3] for row in pose)


def local(pose, vector):
    return tuple(dot(axis, vector) for axis in tuple(zip(*pose))[:3])


def translated(pose, offset):
    return tuple((*row[:3], row[3] + dot(row[:3], offset)) for row in pose)


def limit(offset):
    # Keep the saved center reachable even after an accidental sweep.
    x, y, z = offset
    depth = max(0.35, min(2.0, -z))
    return (max(-depth, min(depth, x)), max(-depth, min(depth, y)), -depth)


def load_offset(path):
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(values, list) and len(values) == 3 and all(
                type(v) in (int, float) and isfinite(v) for v in values):
            return limit(values)
    except (OSError, ValueError, OverflowError):
        pass
    return DEFAULT


@dataclass
class Hold:
    device: int
    start: float
    distance: float
    point: tuple
    center: tuple
    token: str | None


def ray_point(sample, distance):
    return tuple(p + distance * v for p, v in zip(sample["tip"], sample["aim"]))


class Placement:
    def __init__(self, width, height, path=SETTINGS):
        self.path = path
        self.offset = load_offset(path)
        self.width, self.height = width, height
        self.extra_areas = ()
        self.desktop_panels = None
        self._pinned = None
        self.reference = self.pose = None
        self.cancel()

    def cancel(self):
        self.away_since = None
        self.holds = {}
        self.drag = None
        self.last_time = None
        if self.reference is not None:
            self.pose = self._pinned

    def _below_panels(self, head, panels):
        x, y, z = self.offset
        if not panels:
            # A native cursor alone doesn't describe a window. Respect manual placement.
            return (x, DESKTOP_Y, z) if self.offset == DEFAULT else self.offset
        half_w, half_h = self.width / 2, self.height / 2
        right = max([half_w] + [area[2] for area in self.extra_areas])
        top = max([half_h] + [area[3] for area in self.extra_areas])
        blocks = []
        for outline in panels:
            # Compare visual extents at keyboard depth, even when the two planes
            # are at different distances or the user is looking down at an angle.
            points = [local(head, delta(p, origin(head))) for p in outline]
            if any(pz >= -.05 for _, _, pz in points):
                continue
            xs, ys = zip(*((px * z / pz, py * z / pz) for px, py, pz in points))
            if max(xs) > x - half_w and min(xs) < x + right:
                blocks.append((max(ys), min(ys)))
        # Clear higher panels first so moving down cannot land on a lower one.
        for upper, lower in sorted(blocks, reverse=True):
            if upper > y - half_h and lower < y + top + PANEL_GAP:
                y = min(y, max(z * MAX_DOWN_SLOPE, lower - top - PANEL_GAP))
        return x, y, z

    def pin(self, head, *, manual=False):
        self.reference = head
        offset = self.offset
        if not manual and self.desktop_panels is not None:
            panels = self.desktop_panels()
            if panels is not None:
                offset = self._below_panels(head, panels)
        self._pinned = translated(head, offset)
        self.cancel()

    def hit(self, sample, *, clip=True):
        if sample.get("tip") is None or sample.get("aim") is None or sample["grip"]:
            return None
        x, y, z = local(self.pose, delta(sample["tip"], origin(self.pose)))
        dx, dy, dz = local(self.pose, sample["aim"])
        if dz >= -0.05 or z <= 0:
            return None
        distance = -z / dz
        u, v = x + dx * distance, y + dy * distance
        if (not clip or (abs(u) <= self.width / 2 and abs(v) <= self.height / 2)
                or any(left <= u <= right and bottom <= v <= top
                       for left, bottom, right, top in self.extra_areas)):
            return u, v, distance
        return None

    def press(self, hand, sample, t, token):
        hit = self.hit(sample)
        if hit is None:
            return False
        distance = hit[2]
        self.holds[hand] = Hold(sample["device"], t, distance, ray_point(sample, distance),
                                origin(self.pose), token)
        self.away_since = None
        return True

    def save(self, head):
        self.offset = limit(local(head, delta(origin(self.pose), origin(head))))
        self.pin(head, manual=True)
        try:
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(self.offset), encoding="utf-8")
            temp.replace(self.path)
        except OSError as exc:
            print(f"Cannot save keyboard position: {exc}", flush=True)

    def update(self, t, head, hands):
        """Return taps deferred until release. A drag captures both hands."""
        if self.last_time is not None and t - self.last_time >= 0.15:
            self.cancel()
        self.last_time = t
        taps = {}
        for hand, hold in tuple(self.holds.items()):
            sample = hands.get(hand)
            if (not sample or sample["device"] != hold.device or sample["trigger"] is None
                    or sample.get("aim") is None or sample.get("tip") is None):
                if self.drag:
                    self.cancel()
                    return {}
                del self.holds[hand]
                continue
            if not sample["trigger"]:
                if self.drag:
                    self.save(head)
                    return {}
                del self.holds[hand]
                if hold.token is not None:
                    taps[hand] = hold.token
                continue
            move = delta(ray_point(sample, hold.distance), hold.point)
            if not self.drag and t - hold.start >= DRAG_DELAY and dist(move, (0, 0, 0)) >= DRAG_DISTANCE:
                self.drag = hand
                self.holds = {hand: hold}
            if self.drag:
                center = tuple(p + d for p, d in zip(hold.center, move))
                self.pose = translated(head, limit(local(head, delta(center, origin(head)))))
                # Keep the panel orientation stable while manipulating it.
                self.pose = tuple((*r[:3], s[3]) for r, s in zip(self.reference, self.pose))
                return {}

        if self.holds or taps or any(s["trigger"] or s["grip"] for s in hands.values()):
            self.away_since = None
        else:
            facing = dot(tuple(r[2] for r in head), tuple(r[2] for r in self.reference))
            if (facing >= cos(radians(RETURN_ANGLE))
                    and dist(origin(head), origin(self.reference)) < RETURN_DISTANCE):
                self.away_since = None
            elif self.away_since is None:
                self.away_since = t
            elif t - self.away_since >= RETURN_DELAY:
                self.pin(head)
        return taps
