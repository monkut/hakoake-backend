import json
import logging
import re
from datetime import timedelta
from typing import TYPE_CHECKING

import requests
from performers.channel_identity import find_own_channel, shows_japan, title_names_performer

if TYPE_CHECKING:
    from performers.models import Performer, PerformerSong

logger = logging.getLogger(__name__)

MIN_VIDEO_DURATION_SECONDS = 30
MAX_SONGS_PER_PERFORMER = 3


class YouTubeSearcher:
    """Search YouTube for performer videos without requiring API key."""

    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
                )
            }
        )

    def search_videos(self, performer_name: str) -> list[dict]:
        """Return the videos on the first page of a YouTube search for the performer."""
        search_query = f"{performer_name} music video live concert"
        try:
            response = self.session.get(
                "https://www.youtube.com/results", params={"search_query": search_query}, timeout=10
            )
        except requests.RequestException:
            logger.exception(f"Error searching YouTube for {performer_name}")
            return []
        if response.status_code != requests.codes.ok:
            logger.warning(f"YouTube search failed with status {response.status_code}")
            return []
        return self._extract_video_data_from_html(response.text)

    def _extract_video_data_from_html(self, html_content: str) -> list[dict]:  # noqa: C901, PLR0912
        """
        Extract video data from YouTube search results HTML.

        Parses the ytInitialData JSON embedded in the page to extract
        complete video objects with properly associated metadata.
        """
        videos = []

        try:
            # Extract ytInitialData JSON from the HTML
            match = re.search(r"var ytInitialData = ({.*?});</script>", html_content)
            if not match:
                logger.debug("ytInitialData not found in HTML")
                return videos

            data = json.loads(match.group(1))

            # Navigate to video results in the JSON structure
            contents = (
                data.get("contents", {})
                .get("twoColumnSearchResultsRenderer", {})
                .get("primaryContents", {})
                .get("sectionListRenderer", {})
                .get("contents", [])
            )

            seen_video_ids = set()

            for section in contents:
                items = section.get("itemSectionRenderer", {}).get("contents", [])
                for item in items:
                    if "videoRenderer" not in item:
                        continue

                    video = item["videoRenderer"]
                    video_id = video.get("videoId")

                    # Skip if no video ID or already seen (deduplicate)
                    if not video_id or video_id in seen_video_ids:
                        continue
                    seen_video_ids.add(video_id)

                    # Extract title
                    title_runs = video.get("title", {}).get("runs", [])
                    title = title_runs[0].get("text", "") if title_runs else ""

                    # Extract channel name and ID
                    channel_runs = video.get("ownerText", {}).get("runs", [])
                    channel_name = channel_runs[0].get("text", "") if channel_runs else ""
                    channel_id = ""
                    if channel_runs:
                        browse_endpoint = channel_runs[0].get("navigationEndpoint", {}).get("browseEndpoint", {})
                        channel_id = browse_endpoint.get("browseId", "")

                    # Skip live streams — they have no fixed duration and would
                    # otherwise get stored with a fake 0-second value.
                    if self._is_live_video(video):
                        logger.warning(
                            f"Skipping live video: id={video_id!r} title={title!r} "
                            f"lengthText={video.get('lengthText')!r}"
                        )
                        continue

                    # Extract duration: try simpleText first, then accessibility label.
                    # "simpleText" format: "15:30" or "1:23:45"
                    # "label" format (Japanese): "15 分 30 秒" or "1 時間 26 分 5 秒"
                    # lengthText may be JSON null (Python None) for non-live videos that
                    # lack duration data — use `or {}` to guard against AttributeError.
                    length_text_obj = video.get("lengthText") or {}
                    duration_text = length_text_obj.get("simpleText", "")
                    if not duration_text:
                        duration_text = (
                            length_text_obj.get("accessibility", {}).get("accessibilityData", {}).get("label", "")
                        )
                    duration_seconds = self._parse_duration(duration_text)
                    if duration_seconds == 0 and duration_text:
                        logger.warning(
                            f"Could not parse duration for video id={video_id!r} title={title!r}: "
                            f"duration_text={duration_text!r} lengthText={length_text_obj!r}"
                        )

                    # Extract view count
                    view_text = video.get("viewCountText", {}).get("simpleText", "0")
                    view_count = self._parse_view_count(view_text)

                    video_data = {
                        "video_id": video_id,
                        "title": title,
                        "channel_name": channel_name,
                        "channel_id": channel_id,
                        "youtube_url": f"https://www.youtube.com/watch?v={video_id}",
                        "view_count": view_count,
                        "duration_seconds": duration_seconds,
                    }
                    videos.append(video_data)

                    # Limit to first 10 unique results
                    if len(videos) >= 10:  # noqa: PLR2004
                        break

                if len(videos) >= 10:  # noqa: PLR2004
                    break

        except json.JSONDecodeError as e:
            logger.debug(f"Error parsing ytInitialData JSON: {e!s}")
        except Exception as e:  # noqa: BLE001
            logger.debug(f"Error extracting video data from HTML: {e!s}")

        return videos

    def _parse_view_count(self, view_text: str) -> int:  # noqa: C901, PLR0912, PLR0915, PLR0911
        """Parse view count text like '1,234,567 views' to integer."""
        try:
            # Remove commas and 'views' text, then convert to int
            clean_text = re.sub(r"[^\d]", "", view_text)
            return int(clean_text) if clean_text else 0
        except (ValueError, AttributeError):
            return 0

    def _is_live_video(self, video: dict) -> bool:
        """Return True if this video renderer represents a live stream or premiere.

        Real payload observations (confirmed via confirm_yt_payload):
        - Live streams:  lengthText=null, badges contain BADGE_STYLE_TYPE_LIVE_NOW,
                         thumbnailOverlays is empty [].
        - Shorts:        overlay style='SHORTS', very short durations (filtered naturally).
        - Regular:       overlay style='DEFAULT', lengthText.simpleText present.

        Primary detection is via badge style; overlay style is a secondary signal.
        """
        for badge in video.get("badges", []):
            badge_style = badge.get("metadataBadgeRenderer", {}).get("style", "")
            if "LIVE" in badge_style.upper():
                return True
        for overlay in video.get("thumbnailOverlays", []):
            style = overlay.get("thumbnailOverlayTimeStatusRenderer", {}).get("style", "")
            if style == "LIVE":
                return True
        return False

    def _parse_duration(self, duration_text: str) -> int:  # noqa: C901, PLR0912, PLR0915, PLR0911
        """Parse duration text to seconds.

        Handles two formats from ytInitialData:
        - simpleText:  "3:45" (MM:SS) or "1:23:45" (HH:MM:SS)
        - accessibility label: "3 minutes, 45 seconds" or "1 hour, 23 minutes, 45 seconds"

        Returns 0 when the text is empty or cannot be parsed, so the caller can log and
        exclude the video via the duration filters.
        """
        if not duration_text:
            return 0
        # MM:SS or HH:MM:SS
        if ":" in duration_text:
            try:
                parts = duration_text.split(":")
                if len(parts) == 2:  # noqa: PLR2004
                    return int(parts[0]) * 60 + int(parts[1])
                if len(parts) == 3:  # noqa: PLR2004
                    return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
            except ValueError:
                return 0
        # Accessibility label — English: "X hours, Y minutes, Z seconds"
        # Accessibility label — Japanese: "X 時間 Y 分 Z 秒"  (confirmed via confirm_yt_payload)
        hour_match = re.search(r"(\d+)\s*(?:hour|時間)", duration_text, re.IGNORECASE)
        minute_match = re.search(r"(\d+)\s*(?:minute|分)", duration_text, re.IGNORECASE)
        second_match = re.search(r"(\d+)\s*(?:second|秒)", duration_text, re.IGNORECASE)
        if hour_match or minute_match or second_match:
            hours = int(hour_match.group(1)) if hour_match else 0
            minutes = int(minute_match.group(1)) if minute_match else 0
            seconds = int(second_match.group(1)) if second_match else 0
            return hours * 3600 + minutes * 60 + seconds
        # Plain integer seconds
        try:
            return int(float(duration_text))
        except (ValueError, AttributeError):
            return 0


