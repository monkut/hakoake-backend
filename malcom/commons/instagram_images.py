"""Styled Instagram carousel slide generators (1080×1080 JPEG output).

- generate_playlist_cover — numbered lineup cover slide
- generate_performer_card — name or photo of an artist whose event has no flyer
- generate_qr_slide — QR-only slide with metadata
- generate_combined_flyer_qr_slide — flyer or performer card + number and QR card

The design system (palette, fonts, helpers) lives in `commons.design` and
is shared with the playlist video generator in `houses/functions.py` so the
two pipelines never drift again.
"""

from __future__ import annotations

import io
import logging
from datetime import date  # noqa: TC003
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw, ImageFont

from commons.design import (
    AGED_CREAM,
    ASH,
    BRAND_TAGLINE,
    BRAND_WORDMARK,
    FLYER_RED,
    INK_GRAY,
    INSTAGRAM_SQUARE,
    PAPER_BLACK,
    PHOTO_FOCUS_Y,
    SP_LG,
    SP_MD,
    SP_SM,
    SP_XL,
    SP_XS,
    apply_paper_grain,
    body_font,
    bold_body_font,
    brand_wash_canvas,
    build_qr_code,
    crowd_halftone,
    display_font,
    draw_block,
    draw_corner_wordmark,
    draw_text,
    fit_block,
    fit_text,
    label_font,
    label_font_for,
    paste_qr_card,
    paste_sheet,
    qr_size_in_card,
    scale_to_fill,
)

if TYPE_CHECKING:
    from houses.models import PerformanceSchedule
    from performers.models import Performer

logger = logging.getLogger(__name__)

# --- Canvas ---
# Kept as module-level constants for back-compat with tests and external callers.
IMG_W, IMG_H = INSTAGRAM_SQUARE

# The QR card of generate_combined_flyer_qr_slide covers the bottom right corner of every
# artist's image, and its number the top left one. generate_performer_card keeps both free.
_QR_CARD = 380
_QR_CARD_XY = IMG_W - _QR_CARD - SP_LG
_NUMBER_SCRAP = (0, 0, 290, 236)

INSTAGRAM_HASHTAGS = (
    "hakoake",
    "tokyo",
    "livemusic",
    "livehouse",
    "japanmusic",
    "tokyomusic",
    "ライブ",
    "東京",
    "ライブハウス",
    "音楽",
    "バンド",
    "日本音楽",
    "tokyolivemusic",
    "インディーズ",
    "jrock",
)


