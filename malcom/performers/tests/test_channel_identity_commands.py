"""Links and songs come from the performer's own channel, not from another act's (#176)."""

from io import StringIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from unittest.mock import MagicMock, patch

from commons.youtube_search import search_and_create_performer_songs
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from performers.models import Performer, PerformerSocialLink, PerformerSong


def _create_performer(name: str) -> Performer:
    performer = Performer(name=name, name_kana=name, name_romaji=name)
    performer._skip_image_fetch = True  # noqa: SLF001
    performer.save()
    return performer


def _video(video_id: str, title: str, channel_name: str, channel_id: str, views: int = 1) -> dict:
    return {
        "video_id": video_id,
        "title": title,
        "channel_name": channel_name,
        "channel_id": channel_id,
        "youtube_url": f"https://www.youtube.com/watch?v={video_id}",
        "view_count": views,
        "duration_seconds": 200,
    }


@patch("commons.youtube_search.YouTubeSearcher.search_videos")
class TestSearchAndCreate(TestCase):
    def setUp(self) -> None:
        self.performer = _create_performer("LUCY")

    def _videos(self) -> set[str]:
        return set(self.performer.songs.values_list("youtube_video_id", flat=True))

    def test_two_acts_with_the_name_give_no_link_and_no_song(self, mock_search: MagicMock) -> None:
        mock_search.return_value = [
            _video("jp", "LUCY - 星", "Lucy", "UC1"),
            _video("kr", "LUCY - INTRO", "LUCY ISLAND", "UC2", views=99),
        ]

        with self.assertLogs("commons.youtube_search", "WARNING") as logs:
            search_and_create_performer_songs(self.performer)

        self.assertEqual(self._videos(), set())
        self.assertFalse(self.performer.social_links.exists())
        self.assertIn("Lucy, LUCY ISLAND", logs.output[0])

    def test_verified_channel_is_the_only_source(self, mock_search: MagicMock) -> None:
        PerformerSocialLink.objects.create(
            performer=self.performer, platform="youtube", platform_id="UC1", verified_datetime=timezone.now()
        )
        mock_search.return_value = [
            _video("own", "星 (MV)", "Lucy", "UC1"),
            _video("kr", "LUCY - INTRO", "LUCY ISLAND", "UC2", views=99),
        ]

        search_and_create_performer_songs(self.performer)

        self.assertEqual(self._videos(), {"own"})

    def test_label_channel_is_not_the_only_source(self, mock_search: MagicMock) -> None:
        PerformerSocialLink.objects.create(
            performer=self.performer,
            platform="youtube",
            platform_id="UC9",
            verified_datetime=timezone.now(),
            is_label=True,
        )
        mock_search.return_value = [
            _video("label", "別のバンド - 雨", "Some Label", "UC9", views=99),
            _video("own", "LUCY - 星", "LUCY", "UC1"),
        ]

        search_and_create_performer_songs(self.performer)

        self.assertEqual(self._videos(), {"own"})

    def test_upload_by_someone_else_needs_a_sign_of_japan(self, mock_search: MagicMock) -> None:
        mock_search.return_value = [
            _video("us", "Lucy - Lover Boy", "vvforums", "UC5"),
            _video("jp", "LUCY - 星", "ライブ録画", "UC6"),
            _video("venue", "LUCY @ Shibuya CYCLONE", "someone", "UC7"),
        ]

        search_and_create_performer_songs(self.performer)

        self.assertEqual(self._videos(), {"jp", "venue"})

    def test_upload_by_someone_else_is_taken_beside_the_own_channel(self, mock_search: MagicMock) -> None:
        mock_search.return_value = [
            _video("own", "Song", "LUCY", "UC1"),
            _video("other", "LUCY live", "someone", "UC6"),
        ]

        search_and_create_performer_songs(self.performer)

        self.assertEqual(self._videos(), {"own", "other"})


