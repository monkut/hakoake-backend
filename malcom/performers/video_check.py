"""Check that a stored song points to a video of its performer."""

import re
import unicodedata
from collections.abc import Iterable
from pathlib import Path

import jaconv
from commons.youtube_utils import VideoDetails, get_video_details
from django.conf import settings

from performers.models import Performer, PerformerSong


def contains_name(name: str, text: str) -> bool:
    """Tell whether the text has the name, whatever its case, width, kana, spaces or punctuation.

    A name in Latin letters must be a word of its own: "KEN" is not in "Kennedy".
    """
    name, text = (jaconv.kata2hira(unicodedata.normalize("NFKC", value)).lower() for value in (name, text))
    characters = [re.escape(character) for character in name if character.isalnum()]
    if not characters:
        return bool(name.strip()) and name.strip() in text
    pattern = r"[\W_]*".join(characters)
    return re.search(rf"(?<![a-z0-9]){pattern}(?![a-z0-9])" if name.isascii() else pattern, text) is not None


def is_video_of_performer(performer: Performer, video: VideoDetails) -> bool:
    """Tell whether the video is on the performer's verified channel, or names the performer."""
    if performer.social_links.filter(
        platform="youtube", platform_id=video.channel_id, verified_datetime__isnull=False, is_label=False
    ).exists():
        return True
    return contains_name(performer.name, video.title) or contains_name(performer.name, video.channel_title)


def pick_song(performer: Performer, songs: Iterable[PerformerSong], secrets_file: Path) -> PerformerSong | None:
    """Return the first song whose video is the performer's and has a usable length.

    The song has the real title and length of the video. It is not saved.
    """
    songs = list(songs)
    videos = get_video_details([song.youtube_video_id for song in songs], secrets_file)
    min_seconds = settings.MIN_SONG_SELECTION_DURATION_SECONDS
    max_seconds = settings.MAX_SONG_SELECTION_DURATION_MINUTES * 60
    for song in songs:
        video = videos.get(song.youtube_video_id)
        if video and min_seconds <= video.duration_seconds <= max_seconds and is_video_of_performer(performer, video):
            song.title = video.title
            song.youtube_duration_seconds = video.duration_seconds
            return song
    return None
