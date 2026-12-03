"""The still M logo on the welcome card (T9.1).

Logo file: ``champion/tui/assets/m_logo.png``. With Pillow installed it is drawn with
half blocks (two pixels per cell); a white or transparent background becomes the
terminal background, and the image is cropped to the logo first. Without Pillow or
the file, a text M in the logo's blue-to-cyan gradient is shown.

No animation (user, 3 Dec 2026): the M is on the welcome card, which scrolls away with
the conversation, so a moving M showed nothing useful; the running state is shown by
the action block, the hint line, the Stop button and the right panel. The T9.2 GIF
animation and the reduced-motion option were removed.
"""

from __future__ import annotations

from pathlib import Path

from rich.style import Style
from rich.text import Text
from textual.widget import Widget

ASSETS = Path(__file__).resolve().parent / "assets"
LOGO_PNG = ASSETS / "m_logo.png"
LOGO_CELLS = (12, 5)  # width, height in cells (12 x 10 pixels); at 10 x 4 the M's notch and gap were lost
TEXT_M = ("█▙   ▟█", "██▙ ▟██", "█ ▜█▛ █", "█     █")
GRADIENT = ("#0b3dff", "#0a5cff", "#0a7dff", "#099eff", "#0bbcf7", "#0fd6f5", "#13ecf5")


def _hex(pixel) -> str:
    return "#{:02x}{:02x}{:02x}".format(*pixel[:3])


def _transparent(pixel) -> bool:
    r, g, b, a = pixel
    return a < 128 or (r > 235 and g > 235 and b > 235)


def _ink_box(frame):
    """Bounding box of the visible (not white, not transparent) pixels, or None for an empty frame."""
    from PIL import ImageChops
    ink = frame.convert("L").point(lambda v: 255 if v < 236 else 0)
    opaque = frame.getchannel("A").point(lambda a: 255 if a >= 128 else 0)
    return ImageChops.multiply(ink, opaque).getbbox()


def image_lines(path: Path | None, width: int = LOGO_CELLS[0], height: int = LOGO_CELLS[1]) -> list[Text] | None:
    """The first frame of ``path`` as ``height`` lines of half blocks, or None if Pillow or the file is missing."""
    if path is None:
        return None
    try:
        from PIL import Image  # noqa: F401
    except ImportError:
        return None
    try:
        with Image.open(path) as image:
            image.seek(0)
            frame = image.convert("RGBA")
    except (OSError, ValueError):
        return None
    return _half_blocks(frame, _ink_box(frame), width, height)


def _half_blocks(frame, box, width: int, height: int) -> list[Text]:
    from PIL import Image
    if box:
        frame = frame.crop(box)
    scale = min(width / frame.width, height * 2 / frame.height)
    size = (max(1, round(frame.width * scale)), max(1, round(frame.height * scale)))
    small = frame.resize(size, Image.LANCZOS)
    canvas = Image.new("RGBA", (width, height * 2), (0, 0, 0, 0))
    canvas.paste(small, ((width - size[0]) // 2, (height * 2 - size[1]) // 2))
    lines = []
    for row in range(height):
        line = Text()
        for col in range(width):
            top, bottom = canvas.getpixel((col, 2 * row)), canvas.getpixel((col, 2 * row + 1))
            clear_top, clear_bottom = _transparent(top), _transparent(bottom)
            if clear_top and clear_bottom:
                line.append(" ")
            elif clear_top:
                line.append("▄", Style(color=_hex(bottom)))
            elif clear_bottom:
                line.append("▀", Style(color=_hex(top)))
            else:
                line.append("▀", Style(color=_hex(top), bgcolor=_hex(bottom)))
        lines.append(line)
    return lines


def text_lines(color: str | None = None) -> list[Text]:
    """The text M; one gradient colour per column, or ``color`` for every cell."""
    lines = []
    for row in TEXT_M:
        line = Text(" ")
        for col, char in enumerate(row):
            line.append(char, Style(color=color or GRADIENT[col % len(GRADIENT)], bold=True))
        lines.append(line)
    return lines


class LogoState(Widget):
    """The still logo (the name is kept from T9.2; it no longer follows the runtime state): the PNG,
    or the text M without Pillow or the file. No timer: it is drawn once and never redraws on its own."""

    DEFAULT_CSS = "LogoState { width: 12; height: 5; }"

    def __init__(self, image_path: Path | None = LOGO_PNG, **kwargs) -> None:
        super().__init__(**kwargs)
        self._image = image_lines(image_path)

    @property
    def uses_image(self) -> bool:
        return self._image is not None

    def lines(self) -> list[Text]:
        return self._image if self._image is not None else text_lines()

    def render(self) -> Text:
        return Text("\n").join(self.lines())
