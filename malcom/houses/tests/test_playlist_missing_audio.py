"""A performer whose song audio cannot be downloaded is not selected or rendered (#169)."""

from datetime import date, timedelta
from io import StringIO
from unittest.mock import AsyncMock, MagicMock, patch

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from performers.models import Performer, PerformerSocialLink, PerformerSong

from houses.functions import (
    AUDIO_DOWNLOAD_ATTEMPTS,
    download_performer_song_audio,
    generate_weekly_playlist_video_shorts,
)
from houses.models import LiveHouse, LiveHouseWebsite, PerformanceSchedule, WeeklyPlaylist, WeeklyPlaylistEntry

WEEK_START = date(2027, 1, 4)


def _make_performer(name: str, weight: int) -> PerformerSong:
    performer = Performer(name=name, name_kana=name, name_romaji=name, playlist_weight=weight)
    performer._skip_image_fetch = True  # noqa: SLF001
    performer.save()
    PerformerSocialLink.objects.create(
        performer=performer,
        platform="youtube",
        url=f"https://www.youtube.com/@{name}",
        verified_datetime=timezone.now(),
    )
    website = LiveHouseWebsite.objects.create(url=f"https://{name}.example.com")
    live_house = LiveHouse.objects.create(
        website=website,
        name=f"house-{name}",
        name_kana=name,
        name_romaji=name,
        capacity=100,
        opened_date=date(2000, 1, 1),
    )
    schedule = PerformanceSchedule.objects.create(
        live_house=live_house, performance_date=WEEK_START + timedelta(days=1)
    )
    schedule.performers.add(performer)
    return PerformerSong.objects.create(
        performer=performer,
        title=name,
        youtube_video_id=name,
        youtube_url=f"https://www.youtube.com/watch?v={name}",
        youtube_view_count=1,
        youtube_duration_seconds=200,
    )


class TestMissingAudio(TestCase):
    @patch("houses.management.commands.create_weekly_playlist.download_performer_song_audio")
    def test_performer_without_audio_is_not_selected(self, mock_download: MagicMock) -> None:
        _make_performer("silent", weight=10)
        _make_performer("audible", weight=1)
        mock_download.side_effect = lambda song: None if song.title == "silent" else MagicMock()
        out = StringIO()

        call_command(
            "create_weekly_playlist",
            WEEK_START.isoformat(),
            "--top-n=1",
            "--dry-run",
            "--secrets-file=none",
            stdout=out,
        )

        self.assertIn("Skipping silent: audio download failed", out.getvalue())
        self.assertIn("audible: audible", out.getvalue())

    @patch("houses.functions.time.sleep", new=MagicMock())
    @patch("yt_dlp.YoutubeDL")
    def test_download_is_retried(self, mock_ydl: MagicMock) -> None:
        song = _make_performer("flaky", weight=1)
        mock_ydl.return_value.__enter__.return_value.download.side_effect = OSError("boom")

        self.assertIsNone(download_performer_song_audio(song, force=True))
        self.assertEqual(mock_ydl.call_count, AUDIO_DOWNLOAD_ATTEMPTS)

    @patch("houses.functions.save_edge_tts", new=AsyncMock())
    @patch("houses.functions.download_performer_song_audio", new=MagicMock(return_value=None))
    def test_render_fails_when_audio_is_missing(self) -> None:
        song = _make_performer("silent", weight=1)
        playlist = WeeklyPlaylist.objects.create(
            date=WEEK_START, youtube_playlist_id="x", youtube_playlist_url="https://www.youtube.com/playlist?list=x"
        )
        WeeklyPlaylistEntry.objects.create(playlist=playlist, position=1, song=song)

        with self.assertRaisesMessage(RuntimeError, "No audio for silent"):
            generate_weekly_playlist_video_shorts(playlist)
