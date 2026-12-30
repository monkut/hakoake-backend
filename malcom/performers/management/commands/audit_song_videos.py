"""Compare stored songs with their real videos on YouTube.

Reports songs whose video has another title, belongs to someone else, or is
gone (see issue #175). Writes nothing unless a flag asks for it.
"""

from pathlib import Path

from commons.youtube_utils import get_video_details
from django.core.management.base import BaseCommand, CommandParser

from performers.models import PerformerSong
from performers.video_check import is_video_of_performer


class Command(BaseCommand):
    help = "Report songs whose YouTube video has another title, is unrelated to the performer, or is gone"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--secrets-file", type=Path, default=Path("../client_secret.json"))
        parser.add_argument("--performer-ids", nargs="+", type=int, help="Limit the audit to these performers")
        parser.add_argument(
            "--fix-titles", action="store_true", help="Store the real title and length of the performer's own videos"
        )
        parser.add_argument(
            "--delete-unrelated",
            action="store_true",
            help="Delete songs with an unrelated or missing video, except songs used in a playlist",
        )

    def handle(self, *args, **options) -> None:  # noqa: ANN002, ANN003, ARG002
        songs = PerformerSong.objects.exclude(youtube_video_id="").select_related("performer")
        songs = songs.order_by("performer__name", "title")
        if options["performer_ids"]:
            songs = songs.filter(performer__in=options["performer_ids"])
        songs = list(songs)
        videos = get_video_details(sorted({song.youtube_video_id for song in songs}), options["secrets_file"])

        other_title, unrelated, gone = [], [], []
        for song in songs:
            video = videos.get(song.youtube_video_id)
            if not video:
                gone.append(song)
                self._report("gone", song)
            elif not is_video_of_performer(song.performer, video):
                unrelated.append(song)
                self._report("unrelated", song, f"{video.title} [{video.channel_title}]")
            elif song.title != PerformerSong.clean_title(video.title):
                other_title.append(song)
                self._report("other title", song, video.title)
        self.stdout.write(
            f"{len(songs)} songs: {len(other_title)} other title, {len(unrelated)} unrelated, {len(gone)} gone"
        )

        if options["fix_titles"]:
            for song in other_title:
                video = videos[song.youtube_video_id]
                song.title = video.title
                song.youtube_duration_seconds = video.duration_seconds
                song.save(update_fields=["title", "youtube_duration_seconds", "updated_datetime"])
            self.stdout.write(self.style.SUCCESS(f"Corrected {len(other_title)} song(s)"))
        if options["delete_unrelated"]:
            wrong = PerformerSong.objects.filter(pk__in=[song.pk for song in unrelated + gone])
            unused = wrong.filter(weeklyplaylistentry=None, monthlyplaylistentry=None)
            deleted = unused.count()
            unused.delete()
            self.stdout.write(self.style.SUCCESS(f"Deleted {deleted} song(s), kept {wrong.count()} used in a playlist"))

    def _report(self, finding: str, song: PerformerSong, actual: str = "") -> None:
        self.stdout.write(
            f"  {finding}: id={song.pk} {song.performer.name} | {song.title} | {song.youtube_video_id} | {actual}"
        )
