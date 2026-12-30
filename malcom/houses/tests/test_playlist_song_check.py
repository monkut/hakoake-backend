"""A playlist only uses a song whose real video belongs to the performer (#175)."""

from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from unittest.mock import MagicMock, patch

import googleapiclient.errors
from django.core.management import CommandError, call_command
from django.test import TestCase
from django.utils import timezone
from performers.models import Performer, PerformerSocialLink, PerformerSong

from houses.models import LiveHouse, LiveHouseWebsite, PerformanceSchedule, WeeklyPlaylist

WEEK_START = date(2027, 1, 4)
CHANNEL_ID = "UCown"
API_ERROR = googleapiclient.errors.HttpError(MagicMock(status=500, reason="Server Error"), b"Server Error")


def _video(title: str, channel: str = "someone", duration: str = "PT3M20S", channel_id: str = "UCother") -> dict:
    return {
        "snippet": {"title": title, "channelTitle": channel, "channelId": channel_id},
        "contentDetails": {"duration": duration},
    }


def _youtube(videos: dict[str, dict]) -> MagicMock:
    """Return a YouTube client that knows the given videos."""

    def _list(part: str, id: str) -> MagicMock:  # noqa: A002, ARG001
        items = [{"id": video_id, **videos[video_id]} for video_id in id.split(",") if video_id in videos]
        return MagicMock(**{"execute.return_value": {"items": items}})

    client = MagicMock()
    client.videos.return_value.list.side_effect = _list
    return client


def _make_performer(name: str) -> Performer:
    performer = Performer(name=name, name_kana=name, name_romaji=name)
    performer._skip_image_fetch = True  # noqa: SLF001
    performer.save()
    PerformerSocialLink.objects.create(
        performer=performer, platform="youtube", platform_id=CHANNEL_ID, verified_datetime=timezone.now()
    )
    website = LiveHouseWebsite.objects.create(url=f"https://{performer.id}.example.com")
    live_house = LiveHouse.objects.create(
        website=website, name=name, name_kana=name, name_romaji=name, capacity=100, opened_date=date(2000, 1, 1)
    )
    schedule = PerformanceSchedule.objects.create(
        live_house=live_house, performance_date=WEEK_START + timedelta(days=1)
    )
    schedule.performers.add(performer)
    return performer


def _make_song(performer: Performer, video_id: str, title: str, views: int = 1) -> PerformerSong:
    return PerformerSong.objects.create(
        performer=performer,
        title=title,
        youtube_video_id=video_id,
        youtube_view_count=views,
        youtube_duration_seconds=200,
    )


