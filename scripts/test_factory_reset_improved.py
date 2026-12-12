import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("factory-reset-improved.sh")
COUNTER = Path("creality/userdata/config/user_data_not_deleted.json")


class FactoryResetImprovedTests(unittest.TestCase):
    def setUp(self):
        self.shell = shutil.which("bash") or shutil.which("sh")
        if self.shell is None:
            git_for_windows_shell = Path(r"C:\Program Files\Git\bin\bash.exe")
            if git_for_windows_shell.is_file():
                self.shell = str(git_for_windows_shell)
        if self.shell is None:
            self.skipTest("sh is required")
        self.env = os.environ.copy()
        shell_tools = Path(self.shell).parent.parent / "usr" / "bin"
        if shell_tools.is_dir():
            self.env["PATH"] = f"{shell_tools}{os.pathsep}{self.env.get('PATH', '')}"

    def _fixture_script(self, root: Path, fail_name: str = "") -> Path:
        script = SCRIPT.read_text(encoding="utf-8")
        shell_root = root.as_posix()
        # Redirect the update tracker too. No test should touch a real UDISK.
        script = script.replace("UDISK_ROOT=/mnt/UDISK", f"UDISK_ROOT={shlex.quote(shell_root)}", 1)
        script = script.replace("/mnt/UDISK", '"$UDISK_ROOT"')
        script = 'sync() { :; }\n' + script
        if fail_name:
            script = script.replace(
                '    rm -rf -- "$1"',
                '    case "$1" in\n'
                f'        */{fail_name}) return 1 ;;\n'
                '    esac\n'
                '    rm -rf -- "$1"',
                1,
            )
        script = script.replace(
            'if ! echo "all" | /usr/bin/nc -U /var/run/wipe.sock; then',
            'if ! touch "$UDISK_ROOT/reset-requested"; then',
            1,
        )
        self.assertNotIn("/var/run/wipe.sock", script)
        self.assertIn(f"UDISK_ROOT={shlex.quote(shell_root)}", script)
        self.assertIn("reset-requested", script)
        fixture = root.parent / "factory-reset-improved-fixture.sh"
        fixture.write_bytes(script.encode("utf-8"))
        return fixture

    def _run(self, fixture: Path, mode: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [self.shell, str(fixture), mode],
            text=True,
            capture_output=True,
            check=False,
            env=self.env,
        )

    def test_dry_run_previews_counter_protection_without_writing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "UDISK"
            for name in ("root", "bin", "creality", "printer_data"):
                (root / name).mkdir(parents=True)
            (root / "creality/userdata/log").mkdir(parents=True)
            (root / "creality/userdata/log/app-server.log").write_text("active")
            (root / COUNTER).parent.mkdir()
            (root / COUNTER).write_bytes(b"encoded-stats")
            fixture = self._fixture_script(root)

            result = self._run(fixture, "--dry-run")

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"KEEP:   {(root / COUNTER).as_posix()}", result.stdout)
            self.assertIn("BACKUP:", result.stdout)
            self.assertIn(f"REMOVE: {root.as_posix()}/creality/userdata/log", result.stdout)
            self.assertIn(f"REMOVE: {root.as_posix()}/printer_data", result.stdout)
            self.assertEqual((root / COUNTER).read_bytes(), b"encoded-stats")
            self.assertEqual(list((root / "root").iterdir()), [])
            self.assertTrue((root / "creality/userdata/log/app-server.log").is_file())
            self.assertFalse((root / "reset-requested").exists())

    def test_run_preserves_only_live_counter_in_creality_and_verifies_backup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "UDISK"
            for name in ("root", "bin", "creality", "printer_data", "ai_image"):
                (root / name).mkdir(parents=True)
            (root / "creality/userdata/log").mkdir(parents=True)
            (root / "creality/userdata/log/web-server.log").write_text("active")
            counter = root / COUNTER
            counter.parent.mkdir()
            saved = b"encoded-stats-without-newline="
            counter.write_bytes(saved)
            for name in ("creality/.stale", "creality/userdata/..hidden",
                         "creality/userdata/config/user_data_not_deleted.json.old"):
                (root / name).write_text("remove")
            tracker = root / "root/.k2-improvements/installer-state/updater"
            tracker.mkdir(parents=True)
            fixture = self._fixture_script(root)

            result = self._run(fixture, "--run")

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(counter.read_bytes(), saved)
            self.assertEqual(
                [f for f in (root / "creality").rglob("*") if f.is_file()], [counter]
            )
            backups = list((root / "root").glob("k2-print-hours.*/user_data_not_deleted.json"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes(), saved)
            self.assertFalse(tracker.exists())
            self.assertTrue((root / "root").is_dir())
            self.assertTrue((root / "bin").is_dir())
            self.assertFalse((root / "printer_data").exists())
            self.assertFalse((root / "ai_image").exists())
            self.assertTrue((root / "reset-requested").exists())

    def test_missing_counter_warns_and_allows_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "UDISK"
            (root / "creality/userdata/log").mkdir(parents=True)
            result = self._run(self._fixture_script(root), "--run")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("no print counter", result.stderr)
            self.assertFalse((root / "creality/userdata/log").exists())
            self.assertFalse((root / COUNTER).exists())
            self.assertTrue((root / "reset-requested").exists())

    def test_failed_backup_stops_before_cleanup_or_reset(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "UDISK"
            (root / COUNTER).parent.mkdir(parents=True)
            (root / COUNTER).write_bytes(b"original")
            (root / "root").mkdir()
            (root / "printer_data").mkdir()
            fixture = self._fixture_script(root)
            fixture.write_bytes(b'cp() { echo corrupt > "$2"; }\n' + fixture.read_bytes())
            result = self._run(fixture, "--run")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("could not verify", result.stderr)
            self.assertEqual((root / COUNTER).read_bytes(), b"original")
            self.assertTrue((root / "printer_data").is_dir())
            self.assertFalse((root / "reset-requested").exists())

    def test_redirected_config_stops_before_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "UDISK"
            outside = Path(temp) / "other-config"
            outside.mkdir()
            (outside / "settings").write_text("untouched")
            (root / COUNTER).parent.parent.mkdir(parents=True)
            (root / "printer_data").mkdir()
            # Git Bash can create a shell-visible link without Windows
            # developer mode. Confirm that the test shell sees a real link.
            subprocess.run(
                [self.shell, "-c", "ln -s ../../../other-config config && test -L config"],
                cwd=(root / COUNTER).parent.parent,
                env=dict(self.env, MSYS="winsymlinks:sys"),
                check=True,
            )
            result = self._run(self._fixture_script(root), "--run")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unsafe print counter path", result.stderr)
            self.assertTrue((outside / "settings").is_file())
            self.assertTrue((root / "printer_data").is_dir())
            self.assertFalse((root / "reset-requested").exists())

    def test_empty_counter_stops_before_deleting_data(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "UDISK"
            (root / COUNTER).parent.mkdir(parents=True)
            (root / COUNTER).touch()
            (root / "printer_data").mkdir()
            result = self._run(self._fixture_script(root), "--run")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("invalid print counter", result.stderr)
            self.assertTrue((root / "printer_data").is_dir())
            self.assertFalse((root / "reset-requested").exists())

    def test_counter_change_during_cleanup_keeps_backup_and_withholds_reset(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "UDISK"
            (root / COUNTER).parent.mkdir(parents=True)
            (root / COUNTER).write_bytes(b"original")
            (root / "root").mkdir()
            (root / "printer_data").mkdir()
            fixture = self._fixture_script(root)
            fixture.write_bytes(fixture.read_bytes().replace(
                b'remove_path() {', b'remove_path() {\n    echo changed > "$COUNTER"', 1
            ))
            result = self._run(fixture, "--run")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("print counter changed", result.stderr)
            backup, = (root / "root").glob("k2-print-hours.*/user_data_not_deleted.json")
            self.assertEqual(backup.read_bytes(), b"original")
            self.assertFalse((root / "reset-requested").exists())

    def test_delete_failure_falls_back_to_creality_reset(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "UDISK"
            for name in ("root", "bin", "creality", "printer_data", "stubborn"):
                (root / name).mkdir(parents=True)
            fixture = self._fixture_script(root, fail_name="stubborn")

            result = self._run(fixture, "--run")

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("IMPROVED CLEANUP INCOMPLETE", result.stderr)
            self.assertIn("Continuing with the confirmed Creality factory reset", result.stderr)
            self.assertIn("Begin factory reset", result.stdout)
            self.assertTrue((root / "stubborn").is_dir())
            self.assertFalse((root / "printer_data").exists())
            self.assertTrue((root / "reset-requested").exists())

    def test_creality_log_removal_failure_warns_and_still_requests_reset(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "UDISK"
            for name in ("root", "bin", "printer_data", "creality/userdata/log"):
                (root / name).mkdir(parents=True)
            log = root / "creality/userdata/log/app-server.log"
            log.write_text("active")
            (root / COUNTER).parent.mkdir()
            (root / COUNTER).write_bytes(b"original")
            fixture = self._fixture_script(root, fail_name="log")

            result = self._run(fixture, "--run")

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / COUNTER).read_bytes(), b"original")
            self.assertIn("IMPROVED CLEANUP INCOMPLETE", result.stderr)
            self.assertIn("Continuing with the confirmed Creality factory reset", result.stderr)
            self.assertTrue(log.is_file())
            self.assertTrue((root / "root").is_dir())
            self.assertTrue((root / "bin").is_dir())
            self.assertFalse((root / "printer_data").exists())
            self.assertTrue((root / "reset-requested").exists())


if __name__ == "__main__":
    unittest.main()
