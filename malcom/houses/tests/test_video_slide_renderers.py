"""Smoke tests for the playlist video slide renderers in houses.functions.

The renderers replaced the previous create_slide() closure inside
_generate_playlist_video. They produce 1920×1080 PIL images that the moviepy
pipeline turns into video clips. These tests confirm the renderers don't
crash on representative input and that they emit images of the expected size.
"""

from __future__ import annotations

import io
import tempfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import zxingcpp
from commons.design import SP_LG, brand_wash_canvas
from commons.instagram_images import (
    generate_combined_flyer_qr_slide,
    generate_performer_card,
    generate_playlist_cover,
    generate_qr_slide,
)
from commons.tests.utils import contrast
from django.test import TestCase
from PIL import Image, ImageDraw

from houses.functions import (
    SLIDE_PASTE_SECONDS,
    SLIDE_PRINTING_SECONDS,
    SLIDE_PRINTINGS,
    YOUTUBE_CHANNEL_URL,
    _save_printings,
    _slide_clip,
    render_shorts_closing_slide,
    render_shorts_intro_slide,
    render_shorts_performer_slide,
    render_video_closing_slide,
    render_video_intro_slide,
    render_video_performer_slide,
)

VIDEO_SIZE = (1920, 1080)
SHORTS_SIZE = (1080, 1920)
SQUARE_SIZE = (1080, 1080)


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
            channel_url=YOUTUBE_CHANNEL_URL,
        )
        self.assertEqual(img.size, VIDEO_SIZE)

    def test_closing_handles_long_text(self) -> None:
        img = render_video_closing_slide(
            closing_text="Thanks for tuning in to the April lineup, see you in May",
            channel_url=YOUTUBE_CHANNEL_URL,
        )
        self.assertEqual(img.size, VIDEO_SIZE)


class TestClosingSlideAccount(TestCase):
    """hakoake-backend#192: the closing slides named an account that does not exist."""

    def test_name_and_qr_code_are_of_the_real_channel(self) -> None:
        for render in (render_video_closing_slide, render_shorts_closing_slide):
            with (
                self.subTest(render=render.__name__),
                patch.object(ImageDraw.ImageDraw, "text", autospec=True, side_effect=ImageDraw.ImageDraw.text) as text,
            ):
                img = render(closing_text="See you", channel_url=YOUTUBE_CHANNEL_URL)
                written = " ".join(str(call.args[2]) for call in text.call_args_list)
                self.assertIn("Follow @hk0ak3", written)
                found = [code.text for code in zxingcpp.read_barcodes(np.asarray(img.convert("RGB")))]
                self.assertEqual(found, ["https://www.youtube.com/@hk0ak3"])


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
            channel_url=YOUTUBE_CHANNEL_URL,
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
NAMES = (
    "自爆",
    "toe",
    "町田魔子",
    "Mass of the Fermenting Dregs",
    "senchimentarushishunki" * 2,
    LONG_NAME,
    LONG_NAME * 4,
)
ARTIST_URL = "https://www.youtube.com/watch?v=Jjfgq6ZO8iw"
VENUE_URL = "https://www.lamama.net/schedule/"
MIN_CONTRAST = 4.5
MIN_CONTRAST_LARGE = 3  # WCAG 2, for large text: names, dates and numbers
LARGE_TEXT_SIZE = 60


def _photo(performer: object) -> Image.Image:  # noqa: ARG001
    return Image.effect_noise((900, 700), 90).convert("RGB")


def _shorts_performer(name: str = "町田魔子", **kwargs: object) -> Image.Image:
    return render_shorts_performer_slide(
        position=2,
        performer=_stub_performer(name, "senchimentarushishunki" * 4),
        song_title=LONG_TITLE,
        venue_name=LONG_NAME * 2,
        performance_date=date(2027, 1, 9),
        artist_url=ARTIST_URL,
        **kwargs,
    )


def _video_performer(name: str = "町田魔子", venue_url: str | None = VENUE_URL, **kwargs: object) -> Image.Image:
    return render_video_performer_slide(
        position=2,
        performer=_stub_performer(name, "senchimentarushishunki" * 4),
        song_title=LONG_TITLE,
        venue_name=LONG_NAME * 2,
        performance_date=date(2027, 1, 9),
        artist_url=ARTIST_URL,
        venue_url=venue_url,
        **kwargs,
    )


def _card(name: str) -> bytes:
    schedule = SimpleNamespace(performance_date=date(2027, 1, 9), live_house=SimpleNamespace(name=LONG_NAME * 2))
    return generate_performer_card(_stub_performer(name, "senchimentarushishunki" * 4), 2, [schedule, schedule])


