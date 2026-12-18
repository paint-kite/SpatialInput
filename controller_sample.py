"""Shared controller data, independent of any gesture recognizer."""

from dataclasses import dataclass


Rotation = tuple[tuple[float, ...], ...]
Stick = tuple[float, float]


@dataclass(frozen=True)
class Sample:
    t: float
    device: int | None
    pose: Rotation | None
    stick: Stick | None
    aim: tuple[float, float, float] | None = None
