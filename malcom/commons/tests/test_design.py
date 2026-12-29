"""Tests for commons.design — the shared visual system.

These tests cover invariants of the design module that downstream slide
generators depend on. Anything that breaks these tests will silently rot
both the Instagram carousel and the playlist video pipelines.
"""

from __future__ import annotations

from pathlib import Path
from unittest import mock

from django.test import TestCase
from PIL import Image, ImageDraw

from commons.design import (
    AGED_CREAM,
    ASH,
    FLYER_RED,
    INK_GRAY,
    INSTAGRAM_SQUARE,
    PAPER_BLACK,
    VIDEO_WIDESCREEN,
    _split_name,
    apply_paper_grain,
    body_font,
    display_font,
    draw_corner_wordmark,
    fit_block,
    fit_text,
    label_font_for,
    paper_grain,
    paste_sheet,
    scale_to_fill,
    verify_cjk_font_available,
    wrap_text,
)
from commons.tests.utils import contrast

JAPANESE_SAMPLE = "残響のリフレイン"
LATIN_SAMPLE = "HK0-AK3"


def _text_width(font: object, text: str) -> int:
    img = Image.new("RGB", (1000, 200))
    draw = ImageDraw.Draw(img)
    bbox = draw.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0]


class TestPalette(TestCase):
    def test_canvas_sizes_are_correct(self) -> None:
        self.assertEqual(INSTAGRAM_SQUARE, (1080, 1080))
        self.assertEqual(VIDEO_WIDESCREEN, (1920, 1080))

    def test_palette_colors_are_3_tuples(self) -> None:
        for color in (PAPER_BLACK, AGED_CREAM, FLYER_RED):
            self.assertEqual(len(color), 3)
            for channel in color:
                self.assertGreaterEqual(channel, 0)
                self.assertLessEqual(channel, 255)


class TestContrast(TestCase):
    """WCAG 2 contrast: 4.5:1 for small text, 3:1 for large text such as names, dates and numbers."""

    def test_small_text(self) -> None:
        pairs = (
            (AGED_CREAM, PAPER_BLACK),
            (ASH, PAPER_BLACK),
            (INK_GRAY, AGED_CREAM),
            (PAPER_BLACK, AGED_CREAM),
            (PAPER_BLACK, FLYER_RED),
        )
        for text, ground in pairs:
            with self.subTest(text=text, ground=ground):
                self.assertGreaterEqual(contrast(text, ground), 4.5)

    def test_large_text(self) -> None:
        self.assertGreaterEqual(contrast(FLYER_RED, PAPER_BLACK), 3)
        self.assertGreaterEqual(contrast(FLYER_RED, AGED_CREAM), 3)


class TestFontLoaders(TestCase):
    def test_display_font_renders_japanese(self) -> None:
        """Display font (Shippori Mincho B1 → Noto Serif CJK) must render JP glyphs."""
        font = display_font(64)
        cjk_width = _text_width(font, JAPANESE_SAMPLE)
        # 8 chars at 64px against any CJK-capable font should clear ~300px
        self.assertGreater(cjk_width, 300)

    def test_display_font_renders_latin(self) -> None:
        font = display_font(64)
        width = _text_width(font, LATIN_SAMPLE)
        self.assertGreater(width, 200)

    def test_body_font_bold_and_regular_resolve(self) -> None:
        bold = body_font(40, bold=True)
        regular = body_font(40, bold=False)
        self.assertIsNotNone(bold)
        self.assertIsNotNone(regular)

    def test_body_font_renders_japanese(self) -> None:
        font = body_font(48, bold=True)
        cjk_width = _text_width(font, JAPANESE_SAMPLE)
        self.assertGreater(cjk_width, 200)


