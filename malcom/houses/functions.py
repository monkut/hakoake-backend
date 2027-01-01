import asyncio
import datetime as dt
import functools
import json
import logging
import random
import re
import tempfile
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import edge_tts
import numpy as np
import ollama
from aiohttp import WSServerHandshakeError
from commons.design import (
    AGED_CREAM,
    ASH,
    FLYER_RED,
    INK_GRAY,
    PAPER_BLACK,
    PAPER_CORE,
    PHOTO_FOCUS_Y,
    SP_LG,
    SP_MD,
    SP_SM,
    SP_XL,
    SP_XS,
    VIDEO_SHORTS,
    VIDEO_WIDESCREEN,
    bold_body_font,
    brand_wash_canvas,
    build_qr_code,
    crowd_halftone,
    display_font,
    draw_block,
    draw_corner_wordmark,
    draw_text,
    fit_block,
    fit_text,
    label_font,
    label_font_for,
    paste_qr_card,
    paste_sheet,
    qr_size_in_card,
    scale_to_fill,
    torn_offsets,
)
from commons.functions import get_month_end
from commons.instagram_images import _load_performer_image
from django.conf import settings
from django.core import management
from django.db.models import Count
from django.utils import timezone
from moviepy import (
    AudioFileClip,
    CompositeAudioClip,
    ImageClip,
    VideoClip,
    concatenate_audioclips,
    concatenate_videoclips,
)
from moviepy.audio import fx as afx
from performers.models import Performer, PerformerSocialLink, PerformerSong
from PIL import Image, ImageDraw
from pydub import AudioSegment
from pydub.generators import WhiteNoise

from .crawlers import CrawlerRegistry
from .definitions import CrawlerCollectionState, WebsiteProcessingState
from .models import (
    LiveHouse,
    LiveHouseWebsite,
    MonthlyPlaylist,
    MonthlyPlaylistEntry,
    PerformanceSchedule,
    WeeklyPlaylist,
    WeeklyPlaylistEntry,
)

logger = logging.getLogger(__name__)


APP_TEMPLATE_DIR = Path(__file__).parent / "templates"
# The YouTube channel and the Instagram account have the same name.
ACCOUNT_HANDLE = "@hk0ak3"
YOUTUBE_CHANNEL_URL = f"https://www.youtube.com/{ACCOUNT_HANDLE}"


# Robotic voice presets for TTS
ROBOTIC_VOICE_PRESETS = {
    "military": {
        "name": "robotic_military",
        "description": "Military-style robotic voice - authoritative",
        "edge_voice": "en-US-EricNeural",
        "rate": "+5%",
        "pitch": "-15Hz",
        "static_level": -12,
        "bitrate": "56k",
        "sample_rate": 12000,
    },
    "emergency_broadcast": {
        "name": "robotic_emergency_broadcast",
        "description": "Emergency broadcast - military style with light static",
        "edge_voice": "en-US-EricNeural",
        "rate": "+0%",
        "pitch": "-22Hz",
        "static_level": -17,
        "bitrate": "64k",
        "sample_rate": 16000,
    },
}


