"""Swap a performer out of the coming weekly playlist, before the playlist is created."""

from datetime import timedelta
from io import StringIO

from commons.functions import parse_week
from django.core.management import BaseCommand, CommandError, CommandParser, call_command
from houses.models import WeeklyPlaylist
from performers.models import PerformerSocialLink


class Command(BaseCommand):
    help = (
        "Swap a performer out of the coming weekly playlist: removes the verification of their YouTube link, "
        "so that create_weekly_playlist picks the next performer"
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("performer", help="Name of the performer to leave out, as stored")
        parser.add_argument(
            "target_week",
            nargs="?",
            default=None,
            help="Week start date in YYYY-MM-DD format (must be a Monday). Defaults to next week.",
        )
        parser.add_argument("--dry-run", action="store_true", help="Show the new lineup without changing anything")

    def handle(self, *args, **options) -> None:  # noqa: ANN002, ANN003, ARG002
        name = options["performer"]
        try:
            week = parse_week(options["target_week"], default_to_next_week=True)
        except ValueError as e:
            raise CommandError(str(e)) from e

        if WeeklyPlaylist.objects.filter(date=week).exists():
            raise CommandError(f"The playlist for the week of {week} already exists. Nothing was changed.")

        links = PerformerSocialLink.objects.filter(
            performer__name=name,
            platform="youtube",
            verified_datetime__isnull=False,
            performer__performance_schedules__performance_date__gte=week,
            performer__performance_schedules__performance_date__lt=week + timedelta(days=7),
        ).distinct()
        link = links.first()
        if link is None:
            raise CommandError(
                f"{name!r} is not a candidate for the week of {week}: no such performer with a verified "
                "YouTube link plays that week. Nothing was changed."
            )

        # create_weekly_playlist reports a lineup that it cannot fill as text, not as an exception.
        output = StringIO()
        call_command("create_weekly_playlist", str(week), exclude=[name], dry_run=True, stdout=output, stderr=output)
        if "Playlist lineup:" not in output.getvalue():
            raise CommandError(f"{output.getvalue()}\nNothing was changed.")
        self.stdout.write(output.getvalue())

        if options["dry_run"]:
            self.stdout.write(f"DRY RUN: {name} would be swapped out.")
            return

        link.verified_datetime = None
        link.save()
        self.stdout.write(
            self.style.SUCCESS(f"Swapped out {name}: the YouTube link {link.url} (id={link.pk}) is no longer verified.")
        )
