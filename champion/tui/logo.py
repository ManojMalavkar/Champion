"""The M logo in the header (T9.1; Thinking/Working animation T9.2).

Logo files: ``champion/tui/assets/m_logo.png`` (still: Idle) and ``m_logo.gif``
(animation: Thinking and Working). With Pillow installed both are drawn with
braille dots (2 x 4 dots per cell, dots half the size of half blocks; user's
choice 2 Dec 2026); a white or transparent background becomes the terminal
background, and the image is cropped to the logo first. Without
Pillow or the files, a text M in the logo's blue-to-cyan gradient is shown
(its gradient moves while busy). Error is always the text M in red.

States (T9.2): Idle = still; Thinking (request running, no tool open) = the GIF
at half speed; Working (a tool is open) = the GIF at its own speed. Empty GIF
frames (frame 0 and the last one) are skipped and all frames share one crop box,
so the M does not jump. Reduced motion (``--reduced-motion`` or
``CHAMPION_TUI_REDUCED_MOTION=1``) shows the still logo in every state; the
header title still names the state.
"""

from __future__ import annotations

import os
from pathlib import Path

from rich.style import Style
from rich.text import Text
from textual.reactive import reactive
from textual.widget import Widget

ASSETS = Path(__file__).resolve().parent / "assets"
LOGO_PNG = ASSETS / "m_logo.png"
LOGO_GIF = ASSETS / "m_logo.gif"
LOGO_CELLS = (12, 5)  # width, height in cells (24 x 20 braille dots); at 10 x 4 the M's notch and gap were lost
# braille dot bits by [row][column] inside one cell (U+2800 + bits)
BRAILLE_BITS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))
TEXT_M = ("█▙   ▟█", "██▙ ▟██", "█ ▜█▛ █", "█     █")
GRADIENT = ("#0b3dff", "#0a5cff", "#0a7dff", "#099eff", "#0bbcf7", "#0fd6f5", "#13ecf5")
ERROR_COLOR = "#ff4040"
BUSY_STATES = ("thinking", "working")
SPEED = {"working": 1.0, "thinking": 2.0}  # frame time x this (Thinking = slow pulse)
MIN_FRAME_SECONDS = 0.08  # at most ~12 redraws a second of the 12x5 logo (SSH friendly)
TEXT_PULSE_SECONDS = {"working": 0.15, "thinking": 0.45}  # text-M fallback
REDUCED_MOTION_ENV = "CHAMPION_TUI_REDUCED_MOTION"


def reduced_motion_from_env(env=None) -> bool:
    value = (os.environ if env is None else env).get(REDUCED_MOTION_ENV, "")
    return value.strip().lower() in ("1", "true", "yes", "on")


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
    """The first frame of ``path`` as ``height`` lines of braille dots, or None if Pillow or the file is missing."""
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
    return _braille(frame, _ink_box(frame), width, height)


def gif_frames(path: Path | None, width: int = LOGO_CELLS[0],
               height: int = LOGO_CELLS[1]) -> list[tuple[list[Text], float]]:
    """The non-empty frames of an animated image as (braille lines, seconds), all cropped with one
    box (the union of the frames' boxes). Empty list if Pillow or the file is missing."""
    if path is None:
        return []
    try:
        from PIL import Image, ImageSequence
    except ImportError:
        return []
    try:
        with Image.open(path) as image:
            raw = [(f.convert("RGBA"), f.info.get("duration", 40) or 40) for f in ImageSequence.Iterator(image)]
    except (OSError, ValueError):
        return []
    boxes = [(frame, ms, _ink_box(frame)) for frame, ms in raw]
    shown = [(frame, ms, box) for frame, ms, box in boxes if box is not None]  # frame 0 of m_logo.gif is empty
    if not shown:
        return []
    union = (min(b[0] for _, _, b in shown), min(b[1] for _, _, b in shown),
             max(b[2] for _, _, b in shown), max(b[3] for _, _, b in shown))
    return [(_braille(frame, union, width, height), ms / 1000) for frame, ms, _ in shown]