def _ordinal_day(day: int) -> str:
    """Return day number with English ordinal suffix (1 → '1st', 2 → '2nd', etc.)."""
    if 11 <= day % 100 <= 13:  # noqa: PLR2004
        return f"{day}th"
    return f"{day}" + {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")


EDGE_TTS_MAX_ATTEMPTS = 5
EDGE_TTS_RETRY_BASE_DELAY_SECONDS = 5.0
HTTP_TOO_MANY_REQUESTS = 429


async def save_edge_tts(text: str, output_path: Path, voice: str, rate: str, pitch: str) -> None:
    """Save edge-tts speech to output_path, retrying with exponential backoff when rate-limited (HTTP 429)."""
    for attempt in range(1, EDGE_TTS_MAX_ATTEMPTS + 1):
        try:
            communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
            await communicate.save(str(output_path))
        except WSServerHandshakeError as exc:
            if exc.status != HTTP_TOO_MANY_REQUESTS or attempt == EDGE_TTS_MAX_ATTEMPTS:
                raise
            delay = EDGE_TTS_RETRY_BASE_DELAY_SECONDS * 2 ** (attempt - 1)
            logger.warning(f"edge-tts rate-limited (429), retrying in {delay:.0f}s ({attempt}/{EDGE_TTS_MAX_ATTEMPTS})")
            await asyncio.sleep(delay)
        else:
            return


async def generate_robotic_tts(
    text: str,
    output_path: Path,
    voice_preset: str = "emergency_broadcast",
    static_percentage: float = 5.0,
) -> None:
    """Generate TTS audio with robotic effects.

    Args:
        text: Text to convert to speech
        output_path: Path where the MP3 file will be saved
        voice_preset: Voice preset to use ("military" or "emergency_broadcast")
        static_percentage: Percentage of audio to apply static (0-100), default 5%
    """
    if voice_preset not in ROBOTIC_VOICE_PRESETS:
        msg = f"Invalid voice preset: {voice_preset}. Choose from: {list(ROBOTIC_VOICE_PRESETS.keys())}"
        raise ValueError(msg)

    preset = ROBOTIC_VOICE_PRESETS[voice_preset]

    # Generate base TTS audio using edge-tts
    logger.info(f"Generating TTS with voice: {preset['edge_voice']}")
    await save_edge_tts(text, output_path, preset["edge_voice"], preset["rate"], preset["pitch"])

    # Apply robotic effects
    logger.info(f"Applying robotic effects (static: {static_percentage:.1f}%)")

    # Load the audio
    audio = AudioSegment.from_mp3(str(output_path))

    # Convert percentage to probability (0-100 -> 0.0-1.0)
    static_probability = static_percentage / 100.0

    # Apply static intermittently
    chunk_duration_ms = 200  # 200ms chunks for static application
    chunks = []
    static_chunks_count = 0

    # Initialize random generator
    rng = np.random.default_rng()

    for chunk_start in range(0, len(audio), chunk_duration_ms):
        chunk = audio[chunk_start : chunk_start + chunk_duration_ms]

        # Random chance to add static to this chunk
        if rng.random() < static_probability:
            # Generate noise for this chunk only
            noise = WhiteNoise().to_audio_segment(duration=len(chunk))
            # Mix chunk with noise
            chunk = chunk.overlay(noise + preset["static_level"])
            static_chunks_count += 1

        chunks.append(chunk)

    robotic_audio = sum(chunks) if chunks else audio
    logger.info(f"Applied static to {static_chunks_count} chunks ({static_chunks_count * chunk_duration_ms}ms total)")

    # Apply quality reduction based on preset for more "digital" artifacts
    robotic_audio = robotic_audio.set_frame_rate(preset["sample_rate"])

    # Export with preset's bitrate for varied compression artifacts
    robotic_audio.export(str(output_path), format="mp3", bitrate=preset["bitrate"])
    logger.info(f"Robotic TTS audio saved to: {output_path}")


def collect_schedules(venue_id: int | None = None) -> None:
    """
    Collect schedules from registered LiveHouseWebsite objects by running their associated crawlers.
    Only crawl websites that haven't been successfully collected today.

    Args:
        venue_id: Optional LiveHouse ID. If provided, only collect schedules for this venue.
    """
    today = timezone.localdate()

    # Query all LiveHouseWebsite objects that have a crawler_class defined
    # and exclude those that have been successfully collected today
    websites = LiveHouseWebsite.objects.exclude(crawler_class="").exclude(crawler_class__isnull=True)

    # If venue_id is provided, filter to only that venue's website
    if venue_id is not None:
        websites = websites.filter(live_houses__id=venue_id)

    # Filter out websites where any associated LiveHouse was successfully collected today
    websites_to_exclude = set()
    for website in websites:
        live_houses_collected_today = website.live_houses.filter(
            last_collected_datetime__date=today, last_collection_state=CrawlerCollectionState.SUCCESS
        )
        if live_houses_collected_today.exists():
            websites_to_exclude.add(website.id)

    websites = websites.exclude(id__in=websites_to_exclude)

    logger.info(f"Found {websites.count()} websites to crawl (excluding already collected today)")
    if websites_to_exclude:
        logger.info(f"Skipped {len(websites_to_exclude)} websites already successfully collected today")

    success_count = 0
    failed_count = 0
    skipped_count = len(websites_to_exclude)

    for website in websites:
        # Get live house info for this website
        live_house = website.live_houses.first()
        live_house_name = live_house.name if live_house else "Unknown Live House"

        logger.info(f"🏠 Processing Live House: {live_house_name}")
        logger.info(f"   URL: {website.url}")
        logger.info(f"   Crawler: {website.crawler_class}")

        # Get before counts for comparison
        before_schedules = PerformanceSchedule.objects.filter(live_house=live_house).count() if live_house else 0
        before_performers = Performer.objects.count()

        try:
            # Run the crawler for this website
            CrawlerRegistry.run_crawler(website)
        except Exception:  # noqa: BLE001
            failed_count += 1
            logger.exception(f"❌ Failed to crawl {live_house_name} (URL: {website.url})")
            website.state = WebsiteProcessingState.FAILED
            website.save()
            continue

        # Detect failures that the crawler swallowed (e.g. HTTP 503, IntegrityError)
        website.refresh_from_db()
        if website.state == WebsiteProcessingState.FAILED:
            failed_count += 1
            logger.error(f"❌ Failed to crawl {live_house_name} (URL: {website.url})")
            continue

        success_count += 1

        # Get after counts for results
        after_schedules = PerformanceSchedule.objects.filter(live_house=live_house).count() if live_house else 0
        after_performers = Performer.objects.count()

        new_schedules = after_schedules - before_schedules
        new_performers = after_performers - before_performers

        logger.info(f"✅ Successfully crawled {live_house_name}")
        logger.info(f"   📅 Performance Schedules: {new_schedules} new ({after_schedules} total)")
        logger.info(f"   🎭 Performers: {new_performers} new ({after_performers} total)")
        if live_house:
            logger.info(f"   🎪 Venue Capacity: {live_house.capacity}")
        logger.info("")  # Empty line for readability

    logger.info(f"Crawling complete: {success_count} successful, {failed_count} failed, {skipped_count} skipped")

    # After crawling, dump the data
    dump_collected_data()


def dump_collected_data() -> str:
    """
    Dump houses and performers app data to a timestamped JSON file.
    Returns the path to the created file.
    """
    # Generate timestamp
    timestamp = datetime.now().strftime("%Y%m%d_%H%M")  # noqa: DTZ001
    filename = f"collected-{timestamp}.json"

    # Create data directory if it doesn't exist
    data_dir = Path(settings.BASE_DIR) / "data"
    data_dir.mkdir(exist_ok=True)

    filepath = data_dir / filename

    logger.info(f"Dumping data to {filepath}")

    # Use Django's dumpdata command to export houses and performers apps
    with open(filepath, "w") as f:  # noqa: PTH123
        management.call_command("dumpdata", "houses", "performers", format="json", indent=2, stdout=f)

    logger.info(f"Data dumped successfully to {filepath}")

    # Also create a summary
    create_collection_summary(filepath, timestamp)

    return str(filepath)


def create_collection_summary(data_filepath: Path, timestamp: str) -> None:  # noqa: C901, PLR0912, PLR0915, PLR0911
    """Create a summary of the collected data."""
    summary = {
        "collection_timestamp": timestamp,
        "statistics": {
            "live_houses": LiveHouse.objects.count(),
            "performance_schedules": PerformanceSchedule.objects.count(),
            "performers": Performer.objects.count(),
            "websites": {
                "total": LiveHouseWebsite.objects.count(),
                "completed": LiveHouseWebsite.objects.filter(state=WebsiteProcessingState.COMPLETED).count(),
                "failed": LiveHouseWebsite.objects.filter(state=WebsiteProcessingState.FAILED).count(),
                "not_started": LiveHouseWebsite.objects.filter(state=WebsiteProcessingState.NOT_STARTED).count(),
                "in_progress": LiveHouseWebsite.objects.filter(state=WebsiteProcessingState.IN_PROGRESS).count(),
            },
        },
        "data_file": data_filepath.name,
    }

    # Save summary
    summary_path = data_filepath.parent / f"collection-summary-{timestamp}.json"
    with open(summary_path, "w") as f:  # noqa: PTH123
        json.dump(summary, f, indent=2)

    logger.info(f"Summary saved to {summary_path}")
    logger.info("Collection Summary:")
    logger.info(f"  - Live Houses: {summary['statistics']['live_houses']}")
    logger.info(f"  - Performance Schedules: {summary['statistics']['performance_schedules']}")
    logger.info(f"  - Performers: {summary['statistics']['performers']}")
    logger.info(
        f"  - Websites crawled: {summary['statistics']['websites']['completed']}/{summary['statistics']['websites']['total']}"  # noqa: E501
    )


def parse_introduction_sections(introduction_text: str, expected_sections: int) -> list[dict[str, str]]:
    """
    Parse the introduction text into sections for each slide.

    Args:
        introduction_text: The full introduction text with section headers
        expected_sections: Total number of sections expected (intro + performers + closing)

    Returns:
        List of dicts with 'type' and 'text' keys for each section
    """
    sections = []

    # Split by section headers (# INTRO, # PERFORMER N:, # CLOSING)
    pattern = r"#\s+(INTRO|PERFORMER\s+\d+:.*?|CLOSING)\s*\n(.*?)(?=\n#\s+|$)"
    matches = re.findall(pattern, introduction_text, re.DOTALL | re.MULTILINE)

    for header, section_text in matches:
        section_text = section_text.strip()  # noqa: PLW2901
        if section_text:
            if header == "INTRO":
                sections.append({"type": "intro", "text": section_text})
            elif header == "CLOSING":
                sections.append({"type": "closing", "text": section_text})
            elif header.startswith("PERFORMER"):
                sections.append({"type": "performer", "text": section_text})

    # Validate section count
    if len(sections) != expected_sections:
        logger.warning(
            f"Section count mismatch: expected {expected_sections}, got {len(sections)}. "
            f"Will fall back to equal-duration slides."
        )
        return []

    return sections


def apply_robotic_effects_to_audio(audio_path: Path) -> None:
    """Apply robotic effects (static noise and quality reduction) to an audio file."""
    # Load the audio
    audio = AudioSegment.from_mp3(str(audio_path))

    # Create glitchy static at the end of the audio (550ms total)
    # Use fixed seed to ensure same glitchy pattern across all slides
    static_duration_ms = 550
    gap_silence_probability = 0.5  # 50% chance of silence vs quiet noise
    rng = random.Random(42)  # Fixed seed for consistent glitch pattern  # noqa: S311

    # Create glitchy static by combining multiple short bursts with varying levels and gaps
    glitch_static = AudioSegment.silent(duration=0)
    remaining_duration = static_duration_ms

    while remaining_duration > 0:
        # Random burst duration between 20-80ms (but consistent due to seed)
        burst_duration = min(rng.randint(20, 80), remaining_duration)

        # Create noise burst with level variation
        noise_burst = WhiteNoise().to_audio_segment(duration=burst_duration)
        level_variation = rng.uniform(-5.0, 5.0)
        varied_level = settings.EDGE_TTS_STATIC_LEVEL + level_variation
        noise_burst = noise_burst + varied_level

        # Add the burst
        glitch_static = glitch_static + noise_burst
        remaining_duration -= burst_duration

        # Add random gap (silence or very quiet noise) between bursts
        if remaining_duration > 0:
            gap_duration = min(rng.randint(5, 30), remaining_duration)
            if rng.random() < gap_silence_probability:
                # Complete silence
                gap = AudioSegment.silent(duration=gap_duration)
            else:
                # Very quiet noise
                gap = WhiteNoise().to_audio_segment(duration=gap_duration)
                gap = gap + (settings.EDGE_TTS_STATIC_LEVEL - 15)  # Much quieter
            glitch_static = glitch_static + gap
            remaining_duration -= gap_duration

    # Append glitchy static to the end
    robotic_audio = audio + glitch_static
    logger.info(f"Applied {static_duration_ms}ms glitchy static to end of audio")

    # Apply quality reduction for digital artifacts
    robotic_audio = robotic_audio.set_frame_rate(settings.EDGE_TTS_SAMPLE_RATE)

    # Export with configured bitrate
    robotic_audio.export(str(audio_path), format="mp3", bitrate=settings.EDGE_TTS_BITRATE)


# --- Slide motion ---
# A slide is pasted over the one before it, from the top down with a torn edge. After that
# only the ink specks in its big type change, so QR codes and small text stand still.
SLIDE_PRINTINGS = 3
SLIDE_PRINTING_SECONDS = 0.4
SLIDE_PASTE_SECONDS = 0.45
SLIDE_PAUSE_SECONDS = 0.1  # between two slides of the wide video
_SLIDE_TORN_FIBRE = 9


def _save_printings(render: Callable[..., Image.Image], path: Path) -> list[Path]:
    """Render a slide once per printing and save each one beside path. Returns their paths."""
    paths = [path.with_stem(f"{path.stem}_{printing}") for printing in range(SLIDE_PRINTINGS)]
    for printing, printing_path in enumerate(paths):
        render(printing=printing).save(printing_path, compress_level=1)
    return paths


def _slide_clip(printings: list[Path], duration: float, previous: Path | None = None) -> VideoClip:
    """Make the clip of a slide: pasted over the previous slide, then held with its type alive."""

    @functools.lru_cache(maxsize=len(printings) + 1)
    def load(path: Path) -> np.ndarray:
        return np.asarray(Image.open(path).convert("RGB"))

    height, width = load(printings[0]).shape[:2]
    rows = np.arange(height)[:, None]
    edge = torn_offsets(width, seed=1)[None, :]
    reach = np.abs(edge).max() + _SLIDE_TORN_FIBRE

    def frame(t: float) -> np.ndarray:
        slide = load(printings[int(t / SLIDE_PRINTING_SECONDS) % len(printings)])
        if previous is None or t >= SLIDE_PASTE_SECONDS:
            return slide
        progress = 1 - (1 - t / SLIDE_PASTE_SECONDS) ** 3
        front = progress * (height + 2 * reach) - reach + edge
        pasted = np.where((rows < front)[..., None], slide, np.asarray(PAPER_CORE, dtype=np.uint8))
        return np.where((rows < front + _SLIDE_TORN_FIBRE)[..., None], pasted, load(previous))

    return VideoClip(frame_function=frame, duration=duration)


def _generate_introduction_text(  # noqa: C901, PLR0912, PLR0915
    playlist: MonthlyPlaylist | WeeklyPlaylist,
    entry_model: type[MonthlyPlaylistEntry] | type[WeeklyPlaylistEntry],
    entry_set_name: str,
    date_start: dt.date,
    date_end: dt.date,
    period_label: str,
    performances_label: str,
    spotlight_label: str,
) -> tuple[str, list]:
    """Unified introduction text generator for monthly/weekly playlists."""
    playlist_intro_prompt_filepath = APP_TEMPLATE_DIR / "PLAYLIST_INTRO_PROMPT.md"
    assert playlist_intro_prompt_filepath.exists(), f"not found: {playlist_intro_prompt_filepath.resolve()}"
    playlist_intro_prompt = playlist_intro_prompt_filepath.read_text(encoding="utf8")

    messages = [
        {"role": "system", "content": playlist_intro_prompt},
    ]

    performer_playlist_appearances = dict(
        entry_model.objects.exclude(playlist=playlist)
        .values("song__performer")
        .annotate(count=Count("id"))
        .values_list("song__performer", "count")
    )

    playlist_entries = list(getattr(playlist, entry_set_name).select_related("song__performer").order_by("position"))
    entry_count = len(playlist_entries)

    user_query = [
        f"For {period_label} write an introduction to selected artists below, "  # noqa: ISC004
        "describing where and when they will perform live."
        "ALWAYS mention the date and day of the week when introducing where/when the artists perform live."
        "IMPORTANT: The listed song is a SAMPLE only — do NOT say or imply the song will be performed. "
        "The artist may play a completely different setlist."
        "The site's description is as follows (DO NOT INCLUDE it in the result response, but consider it for flavor):\n"
        "Can't see the artist for your seat? Ditch the arenas and stadiums.\n"
        'Your new favorite band is playing in dark cramped basement bars, or "Live Houses".\n'
        'We\'ll help you find your way into the current Tokyo "Live House" scene, '
        "by spotlighting the lesser known bands playing in venues where you can "
        'actually "see" the artists.  '
        "We keep it intimate by only bringing you artists performing at low capacity venues!\n\n"
        "The text generated here is for a slide presentation voice-over.\n"
        "Clearly separate the START/EACH PERFORMER/END text, so they can be "
        "properly applied to the appropriate slide.\n"
        f"IMPORTANT: This playlist has exactly {entry_count} selected artists. "
        "Always state this exact number when referring to the total count of artists.\n"
        "Selected Artists/Performers (appear in the order they appear in the playlist):\n"
    ]

    playlist_entry_data = []
    for entry in playlist_entries:
        entry_data = [
            f"{entry.position}. Artist: {entry.song.performer.name}\n",
            f"\t- name kana: {entry.song.performer.name_kana}\n",
            f"\t- name romaji: {entry.song.performer.name_romaji}\n",
            f"\t- website: {entry.song.performer.website}\n",
            f"\t- email: {entry.song.performer.email}\n",
            f"\t- song (youtube link title): {entry.song.title}\n",
            f"\t- youtube release date: {entry.song.release_date}\n",
            f"\t- playlist appearances: {performer_playlist_appearances.get(entry.song.performer.id, 0)}\n",
        ]
        if entry.is_spotlight:
            entry_data.append(
                f"{spotlight_label} Spotlight Artist: True "
                f"(This performer is a special spotlighted artist for this {spotlight_label.lower()} period!)"
            )

        for social in PerformerSocialLink.objects.filter(performer=entry.song.performer):
            entry_data.append(f"\t- {social.platform}: {social.url}\n")

        performances = (
            PerformanceSchedule.objects.filter(
                performers=entry.song.performer,
                performance_date__gte=date_start,
                performance_date__lt=date_end,
            )
            .select_related("live_house")
            .order_by("performance_date")
        )

        if performances.exists():
            entry_data.append(f"\t- performances in {performances_label}:\n")
            for perf in performances:
                entry_data.append(f"\t\t- date: {perf.performance_date.strftime('%Y-%m-%d (%a)')}\n")
                entry_data.append(f"\t\t  venue: {perf.live_house.name}\n")
                entry_data.append(f"\t\t  venue kana: {perf.live_house.name_kana}\n")
                entry_data.append(f"\t\t  venue romaji: {perf.live_house.name_romaji}\n")
                entry_data.append(f"\t\t  open: {perf.open_time.strftime('%H:%M') if perf.open_time else 'TBA'}\n")
                entry_data.append(f"\t\t  start: {perf.start_time.strftime('%H:%M') if perf.start_time else 'TBA'}\n")

        entry_data.append("\n")

        playlist_entry_data.extend(entry_data)
    user_query.extend(playlist_entry_data)
    messages.append({"role": "user", "content": "".join(user_query)})

    try:
        response = ollama.chat(model=settings.PLAYLIST_INTRO_TEXT_GENERATION_MODEL, messages=messages)
        result_introduction = response["message"]["content"]

    except ollama.ResponseError as e:
        logger.exception("Ollama API error occurred")
        http_not_found = 404
        if e.status_code == http_not_found:
            error_msg = (
                f"Model '{settings.PLAYLIST_INTRO_TEXT_GENERATION_MODEL}' not found. "
                f"Please run: ollama pull hf.co/mmnga/{settings.PLAYLIST_INTRO_TEXT_GENERATION_MODEL}"
            )
        else:
            error_msg = f"Ollama API error: {e.error}"
        logger.exception(error_msg)
        raise

    return result_introduction, playlist_entry_data


def generate_playlist_introduction_text(playlist: MonthlyPlaylist) -> tuple[str, list]:
    """Generate introduction text for a monthly playlist using AI."""
    month_start = playlist.date
    return _generate_introduction_text(
        playlist=playlist,
        entry_model=MonthlyPlaylistEntry,
        entry_set_name="monthlyplaylistentry_set",
        date_start=month_start,
        date_end=get_month_end(month_start),
        period_label=f"the month of {playlist.date.strftime('%B')}",
        performances_label=playlist.date.strftime("%B %Y"),
        spotlight_label="Monthly",
    )


def generate_weekly_playlist_introduction_text(playlist: WeeklyPlaylist) -> tuple[str, list]:
    """Generate introduction text for a weekly playlist using AI."""
    week_start = playlist.date
    return _generate_introduction_text(
        playlist=playlist,
        entry_model=WeeklyPlaylistEntry,
        entry_set_name="weeklyplaylistentry_set",
        date_start=week_start,
        date_end=week_start + timezone.timedelta(days=7),
        period_label=f"the week of {playlist.date.strftime('%Y-%m-%d')}",
        performances_label=f"week of {playlist.date.strftime('%Y-%m-%d')}",
        spotlight_label="Weekly",
    )


# --- Slides ---
# All slides are built alike: a sheet of paper on a dark wall. The opening and closing
# sheets are vermilion, an artist's sheet is cream with the name as large as it goes.
# "printing" picks the ink specks in the big type. The videos alternate between a few
# printings of a slide, so that the type looks alive while everything else stands still.

# Text margin inside the wide video, and the right edge of its sheets.
_WIDE_X = SP_XL
_WIDE_INTRO_SHEET_W = 800
_WIDE_SHEET_W = 1290
_WIDE_SINGLE_COLUMN_MAX = 7

# Shorts and Stories put their own controls over the top and bottom of the picture.
_SHORTS_SHEET_TOP = 176
_SHORTS_SHEET_BOTTOM = 1190
_SHORTS_TEXT_W = VIDEO_SHORTS[0] - 2 * SP_LG


def _print_crowd(canvas: Image.Image, box: tuple[int, int, int, int]) -> None:
    """Print the live-house photo in black halftone on a vermilion sheet."""
    left, top, right, bottom = box
    ink = crowd_halftone((right - left, bottom - top))
    if ink:
        canvas.paste(PAPER_BLACK, (left, top), ink)


def _draw_lineup_rows(  # noqa: PLR0913
    canvas: Image.Image,
    rows: list[tuple[int, str, Path | None, str]],
    box: tuple[int, int, int, int],
    *,
    row_h: int,
    max_name_size: int,
) -> None:
    """Draw numbered names with a rule above each: number | name over its details | photo.

    All names share one size, so that nobody looks more important than the others.
    rows: (position, name, image_path, details)
    """
    draw = ImageDraw.Draw(canvas)
    left, top, right, _ = box
    num_font = label_font(min(int(row_h * 0.62), 150))
    name_x = left + int(max(draw.textlength(f"{pos:02d}", font=num_font) for pos, *_ in rows)) + SP_MD
    thumb_size = min(row_h - SP_MD, 190)
    has_details = any(details for *_, details in rows)
    thumbs = [_load_thumb(image_path, thumb_size) for _, _, image_path, _ in rows]
    widths = [right - name_x - (thumb_size + SP_MD if thumb else 0) for thumb in thumbs]
    size = min(int(row_h * (0.46 if has_details else 0.62)), max_name_size)
    min_size = min(size, SHORTS_MIN_NAME_FONT_SIZE)
    while size > min_size and any(
        draw.textlength(name, font=display_font(size)) > width
        for (_, name, *_), width in zip(rows, widths, strict=True)
    ):
        size -= 2

    for index, ((pos, name, _, details), thumb, width) in enumerate(zip(rows, thumbs, widths, strict=True)):
        y = top + index * row_h
        middle = y + row_h // 2
        draw.rectangle((left, y, right, y + 1), fill=INK_GRAY)
        draw.text((left, middle), f"{pos:02d}", font=num_font, fill=FLYER_RED, anchor="lm")
        font, lines = fit_text(draw, name, display_font, size=size, min_size=size, max_width=width)
        name_middle = middle - int(row_h * 0.17) if has_details else middle
        draw.text((name_x, name_middle), lines[0], font=font, fill=AGED_CREAM, anchor="lm")
        if details:
            meta_size = max(26, min(int(row_h * 0.23), 44))
            meta_font, meta_lines = fit_text(
                draw, details, label_font_for(details), size=meta_size, min_size=24, max_width=width
            )
            draw.text((name_x, middle + int(row_h * 0.3)), meta_lines[0], font=meta_font, fill=ASH, anchor="lm")
        if thumb:
            canvas.paste(thumb, (right - thumb_size, middle - thumb_size // 2))


def _load_thumb(image_path: Path | None, size: int) -> Image.Image | None:
    """Load a photo as a square thumbnail, or None if there is none that can be read."""
    if not image_path or not image_path.exists():
        return None
    try:
        return scale_to_fill(Image.open(image_path).convert("RGB"), (size, size), focus_y=PHOTO_FOCUS_Y)
    except (OSError, ValueError):
        logger.warning(f"Could not read performer image {image_path}")
        return None


def render_video_intro_slide(
    title_label: str,
    lineup: list[tuple[int, str, bool]],
    *,
    printing: int = 0,
) -> Image.Image:
    """Render the opening slide of a playlist video.

    A vermilion sheet with the period on the left, the numbered lineup on the right.
    Long lineups take two columns. Spotlighted performers get a ★ after the name.
    """
    canvas = brand_wash_canvas(VIDEO_WIDESCREEN)
    video_w, video_h = VIDEO_WIDESCREEN
    paste_sheet(canvas, (0, 0, _WIDE_INTRO_SHEET_W, video_h), FLYER_RED, torn="right", seed=1)
    _print_crowd(canvas, (0, 560, _WIDE_INTRO_SHEET_W - SP_LG, video_h))
    draw = ImageDraw.Draw(canvas)
    draw.text((_WIDE_X, SP_XL), "HK0-AK3 // TOKYO LIVE HOUSES", font=label_font(44), fill=PAPER_BLACK, anchor="ls")
    title = fit_block(draw, title_label, max_width=_WIDE_INTRO_SHEET_W - _WIDE_X - SP_XL, max_height=400, max_lines=2)
    draw_block(canvas, title, (_WIDE_X, 160), PAPER_BLACK, seed=printing)

    rows = [(pos, name + (" ★" if spotlight else ""), None, "") for pos, name, spotlight in lineup]
    left, right = _WIDE_INTRO_SHEET_W + SP_LG, video_w - SP_XL
    if len(rows) <= _WIDE_SINGLE_COLUMN_MAX:
        columns = [(rows, left, right)] if rows else []
    else:
        half = (len(rows) + 1) // 2
        column_w = (right - left - SP_LG) // 2
        columns = [(rows[:half], left, left + column_w), (rows[half:], right - column_w, right)]
    for column, x0, x1 in columns:
        row_h = min((video_h - 2 * SP_LG) // len(columns[0][0]), 190)
        top = (video_h - row_h * len(columns[0][0])) // 2
        _draw_lineup_rows(canvas, column, (x0, top, x1, video_h), row_h=row_h, max_name_size=110)
    return canvas


def render_video_performer_slide(
    position: int,
    performer: Performer,
    song_title: str,
    venue_name: str | None,
    performance_date: dt.date | None,
    artist_url: str | None,
    venue_url: str | None,
    *,
    printing: int = 0,
) -> Image.Image:
    """Render a single performer slide for the playlist video.

    A cream sheet on the left: number and label, the name as large as it goes, then
    date, venue and song. A performer photo takes the upper half of the sheet. On the
    right, up to two QR cards (artist and venue).
    """
    canvas = brand_wash_canvas(VIDEO_WIDESCREEN)
    video_w, video_h = VIDEO_WIDESCREEN
    seed = position * 10 + printing
    text_w = _WIDE_SHEET_W - _WIDE_X - SP_XL
    paste_sheet(canvas, (0, 0, _WIDE_SHEET_W, video_h), AGED_CREAM, torn="right", seed=position)

    photo = _load_performer_image(performer)
    name_top = 330
    if photo:
        name_top = 610
        photo_box = (640, 0, _WIDE_SHEET_W - SP_LG, name_top - SP_MD)
        photo = scale_to_fill(photo, (photo_box[2] - photo_box[0], photo_box[3]), focus_y=PHOTO_FOCUS_Y)
        paste_sheet(canvas, photo_box, photo, torn="left right bottom", seed=position + 40)
    draw = ImageDraw.Draw(canvas)
    draw.text((_WIDE_X, SP_LG), "PERFORMER // NOW PLAYING", font=label_font(44), fill=PAPER_BLACK, anchor="lt")
    draw.text((_WIDE_X, 290), f"{position:02d}", font=label_font(260), fill=FLYER_RED, anchor="ls")

    # --- Date, venue and song, from the bottom of the sheet ---
    meta_top = video_h - 236 if photo else video_h - 262
    y = meta_top
    if performance_date:
        text = performance_date.strftime("%a %b %d, %Y").upper()
        draw.text((_WIDE_X, y), text, font=label_font(84), fill=FLYER_RED, anchor="lt")
        venue_x = _WIDE_X + int(draw.textlength(text, font=label_font(84))) + SP_LG
        if venue_name:
            draw_text(
                draw,
                (venue_x, y),
                venue_name,
                label_font_for(venue_name),
                size=58,
                min_size=30,
                max_width=_WIDE_X + text_w - venue_x,
                max_lines=2,
                fill=PAPER_BLACK,
            )
    elif venue_name:
        draw_text(
            draw,
            (_WIDE_X, y),
            venue_name,
            label_font_for(venue_name),
            size=58,
            min_size=30,
            max_width=text_w,
            fill=PAPER_BLACK,
        )
    if song_title:
        draw_text(
            draw,
            (_WIDE_X, y + 104),
            f'"{song_title}"',
            bold_body_font,
            size=34,
            min_size=26,
            max_width=text_w,
            max_lines=2,
            fill=INK_GRAY,
        )

    # --- Name and romaji fill the space in between ---
    has_romaji = performer.name_romaji and performer.name_romaji.lower() != performer.name.lower()
    name_h = meta_top - name_top - SP_LG - (56 if has_romaji else 0)
    block = fit_block(draw, performer.name, max_width=text_w, max_height=name_h, min_size=44)
    draw_block(canvas, block, (_WIDE_X, name_top), PAPER_BLACK, seed=seed)
    if has_romaji:
        draw_text(
            draw,
            (_WIDE_X, name_top + block.height + SP_MD),
            performer.name_romaji,
            label_font,
            size=48,
            min_size=30,
            max_width=text_w,
            fill=INK_GRAY,
        )

    # --- QR cards ---
    qr_targets = [(url, label) for url, label in ((artist_url, "ARTIST"), (venue_url, "VENUE")) if url]
    card_size = 360 if len(qr_targets) > 1 else 460
    total_h = len(qr_targets) * card_size + (len(qr_targets) - 1) * SP_LG
    for idx, (url, label) in enumerate(qr_targets):
        card = (video_w - card_size - SP_XL, (video_h - total_h) // 2 + idx * (card_size + SP_LG))
        paste_qr_card(canvas, build_qr_code(url, qr_size_in_card(card_size)), card, card_size, label)
    draw_corner_wordmark(draw, (video_w - SP_XL, video_h - SP_LG), anchor="rb")
    return canvas


def render_video_closing_slide(closing_text: str, channel_url: str, *, printing: int = 0) -> Image.Image:
    """Render the closing slide of the playlist video.

    A vermilion sheet across the upper part with the closing message, and the QR card of
    the YouTube channel centered below.
    """
    canvas = brand_wash_canvas(VIDEO_WIDESCREEN)
    video_w, video_h = VIDEO_WIDESCREEN
    sheet_h = 700
    paste_sheet(canvas, (0, 0, video_w, sheet_h), FLYER_RED, torn="bottom", seed=2)
    _print_crowd(canvas, (0, 330, video_w, sheet_h - SP_LG))
    draw = ImageDraw.Draw(canvas)
    draw.text((_WIDE_X, SP_XL), "HK0-AK3 // SUBSCRIBE", font=label_font(44), fill=PAPER_BLACK, anchor="ls")

    text_w = video_w - 2 * _WIDE_X
    message = fit_block(draw, closing_text, max_width=text_w, max_height=290, max_lines=2)
    draw_block(canvas, message, (_WIDE_X, 170), PAPER_BLACK, seed=printing)

    card_size = 360
    card_x = (video_w - card_size) // 2
    card_y = video_h - card_size - SP_XL
    qr_img = build_qr_code(channel_url, qr_size_in_card(card_size))
    paste_qr_card(canvas, qr_img, (card_x, card_y), card_size, "YOUTUBE CHANNEL")

    side_w = card_x - _WIDE_X - SP_LG
    draw_text(
        draw,
        (_WIDE_X, sheet_h + SP_LG),
        f"Follow {ACCOUNT_HANDLE} for more Tokyo live houses",
        label_font,
        size=64,
        min_size=40,
        max_width=side_w,
        max_lines=2,
        fill=AGED_CREAM,
    )
    draw_text(
        draw,
        (card_x + card_size + SP_LG, sheet_h + SP_LG),
        "Music: Get in the Groove — Psychedelic Grunge Instrumental — nickpanek",
        label_font,
        size=32,
        min_size=28,
        max_width=side_w,
        max_lines=3,
        fill=ASH,
    )
    return canvas


SHORTS_MAX_PERFORMERS = 12
SHORTS_INTRO_DURATION = 5.0
SHORTS_PERFORMER_DURATION = 10.0
SHORTS_CLOSING_DURATION = 3.0
SHORTS_MAX_TOTAL_DURATION = 70.0
SHORTS_AUDIO_FADE_DURATION = 0.5
SHORTS_MIN_NAME_FONT_SIZE = 32
PERFORMER_SAMPLES_DIR = "performer_samples"

STORY_MAX_PERFORMERS = 5
STORY_MAX_TOTAL_DURATION = 60.0  # Instagram Graph API Story duration limit
AUDIO_DOWNLOAD_ATTEMPTS = 3
AUDIO_DOWNLOAD_RETRY_SECONDS = 5


def download_performer_song_audio(song: PerformerSong, *, force: bool = False) -> Path | None:
    """Download audio from a performer's YouTube song, caching to data/performer_samples/<song_id>.mp3.

    Returns the cached path, or None if the song has no YouTube URL or download fails.
    """
    if not song.youtube_url:
        return None

    import yt_dlp  # noqa: PLC0415

    samples_dir = Path(settings.BASE_DIR) / "data" / PERFORMER_SAMPLES_DIR
    samples_dir.mkdir(parents=True, exist_ok=True)
    output_path = samples_dir / f"{song.id}.mp3"

    if output_path.exists() and not force:
        return output_path

    ydl_opts = {
        "format": "bestaudio/best",
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ],
        "outtmpl": str(samples_dir / f"{song.id}.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
    }
    for attempt in range(1, AUDIO_DOWNLOAD_ATTEMPTS + 1):
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([song.youtube_url])
            return output_path if output_path.exists() else None
        except Exception:  # noqa: BLE001
            logger.exception(f"Failed to download audio for song id={song.id} ({song.youtube_url}), attempt={attempt}")
        if attempt < AUDIO_DOWNLOAD_ATTEMPTS:
            time.sleep(AUDIO_DOWNLOAD_RETRY_SECONDS * attempt)
    return None


def render_shorts_intro_slide(
    title_label: str,
    lineup: list[tuple[int, str, bool, Path | None, str | None, str | None]],
    *,
    printing: int = 0,
) -> Image.Image:
    """Render the opening slide of a YouTube Shorts playlist video (9:16, 1080×1920).

    A vermilion sheet with the period, and the lineup below: number | name over
    "@venue date" | photo if there is one. Spotlighted performers get a ★.

    lineup tuples: (position, name, spotlight, image_path, venue_label, date_label)
    """
    canvas = brand_wash_canvas(VIDEO_SHORTS)
    video_w, video_h = VIDEO_SHORTS
    sheet_bottom = 740
    paste_sheet(canvas, (0, 0, video_w, sheet_bottom), FLYER_RED, torn="bottom", seed=3)
    _print_crowd(canvas, (0, 440, video_w, sheet_bottom - SP_LG))
    draw = ImageDraw.Draw(canvas)
    draw.text((SP_LG, 262), "HK0-AK3 // TOKYO LIVE HOUSES", font=label_font(44), fill=PAPER_BLACK, anchor="ls")
    title = fit_block(draw, title_label, max_width=_SHORTS_TEXT_W, max_height=230, max_lines=2)
    draw_block(canvas, title, (SP_LG, 300), PAPER_BLACK, seed=printing)

    rows = [
        (
            pos,
            name + (" ★" if spotlight else ""),
            image_path,
            "  ".join([*([f"@{venue_label}"] if venue_label else []), *([date_label] if date_label else [])]),
        )
        for pos, name, spotlight, image_path, venue_label, date_label in lineup[:SHORTS_MAX_PERFORMERS]
    ]
    if rows:
        list_top, list_bottom = sheet_bottom + SP_MD, 1580 if len(rows) <= 8 else 1780  # noqa: PLR2004
        row_h = min((list_bottom - list_top) // len(rows), 300)
        box = (SP_LG, list_top, video_w - SP_LG, list_bottom)
        _draw_lineup_rows(canvas, rows, box, row_h=row_h, max_name_size=130)
    draw_corner_wordmark(draw, (SP_LG, video_h - SP_LG), anchor="lb")
    return canvas


def render_shorts_performer_slide(
    position: int,
    performer: Performer,
    song_title: str,
    venue_name: str | None,
    performance_date: dt.date | None,
    artist_url: str | None,
    *,
    printing: int = 0,
) -> Image.Image:
    """Render a single performer slide for a Shorts playlist video (1080×1920).

    The number and the QR card of the artist sit at the center of the frame, at the foot
    of a sheet. Without a photo, the sheet is cream and the name fills it. With one, the
    photo is the sheet and the name goes below it. Date, venue and song follow.
    """
    canvas = brand_wash_canvas(VIDEO_SHORTS)
    video_w, video_h = VIDEO_SHORTS
    seed = position * 10 + printing
    sheet = (0, _SHORTS_SHEET_TOP, video_w, _SHORTS_SHEET_BOTTOM)
    card_size = 380
    card_x, card_y = (video_w - card_size) // 2, (video_h - card_size) // 2

    photo = _load_performer_image(performer)
    if photo:
        paper = scale_to_fill(photo, (video_w, sheet[3] - sheet[1]), focus_y=PHOTO_FOCUS_Y)
        paste_sheet(canvas, sheet, paper, torn="top bottom", seed=position)
        # The number gets its own scrap of paper beside the QR card.
        paste_sheet(
            canvas, (0, card_y, card_x + SP_XS, card_y + card_size), AGED_CREAM, torn="top bottom", seed=position
        )
    else:
        paste_sheet(canvas, sheet, AGED_CREAM, torn="top bottom", seed=position)
    draw = ImageDraw.Draw(canvas)

    # Above the photo, so that no face is covered
    label_y, label_color = (160, AGED_CREAM) if photo else (270, PAPER_BLACK)
    draw.text((SP_LG, label_y), "PERFORMER // NOW PLAYING", font=label_font(44), fill=label_color, anchor="ls")
    draw.text(
        (SP_LG - 8, card_y + card_size // 2), f"{position:02d}", font=label_font(305), fill=FLYER_RED, anchor="lm"
    )
    if artist_url:
        qr_img = build_qr_code(artist_url, qr_size_in_card(card_size))
        paste_qr_card(canvas, qr_img, (card_x, card_y), card_size, "ARTIST")

    # --- Name and romaji: above the QR card on the sheet, or below the photo ---
    romaji = performer.name_romaji
    has_romaji = romaji and romaji.lower() != performer.name.lower()
    y = _SHORTS_SHEET_BOTTOM + SP_LG
    name_top, name_h = (y, 190) if photo else (310, card_y - 310 - SP_LG - (56 if has_romaji else 0))
    block = fit_block(draw, performer.name, max_width=_SHORTS_TEXT_W, max_height=name_h, min_size=44)
    draw_block(canvas, block, (SP_LG, name_top), AGED_CREAM if photo else PAPER_BLACK, seed=seed)
    romaji_y = name_top + block.height + SP_MD
    if has_romaji:
        romaji_y = draw_text(
            draw,
            (SP_LG, romaji_y),
            romaji,
            label_font,
            size=48,
            min_size=30,
            max_width=_SHORTS_TEXT_W,
            fill=ASH if photo else INK_GRAY,
        )
    if photo:
        y = romaji_y + SP_SM

    # --- Date, venue and song on the dark wall ---
    if performance_date:
        date_font = label_font(80 if photo else 120)
        text = performance_date.strftime("%a %b %d, %Y").upper()
        draw.text((SP_LG, y), text, font=date_font, fill=FLYER_RED, anchor="lt")
        y += (56 if photo else 84) + SP_MD
    if venue_name:
        y = draw_text(
            draw,
            (SP_LG, y),
            venue_name,
            label_font_for(venue_name),
            size=56 if photo else 72,
            min_size=36,
            max_width=_SHORTS_TEXT_W,
            max_lines=1 if photo else 2,
            fill=AGED_CREAM,
        )
    if song_title:
        draw_text(
            draw,
            (SP_LG, y + SP_SM),
            f"♪ {song_title}",
            display_font,
            size=44,
            min_size=36,
            max_width=_SHORTS_TEXT_W,
            max_lines=2,
            fill=AGED_CREAM,
        )
    draw_corner_wordmark(draw, (SP_LG, video_h - SP_LG), anchor="lb")
    return canvas


def render_shorts_closing_slide(closing_text: str, channel_url: str, *, printing: int = 0) -> Image.Image:
    """Render the closing slide of a Shorts playlist video (1080×1920).

    A vermilion sheet with the closing message and, at the center of the frame, the QR
    card of the YouTube channel.
    """
    canvas = brand_wash_canvas(VIDEO_SHORTS)
    video_w, video_h = VIDEO_SHORTS
    card_size = 460
    card_y = (video_h - card_size) // 2
    paste_sheet(canvas, (0, 0, video_w, card_y + card_size + SP_XL), FLYER_RED, torn="bottom", seed=4)
    draw = ImageDraw.Draw(canvas)
    draw.text((SP_LG, 262), "HK0-AK3 // SUBSCRIBE", font=label_font(44), fill=PAPER_BLACK, anchor="ls")

    message = fit_block(draw, closing_text, max_width=_SHORTS_TEXT_W, max_height=card_y - 310 - SP_LG)
    draw_block(canvas, message, (SP_LG, 310), PAPER_BLACK, seed=printing)

    qr_img = build_qr_code(channel_url, qr_size_in_card(card_size))
    paste_qr_card(canvas, qr_img, ((video_w - card_size) // 2, card_y), card_size, "YOUTUBE CHANNEL")

    y = card_y + card_size + SP_XL + SP_LG
    draw.text((SP_LG, y), f"Follow {ACCOUNT_HANDLE}", font=label_font(110), fill=AGED_CREAM, anchor="lt")
    draw.text((SP_LG, y + 120), "#HAKKOAKKEI  #TOKYOLIVEHOUSES", font=label_font(48), fill=ASH, anchor="lt")
    draw_corner_wordmark(draw, (SP_LG, video_h - SP_LG), anchor="lb")
    return canvas


def _generate_playlist_video(  # noqa: C901, PLR0915, PLR0912
    playlist: MonthlyPlaylist | WeeklyPlaylist,
    intro_text_func: Callable,
    entry_set_name: str,
    date_start: dt.date,
    date_end: dt.date,
    title_label: str,
    closing_text: str,
    filename_prefix: str,
    timestamp_format: str,
    intro_text: str | None = None,
) -> Path:
    """Unified video generator for monthly/weekly playlists."""
    # Generate or use provided introduction text
    if intro_text:
        result_introduction = intro_text
        playlist_entry_data = []  # Not needed when using custom intro text
    else:
        result_introduction, playlist_entry_data = intro_text_func(playlist)

    # Create temp directory for assets
    temp_dir = Path(tempfile.mkdtemp())
    logger.info(f"Created temp directory: {temp_dir}")

    slide_duration = 8  # seconds per slide
    slides: list[list[Path]] = []

    entry_set = getattr(playlist, entry_set_name).select_related("song__performer")

    # 1. Intro slide
    logger.info("Creating intro slide...")
    intro_lineup: list[tuple[int, str, bool]] = []
    for entry in entry_set.order_by("position"):
        performer = entry.song.performer
        intro_lineup.append((entry.position, performer.name, entry.is_spotlight))

    render_intro = functools.partial(render_video_intro_slide, title_label=title_label, lineup=intro_lineup)
    slides.append(_save_printings(render_intro, temp_dir / "slide_intro.png"))

    # 2. Performer slides
    entries = list(entry_set.order_by("position"))
    logger.info(f"Creating {len(entries)} performer slides...")
    for entry in entries:
        performer = entry.song.performer

        performance = (
            PerformanceSchedule.objects.filter(
                performers=performer,
                performance_date__gte=date_start,
                performance_date__lt=date_end,
            )
            .select_related("live_house", "live_house__website")
            .first()
        )

        artist_url = performer.website or entry.song.youtube_url
        venue_url = (
            performance.live_house.website.url
            if performance and hasattr(performance.live_house, "website") and performance.live_house.website.url
            else None
        )
        venue_name = performance.live_house.name if performance else None
        perf_date = performance.performance_date if performance else None

        render_performer = functools.partial(
            render_video_performer_slide,
            position=entry.position,
            performer=performer,
            song_title=entry.song.title or "",
            venue_name=venue_name,
            performance_date=perf_date,
            artist_url=artist_url,
            venue_url=venue_url,
        )
        slides.append(_save_printings(render_performer, temp_dir / f"slide_performer_{entry.position:02d}.png"))

    # 3. Closing slide
    logger.info("Creating closing slide...")
    render_closing = functools.partial(
        render_video_closing_slide,
        closing_text=closing_text,
        channel_url=YOUTUBE_CHANNEL_URL,
    )
    slides.append(_save_printings(render_closing, temp_dir / "slide_closing.png"))

    # Parse introduction into sections (intro + performers + closing)
    expected_sections = 1 + entry_set.count() + 1
    sections = parse_introduction_sections(result_introduction, expected_sections)

    # Generate TTS using model
    logger.info(f"Generating TTS with model: {settings.VIDEO_TTS_MODEL}")
    tokens_path = temp_dir / "orpheus_tokens.txt"

    use_sectioned_audio = len(sections) == expected_sections
    if use_sectioned_audio:
        logger.info(f"Generating TTS audio for {len(sections)} sections separately...")
    else:
        logger.info("Using single continuous audio (section parsing failed or disabled)")

    # Orpheus token generation
    try:
        prompt = f"<|{settings.VIDEO_TTS_VOICE}|>{result_introduction}<|eot_id|>"
        response = ollama.generate(
            model=settings.VIDEO_TTS_MODEL,
            prompt=prompt,
            options={
                "temperature": settings.VIDEO_TTS_TEMPERATURE,
                "top_p": settings.VIDEO_TTS_TOP_P,
                "repetition_penalty": settings.VIDEO_TTS_REPETITION_PENALTY,
                "num_predict": 2048,
            },
        )

        with tokens_path.open("w") as f:
            if isinstance(response, dict) and "response" in response:
                f.write(response["response"])
            else:
                f.write(str(response))

        logger.info(f"Orpheus TTS tokens generated and saved to: {tokens_path}")

    except Exception:  # noqa: BLE001
        logger.exception("Orpheus TTS generation failed, will use edge-tts fallback")

    # Generate audio using edge-tts
    logger.info(
        f"Generating audio with edge-tts ({settings.EDGE_TTS_VOICE}, "
        f"rate: {settings.EDGE_TTS_RATE}, pitch: {settings.EDGE_TTS_PITCH})..."
    )

    async def generate_tts_audio(text: str, output_path: Path) -> None:
        await save_edge_tts(text, output_path, settings.EDGE_TTS_VOICE, settings.EDGE_TTS_RATE, settings.EDGE_TTS_PITCH)

    audio_files = []
    slide_durations = []

    try:
        if use_sectioned_audio:
            for idx, section in enumerate(sections):
                section_audio_path = temp_dir / f"audio_section_{idx:02d}.mp3"
                asyncio.run(generate_tts_audio(section["text"], section_audio_path))
                logger.info(f"Generated audio for section {idx + 1}/{len(sections)}: {section['type']}")

                apply_robotic_effects_to_audio(section_audio_path)
                audio_files.append(section_audio_path)

                audio_segment = AudioSegment.from_mp3(str(section_audio_path))
                duration_seconds = len(audio_segment) / 1000.0
                slide_durations.append(duration_seconds)

            logger.info(f"Generated {len(audio_files)} audio sections with durations: {slide_durations}")

        else:
            audio_path = temp_dir / "narration.mp3"
            asyncio.run(generate_tts_audio(result_introduction, audio_path))
            logger.info(f"Audio generated successfully: {audio_path}")

            logger.info(
                f"Applying robotic effects (static: {settings.EDGE_TTS_STATIC_LEVEL}dB, "
                f"rate: {settings.EDGE_TTS_SAMPLE_RATE}Hz, bitrate: {settings.EDGE_TTS_BITRATE})..."
            )
            apply_robotic_effects_to_audio(audio_path)
            logger.info("Robotic effects applied successfully")

            audio_files = [audio_path]
            slide_durations = [slide_duration] * len(slides)

    except Exception as exc:
        # Never render a silent narration video: it would be uploaded as-is (#167)
        msg = "TTS audio generation failed; refusing to render a silent video"
        raise RuntimeError(msg) from exc

    # Create video from slides
    logger.info("Creating video from slides...")
    video_clips = []

    has_slide_audio = use_sectioned_audio and len(audio_files) == len(slides)
    for idx, printings in enumerate(slides):
        previous = slides[idx - 1][0] if idx else None
        clip = _slide_clip(printings, slide_durations[idx] if has_slide_audio else slide_duration, previous)
        if has_slide_audio:
            try:
                clip = clip.with_audio(AudioFileClip(str(audio_files[idx])))
            except Exception:  # noqa: BLE001
                logger.exception(f"Failed to add audio to slide {idx}")
        video_clips.append(clip)

        if idx < len(slides) - 1:
            # A short pause between the voices of two slides
            video_clips.append(ImageClip(str(printings[0])).with_duration(SLIDE_PAUSE_SECONDS))
    logger.info(f"Created {len(video_clips)} video clips")

    final_video = concatenate_videoclips(video_clips, method="chain")

    if not use_sectioned_audio and audio_files:
        try:
            audio = AudioFileClip(str(audio_files[0]))
            if audio.duration > final_video.duration:
                audio = audio.subclipped(0, final_video.duration)
            elif audio.duration < final_video.duration:
                loops_needed = int(final_video.duration / audio.duration) + 1
                audio = concatenate_audioclips([audio] * loops_needed).subclipped(0, final_video.duration)

            final_video = final_video.with_audio(audio)
        except Exception:  # noqa: BLE001
            logger.exception("Failed to add audio to video")

    # Add background music if available
    background_music_path = (
        Path(settings.BASE_DIR) / "data" / "get-in-the-groove-psychedelic-grunge-instrumental-391304.mp3"
    )
    if background_music_path.exists() and final_video.audio is not None:
        try:
            logger.info(f"Adding background music: {background_music_path}")

            background_music = AudioFileClip(str(background_music_path))

            if background_music.duration < final_video.duration:
                loops_needed = int(final_video.duration / background_music.duration) + 1
                background_music = concatenate_audioclips([background_music] * loops_needed)

            background_music = background_music.subclipped(0, final_video.duration)
            background_music = background_music.with_volume_scaled(0.09)

            fade_duration = 3.0
            background_music = background_music.with_effects([afx.AudioFadeOut(fade_duration)])

            mixed_audio = CompositeAudioClip([final_video.audio, background_music])
            final_video = final_video.with_audio(mixed_audio)

            logger.info("Background music added successfully with fade-out")

        except Exception:  # noqa: BLE001
            logger.exception("Failed to add background music, continuing without it")

    # Save final video
    video_dir = Path(settings.BASE_DIR) / "data" / "videos"
    video_dir.mkdir(parents=True, exist_ok=True)

    timestamp = playlist.date.strftime(timestamp_format)
    video_filename = f"{filename_prefix}{timestamp}.mp4"
    video_filepath = video_dir / video_filename

    logger.info(f"Rendering final video to {video_filepath}...")
    final_video.write_videofile(
        str(video_filepath),
        fps=24,
        codec="libx264",
        audio_codec="aac",
        temp_audiofile=str(temp_dir / "temp_audio.m4a"),
        remove_temp=True,
    )

    logger.info(f"Video generation complete: {video_filepath}")
    return video_filepath


def generate_playlist_video(playlist: MonthlyPlaylist, intro_text: str | None = None) -> Path:
    """Generate a video for the monthly playlist with QR codes, slides, and TTS narration."""
    month_start = playlist.date
    return _generate_playlist_video(
        playlist=playlist,
        intro_text_func=generate_playlist_introduction_text,
        entry_set_name="monthlyplaylistentry_set",
        date_start=month_start,
        date_end=get_month_end(month_start),
        title_label=playlist.date.strftime("%B %Y"),
        closing_text="See You Next Month!",
        filename_prefix="playlist_intro_",
        timestamp_format="%Y%m",
        intro_text=intro_text,
    )


def generate_weekly_playlist_video(playlist: WeeklyPlaylist, intro_text: str | None = None) -> Path:
    """Generate a video for the weekly playlist with QR codes, slides, and TTS narration."""
    week_start = playlist.date
    return _generate_playlist_video(
        playlist=playlist,
        intro_text_func=generate_weekly_playlist_introduction_text,
        entry_set_name="weeklyplaylistentry_set",
        date_start=week_start,
        date_end=week_start + timezone.timedelta(days=7),
        title_label=f"Week of {playlist.date.strftime('%Y-%m-%d')}",
        closing_text="See You Next Week!",
        filename_prefix="playlist_intro_week_",
        timestamp_format="%Y%m%d",
        intro_text=intro_text,
    )


def _generate_playlist_video_shorts(  # noqa: PLR0913, PLR0915, C901, PLR0912
    playlist: MonthlyPlaylist | WeeklyPlaylist,
    entry_set_name: str,
    date_start: dt.date,
    date_end: dt.date,
    title_label: str,
    closing_text: str,
    filename_prefix: str,
    timestamp_format: str,
    max_performers: int = SHORTS_MAX_PERFORMERS,
    intro_voiceover: str | None = None,
    include_closing: bool = True,
) -> Path:
    """Generate a vertical 9:16 YouTube Shorts video (≤70s) from a playlist.

    Shorts pacing keeps the runtime under 70s by capping the number of
    performer slides and using shorter fixed durations per slide. Each slide
    has a TTS voice-over mixed with background/song audio.
    Set include_closing=False to omit the closing slide (e.g. for Instagram Stories).
    """
    temp_dir = Path(tempfile.mkdtemp())
    logger.info(f"Created temp directory: {temp_dir}")

    entry_set = getattr(playlist, entry_set_name).select_related("song__performer")
    all_entries = list(entry_set.order_by("position"))

    # Budget: leave room for intro (+ optional closing) inside SHORTS_MAX_TOTAL_DURATION.
    closing_budget = SHORTS_CLOSING_DURATION if include_closing else 0.0
    budget = SHORTS_MAX_TOTAL_DURATION - SHORTS_INTRO_DURATION - closing_budget
    capacity_by_duration = int(budget // SHORTS_PERFORMER_DURATION)
    cap = max(1, min(max_performers, capacity_by_duration))
    entries = all_entries[:cap]
    if len(all_entries) > cap:
        logger.info(f"Shorts: capping performer slides at {cap} of {len(all_entries)} to fit 70s budget")

    slides: list[tuple[list[Path], float]] = []

    # Pre-fetch performance data for all entries (needed for both intro and performer slides)
    entry_performances: dict[int, tuple[str | None, dt.date | None]] = {}
    for entry in entries:
        performer = entry.song.performer
        performance = (
            PerformanceSchedule.objects.filter(
                performers=performer,
                performance_date__gte=date_start,
                performance_date__lt=date_end,
            )
            .select_related("live_house")
            .first()
        )
        entry_performances[entry.position] = (
            performance.live_house.name if performance else None,
            performance.performance_date if performance else None,
        )

    # 1. Intro slide
    logger.info("Creating shorts intro slide...")
    intro_lineup: list[tuple[int, str, bool, Path | None, str | None, str | None]] = []
    for entry in entries:
        performer = entry.song.performer
        venue_name, perf_date = entry_performances[entry.position]
        image_path: Path | None = None
        if performer.performer_image:
            image_path = Path(performer.performer_image.path)
        date_label = f"{_ordinal_day(perf_date.day)} {perf_date.strftime('%b')}" if perf_date else None
        intro_lineup.append((entry.position, performer.name, entry.is_spotlight, image_path, venue_name, date_label))

    render_intro = functools.partial(render_shorts_intro_slide, title_label=title_label, lineup=intro_lineup)
    slides.append((_save_printings(render_intro, temp_dir / "shorts_intro.png"), SHORTS_INTRO_DURATION))

    # 2. Performer slides — collect (duration, song, voiceover) so we can build per-performer audio
    logger.info(f"Creating {len(entries)} shorts performer slides...")
    performer_entries: list[tuple[float, PerformerSong | None, str]] = []
    for entry in entries:
        performer = entry.song.performer
        venue_name, perf_date = entry_performances[entry.position]
        artist_url = performer.website or entry.song.youtube_url

        if venue_name and perf_date:
            voiceover_text = (
                f"{performer.name} playing {venue_name} on {perf_date.strftime('%B')} {_ordinal_day(perf_date.day)}"
            )
        elif venue_name:
            voiceover_text = f"{performer.name} playing {venue_name}"
        else:
            voiceover_text = performer.name

        render_performer = functools.partial(
            render_shorts_performer_slide,
            position=entry.position,
            performer=performer,
            song_title=entry.song.title or "",
            venue_name=venue_name,
            performance_date=perf_date,
            artist_url=artist_url,
        )
        printings = _save_printings(render_performer, temp_dir / f"shorts_performer_{entry.position:02d}.png")
        slides.append((printings, SHORTS_PERFORMER_DURATION))
        performer_entries.append((SHORTS_PERFORMER_DURATION, entry.song, voiceover_text))

    # 3. Closing slide (omitted for formats that don't need it, e.g. Instagram Stories)
    if include_closing:
        logger.info("Creating shorts closing slide...")
        render_closing = functools.partial(
            render_shorts_closing_slide,
            closing_text=closing_text,
            channel_url=YOUTUBE_CHANNEL_URL,
        )
        slides.append((_save_printings(render_closing, temp_dir / "shorts_closing.png"), SHORTS_CLOSING_DURATION))

    # Generate TTS voice-over audio files
    async def _gen_tts(text: str, path: Path) -> None:
        await save_edge_tts(text, path, settings.EDGE_TTS_VOICE, settings.EDGE_TTS_RATE, settings.EDGE_TTS_PITCH)

    intro_tts_path: Path | None = None
    if intro_voiceover:
        intro_tts_path = temp_dir / "shorts_intro_tts.mp3"
        try:
            asyncio.run(_gen_tts(intro_voiceover, intro_tts_path))
            logger.info(f"Generated intro voice-over TTS: {intro_voiceover!r}")
        except Exception:  # noqa: BLE001
            logger.exception("Failed to generate intro voice-over TTS")
            intro_tts_path = None

    performer_tts_paths: list[Path | None] = []
    for idx, (_duration, _song, voiceover_text) in enumerate(performer_entries):
        tts_path = temp_dir / f"shorts_performer_tts_{idx:02d}.mp3"
        try:
            asyncio.run(_gen_tts(voiceover_text, tts_path))
            logger.info(f"Generated performer voice-over TTS [{idx}]: {voiceover_text!r}")
            performer_tts_paths.append(tts_path)
        except Exception:  # noqa: BLE001
            logger.exception(f"Failed to generate voice-over TTS for performer index {idx}")
            performer_tts_paths.append(None)

    # Load every song before rendering so a band without music aborts the video.
    performer_audio: list[AudioFileClip] = []
    for _duration, song, _voiceover in performer_entries:
        song_path = download_performer_song_audio(song)
        if not song_path:
            msg = f"No audio for {song.performer.name} (song id={song.id}, {song.youtube_url})"
            raise RuntimeError(msg)
        performer_audio.append(AudioFileClip(str(song_path)))

    # Compose video clips (vertical canvas already baked into the PNGs)
    video_clips = [
        _slide_clip(printings, duration, slides[idx - 1][0][0] if idx else None)
        for idx, (printings, duration) in enumerate(slides)
    ]
    final_video = concatenate_videoclips(video_clips, method="chain")

    # Build audio: background/song music mixed with TTS voice-over per slide.
    background_music_path = (
        Path(settings.BASE_DIR) / "data" / "get-in-the-groove-psychedelic-grunge-instrumental-391304.mp3"
    )
    try:
        audio_clips = []

        # Helper: loop a clip to at least `target_duration` seconds
        def _loop_to_duration(clip: AudioFileClip, target_duration: float) -> AudioFileClip:
            if clip.duration < target_duration:
                loops = int(target_duration / clip.duration) + 1
                clip = concatenate_audioclips([clip] * loops)
            return clip.subclipped(0, target_duration)

        tts_start_offset = 0.3  # brief pause before voice-over starts

        # Intro: background music at low volume + voice-over
        if background_music_path.exists():
            bg_intro = AudioFileClip(str(background_music_path))
            bg_intro = _loop_to_duration(bg_intro, SHORTS_INTRO_DURATION)
            bg_intro = bg_intro.with_volume_scaled(0.3).with_start(0)
            audio_clips.append(bg_intro)
        if intro_tts_path and intro_tts_path.exists():
            try:
                tts_clip = AudioFileClip(str(intro_tts_path))
                tts_clip = tts_clip.with_volume_scaled(0.9).with_start(tts_start_offset)
                audio_clips.append(tts_clip)
            except Exception:  # noqa: BLE001
                logger.exception("Failed to load intro TTS audio clip")

        # Performer slides: song at reduced volume + voice-over on top
        performer_offset = SHORTS_INTRO_DURATION
        for idx, (slide_duration, song, _voiceover) in enumerate(performer_entries):
            perf_audio = _loop_to_duration(performer_audio[idx], slide_duration)
            perf_audio = perf_audio.with_effects(
                [
                    afx.AudioFadeIn(SHORTS_AUDIO_FADE_DURATION),
                    afx.AudioFadeOut(SHORTS_AUDIO_FADE_DURATION),
                ]
            )
            perf_audio = perf_audio.with_volume_scaled(0.25)
            audio_clips.append(perf_audio.with_start(performer_offset))
            logger.info(f"Added audio for {song.performer.name} at t={performer_offset:.1f}s")

            # Voice-over for this performer slide
            tts_path = performer_tts_paths[idx] if idx < len(performer_tts_paths) else None
            if tts_path and tts_path.exists():
                try:
                    tts_clip = AudioFileClip(str(tts_path))
                    tts_clip = tts_clip.with_volume_scaled(0.9).with_start(performer_offset + tts_start_offset)
                    audio_clips.append(tts_clip)
                except Exception:  # noqa: BLE001
                    logger.exception(f"Failed to load TTS audio for performer index {idx}")

            performer_offset += slide_duration

        # Closing: background music with fade-out (only when closing slide is included)
        if include_closing and background_music_path.exists():
            bg_closing = AudioFileClip(str(background_music_path))
            bg_closing = _loop_to_duration(bg_closing, SHORTS_CLOSING_DURATION)
            bg_closing = bg_closing.with_volume_scaled(0.4)
            bg_closing = bg_closing.with_effects([afx.AudioFadeOut(SHORTS_CLOSING_DURATION * 0.8)])
            audio_clips.append(bg_closing.with_start(performer_offset))

        if audio_clips:
            composite_audio = CompositeAudioClip(audio_clips)
            final_video = final_video.with_audio(composite_audio)

    except Exception:  # noqa: BLE001
        logger.exception("Failed to build audio track, rendering without audio")

    video_dir = Path(settings.BASE_DIR) / "data" / "videos"
    video_dir.mkdir(parents=True, exist_ok=True)
    timestamp = playlist.date.strftime(timestamp_format)
    video_filename = f"{filename_prefix}{timestamp}.mp4"
    video_filepath = video_dir / video_filename

    logger.info(f"Rendering shorts video to {video_filepath} (duration={final_video.duration:.1f}s)...")
    final_video.write_videofile(
        str(video_filepath),
        fps=30,
        codec="libx264",
        audio_codec="aac",
        temp_audiofile=str(temp_dir / "temp_audio.m4a"),
        remove_temp=True,
    )
    logger.info(f"Shorts video generation complete: {video_filepath}")
    return video_filepath


def generate_playlist_video_shorts(playlist: MonthlyPlaylist, max_performers: int = SHORTS_MAX_PERFORMERS) -> Path:
    """Generate a YouTube Shorts (9:16, ≤70s) video for a monthly playlist."""
    month_start = playlist.date
    intro_voiceover = f"Bands playing in {month_start.strftime('%B')}"
    return _generate_playlist_video_shorts(
        playlist=playlist,
        entry_set_name="monthlyplaylistentry_set",
        date_start=month_start,
        date_end=get_month_end(month_start),
        title_label=playlist.date.strftime("%B %Y"),
        closing_text="See You Next Month!",
        filename_prefix="playlist_shorts_",
        timestamp_format="%Y%m",
        max_performers=max_performers,
        intro_voiceover=intro_voiceover,
    )


def generate_weekly_playlist_video_shorts(
    playlist: WeeklyPlaylist,
    max_performers: int = SHORTS_MAX_PERFORMERS,
) -> Path:
    """Generate a YouTube Shorts (9:16, ≤70s) video for a weekly playlist."""
    week_start = playlist.date
    intro_voiceover = f"Bands playing the week of {week_start.strftime('%B')} {_ordinal_day(week_start.day)}"
    return _generate_playlist_video_shorts(
        playlist=playlist,
        entry_set_name="weeklyplaylistentry_set",
        date_start=week_start,
        date_end=week_start + timezone.timedelta(days=7),
        title_label=f"WEEK / {week_start.strftime('%b %-d').upper()}",
        closing_text="See You Next Week!",
        filename_prefix="playlist_shorts_week_",
        timestamp_format="%Y%m%d",
        max_performers=max_performers,
        intro_voiceover=intro_voiceover,
    )


def generate_weekly_playlist_video_story(
    playlist: WeeklyPlaylist,
    max_performers: int = STORY_MAX_PERFORMERS,
) -> Path:
    """Generate an Instagram Story (9:16, ≤55s) video for a weekly playlist.

    Structure: intro (5s) + up to 5 performer slides (10s each) = ≤55s.
    Closing slide is omitted to stay within the 60s Instagram Graph API limit.
    """
    week_start = playlist.date
    intro_voiceover = f"Bands playing the week of {week_start.strftime('%B')} {_ordinal_day(week_start.day)}"
    return _generate_playlist_video_shorts(
        playlist=playlist,
        entry_set_name="weeklyplaylistentry_set",
        date_start=week_start,
        date_end=week_start + timezone.timedelta(days=7),
        title_label=f"WEEK / {week_start.strftime('%b %-d').upper()}",
        closing_text="",
        filename_prefix="playlist_story_week_",
        timestamp_format="%Y%m%d",
        max_performers=max_performers,
        intro_voiceover=intro_voiceover,
        include_closing=False,
    )
