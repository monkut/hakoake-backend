"""Smoke tests for the playlist video slide renderers in houses.functions.

The renderers replaced the previous create_slide() closure inside
_generate_playlist_video. They produce 1920×1080 PIL images that the moviepy
pipeline turns into video clips. These tests confirm the renderers don't
crash on representative input and that they emit images of the expected size.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from commons.design import SP_LG, brand_wash_canvas
from commons.instagram_images import generate_playlist_cover, generate_qr_slide
from django.test import TestCase
from PIL import Image, ImageDraw

from houses.functions import (
    render_shorts_closing_slide,
    render_shorts_intro_slide,
    render_shorts_performer_slide,
    render_video_closing_slide,
    render_video_intro_slide,
    render_video_performer_slide,
)

VIDEO_SIZE = (1920, 1080)
SHORTS_SIZE = (1080, 1920)


class TestRenderVideoIntroSlide(TestCase):
    def test_intro_with_full_lineup(self) -> None:
        lineup = [
            (1, "残響のリフレイン", True),
            (2, "OGRE YOU ASSHOLE", False),
            (3, "tricot", False),
            (4, "Mass of the Fermenting Dregs", False),
            (5, "envy", True),
            (6, "toe", False),
        ]
        img = render_video_intro_slide(title_label="April 2026", lineup=lineup)
        self.assertIsInstance(img, Image.Image)
        self.assertEqual(img.size, VIDEO_SIZE)

    def test_intro_with_empty_lineup(self) -> None:
        img = render_video_intro_slide(title_label="April 2026", lineup=[])
        self.assertEqual(img.size, VIDEO_SIZE)

    def test_intro_with_single_entry(self) -> None:
        img = render_video_intro_slide(
            title_label="Week of 2026-04-13",
            lineup=[(1, "tricot", False)],
        )
        self.assertEqual(img.size, VIDEO_SIZE)


def _stub_performer(name: str = "残響のリフレイン", romaji: str = "ZANKYO NO REFRAIN") -> SimpleNamespace:
    return SimpleNamespace(name=name, name_romaji=romaji)


class TestRenderVideoPerformerSlide(TestCase):
    def test_performer_with_all_fields(self) -> None:
        img = render_video_performer_slide(
            position=3,
            performer=_stub_performer(),
            song_title="Crimson Tide",
            venue_name="下北沢SHELTER",
            performance_date=date(2026, 4, 15),
            artist_url="https://example.com/artist",
            venue_url="https://example.com/venue",
        )
        self.assertEqual(img.size, VIDEO_SIZE)

    def test_performer_with_no_qr_targets(self) -> None:
        img = render_video_performer_slide(
            position=1,
            performer=_stub_performer(),
            song_title="",
            venue_name=None,
            performance_date=None,
            artist_url=None,
            venue_url=None,
        )
        self.assertEqual(img.size, VIDEO_SIZE)

    def test_performer_with_only_artist_qr(self) -> None:
        img = render_video_performer_slide(
            position=2,
            performer=_stub_performer(),
            song_title="A Song",
            venue_name="Shibuya WWW",
            performance_date=date(2026, 4, 20),
            artist_url="https://example.com/artist",
            venue_url=None,
        )
        self.assertEqual(img.size, VIDEO_SIZE)

    def test_performer_with_no_romaji(self) -> None:
        img = render_video_performer_slide(
            position=4,
            performer=_stub_performer(name="tricot", romaji="tricot"),
            song_title="Title",
            venue_name="Daikanyama UNIT",
            performance_date=date(2026, 4, 25),
            artist_url="https://example.com/tricot",
            venue_url=None,
        )
        self.assertEqual(img.size, VIDEO_SIZE)


class TestRenderVideoClosingSlide(TestCase):
    def test_closing_renders(self) -> None:
        img = render_video_closing_slide(
            closing_text="See you next month",
            channel_url="https://www.youtube.com/@hakkoakkei",
        )
        self.assertEqual(img.size, VIDEO_SIZE)

    def test_closing_handles_long_text(self) -> None:
        img = render_video_closing_slide(
            closing_text="Thanks for tuning in to the April lineup, see you in May",
            channel_url="https://www.youtube.com/@hakkoakkei",
        )
        self.assertEqual(img.size, VIDEO_SIZE)


class TestRenderShortsIntroSlide(TestCase):
    def test_shorts_intro_with_full_lineup(self) -> None:
        lineup = [
            (1, "残響のリフレイン", True, None, "下北沢SHELTER", "13th Apr"),
            (2, "OGRE YOU ASSHOLE", False, None, "新代田FEVER", "14th Apr"),
            (3, "tricot", False, None, None, None),
            (4, "Mass of the Fermenting Dregs", False, None, "渋谷CLUB QUATTRO", None),
            (5, "envy", True, None, None, "16th Apr"),
            (6, "toe", False, None, "代官山UNIT", "17th Apr"),
        ]
        img = render_shorts_intro_slide(title_label="Week of 2026-04-13", lineup=lineup)
        self.assertIsInstance(img, Image.Image)
        self.assertEqual(img.size, SHORTS_SIZE)

    def test_shorts_intro_with_empty_lineup(self) -> None:
        img = render_shorts_intro_slide(title_label="April 2026", lineup=[])
        self.assertEqual(img.size, SHORTS_SIZE)

    def test_shorts_intro_caps_long_lineup(self) -> None:
        oversized_lineup = [(i, f"Performer {i}", False, None, f"Venue {i}", "1st Apr") for i in range(1, 30)]
        img = render_shorts_intro_slide(title_label="Big Month", lineup=oversized_lineup)
        self.assertEqual(img.size, SHORTS_SIZE)


class TestRenderShortsPerformerSlide(TestCase):
    def test_shorts_performer_with_all_fields(self) -> None:
        img = render_shorts_performer_slide(
            position=3,
            performer=_stub_performer(),
            song_title="Crimson Tide",
            venue_name="下北沢SHELTER",
            performance_date=date(2026, 4, 15),
            artist_url="https://example.com/artist",
        )
        self.assertEqual(img.size, SHORTS_SIZE)

    def test_shorts_performer_with_no_qr_target(self) -> None:
        img = render_shorts_performer_slide(
            position=1,
            performer=_stub_performer(),
            song_title="",
            venue_name=None,
            performance_date=None,
            artist_url=None,
        )
        self.assertEqual(img.size, SHORTS_SIZE)


class TestShortsQrPosition(TestCase):
    """The Shorts UI covers the bottom of the frame, so QR codes sit at its center."""

    MARKER = (255, 0, 255)

    def _marker_qr(self, url: str, size: int) -> Image.Image:  # noqa: ARG002
        return Image.new("RGB", (size, size), self.MARKER)

    def _assert_qr_centered(self, img: Image.Image) -> None:
        width, height = img.size
        points = [(x, y) for y in range(height) for x in range(width) if img.getpixel((x, y)) == self.MARKER]
        xs, ys = zip(*points, strict=True)
        self.assertAlmostEqual((min(xs) + max(xs)) / 2, width / 2, delta=2)
        # The label under the code shifts it slightly above the card center.
        self.assertAlmostEqual((min(ys) + max(ys)) / 2, height / 2, delta=40)

    def test_performer_qr_is_centered(self) -> None:
        with patch("houses.functions.build_qr_code", side_effect=self._marker_qr):
            img = render_shorts_performer_slide(
                position=1,
                performer=_stub_performer(),
                song_title="Crimson Tide",
                venue_name="下北沢SHELTER",
                performance_date=date(2026, 4, 15),
                artist_url="https://example.com/artist",
            )
        self._assert_qr_centered(img)

    def test_closing_qr_is_centered(self) -> None:
        with patch("houses.functions.build_qr_code", side_effect=self._marker_qr):
            img = render_shorts_closing_slide(closing_text="See you", channel_url="https://example.com/c")
        self._assert_qr_centered(img)


class TestRenderShortsClosingSlide(TestCase):
    def test_shorts_closing_renders(self) -> None:
        img = render_shorts_closing_slide(
            closing_text="See you next week",
            channel_url="https://www.youtube.com/@hakkoakkei",
        )
        self.assertEqual(img.size, SHORTS_SIZE)


class TestBrandWashCanvasNoGrain(TestCase):
    """Regression for hakoake-backend#52: brand_wash_canvas must not apply grain.

    Frame-identical grain on consecutive video slides produced a frozen-texture
    glitch. The canvas is deterministic (no grain) so this cannot recur.
    """

    def test_canvas_is_deterministic(self) -> None:
        a = brand_wash_canvas((200, 200))
        b = brand_wash_canvas((200, 200))
        self.assertEqual(a.size, (200, 200))
        self.assertEqual(a.mode, "RGB")
        self.assertEqual(list(a.getdata()), list(b.getdata()))


LONG_NAME = "センチメンタル思春期と長い名前の楽団オーケストラ"
LONG_TITLE = "友川カズキ「夢の総量」「一人ぼっちは絵描きになる」LIVE AT APIA40, 2020.7.24 " * 2


class TestTextStaysInsideTheSlide(TestCase):
    """AC of #187: whatever the length, every text is drawn inside the picture."""

    def setUp(self) -> None:
        self.outside: list[str] = []
        original = ImageDraw.ImageDraw.text

        def text(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, *args: object, **kwargs: object) -> None:
            box = draw.textbbox(xy, text, font=kwargs["font"], anchor=kwargs.get("anchor"))
            if box[0] < SP_LG // 2 or box[2] > draw.im.size[0] - SP_LG // 2:
                self.outside.append(text)
            original(draw, xy, text, *args, **kwargs)

        patcher = patch.object(ImageDraw.ImageDraw, "text", text)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_shorts_and_story(self) -> None:
        row = (1, LONG_NAME, True, None, LONG_NAME, "5th Jan")
        render_shorts_intro_slide(title_label="WEEK / JAN 4", lineup=[row] * 5)
        render_shorts_performer_slide(
            position=1,
            performer=_stub_performer(LONG_NAME, "senchimentarushishunki" * 4),
            song_title=LONG_TITLE,
            venue_name=LONG_NAME * 2,
            performance_date=date(2027, 1, 9),
            artist_url="https://example.com/artist",
        )
        self.assertEqual(self.outside, [])

    def test_wide_video(self) -> None:
        render_video_intro_slide(title_label="WEEK / JAN 4", lineup=[(i, LONG_NAME, True) for i in range(1, 6)])
        render_video_performer_slide(
            position=1,
            performer=_stub_performer(LONG_NAME, "senchimentarushishunki" * 4),
            song_title=LONG_TITLE,
            venue_name=LONG_NAME * 2,
            performance_date=date(2027, 1, 9),
            artist_url="https://example.com/artist",
            venue_url="https://example.com/venue",
        )
        self.assertEqual(self.outside, [])

    def test_carousel(self) -> None:
        generate_qr_slide("https://example.com", 1, LONG_NAME, LONG_NAME * 2, LONG_TITLE, date(2027, 1, 9))
        generate_playlist_cover("", "WEEK / JAN 4", [(1, LONG_NAME), (2, "With A Splash")])
        self.assertEqual(self.outside, [])

    def test_name_with_spaces_is_not_shortened_in_the_second_column(self) -> None:
        with patch.object(ImageDraw.ImageDraw, "text", autospec=True) as mock_text:
            render_video_intro_slide(title_label="W", lineup=[(1, "a", False), (2, "With A Splash", False)])
        self.assertIn("With A Splash", [call.args[2] for call in mock_text.call_args_list])
