"""Tests for shared utilities in commons.functions."""

from unittest.mock import MagicMock, patch

import requests
from django.conf import settings
from django.test import TestCase, override_settings

from commons.functions import (
    LITTERBOX_TTL,
    UPLOAD_MAX_ATTEMPTS,
    CatboxUploadError,
    ImageHostUploadError,
    LitterboxUploadError,
    upload_to_catbox,
    upload_to_litterbox,
    upload_to_public_image_host,
)


class TestUploadToLitterbox(TestCase):
    @patch("commons.functions.requests.post")
    def test_returns_https_url_on_success(self, mock_post: MagicMock) -> None:
        mock_post.return_value = MagicMock(status_code=200, text="https://litter.catbox.moe/abc123.jpg\n")

        url = upload_to_litterbox(b"\xff\xd8\xff\xe0fake-jpeg", "cover.jpg")

        self.assertEqual(url, "https://litter.catbox.moe/abc123.jpg")
        mock_post.assert_called_once()
        _args, kwargs = mock_post.call_args
        self.assertEqual(kwargs["data"], {"reqtype": "fileupload", "time": LITTERBOX_TTL})
        self.assertIn("fileToUpload", kwargs["files"])
        filename, _bytes, content_type = kwargs["files"]["fileToUpload"]
        self.assertEqual(filename, "cover.jpg")
        self.assertEqual(content_type, "image/jpeg")

    @patch("commons.functions.requests.post")
    def test_sends_time_field_as_1h(self, mock_post: MagicMock) -> None:
        """Regression: litterbox requires the ``time`` field; omission yields HTTP 400."""
        mock_post.return_value = MagicMock(status_code=200, text="https://litter.catbox.moe/abc123.jpg")

        upload_to_litterbox(b"jpeg-bytes", "flyer.jpg")

        _args, kwargs = mock_post.call_args
        self.assertEqual(kwargs["data"].get("time"), "1h")

    @patch("commons.functions.time.sleep", MagicMock())
    @patch("commons.functions.requests.post")
    def test_raises_descriptive_error_on_http_failure(self, mock_post: MagicMock) -> None:
        mock_post.return_value = MagicMock(status_code=500, text="Internal Server Error")

        with self.assertRaises(LitterboxUploadError) as cm:
            upload_to_litterbox(b"jpeg-bytes", "flyer_01.jpg")

        self.assertIn("flyer_01.jpg", str(cm.exception))
        self.assertIn("500", str(cm.exception))

    @patch("commons.functions.time.sleep", MagicMock())
    @patch("commons.functions.requests.post")
    def test_raises_on_network_error(self, mock_post: MagicMock) -> None:
        mock_post.side_effect = requests.ConnectionError("dns failure")

        with self.assertRaises(LitterboxUploadError) as cm:
            upload_to_litterbox(b"jpeg-bytes", "qr_02.jpg")

        self.assertIn("qr_02.jpg", str(cm.exception))
        self.assertIn("dns failure", str(cm.exception))

    @patch("commons.functions.requests.post")
    def test_raises_when_response_is_not_https_url(self, mock_post: MagicMock) -> None:
        mock_post.return_value = MagicMock(status_code=200, text="something went wrong")

        with self.assertRaises(LitterboxUploadError) as cm:
            upload_to_litterbox(b"jpeg-bytes", "x.jpg")

        self.assertIn("x.jpg", str(cm.exception))

    @patch("commons.functions.time.sleep")
    @patch("commons.functions.requests.post")
    def test_retries_http_500_then_succeeds(self, mock_post: MagicMock, mock_sleep: MagicMock) -> None:
        """Regression for #157: one HTTP 500 must not fail the upload."""
        mock_post.side_effect = [
            MagicMock(status_code=500, text="Internal Server Error"),
            MagicMock(status_code=200, text="https://litter.catbox.moe/abc123.jpg"),
        ]

        with self.assertLogs("commons.functions", level="WARNING") as logs:
            url = upload_to_litterbox(b"jpeg-bytes", "slide_01.jpg")

        self.assertEqual(url, "https://litter.catbox.moe/abc123.jpg")
        self.assertEqual(mock_post.call_count, 2)
        mock_sleep.assert_called_once_with(2)
        self.assertIn("HTTP 500", logs.output[0])

    @patch("commons.functions.time.sleep")
    @patch("commons.functions.requests.post")
    def test_retries_connection_error_and_timeout_then_succeeds(
        self, mock_post: MagicMock, mock_sleep: MagicMock
    ) -> None:
        mock_post.side_effect = [
            requests.ConnectionError("connection reset"),
            requests.ReadTimeout("timed out"),
            MagicMock(status_code=200, text="https://litter.catbox.moe/abc123.jpg"),
        ]

        self.assertEqual(upload_to_litterbox(b"jpeg-bytes", "x.jpg"), "https://litter.catbox.moe/abc123.jpg")
        self.assertEqual([c.args[0] for c in mock_sleep.call_args_list], [2, 4])

    @patch("commons.functions.time.sleep")
    @patch("commons.functions.requests.post")
    def test_persistent_http_500_raises_after_max_attempts(self, mock_post: MagicMock, mock_sleep: MagicMock) -> None:
        mock_post.return_value = MagicMock(status_code=500, text="Internal Server Error")

        with self.assertRaises(LitterboxUploadError) as cm:
            upload_to_litterbox(b"jpeg-bytes", "x.jpg")

        self.assertIn("HTTP 500", str(cm.exception))
        self.assertEqual(mock_post.call_count, UPLOAD_MAX_ATTEMPTS)
        self.assertEqual(mock_sleep.call_count, UPLOAD_MAX_ATTEMPTS - 1)

    @patch("commons.functions.time.sleep")
    @patch("commons.functions.requests.post")
    def test_client_error_is_not_retried(self, mock_post: MagicMock, mock_sleep: MagicMock) -> None:
        """A 4xx is a refusal; litterbox's firewall blocks clients that repeat them."""
        mock_post.return_value = MagicMock(status_code=403, text="Forbidden")

        with self.assertRaises(LitterboxUploadError):
            upload_to_litterbox(b"jpeg-bytes", "x.jpg")

        mock_post.assert_called_once()
        mock_sleep.assert_not_called()


