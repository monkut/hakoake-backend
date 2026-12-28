"""Tests for ``swap_playlist_performer`` and ``create_weekly_playlist --exclude``."""

from datetime import date, time
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import CommandError, call_command
from django.test import TestCase
from django.utils import timezone
from performers.models import Performer, PerformerSocialLink, PerformerSong

from houses.models import LiveHouse, LiveHouseWebsite, PerformanceSchedule, WeeklyPlaylist

WEEK = "2027-01-04"


@patch("houses.management.commands.create_weekly_playlist.download_performer_song_audio", MagicMock(return_value=True))
class TestSwapPlaylistPerformer(TestCase):
    def setUp(self) -> None:
        website = LiveHouseWebsite.objects.create(url="https://example.com")
        self.house = LiveHouse.objects.create(
            website=website,
            name="Test House",
            name_kana="テストハウス",
            name_romaji="Test House",
            address="Tokyo",
            capacity=100,
            opened_date=date(2020, 1, 1),
        )
        # Six bands for five places: "Band 0" has the highest weight, "Band 5" is the first reserve.
        self.bands = [self._add_band(f"Band {number}", weight=50 - number) for number in range(6)]

    def _add_band(self, name: str, weight: int) -> Performer:
        performer = Performer(name=name, name_kana=name, name_romaji=name, playlist_weight=weight)
        performer._skip_image_fetch = True  # noqa: SLF001
        performer.save()
        PerformerSocialLink.objects.create(
            performer=performer,
            platform="youtube",
            platform_id=f"UC{name}",
            url="https://www.youtube.com/@band",
            verified_datetime=timezone.now(),
        )
        PerformerSong.objects.create(
            performer=performer,
            title=f"{name} song",
            youtube_video_id=f"video-{name}",
            youtube_url="https://www.youtube.com/watch?v=x",
            youtube_duration_seconds=200,
        )
        schedule = PerformanceSchedule.objects.create(
            live_house=self.house,
            performance_name=f"{name} live",
            performance_date=date(2027, 1, 5),
            open_time=time(18, 0),
            start_time=time(19, 0),
        )
        schedule.performers.add(performer)
        return performer

    def _run(self, *args: str, **options) -> str:
        out = StringIO()
        call_command(*args, stdout=out, stderr=out, **options)
        return out.getvalue()

    def _is_verified(self, name: str) -> bool:
        return PerformerSocialLink.objects.get(performer__name=name).verified_datetime is not None

    def _lineup(self, output: str) -> str:
        return output.split("Playlist lineup:")[1]

    def test_exclude_gives_the_place_to_the_next_band(self) -> None:
        self.assertNotIn("Band 5", self._run("create_weekly_playlist", WEEK, dry_run=True))

        lineup = self._lineup(self._run("create_weekly_playlist", WEEK, dry_run=True, exclude=["Band 0"]))

        self.assertNotIn("Band 0", lineup)
        self.assertIn("Band 5", lineup)

    def test_swap_changes_the_next_scheduled_run(self) -> None:
        output = self._run("swap_playlist_performer", "Band 0", WEEK)

        self.assertIn("Band 5", self._lineup(output))
        self.assertFalse(self._is_verified("Band 0"))
        lineup = self._lineup(self._run("create_weekly_playlist", WEEK, dry_run=True))
        self.assertNotIn("Band 0", lineup)
        self.assertIn("Band 5", lineup)

    def test_dry_run_shows_the_lineup_and_changes_nothing(self) -> None:
        output = self._run("swap_playlist_performer", "Band 0", WEEK, dry_run=True)

        self.assertIn("Band 5", self._lineup(output))
        self.assertTrue(self._is_verified("Band 0"))

    def test_stops_when_the_playlist_exists(self) -> None:
        WeeklyPlaylist.objects.create(
            date=date(2027, 1, 4), youtube_playlist_id="PL1", youtube_playlist_url="https://www.youtube.com/playlist"
        )

        with self.assertRaisesMessage(CommandError, "already exists"):
            self._run("swap_playlist_performer", "Band 0", WEEK)

        self.assertTrue(self._is_verified("Band 0"))

    def test_stops_when_too_few_bands_are_left(self) -> None:
        PerformerSocialLink.objects.filter(performer__name="Band 5").update(verified_datetime=None)

        with self.assertRaisesMessage(CommandError, "only 4 performers"):
            self._run("swap_playlist_performer", "Band 0", WEEK)

        self.assertTrue(self._is_verified("Band 0"))

    def test_stops_for_a_band_that_is_unknown_or_not_a_candidate(self) -> None:
        for name, week in (("Nobody", WEEK), ("Band 0", "2027-01-11")):
            with self.subTest(name=name, week=week), self.assertRaisesMessage(CommandError, "is not a candidate"):
                self._run("swap_playlist_performer", name, week)

        self.assertTrue(self._is_verified("Band 0"))

    def test_stops_for_a_week_that_does_not_start_on_monday(self) -> None:
        with self.assertRaisesMessage(CommandError, "must be a Monday"):
            self._run("swap_playlist_performer", "Band 0", "2027-01-05")