def _font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Back-compat shim for the body font loader.

    Existing tests and a couple of legacy call sites import `_font` directly.
    Delegates to `commons.design.body_font` so the CJK fallback chain is
    shared with the video generator.
    """
    return body_font(size, bold=bold)


def _to_jpeg(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _load_performer_image(performer: Performer) -> Image.Image | None:
    """Load the best available performer image (performer_image → fanart → banner → logo)."""
    for field in ("performer_image", "fanart_image", "banner_image", "logo_image"):
        field_val = getattr(performer, field, None)
        if field_val and field_val.name:
            try:
                path = Path(field_val.path)
                if path.exists():
                    return Image.open(path).convert("RGB")
            except OSError as exc:
                logger.debug(f"Could not load {field} for {performer.name}: {exc}")
    return None


def _resize_to_square(raw_bytes: bytes, size: int = 1080) -> bytes:
    """Center-crop raw image bytes to a square JPEG of the given size."""
    img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    cropped = scale_to_fill(img, (size, size))
    return _to_jpeg(cropped)


def generate_qr_code(url: str, size: int = 300) -> Image.Image:
    """Back-compat shim — delegates to commons.design.build_qr_code."""
    return build_qr_code(url, size)


# --- Slide 1: playlist cover ----------------------------------------------------


def generate_playlist_cover(
    _title: str,
    week_label: str,
    entries: list[tuple[int, str]],
) -> bytes:
    """Numbered lineup cover slide.

    A vermilion sheet with the period over a halftone crowd, and the lineup below it.

    Args:
        _title: Reserved for future use; the cover does not display a title.
        week_label: Period label, e.g. "Week of 2026-03-30" or "April 2026".
        entries: Ordered (position, performer_name) tuples in playlist order.
    """
    canvas = brand_wash_canvas(INSTAGRAM_SQUARE)
    sheet_h = 440
    paste_sheet(canvas, (0, 0, IMG_W, sheet_h), FLYER_RED, torn="bottom", seed=5)
    crowd = crowd_halftone((IMG_W, 180))
    if crowd:
        canvas.paste(PAPER_BLACK, (0, sheet_h - 180 - SP_MD), crowd)
    canvas = apply_paper_grain(canvas)
    draw = ImageDraw.Draw(canvas)
    draw.text((SP_LG, SP_LG), "TOKYO LIVE HOUSES // LINEUP", font=label_font(40), fill=PAPER_BLACK, anchor="lt")
    title = fit_block(draw, week_label, max_width=IMG_W - 2 * SP_LG, max_height=140, max_lines=1)
    draw_block(canvas, title, (SP_LG, 110), PAPER_BLACK)

    # --- Numbered lineup ---
    max_visible = 8
    visible = entries[:max_visible]
    list_top, list_bottom = sheet_h + SP_SM, IMG_H - 88
    row_h = min((list_bottom - list_top) // max(len(visible), 1), 140)
    num_font = label_font(int(row_h * 0.72))
    name_x = SP_LG + int(max((draw.textlength(f"{pos:02d}", font=num_font) for pos, _ in visible), default=0)) + SP_MD
    for i, (pos, name) in enumerate(visible):
        y = list_top + i * row_h
        middle = y + row_h // 2
        if i:
            draw.rectangle((SP_LG, y, IMG_W - SP_LG, y + 1), fill=INK_GRAY)
        draw.text((SP_LG, middle), f"{pos:02d}", font=num_font, fill=FLYER_RED, anchor="lm")
        name_font, lines = fit_text(
            draw, name, display_font, size=int(row_h * 0.62), min_size=28, max_width=IMG_W - name_x - SP_LG
        )
        draw.text((name_x, middle), lines[0], font=name_font, fill=AGED_CREAM, anchor="lm")

    if len(entries) > max_visible:
        more = f"+ {len(entries) - max_visible} more"
        draw.text((SP_LG, IMG_H - SP_MD), more, font=label_font(40), fill=AGED_CREAM, anchor="lb")
    draw_corner_wordmark(draw, (IMG_W - SP_LG, IMG_H - SP_MD), anchor="rb")
    return _to_jpeg(canvas)


# --- Slide 2: performer card ----------------------------------------------------


def _draw_number_scrap(canvas: Image.Image, position: int) -> None:
    """Paste the number of an artist on a scrap of cream paper in the top left corner."""
    paste_sheet(canvas, _NUMBER_SCRAP, AGED_CREAM, torn="right bottom", seed=position)
    draw = ImageDraw.Draw(canvas)
    draw.text((SP_LG - 4, SP_MD + 4), f"{position:02d}", font=label_font(240), fill=FLYER_RED, anchor="lt")


def generate_performer_card(
    performer: Performer,
    position: int,
    schedules: list[PerformanceSchedule],
) -> bytes:
    """Performer card for artists whose event has no flyer.

    Without a photo, the name fills a cream sheet. With one, the photo is the sheet and
    the name goes below it. Dates and venues sit bottom left.
    """
    canvas = brand_wash_canvas(INSTAGRAM_SQUARE)
    sheet_h = 640
    column_w = _QR_CARD_XY - SP_LG - SP_MD
    photo = _load_performer_image(performer)
    paper = scale_to_fill(photo, (IMG_W, sheet_h), focus_y=PHOTO_FOCUS_Y) if photo else AGED_CREAM
    paste_sheet(canvas, (0, 0, IMG_W, sheet_h), paper, torn="bottom", seed=position + 20)
    _draw_number_scrap(canvas, position)
    draw = ImageDraw.Draw(canvas)

    # --- Name and romaji ---
    romaji = performer.name_romaji
    has_romaji = bool(romaji) and romaji.lower() != performer.name.lower()
    name_top, name_w, name_h = (sheet_h + SP_SM, column_w, 150) if photo else (264, IMG_W - 2 * SP_LG, 300)
    if has_romaji and not photo:
        name_h -= 50
    block = fit_block(draw, performer.name, max_width=name_w, max_height=name_h, min_size=40)
    draw_block(canvas, block, (SP_LG, name_top), AGED_CREAM if photo else PAPER_BLACK, seed=position)
    y = name_top + block.height + SP_SM
    if has_romaji:
        y = draw_text(
            draw,
            (SP_LG, y),
            romaji,
            label_font,
            size=40,
            min_size=26,
            max_width=name_w,
            fill=ASH if photo else INK_GRAY,
        )

    # --- Dates and venues ---
    y = y + SP_SM if photo else sheet_h + SP_LG
    shown = schedules[:2]
    crowded = bool(photo) or len(shown) > 1
    for sched in shown:
        date_size = 64 if crowded else 100
        date_str = sched.performance_date.strftime("%a %b %d").upper()
        draw.text((SP_LG, y), date_str, font=label_font(date_size), fill=FLYER_RED, anchor="lt")
        venue = sched.live_house.name
        y = (
            draw_text(
                draw,
                (SP_LG, y + int(date_size * 0.7) + SP_SM),
                venue,
                label_font_for(venue),
                size=40 if crowded else 60,
                min_size=30,
                max_width=column_w,
                max_lines=1 if crowded else 2,
                fill=AGED_CREAM,
            )
            + SP_MD
        )
    if not shown:
        draw.text((SP_LG, y), "TOKYO LIVE HOUSES", font=label_font(48), fill=ASH, anchor="lt")
    return _to_jpeg(canvas)


# --- Slide 3: QR-only slide -----------------------------------------------------


def generate_qr_slide(
    url: str,
    position: int,
    performer_name: str,
    venue_name: str,
    event_name: str,
    event_date: date,
) -> bytes:
    """QR slide: a cream sheet with name, date and venue on the left, the QR card on the right.

    Args:
        url: QR target URL.
        position: Performer position in the playlist.
        performer_name: Performer name (display).
        venue_name: Live house name.
        event_name: PerformanceSchedule.performance_name (may be empty).
        event_date: PerformanceSchedule.performance_date.
    """
    canvas = brand_wash_canvas(INSTAGRAM_SQUARE)
    card_size = 420
    card_x = IMG_W - card_size - SP_LG
    sheet_w = card_x - SP_MD
    text_w = sheet_w - SP_LG - SP_XL // 2
    paste_sheet(canvas, (0, 0, sheet_w, IMG_H), AGED_CREAM, torn="right", seed=position)
    canvas = apply_paper_grain(canvas)
    draw = ImageDraw.Draw(canvas)
    draw.text((SP_LG - 4, SP_LG), f"{position:02d}", font=label_font(260), fill=FLYER_RED, anchor="lt")
    name = fit_block(draw, performer_name, max_width=text_w, max_height=380)
    draw_block(canvas, name, (SP_LG, 290), PAPER_BLACK, seed=position)

    y = 720
    draw.text((SP_LG, y), event_date.strftime("%a %b %d, %Y").upper(), font=label_font(76), fill=FLYER_RED, anchor="lt")
    y = draw_text(
        draw,
        (SP_LG, y + 76),
        venue_name,
        label_font_for(venue_name),
        size=48,
        min_size=28,
        max_width=text_w,
        max_lines=2,
        fill=PAPER_BLACK,
    )
    if event_name:
        draw_text(
            draw,
            (SP_LG, y + SP_MD),
            event_name,
            bold_body_font,
            size=30,
            min_size=24,
            max_width=text_w,
            max_lines=2,
            fill=INK_GRAY,
        )

    qr_img = generate_qr_code(url, qr_size_in_card(card_size))
    paste_qr_card(canvas, qr_img, (card_x, (IMG_H - card_size) // 2), card_size, "SCAN // GET TICKETS")
    draw_corner_wordmark(draw, (IMG_W - SP_LG, IMG_H - SP_LG), anchor="rb")
    return _to_jpeg(canvas)


# --- Slide 4: combined flyer + QR ----------------------------------------------


def generate_combined_flyer_qr_slide(
    flyer_bytes: bytes,
    url: str,
    position: int,
    performer_name: str,
    venue_name: str,
    event_name: str,  # noqa: ARG001
    event_date: date,
) -> bytes:
    """Flyer-as-background + QR card overlay.

    The flyer (or performer card) fills the canvas. The number sits on a scrap of paper
    top left, the QR card with name, venue and date bottom right.
    """
    flyer_img = Image.open(io.BytesIO(flyer_bytes)).convert("RGB")
    canvas = apply_paper_grain(scale_to_fill(flyer_img, INSTAGRAM_SQUARE))
    _draw_number_scrap(canvas, position)
    draw = ImageDraw.Draw(canvas)

    # --- QR card (bottom right) ---
    x = y = _QR_CARD_XY
    bar_h = 52
    draw.rectangle((x, y, x + _QR_CARD, y + _QR_CARD), fill=AGED_CREAM, outline=PAPER_BLACK, width=4)
    qr_size = 240
    canvas.paste(generate_qr_code(url, qr_size), (x + (_QR_CARD - qr_size) // 2, y + SP_XS))
    center = x + _QR_CARD // 2
    text_w = _QR_CARD - 2 * SP_SM
    name_font, names = fit_text(draw, performer_name, bold_body_font, size=30, min_size=22, max_width=text_w)
    draw.text((center, y + 266), names[0], font=name_font, fill=PAPER_BLACK, anchor="mm")
    if venue_name:
        venue_font, venues = fit_text(
            draw, venue_name, label_font_for(venue_name), size=28, min_size=22, max_width=text_w
        )
        draw.text((center, y + 304), venues[0], font=venue_font, fill=INK_GRAY, anchor="mm")
    draw.rectangle((x, y + _QR_CARD - bar_h, x + _QR_CARD, y + _QR_CARD), fill=PAPER_BLACK)
    date_str = event_date.strftime("%a %b %d").upper()
    draw.text((center, y + _QR_CARD - bar_h // 2), date_str, font=label_font(44), fill=AGED_CREAM, anchor="mm")

    # --- Wordmark top right, on a black strip so that it reads on any flyer ---
    mark = f"{BRAND_WORDMARK}  {BRAND_TAGLINE}"
    mark_w = int(draw.textlength(mark, font=label_font(34)))
    draw.rectangle((IMG_W - mark_w - 2 * SP_MD, 0, IMG_W, 60), fill=PAPER_BLACK)
    draw_corner_wordmark(draw, (IMG_W - SP_MD, 30), anchor="rm", color=AGED_CREAM)
    return _to_jpeg(canvas)
