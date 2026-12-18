"""System fonts shared by the Pillow panels."""

from functools import lru_cache
import os
from pathlib import Path

from PIL import ImageFont


FONTS = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
FONT_PATH = FONTS / "msyhbd.ttc"
CHINESE = FONT_PATH.is_file()


@lru_cache(maxsize=24)
def font(size, bold=False):
    name = "segoeuib.ttf" if bold else "segoeui.ttf"
    try:
        return ImageFont.truetype(str(FONTS / name), size)
    except OSError:
        return ImageFont.load_default(size=size)


@lru_cache(maxsize=8)
def label_font(size):
    return ImageFont.truetype(str(FONT_PATH), size) if CHINESE else font(size, True)