class TestLayoutHelpers(TestCase):
    def test_wrap_text_splits_long_input(self) -> None:
        img = Image.new("RGB", (200, 200))
        draw = ImageDraw.Draw(img)
        font = body_font(32, bold=True)
        lines = wrap_text(draw, "the quick brown fox jumps over the lazy dog", font, max_width=200)
        self.assertGreater(len(lines), 1)

    def test_wrap_text_returns_at_least_one_line_for_unsplittable(self) -> None:
        img = Image.new("RGB", (200, 200))
        draw = ImageDraw.Draw(img)
        font = body_font(120, bold=True)
        lines = wrap_text(draw, "Supercalifragilistic", font, max_width=50)
        self.assertGreaterEqual(len(lines), 1)

    def test_wrap_text_breaks_japanese_without_spaces(self) -> None:
        draw = ImageDraw.Draw(Image.new("RGB", (200, 200)))
        font = display_font(40)
        text = "友川カズキ「夢の総量」「一人ぼっちは絵描きになる」"
        lines = wrap_text(draw, text, font, max_width=300)
        self.assertEqual("".join(lines), text)
        for line in lines:
            self.assertLessEqual(draw.textlength(line, font=font), 300)
            self.assertNotIn(line[0], "」、。ー")
            self.assertNotEqual(line[-1], "「")

    def test_fit_text_keeps_text_that_fits(self) -> None:
        draw = ImageDraw.Draw(Image.new("RGB", (200, 200)))
        font, lines = fit_text(draw, "With A Splash", display_font, size=96, min_size=40, max_width=752, max_lines=2)
        self.assertEqual((font.size, lines), (96, ["With A Splash"]))

    def test_fit_text_shrinks_a_name_before_breaking_it(self) -> None:
        draw = ImageDraw.Draw(Image.new("RGB", (200, 200)))
        name = "センチメンタル思春期"
        font, lines = fit_text(draw, name, display_font, size=96, min_size=40, max_width=752, max_lines=2)
        self.assertEqual(lines, [name])
        self.assertLess(font.size, 96)
        self.assertLessEqual(draw.textlength(name, font=font), 752)

    def test_fit_text_marks_text_that_is_still_too_long(self) -> None:
        draw = ImageDraw.Draw(Image.new("RGB", (200, 200)))
        font, lines = fit_text(draw, "長い名前" * 30, display_font, size=60, min_size=40, max_width=400, max_lines=2)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[-1].endswith("…"))
        for line in lines:
            self.assertLessEqual(draw.textlength(line, font=font), 400)

    def test_paper_grain_returns_rgba_of_correct_size(self) -> None:
        grain = paper_grain((100, 100))
        self.assertEqual(grain.size, (100, 100))
        self.assertEqual(grain.mode, "RGBA")

    def test_apply_paper_grain_preserves_size_and_mode(self) -> None:
        base = Image.new("RGB", (300, 300), PAPER_BLACK)
        result = apply_paper_grain(base)
        self.assertEqual(result.size, (300, 300))
        self.assertEqual(result.mode, "RGB")

    def test_scale_to_fill_produces_target_size(self) -> None:
        wide = Image.new("RGB", (1920, 600), AGED_CREAM)
        out = scale_to_fill(wide, (500, 500))
        self.assertEqual(out.size, (500, 500))

    def test_sheet_covers_its_box_and_leaves_the_rest(self) -> None:
        img = Image.new("RGB", (400, 400), PAPER_BLACK)
        paste_sheet(img, (0, 0, 400, 200), AGED_CREAM, torn="bottom")
        self.assertEqual(img.getpixel((200, 5)), AGED_CREAM)
        self.assertEqual(img.getpixel((200, 150)), AGED_CREAM)
        self.assertEqual(img.getpixel((200, 201)), PAPER_BLACK)

    def test_split_name_breaks_where_the_script_changes(self) -> None:
        self.assertEqual(_split_name("センチメンタル思春期"), ["センチメンタル", "思春期"])
        self.assertEqual(_split_name("稲アレルギー"), ["稲", "アレルギー"])
        self.assertEqual(_split_name("長い名前"), ["長い", "名前"])
        self.assertEqual(_split_name("With A Splash"), ["With", " A", " Splash"])
        self.assertEqual(_split_name(""), [])

    def test_fit_block_stays_in_its_box_and_keeps_the_name(self) -> None:
        draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
        names = ("町田魔子", "センチメンタル思春期", "With A Splash", "a", "", "長い名前" * 30, "x" * 80)
        for name in names:
            for width, height in ((984, 380), (580, 150)):
                block = fit_block(draw, name, max_width=width, max_height=height)
                with self.subTest(name=name, width=width):
                    self.assertLessEqual(block.height, height)
                    for line in block.lines:
                        self.assertLessEqual(draw.textlength(line.text, font=line.font), width * 1.02)
                    shown = "".join(line.text for line in block.lines).replace(" ", "")
                    self.assertTrue(shown.endswith("…") or shown == name.replace(" ", ""))

    def test_fit_block_sets_a_name_far_larger_than_the_text_around_it(self) -> None:
        draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
        block = fit_block(draw, "センチメンタル思春期", max_width=984, max_height=380)
        self.assertEqual([line.text for line in block.lines], ["センチメンタル", "思春期"])
        self.assertGreater(min(line.font.size for line in block.lines), 100)

    def test_label_font_covers_japanese(self) -> None:
        self.assertEqual(label_font_for("Shibuya La.mama")(40).getname()[0], "Barlow Condensed")
        self.assertNotEqual(label_font_for("渋谷CLUB QUATTRO")(40).getname()[0], "Barlow Condensed")

    def test_draw_corner_wordmark_does_not_raise(self) -> None:
        img = Image.new("RGB", (400, 400), PAPER_BLACK)
        draw = ImageDraw.Draw(img)
        for anchor in ("lt", "rt", "lb", "rb"):
            draw_corner_wordmark(draw, (200, 200), anchor=anchor)


class TestVerifyCjkFontAvailable(TestCase):
    DEJAVU_ONLY = ((Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"), None),)
    ALL_MISSING = ((Path("/nonexistent/NoSuchFont-Bold.ttc"), 0),)

    def test_passes_in_normal_environment(self) -> None:
        """With Noto CJK / Shippori installed (dev and CI baseline) the check passes."""
        self.assertTrue(verify_cjk_font_available())

    def test_fails_when_only_latin_fallback_resolves(self) -> None:
        """If every CJK face is missing and only DejaVu resolves, the check logs CRITICAL.

        This is the silent-tofu scenario this check exists for: the fallback
        chain still "succeeds" but Japanese text renders as .notdef boxes.
        """
        with (
            mock.patch("commons.design._DISPLAY_FALLBACKS", self.DEJAVU_ONLY),
            mock.patch("commons.design._BODY_BOLD_FALLBACKS", self.DEJAVU_ONLY),
            mock.patch("commons.design._BODY_REGULAR_FALLBACKS", self.DEJAVU_ONLY),
            self.assertLogs("commons.design", level="CRITICAL") as captured,
        ):
            self.assertFalse(verify_cjk_font_available())
        self.assertIn("fonts-noto-cjk", captured.output[0])
        self.assertIn("display", captured.output[0])

    def test_fails_when_no_font_resolves_at_all(self) -> None:
        """If no chain entry resolves (PIL default bitmap font), the check still fails."""
        with (
            mock.patch("commons.design._DISPLAY_FALLBACKS", self.ALL_MISSING),
            mock.patch("commons.design._BODY_BOLD_FALLBACKS", self.ALL_MISSING),
            mock.patch("commons.design._BODY_REGULAR_FALLBACKS", self.ALL_MISSING),
            self.assertLogs("commons.design", level="CRITICAL"),
        ):
            self.assertFalse(verify_cjk_font_available())