class TestUploadToCatbox(TestCase):
    @patch("commons.functions.requests.post")
    def test_returns_https_url_and_sends_no_expiry(self, mock_post: MagicMock) -> None:
        mock_post.return_value = MagicMock(status_code=200, text="https://files.catbox.moe/abc123.jpg\n")

        self.assertEqual(upload_to_catbox(b"jpeg-bytes", "cover.jpg"), "https://files.catbox.moe/abc123.jpg")

        args, kwargs = mock_post.call_args
        self.assertEqual(args[0], "https://catbox.moe/user/api.php")
        self.assertEqual(kwargs["data"], {"reqtype": "fileupload"})
        self.assertEqual(kwargs["files"]["fileToUpload"], ("cover.jpg", b"jpeg-bytes", "image/jpeg"))

    @patch("commons.functions.requests.post")
    def test_raises_its_own_error(self, mock_post: MagicMock) -> None:
        mock_post.return_value = MagicMock(status_code=412, text="Anon Uploads are temporarily paused due to abuse!")

        with self.assertRaisesMessage(CatboxUploadError, "HTTP 412"):
            upload_to_catbox(b"jpeg-bytes", "cover.jpg")


@patch("commons.functions.IMAGE_HOST_PROVIDERS_AVAILABLE", ("litterbox", "catbox", "backup"))
class TestUploadToPublicImageHost(TestCase):
    """The chain is exercised with ``backup``, a stand-in second provider."""

    def test_litterbox_error_is_an_image_host_error(self) -> None:
        """Backward compatibility: callers catching LitterboxUploadError keep working."""
        self.assertTrue(issubclass(LitterboxUploadError, ImageHostUploadError))

    @patch("commons.functions.upload_to_backup", create=True)
    @patch("commons.functions.upload_to_litterbox", return_value="https://litter.catbox.moe/ok.jpg")
    def test_first_provider_success_skips_rest(self, mock_litterbox: MagicMock, mock_backup: MagicMock) -> None:
        url = upload_to_public_image_host(b"jpeg", "cover.jpg", providers=("litterbox", "backup"))

        self.assertEqual(url, "https://litter.catbox.moe/ok.jpg")
        mock_litterbox.assert_called_once_with(b"jpeg", "cover.jpg")
        mock_backup.assert_not_called()

    @patch("commons.functions.upload_to_backup", create=True, return_value="https://backup.example/ok.jpg")
    @patch("commons.functions.upload_to_litterbox", side_effect=LitterboxUploadError("HTTP 500"))
    def test_falls_back_and_logs_warning(self, mock_litterbox: MagicMock, mock_backup: MagicMock) -> None:
        with self.assertLogs("commons.functions", level="WARNING") as logs:
            url = upload_to_public_image_host(b"jpeg", "cover.jpg", providers=("litterbox", "backup"))

        self.assertEqual(url, "https://backup.example/ok.jpg")
        mock_litterbox.assert_called_once()
        mock_backup.assert_called_once_with(b"jpeg", "cover.jpg")
        self.assertEqual(len(logs.records), 1)
        self.assertIn("litterbox", logs.output[0])
        self.assertIn("HTTP 500", logs.output[0])

    @patch("commons.functions.upload_to_backup", create=True, side_effect=ImageHostUploadError("HTTP 503"))
    @patch("commons.functions.upload_to_litterbox", side_effect=LitterboxUploadError("HTTP 412"))
    def test_all_providers_fail_raises_aggregate_error(self, mock_litterbox: MagicMock, mock_backup: MagicMock) -> None:
        with self.assertRaises(ImageHostUploadError) as cm:
            upload_to_public_image_host(b"jpeg", "cover.jpg", providers=("litterbox", "backup"))

        message = str(cm.exception)
        self.assertIn("cover.jpg", message)
        self.assertIn("litterbox", message)
        self.assertIn("HTTP 412", message)
        self.assertIn("backup", message)
        self.assertIn("HTTP 503", message)
        self.assertIsInstance(cm.exception.__cause__, ImageHostUploadError)

    @patch("commons.functions.upload_to_backup", create=True, return_value="https://backup.example/ok.jpg")
    @patch("commons.functions.upload_to_litterbox", side_effect=LitterboxUploadError("HTTP 412"))
    def test_each_provider_is_tried_once_per_call(self, mock_litterbox: MagicMock, mock_backup: MagicMock) -> None:
        upload_to_public_image_host(b"jpeg", "cover.jpg", providers=("litterbox", "backup"))

        self.assertEqual(mock_litterbox.call_count, 1)
        self.assertEqual(mock_backup.call_count, 1)

    def test_unknown_provider_name_is_a_configuration_error(self) -> None:
        with self.assertRaises(ValueError) as cm:
            upload_to_public_image_host(b"jpeg", "cover.jpg", providers=("litterbox", "imgur"))

        self.assertIn("imgur", str(cm.exception))

    def test_empty_provider_list_is_a_configuration_error(self) -> None:
        with self.assertRaises(ValueError):
            upload_to_public_image_host(b"jpeg", "cover.jpg", providers=())

    @override_settings(IMAGE_HOST_PROVIDERS=("backup",))
    @patch("commons.functions.upload_to_backup", create=True, return_value="https://backup.example/ok.jpg")
    @patch("commons.functions.upload_to_litterbox")
    def test_default_providers_come_from_settings(self, mock_litterbox: MagicMock, mock_backup: MagicMock) -> None:
        url = upload_to_public_image_host(b"jpeg", "cover.jpg")

        self.assertEqual(url, "https://backup.example/ok.jpg")
        mock_litterbox.assert_not_called()

    def test_default_setting_has_catbox_as_backup(self) -> None:
        """Litterbox alone failed four of five weekly posts (#157)."""
        self.assertEqual(settings.IMAGE_HOST_PROVIDERS, ("litterbox", "catbox"))

    @patch("commons.functions.upload_to_backup", create=True, return_value="https://backup.example/ok.jpg")
    @patch("commons.functions.requests.post")
    def test_regression_2026_04_13_anon_uploads_paused(self, mock_post: MagicMock, mock_backup: MagicMock) -> None:
        """Regression for the 2026-04-13 incident: the primary host answers 412, the fallback serves the URL."""
        mock_post.return_value = MagicMock(status_code=412, text="Anon Uploads are temporarily paused due to abuse!")

        url = upload_to_public_image_host(b"jpeg", "cover.jpg", providers=("litterbox", "backup"))

        self.assertEqual(url, "https://backup.example/ok.jpg")
        mock_post.assert_called_once()
        mock_backup.assert_called_once()

    @patch("commons.functions.requests.post")
    def test_regression_157_litterbox_412_uses_catbox(self, mock_post: MagicMock) -> None:
        """Regression for the 2026-12-21 run: litterbox answered 412 and there was no second host."""
        mock_post.side_effect = [
            MagicMock(status_code=412, text="No file!"),
            MagicMock(status_code=200, text="https://files.catbox.moe/ok.jpg"),
        ]

        self.assertEqual(upload_to_public_image_host(b"jpeg", "cover.jpg"), "https://files.catbox.moe/ok.jpg")

    @patch("commons.functions.time.sleep", MagicMock())
    @patch("commons.functions.requests.post")
    def test_total_failure_raises_clearly_with_default_providers(self, mock_post: MagicMock) -> None:
        mock_post.return_value = MagicMock(status_code=500, text="Internal Server Error")

        with self.assertRaises(ImageHostUploadError) as cm:
            upload_to_public_image_host(b"jpeg", "cover.jpg")

        self.assertIn("all image hosts failed for 'cover.jpg'", str(cm.exception))
        self.assertIn("HTTP 500", str(cm.exception))
