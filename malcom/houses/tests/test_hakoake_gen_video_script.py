"""Tests for scripts/hakoake-gen-video.sh, run with a stand-in for `uv`: nothing is generated or posted."""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "hakoake-gen-video.sh"

# Exported to the script as a bash function, which wins over any `uv` on the PATH.
FAKE_UV = """() {
    echo "$*" >> "$CALLS"
    case "$*" in
        *list_weekly_playlist*) echo "{\\"id\\": 43, \\"instagram_post_id\\": ${POST_ID}}" ;;
        *"--format story"*) return "$STORY_EXIT" ;;
    esac
}"""


class TestHakoakeGenVideoScript(SimpleTestCase):
    def run_script(self, *, post_id: str = "null", story_exit: int = 0) -> tuple[int, str]:
        """Return the exit code and the commands that the script ran."""
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / "projects/hakoake-backend/malcom").mkdir(parents=True)
            calls = Path(home) / "calls"
            env = {
                "PATH": os.environ["PATH"],
                "HOME": home,
                "FORCE_DATE": "2027-01-04",
                "CALLS": str(calls),
                "POST_ID": post_id,
                "STORY_EXIT": str(story_exit),
                "BASH_FUNC_uv%%": FAKE_UV,
            }
            bash = shutil.which("bash") or "/bin/bash"
            result = subprocess.run([bash, str(SCRIPT)], env=env, capture_output=True, check=False)  # noqa: S603
            return result.returncode, calls.read_text()

    def test_posts_story_and_carousel(self) -> None:
        code, calls = self.run_script()

        self.assertEqual(code, 0)
        self.assertIn("--format story", calls)
        self.assertIn("post_weekly_playlist", calls)

    def test_failed_story_still_posts_carousel_and_fails_the_run(self) -> None:
        code, calls = self.run_script(story_exit=1)

        self.assertNotEqual(code, 0)
        self.assertIn("post_weekly_playlist", calls)

    def test_rerun_retries_only_the_story_when_carousel_is_posted(self) -> None:
        code, calls = self.run_script(post_id='"17916094578669812"')

        self.assertEqual(code, 0)
        self.assertEqual(calls.count("generate_weekly_playlist_video"), 1)
        self.assertIn("--format story", calls)
        self.assertNotIn("post_weekly_playlist", calls)

    def test_rerun_fails_when_the_story_fails_again(self) -> None:
        code, _ = self.run_script(post_id='"17916094578669812"', story_exit=1)

        self.assertNotEqual(code, 0)
