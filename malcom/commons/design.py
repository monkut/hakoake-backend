"""Hakoake design system — single source of truth for colors, fonts, and layout helpers.

The visual language is a sheet of printed paper on a dark live-house wall. The
artist's name fills the sheet in Shippori Mincho B1 Bold. Numbers, dates and labels
are Barlow Condensed Bold. Both are committed under commons/fonts/. Japanese text
outside the big names is Noto Sans CJK JP.

The Instagram images (commons/instagram_images.py) and the video slides
(houses/functions.py) import constants and helpers from this module. Keep new
constants here, not in either caller.
"""

from __future__ import annotations

import functools
import logging
from itertools import combinations, pairwise
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import numpy as np
import qrcode
from django.conf import settings
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

type Font = ImageFont.FreeTypeFont | ImageFont.ImageFont

# --- Palette ---
PAPER_BLACK = (14, 11, 8)  # warm near-black, NOT cold navy
AGED_CREAM = (242, 235, 216)  # paper; primary text on dark
FLYER_RED = (232, 68, 42)  # vermilion, the single accent; only for large text and whole sheets
ASH = (182, 173, 158)  # small text on PAPER_BLACK
INK_GRAY = (92, 84, 74)  # small text on AGED_CREAM
PAPER_CORE = (252, 248, 238)  # the raw fibre that shows where a sheet is torn

# Photos are cropped near their top, where the faces are.
PHOTO_FOCUS_Y = 0.08

PAPER_BLACK_WASH = (14, 11, 8, 210)  # over the brand background photo

# --- Spacing scale (8px base) ---
SP_XS = 8
SP_SM = 16
SP_MD = 24
SP_LG = 48
SP_XL = 96
SP_XXL = 144

# --- Canvas sizes ---
INSTAGRAM_SQUARE = (1080, 1080)
VIDEO_WIDESCREEN = (1920, 1080)
VIDEO_SHORTS = (1080, 1920)  # 9:16 vertical, for YouTube Shorts

# --- Fonts ---
_FONTS_DIR = Path(__file__).resolve().parent / "fonts"
_SHIPPORI_BOLD = _FONTS_DIR / "ShipporiMinchoB1-Bold.ttf"
_BARLOW_CONDENSED_BOLD = _FONTS_DIR / "BarlowCondensed-Bold.ttf"

