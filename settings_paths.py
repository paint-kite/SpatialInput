"""Keep local source runs and installed Windows builds independent."""

import os
from pathlib import Path
import sys


def settings_file(name):
    if not getattr(sys, "frozen", False):
        return Path(__file__).with_name(name)
    base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    directory = Path(base) / "SpatialInput"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / name
