"""Tests for houses.functions.save_edge_tts — retry on edge-tts rate limiting (#167)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp import WSServerHandshakeError
from django.test import SimpleTestCase

from houses.functions import EDGE_TTS_MAX_ATTEMPTS, save_edge_tts

OUTPUT_PATH = Path("out.mp3")


def _handshake_error(status: int) -> WSServerHandshakeError:
    return WSServerHandshakeError(request_info=MagicMock(), history=(), status=status, message="rate limited")


def _run() -> None:
    asyncio.run(save_edge_tts("hello", OUTPUT_PATH, "en-US-GuyNeural", "-13%", "-20Hz"))


@patch("houses.functions.asyncio.sleep", new_callable=AsyncMock)
@patch("houses.functions.edge_tts.Communicate")
class SaveEdgeTtsTestCase(SimpleTestCase):
    def test_retries_on_429_then_succeeds(self, mock_communicate: MagicMock, mock_sleep: AsyncMock) -> None:
        mock_communicate.return_value.save = AsyncMock(side_effect=[_handshake_error(429), _handshake_error(429), None])

        _run()

        self.assertEqual(mock_communicate.return_value.save.await_count, 3)
        self.assertEqual([c.args[0] for c in mock_sleep.await_args_list], [5.0, 10.0])

    def test_raises_after_max_attempts(self, mock_communicate: MagicMock, mock_sleep: AsyncMock) -> None:
        mock_communicate.return_value.save = AsyncMock(side_effect=_handshake_error(429))

        with self.assertRaises(WSServerHandshakeError):
            _run()

        self.assertEqual(mock_communicate.return_value.save.await_count, EDGE_TTS_MAX_ATTEMPTS)
        self.assertEqual(mock_sleep.await_count, EDGE_TTS_MAX_ATTEMPTS - 1)

    def test_does_not_retry_other_status(self, mock_communicate: MagicMock, mock_sleep: AsyncMock) -> None:
        mock_communicate.return_value.save = AsyncMock(side_effect=_handshake_error(403))

        with self.assertRaises(WSServerHandshakeError):
            _run()

        self.assertEqual(mock_communicate.return_value.save.await_count, 1)
        mock_sleep.assert_not_awaited()