@patch("houses.management.commands.create_monthly_playlist.download_performer_song_audio", new=MagicMock())
@patch("houses.management.commands.create_weekly_playlist.download_performer_song_audio", new=MagicMock())
@patch("houses.management.commands.create_monthly_playlist.add_video_to_playlist", new=MagicMock(return_value=True))
@patch("houses.management.commands.create_weekly_playlist.add_video_to_playlist", new=MagicMock(return_value=True))
@patch("houses.management.commands.create_monthly_playlist.create_youtube_playlist", new=MagicMock(return_value="PL"))
@patch("houses.management.commands.create_weekly_playlist.create_youtube_playlist", new=MagicMock(return_value="PL"))
@patch("commons.youtube_utils.get_authorized_youtube_client")
class TestPlaylistSongCheck(TestCase):
    def setUp(self) -> None:
        with NamedTemporaryFile(delete=False) as secrets:
            self.secrets = Path(secrets.name)
        self.addCleanup(self.secrets.unlink)
        self.performer = _make_performer("夜の猫")

    def _weekly(self, *args: str) -> str:
        out = StringIO()
        call_command(
            "create_weekly_playlist",
            WEEK_START.isoformat(),
            "--top-n=1",
            f"--secrets-file={self.secrets}",
            *args,
            stdout=out,
            stderr=out,
        )
        return out.getvalue()

    def _entry_song(self) -> PerformerSong:
        return WeeklyPlaylist.objects.get().weeklyplaylistentry_set.get().song

    def test_unrelated_video_is_not_picked(self, mock_client: MagicMock) -> None:
        _make_song(self.performer, "wrong", "夜の猫 - 月", views=9)
        right = _make_song(self.performer, "right", "夜の猫 - 星", views=1)
        mock_client.return_value = _youtube({"wrong": _video("別のバンド - 雨"), "right": _video("夜の猫 - 星")})

        self._weekly()

        self.assertEqual(self._entry_song(), right)

    def test_missing_video_is_not_picked(self, mock_client: MagicMock) -> None:
        _make_song(self.performer, "gone", "夜の猫 - 月", views=9)
        right = _make_song(self.performer, "right", "夜の猫 - 星", views=1)
        mock_client.return_value = _youtube({"right": _video("夜の猫 - 星")})

        self._weekly()

        self.assertEqual(self._entry_song(), right)

    def test_video_with_a_real_length_out_of_range_is_not_picked(self, mock_client: MagicMock) -> None:
        _make_song(self.performer, "long", "夜の猫 - 月", views=9)
        right = _make_song(self.performer, "right", "夜の猫 - 星", views=1)
        mock_client.return_value = _youtube(
            {"long": _video("夜の猫 - 月", duration="PT41M12S"), "right": _video("夜の猫 - 星")}
        )

        self._weekly()

        self.assertEqual(self._entry_song(), right)

    def test_picked_song_gets_the_real_title_and_length(self, mock_client: MagicMock) -> None:
        song = _make_song(self.performer, "vid", "別の曲")
        mock_client.return_value = _youtube({"vid": _video("夜の猫 - 星", duration="PT4M")})

        output = self._weekly()

        song.refresh_from_db()
        self.assertEqual((song.title, song.youtube_duration_seconds), ("夜の猫 - 星", 240))
        self.assertIn("夜の猫: 夜の猫 - 星", output)

    def test_dry_run_checks_but_changes_nothing(self, mock_client: MagicMock) -> None:
        song = _make_song(self.performer, "vid", "別の曲")
        mock_client.return_value = _youtube({"vid": _video("夜の猫 - 星")})

        output = self._weekly("--dry-run")

        song.refresh_from_db()
        self.assertEqual(song.title, "別の曲")
        self.assertIn("夜の猫 - 星", output)

    def test_video_on_the_verified_channel_needs_no_name(self, mock_client: MagicMock) -> None:
        song = _make_song(self.performer, "vid", "星")
        mock_client.return_value = _youtube({"vid": _video("星 (MV)", channel="yorunoneko", channel_id=CHANNEL_ID)})

        self._weekly()

        self.assertEqual(self._entry_song(), song)

    def test_label_channel_does_not_replace_the_name(self, mock_client: MagicMock) -> None:
        PerformerSocialLink.objects.update(is_label=True)
        _make_song(self.performer, "vid", "夜の猫 - 星")
        mock_client.return_value = _youtube({"vid": _video("別のバンド - 雨", channel_id=CHANNEL_ID)})

        self._weekly()

        self.assertFalse(WeeklyPlaylist.objects.exists())

    def test_failed_check_stops_without_changes(self, mock_client: MagicMock) -> None:
        song = _make_song(self.performer, "vid", "夜の猫 - 星")
        legacy = timezone.now().replace(year=2025)
        PerformerSong.objects.update(updated_datetime=legacy)
        mock_client.return_value.videos.return_value.list.return_value.execute.side_effect = API_ERROR

        with self.assertRaisesMessage(CommandError, "Could not check the songs on YouTube"):
            self._weekly()

        song.refresh_from_db()
        self.assertEqual(song.youtube_duration_seconds, 200)
        self.assertFalse(WeeklyPlaylist.objects.exists())

    def test_monthly_playlist_applies_the_same_check(self, mock_client: MagicMock) -> None:
        _make_song(self.performer, "wrong", "夜の猫 - 月", views=9)
        _make_song(self.performer, "right", "夜の猫 - 星", views=1)
        mock_client.return_value = _youtube({"wrong": _video("別のバンド - 雨"), "right": _video("夜の猫 - 星")})
        out = StringIO()

        call_command("create_monthly_playlist", "2027-01", f"--secrets-file={self.secrets}", stdout=out, stderr=out)

        self.assertIn("[1] 夜の猫 - 夜の猫 - 星", out.getvalue())