def select_performer_videos(performer: "Performer", videos: list[dict]) -> tuple[list[dict], str | None]:
    """Return the performer's videos, most popular first, and the ID of the performer's channel.

    Videos on a channel that a person or the validation verified win over all
    others. Without one, both results are empty when the search shows more
    than one act with the name.
    """
    videos = [video for video in videos if video["duration_seconds"] >= MIN_VIDEO_DURATION_SECONDS]
    videos.sort(key=lambda video: video["view_count"], reverse=True)

    verified_ids = performer.social_links.filter(
        platform="youtube", platform_id__startswith="UC", verified_datetime__isnull=False, is_label=False
    ).values_list("platform_id", flat=True)
    on_verified_channel = [video for video in videos if video["channel_id"] in verified_ids]
    if on_verified_channel:
        return on_verified_channel, on_verified_channel[0]["channel_id"]

    channel_id, acts = find_own_channel(performer.name, videos)
    if acts:
        logger.warning(f"More than one act named {performer.name}, link the channel by hand: {', '.join(acts)}")
        return [], None
    return [
        video
        for video in videos
        if (channel_id and video["channel_id"] == channel_id)
        or (
            title_names_performer(performer.name, video["title"])
            and (channel_id or shows_japan("", video["title"], video["channel_name"]))
        )
    ], channel_id


def search_and_create_performer_songs(performer: "Performer") -> list["PerformerSong"]:
    """
    Search YouTube for the performer and create PerformerSong instances for the most popular videos.

    Also links the performer's own channel, unverified, if the performer has no YouTube link.

    Args:
        performer: Performer instance

    Returns:
        List of created PerformerSong instances
    """
    from performers.models import PerformerSocialLink, PerformerSong  # noqa: PLC0415

    # Check if performer already has songs to avoid duplicates
    if performer.songs.filter(youtube_video_id__isnull=False).exclude(youtube_video_id="").exists():
        logger.debug(f"Performer {performer.name} already has YouTube songs")
        return []

    videos, channel_id = select_performer_videos(performer, YouTubeSearcher().search_videos(performer.name))
    if not videos:
        logger.debug(f"No suitable YouTube videos found for {performer.name}")
        return []

    created_songs = []
    for video in videos[:MAX_SONGS_PER_PERFORMER]:
        try:
            song = PerformerSong.objects.create(
                performer=performer,
                title=video["title"],
                duration=timedelta(seconds=video["duration_seconds"]),
                youtube_video_id=video["video_id"],
                youtube_url=video["youtube_url"],
                youtube_view_count=video["view_count"],
                youtube_duration_seconds=video["duration_seconds"],
            )
        except Exception:  # noqa: BLE001
            logger.exception(f"Failed to create PerformerSong for {performer.name}")
            continue
        logger.info(f"Created song for {performer.name}: {song.title}")
        created_songs.append(song)

    if channel_id:
        link, created = PerformerSocialLink.objects.get_or_create(
            performer=performer,
            platform="youtube",
            defaults={"platform_id": channel_id, "url": f"https://www.youtube.com/channel/{channel_id}"},
        )
        if created:
            logger.info(f"Created YouTube social link for {performer.name}: {link.url}")

    return created_songs
