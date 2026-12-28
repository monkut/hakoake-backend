"""Tests for the audit_song_videos command (#175)."""

from datetime import date
from io import StringIO
from unittest.mock import patch

from commons.youtube_utils import VideoDetails
from django.core.management import call_command
from django.test import TestCase
from houses.models import WeeklyPlaylist, WeeklyPlaylistEntry

from performers.models import Performer, PerformerSong
from performers.video_check import contains_name


class TestContainsName(TestCase):
    def test_same_name_written_differently(self) -> None:
        for name, text in (
            ("サムライ・シバ・ロック", "サムライシバロック LIVE"),
            ("ＴＨＥ ＣＡＴ", "the cat - Song"),
            ("With A Splash", "With a Splash「Song」"),
            ("LUCY", "LUCYのライブ"),
            ("ねこ", "ネコ「星」"),
        ):
            with self.subTest(name=name):
                self.assertTrue(contains_name(name, text))

    def test_part_of_a_latin_word_is_another_name(self) -> None:
        self.assertFalse(contains_name("KEN", "Kennedy - Song"))
        self.assertFalse(contains_name("RAN", "France Gall"))

    def test_empty_name_is_in_nothing(self) -> None:
        self.assertFalse(contains_name("", "Song"))


class TestAuditSongVideos(TestCase):
    def setUp(self) -> None:
        self.performer = Performer(name="夜の猫", name_kana="夜の猫", name_romaji="yoru")
        self.performer._skip_image_fetch = True  # noqa: SLF001
        self.performer.save()
        self.songs = {
            video_id: PerformerSong.objects.create(
                performer=self.performer, title="夜の猫 - 星", youtube_video_id=video_id, youtube_duration_seconds=200
            )
            for video_id in ("same", "renamed", "unrelated", "gone")
        }
        videos = {
            "same": VideoDetails("夜の猫 - 星", "UC1", "someone", 200),
            "renamed": VideoDetails("夜の猫 - 月", "UC1", "someone", 180),
            "unrelated": VideoDetails("別のバンド - 雨", "UC2", "別のバンド", 200),
        }
        patcher = patch("performers.management.commands.audit_song_videos.get_video_details", return_value=videos)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, *args: str) -> str:
        out = StringIO()
        call_command("audit_song_videos", *args, stdout=out)
        return out.getvalue()

    def _titles(self) -> dict[str, str]:
        return dict(PerformerSong.objects.values_list("youtube_video_id", "title"))

    def test_reports_without_changes(self) -> None:
        before = self._titles()

        output = self._run()

        self.assertIn("4 songs: 1 other title, 1 unrelated, 1 gone", output)
        self.assertIn("夜の猫 - 月", output)
        self.assertEqual(self._titles(), before)

    def test_fix_titles_changes_only_the_performers_own_videos(self) -> None:
        self._run("--fix-titles")

        self.assertEqual(self._titles()["renamed"], "夜の猫 - 月")
        self.assertEqual(self._titles()["unrelated"], "夜の猫 - 星")
        self.songs["renamed"].refresh_from_db()
        self.assertEqual(self.songs["renamed"].youtube_duration_seconds, 180)

    def test_delete_unrelated_keeps_songs_of_a_playlist(self) -> None:
        playlist = WeeklyPlaylist.objects.create(
            date=date(2027, 1, 4), youtube_playlist_id="x", youtube_playlist_url="https://www.youtube.com/playlist"
        )
        WeeklyPlaylistEntry.objects.create(playlist=playlist, position=1, song=self.songs["unrelated"])

        output = self._run("--delete-unrelated")

        self.assertEqual(set(self._titles()), {"same", "renamed", "unrelated"})
        self.assertIn("Deleted 1 song(s), kept 1 used in a playlist", output)

    def test_performer_filter(self) -> None:
        self.assertIn("0 songs", self._run("--performer-ids", "999999"))
