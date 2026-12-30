"""Execute migration bookkeeping without touching printer state."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"


@unittest.skipUnless(Path(BASH).exists(), "bash required")
class DependencyCompletionTests(unittest.TestCase):
    def test_moonraker_setup_and_repeat_upgrade_only_record_verified_source(self):
        for menu in ("install_all.sh", "install_no_carto.sh"):
            source = (ROOT / "installer/menus" / menu).read_text()
            self.assertIn("moonraker|better-init|fluidd|", source)
        script = r'''
. "$UPDATE_SCRIPT"
. "$INSTALLER_DIR/installer/migrations/catalog.sh"
warn() { return 0; }
migration_component_installed() { [ "$1" = moonraker-source ] && [ "$VERIFIED" = yes ]; }
migration_component_present() { [ "$1" = moonraker-source ]; }
VERIFIED=no
migration_mark_fresh_setup_component_current moonraker && exit 1
[ ! -e "$MIGRATION_COMPLETED" ] || exit 2
echo moonraker-maintained-fork-v1 > "$MIGRATION_COMPLETED"
migration_pending_components
VERIFIED=yes
migration_mark_fresh_setup_component_current moonraker || exit 3
migration_mark_component_current moonraker-source || exit 4
migration_pending_components
cat "$MIGRATION_COMPLETED"
'''
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [BASH, "-c", script], capture_output=True, text=True,
                env=dict(os.environ, INSTALLER_DIR=ROOT.as_posix(),
                         UPDATE_SCRIPT=(ROOT / "installer/menus/update.sh").as_posix(),
                         MIGRATION_STATE_DIR=Path(directory).as_posix()),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), [
                "moonraker-source", "moonraker-maintained-fork-v1",
                "moonraker-dashboard-subscriptions-v1", "moonraker-metadata-queue-v1"
            ])

    def test_queue_upgrade_requires_successful_restart_and_verified_source(self):
        script = r'''
. "$INSTALLER_DIR/installer/menus/update.sh"
. "$INSTALLER_DIR/installer/migrations/catalog.sh"
warn() { echo "$*" >&2; }
c_green() { echo "$*"; }
migration_require_idle() { return 0; }
migration_component_present() { [ "$1" = moonraker-source ] && [ "$managed" = yes ]; }
python3() {
    [ "$1" = "$INSTALLER_DIR/features/moonraker/source.py" ] || return 1
    case "$3" in
        --migrate) echo migrate >> "$calls"; return 0 ;;
        --check) [ "$verified" = yes ] ;;
        *) return 1 ;;
    esac
}
restart_moonraker_and_wait() { echo restart >> "$calls"; [ "$restart" = yes ]; }
calls="$MIGRATION_STATE_DIR/calls"
plan="$MIGRATION_STATE_DIR/plan"
id=moonraker-metadata-queue-v1
migration_catalog | awk -F'|' -v id="$id" '$1 != id {print $1}' > "$MIGRATION_COMPLETED"
managed=no verified=no restart=no
[ -z "$(migration_pending_components)" ] || exit 1
managed=yes
migration_pending_components > "$plan"
[ "$(cat "$plan")" = moonraker-source ] || exit 2
migration_apply_components "$plan" && exit 3
migration_is_complete "$id" && exit 4
restart=yes
migration_apply_components "$plan" && exit 5
migration_is_complete "$id" && exit 6
verified=yes
[ "$(migration_pending_components)" = moonraker-source ] || exit 7
migration_apply_components "$plan" || exit 8
migration_is_complete "$id" || exit 9
[ -z "$(migration_pending_components)" ] || exit 10
'''
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [BASH, "-c", script], capture_output=True, text=True, timeout=30,
                env=dict(os.environ, INSTALLER_DIR=ROOT.as_posix(),
                         MIGRATION_STATE_DIR=Path(directory).as_posix()),
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((Path(directory) / "calls").read_text().splitlines(),
                             ["migrate", "restart"] * 3)

    def test_verified_moonraker_fork_needs_no_receipt_but_future_updates_remain(self):
        for verified in (0, 1):
            with self.subTest(verified=verified), tempfile.TemporaryDirectory() as directory:
                script = '''
. "$UPDATE_SCRIPT"
migration_catalog() {
    printf '%s\\n' 'moonraker-maintained-fork-v1|moonraker-source|check|fork' 'future-moonraker|moonraker-source|check|future'
}
migration_component_applicable() { return 0; }
migration_component_installed() {
    [ "$1" = moonraker-source ] && return "$VERIFY_RESULT"
    return 1
}
migration_pending_entries
'''
                result = subprocess.run(
                    [BASH, '-c', script], capture_output=True, text=True,
                    env=dict(os.environ,
                             UPDATE_SCRIPT=(ROOT / 'installer/menus/update.sh').as_posix(),
                             MIGRATION_STATE_DIR=Path(directory).as_posix(),
                             VERIFY_RESULT=str(verified)),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('future-moonraker|', result.stdout)
                self.assertEqual('moonraker-maintained-fork-v1|' in result.stdout,
                                 verified == 1)
                self.assertFalse((Path(directory) / 'completed-migrations').exists())

    def test_verified_legacy_usb_receipts_are_filtered_but_future_updates_remain(self):
        for result in (0,1):
            with self.subTest(result=result), tempfile.TemporaryDirectory() as directory:
                script='''
. "$UPDATE_SCRIPT"
migration_catalog() {
    printf '%s\\n' 'nozzle-usb-cartographer-protection-v1|nozzle-usb-cartographer|check|old' 'nozzle-usb-cartographer-boot-dependencies-v2|nozzle-usb-cartographer|check|old' 'future-usb|nozzle-usb-cartographer|check|new'
}
migration_component_applicable() { return 0; }
python3() { return "$VERIFY_RESULT"; }
migration_pending_entries
'''
                run=subprocess.run([BASH,'-c',script],capture_output=True,text=True,
                    env=dict(os.environ,UPDATE_SCRIPT=(ROOT/'installer/menus/update.sh').as_posix(),INSTALLER_DIR=ROOT.as_posix(),
                             MIGRATION_STATE_DIR=Path(directory).as_posix(),VERIFY_RESULT=str(result)))
                self.assertEqual(run.returncode,0,run.stderr)
                self.assertIn('future-usb|',run.stdout)
                self.assertEqual('nozzle-usb-cartographer-protection-v1|' in run.stdout,result==1)
                self.assertEqual('nozzle-usb-cartographer-boot-dependencies-v2|' in run.stdout,result==1)
                self.assertFalse((Path(directory)/'completed-migrations').exists())

    def test_fresh_setup_completes_fluidd_cache_migration_before_marking(self):
        for failed_step in ("", "reset", "restart", "verify", "mark"):
            with self.subTest(failed_step=failed_step):
                script = '''
. "$UPDATE_SCRIPT"
migration_reset_fluidd_update_cache() { echo reset; [ "$FAILED_STEP" != reset ]; }
migration_restart_moonraker() { echo restart; [ "$FAILED_STEP" != restart ]; }
migration_reconcile_fluidd_layout() { echo verify; [ "$FAILED_STEP" != verify ]; }
migration_mark_component_current() { echo mark; [ "$FAILED_STEP" != mark ]; }
migration_mark_fresh_setup_component_current fluidd
'''
                result = subprocess.run(
                    [BASH, "-c", script], capture_output=True, text=True,
                    env=dict(os.environ,
                             UPDATE_SCRIPT=(ROOT / "installer/menus/update.sh").as_posix(),
                             FAILED_STEP=failed_step),
                )
                events = result.stdout.splitlines()
                expected = ["reset", "restart", "verify", "mark"]
                if failed_step:
                    expected = expected[: expected.index(failed_step) + 1]
                self.assertEqual(events, expected)
                self.assertEqual(result.returncode == 0, not failed_step)

    def test_both_full_setup_flows_track_fluidd_completion(self):
        for menu in ("install_all.sh", "install_no_carto.sh"):
            with self.subTest(menu=menu):
                source = (ROOT / "installer/menus" / menu).read_text()
                self.assertRegex(source, r"better-init\|fluidd\|screws_tilt_adjust")
                self.assertIn('migration_mark_fresh_setup_component_current "$name"', source)

    def test_untracked_component_completion_is_a_clean_noop(self):
        script = '''
. "$UPDATE_SCRIPT"
migration_catalog() { echo 'tracked|cartographer|is_cartographer|test'; }
migration_component_installed() { return 1; }
warn() { printf '%s\\n' "$*" >&2; }
migration_mark_component_current entware
'''
        result = subprocess.run(
            [BASH, "-c", script],
            capture_output=True,
            text=True,
            env=dict(
                os.environ,
                UPDATE_SCRIPT=(ROOT / "installer/menus/update.sh").as_posix(),
            ),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")

    def test_memory_diagnostics_completion_requires_all_installed_files(self):
        for missing in (None, "config", "module", "include"):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory(
                prefix="k2-memory-verification-"
            ) as directory:
                base = Path(directory)
                custom = base / "config/custom"
                extras = base / "klipper/klippy/extras"
                custom.mkdir(parents=True)
                extras.mkdir(parents=True)
                if missing != "config":
                    (custom / "memory_diagnostics.cfg").touch()
                if missing != "module":
                    (extras / "memory_diagnostics.py").touch()
                (custom / "main.cfg").write_text(
                    "" if missing == "include" else "[include memory_diagnostics.cfg]\n"
                )
                env = dict(
                    os.environ,
                    UPDATE_SCRIPT=(ROOT / "installer/menus/update.sh").as_posix(),
                    DETECT_SCRIPT=(ROOT / "installer/detect/features.sh").as_posix(),
                    PRINTER_CFG_DIR=(base / "config").as_posix(),
                    KLIPPER_DIR=(base / "klipper").as_posix(),
                    MIGRATION_STATE_DIR=(base / "state").as_posix(),
                )
                result = subprocess.run([BASH, "-c", '''
. "$DETECT_SCRIPT"
. "$UPDATE_SCRIPT"
migration_catalog() { echo 'memory-test|memory-diagnostics|is_memory_diagnostics|test'; }
warn() { printf '%s\\n' "$*" >&2; }
migration_mark_component_current memory-diagnostics
'''], env=env, capture_output=True, text=True)
                state = base / "state/completed-migrations"
                if missing is None:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(state.read_text().strip(), "memory-test")
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(state.exists())

    def test_memory_diagnostics_verification_uses_detector(self):
        for installed in (0, 1):
            with self.subTest(installed=installed):
                script = '''
. "$UPDATE_SCRIPT"
is_memory_diagnostics() { return "$DETECTOR_RESULT"; }
migration_component_installed memory-diagnostics
'''
                result = subprocess.run(
                    [BASH, "-c", script], capture_output=True, text=True,
                    env=dict(os.environ,
                             UPDATE_SCRIPT=(ROOT / "installer/menus/update.sh").as_posix(),
                             DETECTOR_RESULT=str(installed)),
                )
                self.assertEqual(result.returncode, installed, result.stderr)

    def test_menu_callers_report_failed_verification(self):
        for menu in ("features.sh", "extras.sh"):
            with self.subTest(menu=menu):
                source = (ROOT / "installer/menus" / menu).read_text()
                start = source.index('        if command -v migration_mark_component_current',
                                     source.index('info "running'))
                end = source.index('\n    else', start)
                block = source[start:end]
                script = '''
name=cartographer
warn() { printf '%s\\n' "$*"; }
migration_mark_component_current() { return 1; }
''' + block
                result = subprocess.run([BASH, "-c", script], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("update verification is incomplete", result.stdout)
                self.assertIn("pending actions", result.stdout)

    def run_mark(self, failed="", parent="cartographer"):
        with tempfile.TemporaryDirectory(prefix="k2-migration-test-") as directory:
            env = os.environ.copy()
            env.update(MIGRATION_STATE_DIR=Path(directory).as_posix(),
                       UPDATE_SCRIPT=(ROOT / "installer/menus/update.sh").as_posix(),
                       FAILED_COMPONENT=failed, PARENT_COMPONENT=parent)
            script = '''
. "$UPDATE_SCRIPT"
migration_catalog() {
    printf '%s\\n' 'carto|cartographer|check|reason' 'save|save-config-restart|check|reason' 'guard|virtual-sdcard-guard|check|reason' 'macro|macros|check|reason'
}
migration_component_installed() { [ "$1" != "$FAILED_COMPONENT" ]; }
warn() { printf '%s\\n' "$*" >&2; }
migration_mark_component_current "$PARENT_COMPONENT"
'''
            result = subprocess.run([BASH, "-c", script], env=env, capture_output=True, text=True)
            state = Path(directory) / "completed-migrations"
            completed = state.read_text().splitlines() if state.exists() else []
            return result, completed

    def test_cartographer_records_verified_dependencies(self):
        result, completed = self.run_mark()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(completed), {"carto", "save", "guard"})

    def test_missing_dependency_stays_pending(self):
        for name, missing in (("save-config-restart", "save"), ("virtual-sdcard-guard", "guard")):
            with self.subTest(name=name):
                result, completed = self.run_mark(failed=name)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("carto", completed)
                self.assertNotIn(missing, completed)
                self.assertIn("still appears incomplete", result.stderr)

    def test_failed_parent_does_not_acknowledge_dependencies(self):
        result, completed = self.run_mark(failed="cartographer")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(completed, [])

    def test_unrelated_component_does_not_acknowledge_dependencies(self):
        result, completed = self.run_mark(parent="macros")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(completed, ["macro"])


if __name__ == "__main__":
    unittest.main()
