from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.signing import TimestampSigner
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from NEMO_online_training.models import Training, TrainingRecord, TrainingUser


class TrainingMediaSecurityTest(TestCase):
    def setUp(self):
        temporary_directory = TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.media_root = Path(temporary_directory.name) / "media"
        self.media_root.mkdir()
        (self.media_root.parent / "outside.txt").write_text("outside media")
        self.settings_override = override_settings(MEDIA_ROOT=str(self.media_root))
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

        protected_directory = self.media_root / "protected"
        protected_directory.mkdir()
        (protected_directory / "secret.txt").write_text("protected media")
        (self.media_root / "public.txt").write_text("public media")
        (self.media_root / "protectedness.txt").write_text("not protected")

        training = Training.objects.create(
            name="Media Security Training",
            completion_time_limit=120,
            enabled=True,
            default_due_date_days=30,
        )
        training_user = TrainingUser.objects.create(first_name="Public", last_name="User", email="public@example.com")
        self.record = TrainingRecord.objects.create(
            training=training,
            training_user=training_user,
            start=timezone.now(),
        )
        self.token = TimestampSigner().sign(str(self.record.pk))

    def media_url(self, file_path, token=None):
        return reverse("public_online_training_media", args=(token or self.token, file_path))

    @staticmethod
    def response_content(response):
        return b"".join(response.streaming_content) if response.streaming else response.content

    def test_denies_protected_media_for_valid_anonymous_training_link(self):
        protected_paths = (
            "protected/secret.txt",
            "./protected/secret.txt",
            "nested/../protected/secret.txt",
            "protected\\secret.txt",
        )

        for file_path in protected_paths:
            with self.subTest(file_path=file_path):
                response = self.client.get(self.media_url(file_path))
                self.assertEqual(response.status_code, 403)

        encoded_slash_url = self.media_url("protected/secret.txt").replace(
            "protected/secret.txt", "protected%2Fsecret.txt"
        )
        encoded_backslash_url = self.media_url("protected/secret.txt").replace(
            "protected/secret.txt", "protected%5Csecret.txt"
        )
        for url in (encoded_slash_url, encoded_backslash_url):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 403)

    def test_allows_public_media_and_names_that_only_share_the_protected_prefix(self):
        for file_path, expected_content in (
            ("public.txt", b"public media"),
            ("protectedness.txt", b"not protected"),
        ):
            with self.subTest(file_path=file_path):
                response = self.client.get(self.media_url(file_path))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(self.response_content(response), expected_content)

    @override_settings(DEBUG=False)
    def test_rejects_traversal_outside_media_root(self):
        response = self.client.get(self.media_url("../outside.txt"))
        self.assertIn(response.status_code, (400, 403, 404))
        self.assertNotIn(b"outside media", self.response_content(response))

    def test_returns_not_found_for_missing_media(self):
        response = self.client.get(self.media_url("missing.txt"))
        self.assertEqual(response.status_code, 404)

    def test_invalid_token_does_not_serve_media(self):
        response = self.client.get(self.media_url("protected/secret.txt", token="invalid-token"))
        self.assertNotContains(response, b"protected media")

    def test_completed_training_link_does_not_serve_media(self):
        self.record.status = TrainingRecord.TrainingStatus.COMPLETED
        self.record.end = timezone.now()
        self.record.save(update_fields=["status", "end"])

        response = self.client.get(self.media_url("protected/secret.txt"))
        self.assertNotContains(response, b"protected media")