# Display font fallback chain. Shippori Mincho B1 Bold is the primary editorial
# display face (committed under commons/fonts/). Noto Serif CJK JP Bold is a
# system-installed fallback with a compatible mincho aesthetic. Final fallback
# is the Noto Sans CJK JP Bold that the body face uses.
_DISPLAY_FALLBACKS: tuple[tuple[Path, int | None], ...] = (
    (_SHIPPORI_BOLD, None),
    (Path("/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc"), 0),
    (Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"), 0),
    (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"), None),
)

# Body font fallback chains. Noto Sans CJK JP is the workhorse — Latin + full
# Japanese (kanji + kana). DejaVu is a last-resort Latin-only fallback.
_BODY_BOLD_FALLBACKS: tuple[tuple[Path, int | None], ...] = (
    (Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"), 0),
    (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"), None),
)
_BODY_REGULAR_FALLBACKS: tuple[tuple[Path, int | None], ...] = (
    (Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"), 0),
    (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), None),
)

# Numbers, dates and Latin labels. Latin only: use label_font_for() for text that may be Japanese.
_LABEL_FALLBACKS: tuple[tuple[Path, int | None], ...] = ((_BARLOW_CONDENSED_BOLD, None), *_BODY_BOLD_FALLBACKS)
_LAST_LATIN_CODEPOINT = 0x24F


def _load_font(
    fallbacks: tuple[tuple[Path, int | None], ...],
    size: int,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Walk a fallback chain and return the first usable font; never raise."""
    for path, index in fallbacks:
        try:
            if index is not None:
                return ImageFont.truetype(str(path), size, index=index)
            return ImageFont.truetype(str(path), size)
        except (OSError, ValueError):
            continue
    logger.warning("No usable TrueType font found in fallback chain; using PIL default")
    return ImageFont.load_default()


def display_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Editorial display face: Shippori Mincho B1 Bold → Noto Serif CJK → Noto Sans CJK."""
    return _load_font(_DISPLAY_FALLBACKS, size)


def body_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Body face: Noto Sans CJK JP (Regular or Bold) → DejaVu."""
    return _load_font(_BODY_BOLD_FALLBACKS if bold else _BODY_REGULAR_FALLBACKS, size)


def bold_body_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Bold body face, in the form that fit_text takes."""
    return body_font(size, bold=True)


def label_font(size: int) -> Font:
    """Condensed Latin face for numbers, dates and labels: Barlow Condensed Bold → Noto Sans CJK."""
    return _load_font(_LABEL_FALLBACKS, size)


def label_font_for(text: str) -> Callable[[int], Font]:
    """Return the font loader for a label: condensed for Latin text, Noto Sans CJK if it has Japanese.

    The condensed face looks smaller at the same size, so it is drawn a little larger.
    """
    if all(ord(char) <= _LAST_LATIN_CODEPOINT for char in text):
        return lambda size: label_font(round(size * 1.15))
    return bold_body_font


# --- CJK availability check ---
# The final fallback in every chain (DejaVu) is Latin-only, so if every CJK face
# is missing the chains still "succeed" and Japanese text silently renders as
# tofu (□). verify_cjk_font_available makes that failure loud at startup.
_CJK_PROBE_GLYPH = "あ"  # hiragana 'a' — any Japanese-capable face must map it
_UNMAPPED_PROBE_GLYPH = "￾"  # Unicode noncharacter — no font maps it, always renders .notdef
_CJK_PROBE_SIZE = 32


def _render_probe_glyph(font: ImageFont.FreeTypeFont | ImageFont.ImageFont, char: str) -> bytes:
    """Render a single glyph onto a fixed canvas and return the raw pixel bytes."""
    canvas = Image.new("L", (_CJK_PROBE_SIZE * 2, _CJK_PROBE_SIZE * 2), 0)
    ImageDraw.Draw(canvas).text((4, 4), char, font=font, fill=255)
    return canvas.tobytes()


def _renders_cjk(font: ImageFont.FreeTypeFont | ImageFont.ImageFont) -> bool:
    """Return True if the font draws the CJK probe glyph as a real glyph, not .notdef tofu.

    A font without a glyph for a codepoint renders its .notdef shape instead.
    U+FFFE is a noncharacter no font maps, so its rendering IS the .notdef shape -
    if the CJK probe glyph renders identically, the font cannot draw Japanese.
    """
    try:
        return _render_probe_glyph(font, _CJK_PROBE_GLYPH) != _render_probe_glyph(font, _UNMAPPED_PROBE_GLYPH)
    except OSError:
        return False


def verify_cjk_font_available() -> bool:
    """Verify every font fallback chain resolves to a CJK-capable face.

    Logs CRITICAL naming the failing chain(s) and returns False when Japanese
    text would render as tofu - e.g. the ``fonts-noto-cjk`` system package is
    not installed. Called from ``CommonsConfig.ready()`` so a broken font
    install is loud at startup instead of discovered in published slides.
    """
    chains = (
        ("display", _DISPLAY_FALLBACKS),
        ("body-bold", _BODY_BOLD_FALLBACKS),
        ("body-regular", _BODY_REGULAR_FALLBACKS),
    )
    failed = [name for name, chain in chains if not _renders_cjk(_load_font(chain, _CJK_PROBE_SIZE))]
    if failed:
        logger.critical(
            "No CJK-capable font resolved for font chain(s): %s - "
            "Japanese text will render as tofu. Install the 'fonts-noto-cjk' system package.",
            ", ".join(failed),
        )
        return False
    return True


# --- Layout helpers ---


# Japanese line breaking: these do not start a line, or do not end one.
_NOT_AT_LINE_START = frozenset(
    "、。，．・：；？！ー々」』】〕）］｝〉》”’ぁぃぅぇぉっゃゅょァィゥェォッャュョ),.!?:;]}"
)
_NOT_AT_LINE_END = frozenset("「『【〔（［｛〈《“‘([{")

# How far fit_text shrinks a text to keep its words whole.
_MIN_SHRINK = 0.6


def _break_word(draw: ImageDraw.ImageDraw, word: str, font: Font, max_width: int) -> list[str]:
    """Split a word that is wider than max_width between its characters."""
    lines: list[str] = []
    current = ""
    for char in word:
        if current and draw.textlength(current + char, font=font) > max_width:
            cut = len(current)
            text = current + char
            while cut > 1 and (text[cut] in _NOT_AT_LINE_START or text[cut - 1] in _NOT_AT_LINE_END):
                cut -= 1
            if cut == 1:
                cut = len(current)
            lines.append(text[:cut])
            current = text[cut:]
        else:
            current += char
    return [*lines, current]


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font: Font, max_width: int) -> list[str]:
    """Split text into lines that fit within max_width pixels.

    Breaks at spaces, and inside a word only if the word alone is too wide, as
    Japanese names and titles often are.
    """
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if draw.textlength(candidate, font=font) <= max_width:
            current = candidate
        elif draw.textlength(word, font=font) <= max_width:
            lines.append(current)
            current = word
        else:
            *full, current = _break_word(draw, candidate, font, max_width)
            lines.extend(full)
    if current:
        lines.append(current)
    return lines or [text]


def fit_text(  # noqa: PLR0913
    draw: ImageDraw.ImageDraw,
    text: str,
    font_for_size: Callable[[int], Font],
    *,
    size: int,
    min_size: int,
    max_width: int,
    max_lines: int = 1,
) -> tuple[Font, list[str]]:
    """Return the font and lines for a text that must stay within max_width.

    Shrinks by up to 40% to keep words whole. Beyond that, takes the largest size
    at which the text fits with breaks inside words. A text that is too long even
    at min_size ends with an ellipsis.
    """
    sizes = [*range(size, min_size, -4), min_size]
    for keep_words in (True, False):
        for candidate in sizes:
            if keep_words and candidate < size * _MIN_SHRINK:
                break
            font = font_for_size(candidate)
            if keep_words and any(draw.textlength(word, font=font) > max_width for word in text.split()):
                continue
            lines = wrap_text(draw, text, font, max_width)
            if len(lines) <= max_lines:
                return font, lines
    font = font_for_size(min_size)
    lines = wrap_text(draw, text, font, max_width)[:max_lines]
    while len(lines[-1]) > 1 and draw.textlength(f"{lines[-1]}…", font=font) > max_width:
        lines[-1] = lines[-1][:-1]
    lines[-1] = f"{lines[-1].rstrip()}…"
    return font, lines


def draw_text(  # noqa: PLR0913
    draw: ImageDraw.ImageDraw,
    position: tuple[int, int],
    text: str,
    font_for_size: Callable[[int], Font],
    *,
    size: int,
    min_size: int,
    max_width: int,
    fill: tuple[int, int, int],
    max_lines: int = 1,
) -> int:
    """Draw a text with fit_text below the position and return the y at which it ends."""
    x, y = position
    font, lines = fit_text(
        draw, text, font_for_size, size=size, min_size=min_size, max_width=max_width, max_lines=max_lines
    )
    ascent, descent = font.getmetrics()
    # Leave out the empty space that the fonts have above their letters.
    cap_top = ascent + draw.textbbox((0, 0), "H", font=font, anchor="ls")[1]
    for line in lines:
        draw.text((x, y - cap_top), line, font=font, fill=fill, anchor="la")
        y += int((ascent + descent) * 0.92)
    return y - cap_top // 2


class PlacedLine(NamedTuple):
    """One line of a text block: where its baseline starts, relative to the top left of the block."""

    text: str
    font: Font
    x: int
    y: int


class TextBlock(NamedTuple):
    lines: list[PlacedLine]
    width: int
    height: int


# In a block, the largest line is at most this many times the smallest one.
_MAX_LINE_RATIO = 2.2
# A block with one more line must fill this much more area to be chosen.
_EXTRA_LINE_PENALTY = 0.85
_MAX_BLOCK_WORDS = 12


def _script(char: str) -> str:
    """Return the kind of a character, to find the places where a Japanese name may break."""
    if char in "ー・々" or char in _NOT_AT_LINE_START:
        return "joined"
    if "\u3040" <= char <= "\u309f":
        return "hiragana"
    if "\u30a0" <= char <= "\u30ff":
        return "katakana"
    if "\u3400" <= char <= "\u9fff":
        return "kanji"
    return "other"


def _split_name(name: str) -> list[str]:
    """Split a name at its spaces and, within Japanese, where the script changes.

    センチメンタル思春期 becomes センチメンタル + 思春期. Hiragana stays with the word
    before it, because it is mostly an ending or a particle. A piece that starts a new
    word after a space begins with that space.
    """
    pieces: list[str] = []
    for index, word in enumerate(name.split()):
        pieces.append(f" {word[0]}" if index else word[0])
        for before, char in pairwise(word):
            kinds = _script(before), _script(char)
            same_word = kinds[0] == kinds[1] or "joined" in kinds or kinds[1] == "hiragana"
            if same_word or before in _NOT_AT_LINE_END:
                pieces[-1] += char
            else:
                pieces.append(char)
    return pieces


def _flush_left(line: PlacedLine) -> PlacedLine:
    """Move a line so that its ink, not the empty space beside its first letter, starts at the left edge."""
    size = line.font.size
    probe = Image.new("L", (int(size * 3), int(size * 2)), 0)
    ImageDraw.Draw(probe).text((size, size * 1.5), line.text[0], font=line.font, fill=255, anchor="ls")
    ink = probe.getbbox()
    return line._replace(x=int(size - ink[0])) if ink else line


def _set_block(
    draw: ImageDraw.ImageDraw, lines: list[str], max_width: int, max_height: int, max_size: int
) -> TextBlock:
    """Set each line as wide as the block, then shrink all of them together until they fit its height."""
    probe = display_font(100)
    sizes = [min(max_size, 100 * max_width / max(1, draw.textlength(line, font=probe))) for line in lines]
    sizes = [min(size, min(sizes) * _MAX_LINE_RATIO) for size in sizes]
    scale = 1.0
    while True:
        placed: list[PlacedLine] = []
        y = width = 0
        for line, size in zip(lines, sizes, strict=True):
            font = display_font(max(1, int(size * scale)))
            left, top, right, bottom = draw.textbbox((0, 0), line, font=font, anchor="ls")
            y += int(size * scale * 0.16) if placed else 0
            placed.append(PlacedLine(line, font, 0, int(y - top)))
            y += int(bottom - top)
            width = max(width, int(right - left))
        if (y <= max_height and width <= max_width) or scale < 0.05:  # noqa: PLR2004
            return TextBlock(placed, width, y)
        scale *= min(0.98, max_height / y)


def fit_block(  # noqa: PLR0913
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    max_width: int,
    max_height: int,
    max_lines: int = 3,
    max_size: int = 420,
    min_size: int = 40,
) -> TextBlock:
    """Set a name as large as the given area allows, like the headliner on a flyer.

    Every line gets its own size, so that each one fills the width. Of all ways to break
    the name into lines, takes the one that covers the most area. A name too long for that
    is set in lines of one size, and ends with an ellipsis if it is still too long.
    """
    pieces = _split_name(text)
    best: TextBlock | None = None
    best_score = 0.0
    if len(pieces) <= _MAX_BLOCK_WORDS:
        for count in range(1, min(max_lines, len(pieces)) + 1):
            for cuts in combinations(range(1, len(pieces)), count - 1):
                edges = (0, *cuts, len(pieces))
                lines = ["".join(pieces[a:b]).strip() for a, b in pairwise(edges)]
                block = _set_block(draw, lines, max_width, max_height, max_size)
                if min(line.font.size for line in block.lines) < min_size:
                    continue
                area = sum(draw.textlength(line.text, font=line.font) * line.font.size for line in block.lines)
                score = area * _EXTRA_LINE_PENALTY ** (count - 1)
                if score > best_score:
                    best, best_score = block, score
    if best:
        return best._replace(lines=[_flush_left(line) for line in best.lines])

    line_count = max(1, min(max_lines, int(max_height / (min_size * 1.2))))
    size = min(max_size, int(max_height / line_count / 1.2))
    font, lines = fit_text(
        draw, text, display_font, size=max(size, min_size), min_size=min_size, max_width=max_width, max_lines=line_count
    )
    return TextBlock(
        [PlacedLine(line, font, 0, int(font.size * (0.88 + 1.2 * i))) for i, line in enumerate(lines)],
        max_width,
        int(font.size * 1.2 * len(lines)),
    )


@functools.lru_cache(maxsize=16)
def _ink_wear(size: tuple[int, int], seed: int) -> Image.Image:
    """Mask of an unevenly inked print: mostly solid, with small specks where no ink took."""
    width, height = size
    rng = np.random.default_rng(seed)
    specks = rng.random((height // 2 + 1, width // 2 + 1), dtype=np.float32)
    patches = Image.fromarray(rng.integers(0, 256, (height // 60 + 2, width // 60 + 2), dtype=np.uint8))
    patches = patches.resize((specks.shape[1], specks.shape[0]), Image.Resampling.BICUBIC)
    threshold = 0.004 + 0.10 * np.clip(np.asarray(patches, dtype=np.float32) / 255 - 0.55, 0, 1)
    mask = np.where(specks < threshold, 70, 255).astype(np.uint8)
    return Image.fromarray(mask).resize(size, Image.Resampling.BILINEAR)


def draw_block(  # noqa: PLR0913
    canvas: Image.Image,
    block: TextBlock,
    position: tuple[int, int],
    color: tuple[int, int, int],
    *,
    seed: int = 0,
) -> None:
    """Print a text block on the canvas, with its top left corner at the position.

    Another seed gives another print of the same text: same shape, other ink specks.
    """
    mask = Image.new("L", canvas.size, 0)
    draw = ImageDraw.Draw(mask)
    for line in block.lines:
        draw.text((position[0] + line.x, position[1] + line.y), line.text, font=line.font, fill=255, anchor="ls")
    canvas.paste(color, (0, 0), ImageChops.multiply(mask, _ink_wear(canvas.size, seed)))


@functools.lru_cache(maxsize=4)
def paper_grain(size: tuple[int, int], *, opacity: int = 20, seed: int = 42) -> Image.Image:
    """Procedural paper-grain noise overlay (cached by size).

    Returns an RGBA image of the given size with random monochrome grain at the
    specified alpha. Composite over any base image to add a subtle printed-paper
    texture. opacity=20 is ~8% — barely perceptible but breaks the digital flatness.
    Vectorized with numpy — a 1920×1080 overlay is ~100× faster than a Python loop.
    """
    width, height = size
    rng = np.random.default_rng(seed)
    values = rng.integers(0, 256, size=(height, width), dtype=np.uint8)
    alpha = np.full((height, width), opacity, dtype=np.uint8)
    rgba = np.stack([values, values, values, alpha], axis=-1)
    return Image.fromarray(rgba, mode="RGBA")


def apply_paper_grain(base: Image.Image, *, opacity: int = 10) -> Image.Image:
    """Composite a paper-grain overlay onto an RGB image. Returns an RGB image."""
    grain = paper_grain(base.size, opacity=opacity)
    rgba = base.convert("RGBA")
    rgba.alpha_composite(grain)
    return rgba.convert("RGB")


def scale_to_fill(img: Image.Image, target: tuple[int, int], *, focus_y: float = 0.5) -> Image.Image:
    """Scale-crop an image to fill the target size exactly.

    focus_y is the part of the surplus height that is cut from the top: 0.5 keeps the
    middle, less keeps more of the top, where the faces are.
    """
    target_w, target_h = target
    ratio = max(target_w / img.width, target_h / img.height)
    new_w = int(img.width * ratio)
    new_h = int(img.height * ratio)
    resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    x = (new_w - target_w) // 2
    y = int((new_h - target_h) * focus_y)
    return resized.crop((x, y, x + target_w, y + target_h))


# --- Shared brand background loader ---
# The basement-flyer-wall photograph under `static/hakkoake_slide_background_202511.png`
# is the brand DNA. Both the Instagram and video pipelines used to re-resolve its
# path separately (one via __file__, one via settings.BASE_DIR). Consolidate here.
_BRAND_BG_FILENAME = "hakkoake_slide_background_202511.png"


@functools.lru_cache(maxsize=4)
def load_brand_background(target_size: tuple[int, int]) -> Image.Image | None:
    """Load the brand background photo scaled to fill target_size.

    Cached per target size so the file is only read once per canvas. Returns
    None if the file is missing, so callers can fall back gracefully.
    """
    bg_path = Path(settings.BASE_DIR).parent / "static" / _BRAND_BG_FILENAME
    try:
        bg = Image.open(bg_path).convert("RGB")
    except OSError as exc:
        logger.debug(f"Could not load brand background {bg_path}: {exc}")
        return None
    return scale_to_fill(bg, target_size)


def brand_wash_canvas(size: tuple[int, int]) -> Image.Image:
    """Build the shared base canvas: brand bg photo + dark wash.

    Used by every video slide. Falls back to a PAPER_BLACK canvas if the
    brand photo is unavailable.
    """
    base = load_brand_background(size)
    if base is None:
        base = Image.new("RGB", size, PAPER_BLACK)
    rgba = base.convert("RGBA")
    wash = Image.new("RGBA", size, PAPER_BLACK_WASH)
    rgba.alpha_composite(wash)
    return rgba.convert("RGB")


# --- Shared QR code builder ---
# Same call signature used by both pipelines so the QR card looks identical
# on Instagram and in the video.


def build_qr_code(url: str, size: int = 300) -> Image.Image:
    """Build a PAPER_BLACK-on-AGED_CREAM QR code resized to `size` square pixels."""
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=2,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color=PAPER_BLACK, back_color=AGED_CREAM)
    return img.resize((size, size), Image.Resampling.LANCZOS)


# Height of the bar with the label under a QR code, and the paper around the code.
_QR_BAR = 44
_QR_PADDING = 14


def qr_size_in_card(card_size: int) -> int:
    """Size of the QR code that belongs in a card of this size."""
    return card_size - 2 * _QR_PADDING - _QR_BAR


def paste_qr_card(canvas: Image.Image, qr_img: Image.Image, position: tuple[int, int], size: int, label: str) -> None:
    """Paste a QR code as a square paper stub with its label in a black bar at the bottom."""
    x, y = position
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((x, y, x + size - 1, y + size - 1), fill=AGED_CREAM, outline=PAPER_BLACK, width=4)
    canvas.paste(qr_img, (x + (size - qr_img.width) // 2, y + _QR_PADDING))
    draw.rectangle((x, y + size - _QR_BAR, x + size - 1, y + size - 1), fill=PAPER_BLACK)
    draw.rectangle((x, y, x + size - 1, y + size - 1), outline=PAPER_BLACK, width=4)
    draw.text((x + size // 2, y + size - _QR_BAR // 2), label, font=label_font(32), fill=AGED_CREAM, anchor="mm")


def torn_offsets(length: int, seed: int) -> np.ndarray:
    """Offsets of a torn edge: a slow wander with small tooth on top."""
    rng = np.random.default_rng(seed)
    along = np.arange(length)
    offsets = np.zeros(length)
    for step, reach in ((180, 9.0), (34, 4.0), (6, 1.8)):
        knots = rng.uniform(-reach, reach, length // step + 2)
        offsets += np.interp(along, np.arange(len(knots)) * step, knots)
    return offsets


def paste_sheet(  # noqa: PLR0913
    canvas: Image.Image,
    box: tuple[int, int, int, int],
    paper: tuple[int, int, int] | Image.Image,
    *,
    torn: str = "bottom",
    seed: int = 0,
) -> None:
    """Paste a sheet of paper, a color or a picture as large as the box, with torn edges.

    torn names the torn sides, e.g. "top bottom". Their raw fibre reaches some pixels
    beyond the printed area.
    """
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    rows, columns = np.arange(height)[:, None], np.arange(width)[None, :]
    printed = np.ones((height, width), dtype=bool)
    fibre = np.ones((height, width), dtype=bool)
    distances = {"top": rows, "bottom": height - 1 - rows, "left": columns, "right": width - 1 - columns}
    for index, side in enumerate(torn.split()):
        horizontal = side in ("top", "bottom")
        length = width if horizontal else height
        edge = torn_offsets(length, seed * 10 + index) + 18
        core = edge - 4 - 0.4 * (torn_offsets(length, seed * 10 + index + 5) + 15).clip(0)
        edge, core = (edge[None, :], core[None, :]) if horizontal else (edge[:, None], core[:, None])
        printed &= distances[side] >= edge
        fibre &= distances[side] >= core
    canvas.paste(PAPER_CORE, (left, top), Image.fromarray(fibre.astype(np.uint8) * 255))
    mask = Image.fromarray(printed.astype(np.uint8) * 255)
    if isinstance(paper, Image.Image):
        canvas.paste(paper, (left, top), mask)
    else:
        canvas.paste(paper, (left, top, right, bottom), mask)


# A crowd in front of a small stage; lives at the repo root.
_CROWD_PHOTO = Path(__file__).resolve().parent.parent.parent / "insta-background.png"
_HALFTONE_CELL = 11


@functools.lru_cache(maxsize=4)
def crowd_halftone(size: tuple[int, int]) -> Image.Image | None:
    """Ink mask of the live-house photo as a coarse halftone that fades out toward its top.

    Returns None if the photo is missing, so callers can leave the sheet plain.
    """
    try:
        photo = Image.open(_CROWD_PHOTO).convert("L")
    except OSError as exc:
        logger.debug(f"Could not load {_CROWD_PHOTO}: {exc}")
        return None
    # The stage and the heads in front of it, without the ceiling and the backs.
    photo = photo.crop((0, int(photo.height * 0.2), photo.width, int(photo.height * 0.72)))
    tone = np.asarray(ImageOps.autocontrast(scale_to_fill(photo, size), cutoff=2), dtype=np.float32) / 255
    width, height = size
    y, x = np.mgrid[0:height, 0:width] * (2 * np.pi / _HALFTONE_CELL / np.sqrt(2))
    screen = (np.cos(x + y) * np.cos(x - y) + 1) / 2
    fade = np.clip(np.linspace(0, 2.2, height), 0, 1)[:, None]
    ink = (1 - tone**0.6) * fade * 0.95
    return Image.fromarray((np.clip((ink - screen) * 6 + 0.5, 0, 1) * 255).astype(np.uint8))


# --- Brand mark ---
# Keep this minimal and corner-placed per the design decision to minimize
# branding. This is the ONLY place the wordmark string lives — if the
# brand spelling changes later, change it here.
BRAND_WORDMARK = "HK0-AK3"
BRAND_TAGLINE = "TOKYO LIVE HOUSES"


def draw_corner_wordmark(
    draw: ImageDraw.ImageDraw,
    position: tuple[int, int],
    *,
    anchor: str = "lt",
    color: tuple[int, int, int] = ASH,
    size: int = 34,
) -> None:
    """Draw the wordmark and tagline on one line.

    position is the anchor point, anchor a PIL text anchor code (lt, rt, lb, rb).
    """
    draw.text(position, f"{BRAND_WORDMARK}  {BRAND_TAGLINE}", font=label_font(size), fill=color, anchor=anchor)