def _combined(name: str) -> bytes:
    return generate_combined_flyer_qr_slide(_card(name), VENUE_URL, 2, name, LONG_NAME * 2, "", date(2027, 1, 9))


class TestTextStaysInsideTheSlide(TestCase):
    """AC of #187 and #189: whatever the length, every text is inside the margins and easy to read."""

    def setUp(self) -> None:
        self.outside: list[str] = []
        self.faint: list[tuple[str, float]] = []
        original = ImageDraw.ImageDraw.text

        def text(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, *args: object, **kwargs: object) -> None:
            original(draw, xy, text, *args, **kwargs)
            slide = draw._image
            if slide.size not in (VIDEO_SIZE, SHORTS_SIZE, SQUARE_SIZE):
                return
            # Big type is drawn on a mask, where the ink itself can be measured.
            is_mask = slide.mode == "L"
            box = slide.getbbox() if is_mask else draw.textbbox(xy, text, font=kwargs["font"], anchor=kwargs["anchor"])
            margin = SP_LG // 2 - 8
            left, top, right, bottom = box
            if left < margin or right > slide.width - margin or top < 0 or bottom > slide.height - margin // 2:
                self.outside.append(text)
            if not is_mask:
                area = np.asarray(slide.crop([round(edge) for edge in box])).reshape(-1, 3)
                self._check_contrast(text, kwargs["fill"], area, kwargs["font"].size)

        patcher = patch.object(ImageDraw.ImageDraw, "text", text)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        self.assertEqual(self.faint, [])

    def _check_contrast(self, text: str, fill: tuple[int, int, int], area: np.ndarray, size: int) -> None:
        """Compare the text color with the most common color around the letters."""
        colors, counts = np.unique(
            area[np.abs(area.astype(int) - fill).sum(axis=1) > 0] // 8, axis=0, return_counts=True
        )
        ratio = contrast(fill, tuple(colors[counts.argmax()] * 8 + 4))
        if ratio < (MIN_CONTRAST if size < LARGE_TEXT_SIZE else MIN_CONTRAST_LARGE):
            self.faint.append((text, round(float(ratio), 1)))

    def _with_and_without_photo(self, render: object) -> None:
        for name in NAMES:
            render(name)
            with (
                patch("houses.functions._load_performer_image", _photo),
                patch("commons.instagram_images._load_performer_image", _photo),
            ):
                render(name)
        self.assertEqual(self.outside, [])

    def test_shorts_intro(self) -> None:
        for count in (1, 3, 6, 12):
            row = (1, LONG_NAME, True, None, LONG_NAME, "5th Jan")
            render_shorts_intro_slide(title_label="September 2027", lineup=[row] * count)
        self.assertEqual(self.outside, [])

    def test_shorts_performer(self) -> None:
        self._with_and_without_photo(_shorts_performer)

    def test_video_intro(self) -> None:
        for count in (1, 5, 8, 20):
            render_video_intro_slide(
                title_label="Week of 2027-01-04", lineup=[(i, LONG_NAME, True) for i in range(1, count + 1)]
            )
        self.assertEqual(self.outside, [])

    def test_video_performer(self) -> None:
        self._with_and_without_photo(_video_performer)

    def test_closing(self) -> None:
        render_shorts_closing_slide("See You Next Month!", YOUTUBE_CHANNEL_URL)
        render_video_closing_slide("See You Next Month!", YOUTUBE_CHANNEL_URL)
        self.assertEqual(self.outside, [])

    def test_carousel(self) -> None:
        generate_qr_slide("https://example.com", 1, LONG_NAME, LONG_NAME * 2, LONG_TITLE, date(2027, 1, 9))
        for count in (1, 5, 10):
            generate_playlist_cover("", "Week of 2027-01-04", [(i, LONG_NAME) for i in range(1, count + 1)])
        self._with_and_without_photo(_combined)

    def test_name_with_spaces_is_not_shortened_in_the_second_column(self) -> None:
        lineup = [(i, "With A Splash", False) for i in range(1, 11)]
        with patch.object(ImageDraw.ImageDraw, "text", autospec=True) as mock_text:
            render_video_intro_slide(title_label="W", lineup=lineup)
        self.assertEqual([call.args[2] for call in mock_text.call_args_list].count("With A Splash"), 10)