class TestVerifyView(TestCase):
    @patch("commons.youtube_search.YouTubeSearcher.search_videos", new=MagicMock(return_value=[]))
    def test_edited_channel_url_replaces_the_channel_id(self) -> None:
        self.client.force_login(get_user_model().objects.create_user(username="testuser"))
        link = PerformerSocialLink.objects.create(
            performer=_create_performer("LUCY"), platform="youtube", platform_id="UCwrong", url="https://youtube.com/x"
        )
        url = "https://www.youtube.com/channel/UCright_-1"

        self.client.post(
            reverse("performers:verify_social_link_action"),
            {"link_id": link.id, "action": "verify", "platform_url": url, "current_index": "0"},
        )

        link.refresh_from_db()
        self.assertEqual((link.url, link.platform_id), (url, "UCright_-1"))


class CommandTestCase(TestCase):
    def setUp(self) -> None:
        with NamedTemporaryFile(delete=False) as secrets:
            self.secrets = Path(secrets.name)
        self.addCleanup(self.secrets.unlink)

    def _run(self, command: str) -> str:
        out = StringIO()
        call_command(command, f"--secrets-file={self.secrets}", stdout=out, stderr=out)
        return out.getvalue()


@patch("performers.management.commands.validate_youtube_sociallinks.time.sleep", new=MagicMock())
@patch("performers.management.commands.validate_youtube_sociallinks.get_authorized_youtube_client")
class TestValidate(CommandTestCase):
    def _validate(self, client: MagicMock, title: str, uploads: tuple[str, ...] = (), **snippet: str) -> bool:
        link = PerformerSocialLink.objects.create(
            performer=_create_performer("LUCY"), platform="youtube", platform_id="UC1"
        )
        channel = {
            "id": "UC1",
            "snippet": {"title": title, **snippet},
            "statistics": {"videoCount": "50"},
            "contentDetails": {"relatedPlaylists": {"uploads": "UU1"}},
        }
        client.return_value.channels().list().execute.return_value = {"items": [channel]}
        client.return_value.playlistItems().list().execute.return_value = {
            "items": [{"snippet": {"title": upload}} for upload in uploads]
        }
        self.output = self._run("validate_youtube_sociallinks")
        link.refresh_from_db()
        return link.verified_datetime is not None

    def test_own_japanese_channel_is_verified(self, mock_client: MagicMock) -> None:
        self.assertTrue(self._validate(mock_client, "LUCY Official", country="JP"))

    def test_recent_uploads_can_show_japan(self, mock_client: MagicMock) -> None:
        self.assertTrue(self._validate(mock_client, "LUCY", uploads=("Song", "LIVE at 渋谷CYCLONE")))

    def test_channel_without_a_sign_of_japan_is_left_for_a_person(self, mock_client: MagicMock) -> None:
        self.assertFalse(self._validate(mock_client, "LUCY", uploads=("Song",)))
        self.assertIn("NO SIGN OF JAPAN (1)", self.output)

    def test_foreign_channel_is_left_for_a_person(self, mock_client: MagicMock) -> None:
        self.assertFalse(self._validate(mock_client, "LUCY", uploads=("東京 LIVE",), country="KR"))

    def test_longer_name_is_a_mismatch(self, mock_client: MagicMock) -> None:
        self.assertFalse(self._validate(mock_client, "LUCY ISLAND", country="JP"))
        self.assertIn("NAME MISMATCH (1)", self.output)

    def test_name_in_the_description_is_not_enough(self, mock_client: MagicMock) -> None:
        self.assertFalse(self._validate(mock_client, "Some Label", description="Songs by LUCY", country="JP"))


@patch("performers.management.commands.backfill_youtube_sociallinks.get_authorized_youtube_client")
class TestBackfill(CommandTestCase):
    def _backfill(self, client: MagicMock, channel_title: str) -> bool:
        performer = _create_performer("With A Splash")
        PerformerSong.objects.create(performer=performer, title="Song", youtube_video_id="vid")
        snippet = {"channelId": "UC1", "channelTitle": channel_title}
        client.return_value.videos().list().execute.return_value = {"items": [{"id": "vid", "snippet": snippet}]}
        self._run("backfill_youtube_sociallinks")
        return performer.social_links.exists()

    def test_own_channel_is_linked(self, mock_client: MagicMock) -> None:
        self.assertTrue(self._backfill(mock_client, "With A Splash"))

    def test_other_channel_is_not_linked(self, mock_client: MagicMock) -> None:
        self.assertFalse(self._backfill(mock_client, "City Splash Festival"))
