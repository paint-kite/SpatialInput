"""Device-independent, immutable input snapshots. All positions are standing-space metres."""

from dataclasses import dataclass, replace
from typing import Literal, Protocol

Pose = tuple[tuple[float, float, float, float], ...]
Point = tuple[float, float, float]
Method = Literal["controller"]


@dataclass(frozen=True, slots=True)
class HandState:
    """A controller sample. Omit missing devices. None means an unavailable action."""

    source: str
    hand: Literal["left", "right"]
    device: int | str
    pose: Pose
    method: Method = "controller"
    grip: bool = False
    select: bool | None = None
    secondary: bool | None = None
    stick: tuple[float, float] | None = None
    tip: Point | None = None
    aim: Point | None = None
    controls: tuple[tuple[str, bool | None], ...] = ()

    @property
    def position(self):
        return tuple(row[3] for row in self.pose)


@dataclass(frozen=True, slots=True)
class InputFrame:
    """One monotonic sample. A changed epoch invalidates all prior spatial anchors."""

    t: float
    head: Pose | None
    hands: tuple[HandState, ...]
    epoch: int = 0
    shortcuts: frozenset[str] = frozenset()

    @property
    def heading(self):
        if self.head is not None:
            return -self.head[0][2], -self.head[2][2]
        return None

    def for_method(self, method: Method, *, source=None):
        """Select one stream per side. Suppress an ambiguous side until a source is chosen."""
        chosen = tuple(h for h in self.hands if h.method == method and (source is None or h.source == source))
        sides = [h.hand for h in chosen]
        if len(chosen) == len(self.hands) and len(set(sides)) == len(sides):
            return self
        return replace(self, hands=tuple(h for h in chosen if sides.count(h.hand) == 1))

    def buttons(self):
        return {side: side in self.shortcuts for side in ("left", "right")}


class InputProvider(Protocol):
    """A provider supplies the latest frame without queuing old poses or clicks."""

    def read(self, t: float) -> InputFrame: ...

    def reset_origin(self) -> None: ...


def motion_samples(frame: InputFrame):
    """Bridge a selected stream to the existing M2, ray and mouse recognizers."""
    return {
        h.hand: dict(device=(h.source, h.device, h.method), position=h.position, pose=h.pose,
                     grip=h.grip, trigger=h.select, b=h.secondary, stick=h.stick, tip=h.tip, aim=h.aim,
                     controls=dict(h.controls))
        for h in frame.hands
    }