class TestQrCodesDecode(TestCase):
    """AC of #189: a phone can read every QR code, also after the picture was scaled down."""

    def _assert_reads(self, img: Image.Image | bytes, *urls: str) -> None:
        if isinstance(img, bytes):
            img = Image.open(io.BytesIO(img)).convert("RGB")
        small = img.resize((img.width * 2 // 3, img.height * 2 // 3))
        for picture in (img, small):
            found = zxingcpp.read_barcodes(np.asarray(picture))
            self.assertEqual(sorted(code.text for code in found), sorted(urls))

    def test_shorts(self) -> None:
        self._assert_reads(_shorts_performer(), ARTIST_URL)
        with patch("houses.functions._load_performer_image", _photo):
            self._assert_reads(_shorts_performer(), ARTIST_URL)
        self._assert_reads(render_shorts_closing_slide("See You Next Week!", YOUTUBE_CHANNEL_URL), YOUTUBE_CHANNEL_URL)

    def test_wide_video(self) -> None:
        self._assert_reads(_video_performer(), ARTIST_URL, VENUE_URL)
        self._assert_reads(_video_performer(venue_url=None), ARTIST_URL)
        self._assert_reads(render_video_closing_slide("See You Next Week!", YOUTUBE_CHANNEL_URL), YOUTUBE_CHANNEL_URL)

    def test_instagram(self) -> None:
        self._assert_reads(_combined("町田魔子"), VENUE_URL)
        self._assert_reads(generate_qr_slide(VENUE_URL, 1, "toe", "LOFT", "", date(2027, 1, 9)), VENUE_URL)


class TestPhotoIsShown(TestCase):
    """The torn edge used to paint over the whole photo, so that no photo was ever visible."""

    def _photo_share(self, img: Image.Image) -> float:
        pixels = np.asarray(img.convert("RGB")).reshape(-1, 3)
        return float(np.all(np.abs(pixels.astype(int) - (0, 90, 200)) < 12, axis=1).mean())  # noqa: PLR2004

    def test_photo_fills_a_good_part_of_the_slide(self) -> None:
        photo = Image.new("RGB", (800, 800), (0, 90, 200))
        with (
            patch("houses.functions._load_performer_image", return_value=photo),
            patch("commons.instagram_images._load_performer_image", return_value=photo),
        ):
            self.assertGreater(self._photo_share(_shorts_performer()), 0.3)
            self.assertGreater(self._photo_share(_video_performer()), 0.12)
            self.assertGreater(self._photo_share(Image.open(io.BytesIO(_card("toe")))), 0.4)

    def test_photo_that_cannot_be_read_is_left_out(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".jpg") as broken:
            row = (1, "toe", False, Path(broken.name), None, None)
            img = render_shorts_intro_slide(title_label="W", lineup=[row])
        self.assertEqual(img.size, SHORTS_SIZE)


class TestSlideMotion(TestCase):
    def setUp(self) -> None:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.dir = Path(temp_dir.name)

    def test_printings_differ_only_in_the_big_type(self) -> None:
        first, second = (np.asarray(_shorts_performer(printing=i)).astype(int) for i in (0, 1))
        rows = np.flatnonzero(np.abs(first - second).sum(axis=(1, 2)))
        self.assertGreater(len(rows), 0)
        # Everything from the QR card down is the same in each frame.
        self.assertLess(rows.max(), (1920 - 380) // 2)

    def test_slide_is_pasted_over_the_previous_one_and_keeps_its_duration(self) -> None:
        def render(printing: int) -> Image.Image:
            return Image.new("RGB", (90, 160), (printing + 1, 0, 0))

        previous = self.dir / "previous.png"
        Image.new("RGB", (90, 160), (0, 0, 200)).save(previous)
        printings = _save_printings(render, self.dir / "slide.png")
        self.assertEqual(len(printings), SLIDE_PRINTINGS)
        clip = _slide_clip(printings, 10.0, previous)
        self.assertEqual(clip.duration, 10.0)

        start, middle, end = clip.get_frame(0), clip.get_frame(SLIDE_PASTE_SECONDS / 4), clip.get_frame(9.9)
        self.assertEqual(start[-1, 45].tolist(), [0, 0, 200])
        self.assertEqual(middle[2, 45, 2], 0)
        self.assertEqual(middle[-1, 45].tolist(), [0, 0, 200])
        self.assertEqual(int(end[..., 2].max()), 0)
        shown = {int(clip.get_frame(SLIDE_PASTE_SECONDS + i * SLIDE_PRINTING_SECONDS)[0, 0, 0]) for i in range(6)}
        self.assertEqual(shown, {1, 2, 3})
