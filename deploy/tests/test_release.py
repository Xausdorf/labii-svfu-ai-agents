import importlib.util
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import call, patch


spec = importlib.util.spec_from_file_location(
    "receiver", Path(__file__).resolve().parents[1] / "receive-release.py")
receiver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receiver)

SHA = "a" * 40
DIGEST = "b" * 64
BACKUP = call("start", "teaching-assistant-backup.service")
MIGRATE = call("start", "teaching-assistant-migrate.service")
RESTART = call("restart", "teaching-assistant.service")


def release_archive():
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as tar:
        for filename in sorted(receiver.REQUIRED):
            tar.addfile(tarfile.TarInfo(filename), io.BytesIO())
    archive.seek(0)
    return archive


class PublicationTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.builds = base / "builds"
        self.builds.mkdir()
        self.previous = base / "previous"
        self.previous.mkdir()
        self.live = base / "live"
        self.live.symlink_to(self.previous)
        self.candidate = base / "candidate"
        self.enterContext(patch.multiple(receiver, BASE=base, BUILDS=self.builds, LIVE=self.live))
        self.enterContext(patch.object(receiver.subprocess, "run", autospec=True))
        self.unit = self.enterContext(patch.object(receiver, "unit", autospec=True))
        self.health = self.enterContext(patch.object(receiver, "wait_for_app", autospec=True))

    def test_publish_retry_and_stale_run(self):
        receiver.publish(release_archive(), SHA, 2)
        active = self.live.resolve(strict=True)
        self.assertEqual(active.parent, self.builds)
        self.assertTrue((active / "teaching_assistant/static/dist/index.html").is_file())
        self.assertFalse(self.candidate.is_symlink())
        self.assertEqual(self.unit.call_args_list, [BACKUP, MIGRATE, RESTART])

        self.unit.reset_mock()
        self.health.reset_mock()
        receiver.publish(release_archive(), SHA, 2)
        receiver.publish(release_archive(), "c" * 40, 1)
        self.unit.assert_not_called()
        self.health.assert_called_once_with()
        self.assertEqual(list(self.builds.iterdir()), [active])
        self.assertEqual(self.live.resolve(), active)

    def test_failed_health_check_restarts_and_verifies_previous_release(self):
        checked = []

        def check():
            checked.append(self.live.resolve(strict=True))
            if len(checked) == 1:
                raise RuntimeError("new version unhealthy")

        self.health.side_effect = check
        with self.assertRaisesRegex(RuntimeError, "new version unhealthy"):
            receiver.publish(release_archive(), SHA, 2)
        self.assertEqual(self.unit.call_args_list, [BACKUP, MIGRATE, RESTART, RESTART])
        self.assertEqual(len(checked), 2)
        self.assertEqual(checked[0].parent, self.builds)
        self.assertEqual(checked[1], self.previous)
        self.assertEqual(self.live.resolve(), self.previous)
        self.assertEqual(list(self.builds.iterdir()), [])

    def test_failed_migration_preserves_live_release(self):
        def run_unit(action, name):
            if name == "teaching-assistant-migrate.service":
                self.assertTrue((self.candidate / "deploy/grants.sql").is_file())
                self.assertEqual(self.live.resolve(), self.previous)
                raise RuntimeError("migration failed")

        self.unit.side_effect = run_unit
        with self.assertRaisesRegex(RuntimeError, "migration failed"):
            receiver.publish(release_archive(), SHA, 2)
        self.assertEqual(self.unit.call_args_list, [BACKUP, MIGRATE])
        self.health.assert_not_called()
        self.assertEqual(self.live.resolve(), self.previous)
        self.assertFalse(self.candidate.is_symlink())
        self.assertEqual(list(self.builds.iterdir()), [])


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.claims = {
            "run_number": "4", "repository_id": "1474576373", "repository": "Xausdorf/labii-svfu-ai-agents",
            "ref": "refs/heads/main", "event_name": "workflow_run",
            "workflow_ref": "Xausdorf/labii-svfu-ai-agents/.github/workflows/deploy.yml@refs/heads/main",
            "sha": SHA, "workflow_sha": SHA,
        }
        self.jwks = self.enterContext(patch.object(receiver.jwt, "PyJWKClient", autospec=True))
        self.verify = self.enterContext(patch.object(receiver.jwt, "decode", return_value=self.claims))

    def test_identity_binds_archive_and_revision_to_github_verification(self):
        self.assertEqual(receiver.authorize(SHA, DIGEST, io.BytesIO(b"fixture\n")), 4)
        self.jwks.assert_called_once_with("https://token.actions.githubusercontent.com/.well-known/jwks")
        get_key = self.jwks.return_value.get_signing_key_from_jwt
        get_key.assert_called_once_with("fixture")
        self.verify.assert_called_once_with(
            "fixture", get_key.return_value.key, algorithms=["RS256"],
            issuer="https://token.actions.githubusercontent.com",
            audience=f"https://assistant.dimkolya.ru/deploy/{SHA}/{DIGEST}",
            options={"require": ["exp", "iat", "nbf", "run_number"]})

    def test_claims_from_another_context_are_rejected(self):
        for field in ("repository_id", "repository", "ref", "event_name", "workflow_ref", "workflow_sha", "sha"):
            with self.subTest(field=field):
                self.verify.return_value = {**self.claims, field: "other"}
                with self.assertRaisesRegex(ValueError, "Unexpected GitHub workflow or revision"):
                    receiver.authorize(SHA, DIGEST, io.BytesIO(b"fixture\n"))

    def test_verification_failure_rejects_release(self):
        self.verify.side_effect = receiver.jwt.InvalidTokenError("bad signature")
        with self.assertRaises(receiver.jwt.InvalidTokenError):
            receiver.authorize(SHA, DIGEST, io.BytesIO(b"fixture\n"))