def _braille(frame, box, width: int, height: int) -> list[Text]:
    """``frame`` cropped to ``box`` on a canvas of width x 2 by height x 4 dots; each cell is one
    braille character in the mean colour of its lit dots (a cell has one colour)."""
    from PIL import Image
    # an image with a transparent background: only transparency is background, so the logo's
    # near-white highlights stay dots (with white = background they left holes at braille size)
    alpha_only = frame.getchannel("A").getextrema()[0] < 128
    if box:
        frame = frame.crop(box)
    dots_w, dots_h = width * 2, height * 4
    scale = min(dots_w / frame.width, dots_h / frame.height)
    size = (max(1, round(frame.width * scale)), max(1, round(frame.height * scale)))
    small = frame.resize(size, Image.LANCZOS)
    canvas = Image.new("RGBA", (dots_w, dots_h), (0, 0, 0, 0))
    canvas.paste(small, ((dots_w - size[0]) // 2, (dots_h - size[1]) // 2))
    lines = []
    for row in range(height):
        line = Text()
        for col in range(width):
            bits, lit = 0, []
            for dy, bit_row in enumerate(BRAILLE_BITS):
                for dx, bit in enumerate(bit_row):
                    pixel = canvas.getpixel((col * 2 + dx, row * 4 + dy))
                    if (pixel[3] >= 128) if alpha_only else not _transparent(pixel):
                        bits |= bit
                        lit.append(pixel)
            if not bits:
                line.append(" ")
                continue
            mean = tuple(sum(p[i] for p in lit) // len(lit) for i in range(3))
            line.append(chr(0x2800 + bits), Style(color=_hex(mean)))
        lines.append(line)
    return lines


def text_lines(color: str | None = None, shift: int = 0) -> list[Text]:
    """The text M; one gradient colour per column (moved by ``shift`` for the busy pulse), or
    ``color`` for every cell."""
    lines = []
    for row in TEXT_M:
        line = Text(" ")
        for col, char in enumerate(row):
            line.append(char, Style(color=color or GRADIENT[(col + shift) % len(GRADIENT)], bold=True))
        lines.append(line)
    return lines


class LogoState(Widget):
    """The logo; ``state`` is one of ``state.RUNTIME_STATES``. Animates only while Thinking or
    Working; when Idle no timer runs (the header does not redraw)."""

    DEFAULT_CSS = "LogoState { width: 12; height: 5; }"
    state = reactive("idle")

    def __init__(self, image_path: Path | None = LOGO_PNG, gif_path: Path | None = LOGO_GIF, *,
                 reduced_motion: bool = False, **kwargs) -> None:
        super().__init__(**kwargs)
        self._image = image_lines(image_path)
        self._frames = gif_frames(gif_path) if not reduced_motion else []
        self.reduced_motion = reduced_motion
        self.frame = 0  # index into the frames (or text pulse step) while busy
        self.frames_shown = 0  # counts animation steps (tests, checks)
        self._timer = None

    @property
    def uses_image(self) -> bool:
        return self._image is not None

    @property
    def frame_count(self) -> int:
        return len(self._frames)

    @property
    def animates(self) -> bool:
        """Whether busy states move: the GIF, or the text M when there is no image."""
        return not self.reduced_motion and (bool(self._frames) or self._image is None)

    @property
    def animating(self) -> bool:
        return self._timer is not None

    def lines(self) -> list[Text]:
        if self.state == "error":
            return text_lines(ERROR_COLOR)
        if self.state in BUSY_STATES and self.animates:
            if self._frames:
                return self._frames[self.frame % len(self._frames)][0]
            return text_lines(shift=self.frame)
        return self._image if self._image is not None else text_lines()

    # ------------------------------------------------------------ animation (T9.2)
    def watch_state(self, old: str, new: str) -> None:
        if new in BUSY_STATES and self.animates:
            if self._timer is None:
                if old not in BUSY_STATES:
                    self.frame = 0
                self._schedule()
        else:
            self._stop()
            self.frame = 0
        self.refresh()

    def _delay(self) -> float:
        if not self._frames:
            return TEXT_PULSE_SECONDS.get(self.state, 0.3)
        # floor first, then the state's speed: most GIF frames are 40 ms, so with the floor last
        # Thinking and Working both became 0.08 s and looked the same
        seconds = max(MIN_FRAME_SECONDS, self._frames[self.frame % len(self._frames)][1])
        return seconds * SPEED.get(self.state, 1.0)

    def _schedule(self) -> None:
        self._timer = self.set_timer(self._delay(), self._advance)

    def _advance(self) -> None:
        self._timer = None
        if self.state not in BUSY_STATES or not self.animates:
            return
        self.frame += 1
        self.frames_shown += 1
        self.refresh()
        self._schedule()

    def _stop(self) -> None:
        if self._timer is not None:
            self._timer.stop()
            self._timer = None

    def on_unmount(self) -> None:
        self._stop()

    def render(self) -> Text:
        return Text("\n").join(self.lines())
