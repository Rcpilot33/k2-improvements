"""Disposable local Git repositories: no network or printer access."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("moonraker_source", Path(__file__).with_name("source.py"))
source = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(source)
META = '''BASE_CONFIG: dict = {"moonraker": {
    "origin": "https://github.com/Rcpilot33/moonraker.git",
    "primary_branch": "k2", "channel": "dev"}}
'''


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="k2-moonraker-test-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.repo = self.base / "installed"
        self.remote = self.base / "fork"
        self.backups = self.base / "recovery"
        hooks = self.base / "empty-hooks"
        hooks.mkdir()
        for repo in (self.repo, self.remote):
            subprocess.run(["git", "-c", f"core.hooksPath={hooks.as_posix()}",
                            "init", "-b", "k2", str(repo)], check=True, capture_output=True)
            source.git(repo, "config", "core.hooksPath", hooks.as_posix())
            source.git(repo, "config", "user.name", "K2 source test")
            source.git(repo, "config", "user.email", "test@example.invalid")
        self.common = Path("moonraker/components/update_manager/common.py")
        self.write_commit(self.repo, self.common, META.replace("Rcpilot33", "arksine"))
        self.original = source.git(self.repo, "rev-parse", "HEAD")
        source.git(self.remote, "fetch", str(self.repo), "k2")
        source.git(self.remote, "reset", "--hard", "FETCH_HEAD")
        self.write_commit(self.remote, self.common, META)
        self.module = Path("moonraker/components/klippy_connection.py")
        self.write_commit(self.remote, self.module, "K2_SUBSCRIPTION_VERSION = 1\n")
        self.queue = Path("moonraker/components/file_manager/file_manager.py")
        self.write_commit(self.remote, self.queue, "K2_METADATA_QUEUE_VERSION = 1\n")
        source.git(self.repo, "remote", "add", "origin", "https://github.com/Jacob10383/moonraker.git")
        original_git = source.git

        def offline_git(repo, *args):
            args = tuple(str(self.remote) if x == source.ORIGIN else x for x in args) if args[0] == "fetch" else args
            return original_git(repo, *args)
        self.mock = patch.object(source, "git", side_effect=offline_git)
        self.mock.start()
        self.addCleanup(self.mock.stop)

    def write_commit(self, repo, path, content):
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        source.git(repo, "add", str(path))
        source.git(repo, "commit", "-m", "Test fixture")

    def migrate(self):
        source.select_source(self.repo, self.backups, migrate=True)

    def assert_untouched(self):
        self.assertEqual(source.git(self.repo, "rev-parse", "HEAD"), self.original)
        self.assertIn("Jacob10383", source.git(self.repo, "remote", "get-url", "origin"))

    def fresh_clone(self):
        fresh = self.base / "fresh"
        run = subprocess.run

        def local_clone(args, **kwargs):
            if args[:2] == ["git", "clone"]:
                self.assertEqual(args[-2], source.ORIGIN)
                args = ["git", "-c", f"url.{self.remote.as_posix()}.insteadOf={source.ORIGIN}",
                        *args[1:]]
            return run(args, **kwargs)

        with patch.object(subprocess, "run", side_effect=local_clone):
            source.select_source(fresh, self.backups)
        return fresh

    def test_fresh_clone_verifies_both_updates_without_backup(self):
        fresh = self.fresh_clone()
        self.assertTrue(source.current(fresh))
        self.assertFalse(self.backups.exists())

    def test_fresh_clone_rejects_old_queue_and_can_retry(self):
        self.write_commit(self.remote, self.queue, "# K2_METADATA_QUEUE_VERSION = 1\n")
        with self.assertRaisesRegex(RuntimeError, "metadata queue update"):
            self.fresh_clone()
        fresh = self.base / "fresh"
        self.assertFalse(source.current(fresh))
        self.write_commit(self.remote, self.queue, "K2_METADATA_QUEUE_VERSION = 1\n")
        source.select_source(fresh, self.backups)
        self.assertTrue(source.current(fresh))

    def test_existing_fork_needs_subscription_build_and_retry_is_safe(self):
        self.check_update_retry(self.module, "K2_SUBSCRIPTION_VERSION", "subscription update")

    def test_subscription_build_needs_queue_fix_and_retry_is_safe(self):
        self.check_update_retry(self.queue, "K2_METADATA_QUEUE_VERSION", "metadata queue update")

    def check_update_retry(self, module, marker, message):
        self.write_commit(self.remote, module, "# original handler\n")
        source.git(self.repo, "fetch", str(self.remote), "k2")
        source.git(self.repo, "merge", "--ff-only", "FETCH_HEAD")
        source.git(self.repo, "remote", "set-url", "origin", source.ORIGIN)
        source.git(self.repo, "update-ref", "refs/remotes/origin/k2", "HEAD")
        source.git(self.repo, "branch", "--set-upstream-to=origin/k2", "k2")
        old_head = source.git(self.repo, "rev-parse", "HEAD")
        self.assertFalse(source.current(self.repo))
        self.write_commit(self.remote, module, f"{marker} = True\n")
        with self.assertRaisesRegex(RuntimeError, message):
            self.migrate()
        self.assertEqual(source.git(self.repo, "rev-parse", "HEAD"), old_head)
        self.assertFalse(self.backups.exists())
        self.write_commit(self.remote, module, f"{marker} = 1\n")
        self.migrate()
        self.assertTrue(source.current(self.repo))
        self.migrate()
        self.assertTrue(source.current(self.repo))

    def test_migrates_fast_forward_and_preserves_external_configuration(self):
        config = self.base / "moonraker.conf"
        config.write_bytes(b"[server]\n# keep my configuration\n")
        self.migrate()
        self.assertTrue(source.current(self.repo))
        self.assertEqual(config.read_bytes(), b"[server]\n# keep my configuration\n")
        self.assertEqual(len(list(self.backups.glob("*/receipt.json"))), 1)
        self.migrate()
        self.assertTrue(source.current(self.repo))

    def test_dirty_checkout_refused(self):
        (self.repo / self.common).write_text("local edit")
        with self.assertRaisesRegex(RuntimeError, "local changes"):
            self.migrate()
        self.assert_untouched()

    def test_untracked_files_refused(self):
        (self.repo / "custom.py").write_text("keep")
        with self.assertRaisesRegex(RuntimeError, "untracked"):
            self.migrate()
        self.assert_untouched()

    def test_unknown_origin_refused(self):
        source.git(self.repo, "remote", "set-url", "origin", "https://example.invalid/moonraker")
        with self.assertRaisesRegex(RuntimeError, "Unrecognized"):
            self.migrate()
        self.assertEqual(source.git(self.repo, "rev-parse", "HEAD"), self.original)

    def test_wrong_branch_refused(self):
        source.git(self.repo, "checkout", "-b", "master")
        with self.assertRaisesRegex(RuntimeError, "not on k2"):
            self.migrate()
        self.assert_untouched()

    def test_diverged_checkout_refused(self):
        self.write_commit(self.repo, Path("custom.py"), "local commit")
        head = source.git(self.repo, "rev-parse", "HEAD")
        with self.assertRaises(subprocess.CalledProcessError):
            self.migrate()
        self.assertEqual(source.git(self.repo, "rev-parse", "HEAD"), head)
        self.assertIn("Jacob10383", source.git(self.repo, "remote", "get-url", "origin"))

    def test_unpublished_metadata_refused(self):
        self.write_commit(self.remote, self.common, META.replace("Rcpilot33", "arksine"))
        with self.assertRaisesRegex(RuntimeError, "publish"):
            self.migrate()
        self.assert_untouched()

    def test_dependency_upgrade_refused_in_migration(self):
        self.write_commit(self.remote, Path("scripts/moonraker-requirements.txt"), "new-dependency")
        with self.assertRaisesRegex(RuntimeError, "dependencies"):
            self.migrate()
        self.assert_untouched()

    def test_stock_install_not_migrated(self):
        with self.assertRaisesRegex(RuntimeError, "stock"):
            source.select_source(self.base / "stock", self.backups, migrate=True)

    def test_origin_validation_is_exact(self):
        self.assertTrue(source.known_origin("git@github.com:Rcpilot33/moonraker.git"))
        self.assertFalse(source.known_origin("https://example.com/Jacob10383/moonraker"))
        self.assertFalse(source.known_origin("https://github.com/Jacob10383/moonraker-other.git"))


if __name__ == "__main__":
    unittest.main()
