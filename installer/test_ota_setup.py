"""Exercise installer recovery against a preserved printer configuration."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"


@unittest.skipUnless(Path(BASH).is_file(), "requires Bash")
class PreservedSetupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.cfg = self.base / "printer_data/config"
        self.custom = self.cfg / "custom"
        self.custom.mkdir(parents=True)
        self.env = dict(os.environ, PRINTER_CFG_DIR=self.cfg.as_posix(),
                        KLIPPER_DIR=(self.base / "klipper").as_posix(),
                        TEST_PYTHON=Path(sys.executable).as_posix())

    def shell(self, script, stdin=""):
        return subprocess.run([BASH, "-c", script], cwd=ROOT, env=self.env,
                              input=stdin, capture_output=True, text=True, timeout=30)

    def test_delayed_moonraker_reports_progress_without_a_second_restart(self):
        common = (ROOT / "installer/lib/common.sh").read_text()
        fixture = self.base / "common.sh"
        fixture.write_bytes(common.replace("/etc/init.d/moonraker restart", "echo restarting").encode())
        result = self.shell("""
. "$PRINTER_CFG_DIR/../../common.sh"
sleep() { :; }
checks=0
nc() { checks=$((checks + 1)); [ "$checks" -gt 6 ]; }
restart_moonraker_and_wait
""")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "restarting", "I: Waiting for Moonraker (check 5 of 60)"])

    def test_install_log_shows_error_and_retains_status_and_input(self):
        result = self.shell("""
. installer/lib/common.sh
detect_printer_fw() { echo 1.1.8.0; }
detect_installer_commit() { echo abcdef; }
fixture() { read -r answer; echo "choice=$answer"; echo "missing overrides" >&2; return 7; }
run_logged_install cartographer fixture
""", "yes\n")
        self.assertEqual(result.returncode, 7, result.stderr)
        log = (self.cfg.parent / "logs/k2-installer.log").read_text()
        for expected in ("1.1.8.0", "abcdef", "choice=yes", "missing overrides", "exit code 7"):
            self.assertIn(expected, result.stdout)
            self.assertIn(expected, log)

    def test_closed_prompt_does_not_mark_logged_repair_successful(self):
        result = self.shell("""
. installer/lib/common.sh
detect_printer_fw() { echo 1.1.8.0; }
detect_installer_commit() { echo abcdef; }
run_logged_install ota-review confirm 'Apply repair?'
""")
        self.assertEqual(result.returncode, 75, result.stderr)
        log = (self.cfg.parent / "logs/k2-installer.log").read_text()
        self.assertIn("ota-review interrupted before completion", log)
        self.assertNotIn("Successful.", log)

    def test_busy_printer_stops_install_paths_before_changes(self):
        common = """
. installer/detect/printer_fw.sh
K2_PRINTER_MODEL=F008
detect_installed_firmware() { echo 1.1.8.0; }
. installer/menus/update.sh
. installer/menus/install_all.sh
. installer/menus/install_no_carto.sh
. installer/menus/features.sh
. installer/menus/extras.sh
INSTALLER_DIR=$PWD
clear() { :; }
ui_heading() { :; }
show_feature_readme() { :; }
confirm() { return 0; }
press_enter() { :; }
warn() { echo "$*"; }
c_yellow() { :; }
has_cartographer_configuration() { return 1; }
state_installed() { :; }
state_pending() { :; }
printer_activity_state() { echo "$STATE"; }
_INSTALL_ALL_ORDER='example|false|fake'
_INSTALL_NO_CARTO_ORDER=$_INSTALL_ALL_ORDER
sh() { echo INSTALL_RAN; }
run_logged_install() { echo INSTALL_RAN; }
"""
        for state in ("printing", "paused"):
            for action in ("menu_install_all", "menu_install_no_carto", "install_feature macros",
                           "install_extra 'material-z-offsets|false||installer/extras/material-z-offsets/install.sh|'"):
                with self.subTest(state=state, action=action):
                    result = self.shell(common + "\nSTATE=" + state + "\n" + action)
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertIn("printer is " + state, result.stdout)
                    self.assertNotIn("INSTALL_RAN", result.stdout)

    def test_protected_restarts_refuse_active_jobs_before_restart(self):
        curl = self.base / "query"
        curl.write_bytes(b"""#!/bin/sh
case "$*" in
    *'print_stats=state'*) printf '{"result":{"status":{"print_stats":{"state":"%s"}}}}' "$STATE" ;;
    *) echo unexpected-request >&2; exit 1 ;;
esac
""")
        curl.chmod(0o755)
        self.env.update(K2_CURL=curl.as_posix(), K2_KLIPPER_SERVICE="false")
        for state in ("printing", "paused"):
            self.env["STATE"] = state
            for helper in ("firmware_restart.sh", "klippy_code_restart.sh"):
                with self.subTest(state=state, helper=helper):
                    result = self.shell("sh scripts/" + helper)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("cannot restart Klipper while the printer is " + state, result.stderr)
                    self.assertNotIn("unexpected-request", result.stderr)
                    self.assertNotIn("restarting the Klippy host process", result.stdout)

    def test_surviving_configuration_with_missing_driver_is_incomplete(self):
        (self.custom / "cartographer.cfg").write_text("[cartographer]\n")
        result = self.shell("""
. installer/detect/features.sh
is_essentials_core() { return 0; }
detect_install_profile
""")
        self.assertEqual(result.stdout.strip(), "Cartographer (incomplete)")

    def test_fluidd_ui_survives_without_updater(self):
        script = """
. installer/menus/ota_review.sh
INSTALLER_DIR=$PWD
is_fluidd() { return 0; }
python3() { "$TEST_PYTHON" "$@"; }
ota_component_ready fluidd
"""
        config = self.cfg / "moonraker.conf"
        config.write_text("[include updates/fluidd.cfg]\n")
        self.assertNotEqual(self.shell(script).returncode, 0)
        (self.cfg / "updates").mkdir()
        shutil.copyfile(ROOT / "features/fluidd/update-manager.cfg", self.cfg / "updates/fluidd.cfg")
        self.assertEqual(self.shell(script).returncode, 0)
        config.write_text("# updater include lost\n")
        self.assertNotEqual(self.shell(script).returncode, 0)

    def moonraker_fixture(self):
        source = (ROOT / "features/moonraker/install.sh").read_text()
        # Redirect printer system paths into a disposable filesystem.
        source = re.sub(r"(?<![\w/}])/(etc|opt|usr|mnt|var|proc|lib)/", r"${FIXTURE}/\1/", source)
        (self.base / "install.sh").write_bytes(source.encode("utf-8"))
        self.env["FIXTURE_PATH"] = self.base.as_posix()
        return r"""
set -e
export FIXTURE=$(cd "$FIXTURE_PATH" && pwd)
cd "$FIXTURE"
export HOME="$FIXTURE/mnt/UDISK/root"
mkdir -p etc/init.d etc/rc.d opt/bin opt/etc/init.d var/run proc/83 lib libs \
    mnt/UDISK/printer_data/config "$HOME"
touch opt/bin/opkg libs/test.so
echo default-config > moonraker.conf
echo 42 > var/run/moonraker.pid
cat > moonraker.init <<'SH'
#!/bin/sh
if [ "$1" = start ]; then
    echo 83 > "$FIXTURE/var/run/moonraker.pid"
    printf '%s\0' python "$HOME/moonraker/moonraker/moonraker.py" > "$FIXTURE/proc/83/cmdline"
fi
SH
chmod +x moonraker.init
nc() { return 0; }
export -f nc
"""

    def test_moonraker_pip_storage_on_fresh_install_and_retry(self):
        script = self.moonraker_fixture() + r"""
export PIP_CONFIG_FILE="$FIXTURE/etc/pip.conf" PIP_INDEX_URL=https://fixture.invalid/simple
export PIP_CACHE_DIR=/tmp/.cache PIP_LOG=/tmp/pip-log.txt PIP_NO_CACHE_DIR=
export PIP_LOG_FILE=/tmp/old-log PIP_LOCAL_LOG=/tmp/old-local-log
printf '[global]\ncache-dir = /tmp/.cache\nlog = /tmp/pip-log.txt\n' > "$PIP_CONFIG_FILE"
cp "$PIP_CONFIG_FILE" original.conf
cat >> moonraker.init <<'SH'
test "$PIP_LOG" = /tmp/pip-log.txt && test -z "$PIP_NO_CACHE_DIR"
SH

# Simulate a missing virtualenv regardless of what's installed on the test host.
command() {
    if [ "$*" = "-v virtualenv" ]; then test -f "$FIXTURE/bootstrapped"
    else builtin command "$@"; fi
}
python3() { :; }
check_storage() {
    test -d "$TMPDIR" && test "$TMPDIR" = "$FIXTURE/mnt/UDISK/tmp" &&
    test "$TEMP" = "$TMPDIR" && test "$TMP" = "$TMPDIR" &&
    test "$PIP_NO_CACHE_DIR" = 1 && test "$PIP_LOG" = /dev/null &&
    test -z "$PIP_CACHE_DIR$PIP_LOG_FILE$PIP_LOCAL_LOG" &&
    test "$PIP_CONFIG_FILE" = "$FIXTURE/etc/pip.conf" &&
    test "$PIP_INDEX_URL" = https://fixture.invalid/simple || exit 99
}
pip() {
    check_storage
    echo "$*" >> "$FIXTURE/calls"
    if [ "$*" = "install virtualenv" ]; then touch "$FIXTURE/bootstrapped"; fi
    if [ "$FAIL_PIP" = yes ] && [[ "$*" == *--requirement* ]]; then return 7; fi
}
virtualenv() {
    check_storage
    mkdir -p moonraker-env/bin
    printf '#!/bin/bash\npip "$@"\n' > moonraker-env/bin/pip
    chmod +x moonraker-env/bin/pip
}
export -f command python3 check_storage pip virtualenv
FAIL_PIP=yes bash ./install.sh || failed=$?
test "$failed" = 7
test ! -e etc/init.d/moonraker
bash ./install.sh
test "$(cat var/run/moonraker.pid)" = 83
cmp original.conf "$PIP_CONFIG_FILE"
"""
        result = self.shell(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = (self.base / "calls").read_text().splitlines()
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[0], "install virtualenv")
        self.assertIn("--requirement moonraker/scripts/moonraker-requirements.txt", calls[1])
        self.assertEqual(calls[1], calls[2])
        self.assertIn("lmdb==1.7.3", calls[3])

    def test_restore_retained_moonraker_service_with_and_without_existing_config(self):
        script = self.moonraker_fixture() + r"""
mkdir -p "$HOME/moonraker/moonraker" "$HOME/moonraker-env/bin"
touch "$HOME/moonraker/moonraker/moonraker.py"
echo '#!/bin/sh' > "$HOME/moonraker-env/bin/python"
chmod +x "$HOME/moonraker-env/bin/python"
bash ./install.sh --restore-service
test ! -e mnt/UDISK/tmp
"""
        config = self.base / "mnt/UDISK/printer_data/config/moonraker.conf"
        for expected in ("default-config\n", "# retained user settings\n"):
            if config.exists():
                config.write_bytes(expected.encode())
            result = self.shell(script)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(config.read_bytes(), expected.encode())

    def test_plus_preparation_migration_retries_until_live_and_skips_stock(self):
        self.check_preparation_migration("F008")

    def test_pro_preparation_migration_retries_until_live_and_skips_stock(self):
        self.check_preparation_migration("F012")

    def test_standard_preparation_migration_retries_until_live_and_skips_stock(self):
        self.check_preparation_migration("F021")

    def check_preparation_migration(self, model):
        # Use only a disposable printer tree. Simulate the root home, protected
        # restart and Moonraker response, not the update planner or repair.
        klippy = self.base / "klipper/klippy"
        (klippy / "extras").mkdir(parents=True)
        (klippy / "extras/cartographer.py").touch()
        (klippy / "mcu.py").write_text("class TriggerDispatch:\n")
        (self.cfg / "printer.cfg").write_text("[include custom/main.cfg]\n")
        (self.custom / "main.cfg").write_text("[include cartographer.cfg]\n[include overrides.cfg]\n")
        overrides = self.custom / "overrides.cfg"
        overrides.write_text("# keep my settings\n")
        state = self.base / "state"
        state.mkdir()
        self.env.update(MIGRATION_STATE_DIR=state.as_posix(), K2_PRINTER_MODEL=model)
        setup = r"""
export INSTALLER_DIR="$PWD"
. installer/lib/common.sh
. installer/detect/features.sh
. installer/migrations/catalog.sh
. installer/menus/update.sh
. installer/menus/ota_review.sh
awk() {
    if [ "${3:-}" = /etc/passwd ]; then (cd "$PRINTER_CFG_DIR/../.." && pwd)
    else command awk "$@"; fi
}
sh() {
    case "$1" in
        */klippy_code_restart.sh) echo protected-restart; return 0 ;;
        */install_prtouch_version_compat.sh)
            [ "$HOME" = "$(cd "$PRINTER_CFG_DIR/../.." && pwd)" ] || return 1
            command sh "$@" ;;
        *) return 1 ;;
    esac
}
python3() { [ "$2" = --preparation ] && [ -f "$MIGRATION_STATE_DIR/live" ]; }
migration_require_idle() { return 0; }
"""
        migration = "cartographer-ota-preparation-v1"
        initialize = setup + """
migration_catalog | cut -d'|' -f1 | grep -vx cartographer-ota-preparation-v1 > "$MIGRATION_COMPLETED"
echo cartographer-preparation > "$MIGRATION_INSTALLED_SNAPSHOT"
"""
        self.assertEqual(self.shell(initialize).returncode, 0)
        plan = setup + "migration_pending_components"
        self.assertEqual(self.shell(plan).stdout, "")  # No-Carto, even with a stale snapshot.
        cfg = self.custom / "cartographer.cfg"
        cfg.write_text("[cartographer]\nserial: /dev/cartographer\n")
        self.assertEqual(self.shell(setup + "K2_PRINTER_MODEL=other migration_pending_components").stdout, "")
        printer = self.cfg / "printer.cfg"
        printer.write_text("[prtouch_v3]\n")
        self.assertEqual(self.shell(plan).stdout, "")
        self.assertNotEqual(self.shell(setup + "migration_repair_component cartographer-preparation").returncode, 0)
        self.assertFalse((state / "cartographer-preparation-pending").exists())
        printer.write_text("[include custom/main.cfg]\n")
        self.assertEqual(self.shell(plan).stdout.strip(), "cartographer-preparation")
        apply = setup + """
migration_pending_components > "$MIGRATION_STATE_DIR/plan"
migration_apply_components "$MIGRATION_STATE_DIR/plan"
"""
        failed = self.shell(apply)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("protected-restart", failed.stdout, failed.stderr)
        self.assertNotIn(migration, (state / "completed-migrations").read_text().splitlines())
        self.assertEqual(self.shell(plan).stdout.strip(), "cartographer-preparation")
        (state / "live").touch()
        result = self.shell(apply)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.count("protected-restart"), 1)
        self.assertEqual((state / "completed-migrations").read_text().splitlines().count(migration), 1)
        self.assertEqual(self.shell(plan).stdout, "")
        self.assertFalse((state / "cartographer-preparation-pending").exists())
        self.assertEqual((self.custom / "main.cfg").read_text().count("[include k2_prtouch_version_compat.cfg]"), 1)
        self.assertEqual(overrides.read_text(), "# keep my settings\n")
        self.assertEqual(cfg.read_text(), "[cartographer]\nserial: /dev/cartographer\n")

    def test_repair_missing_includes_and_updater_and_retry_failed_layout(self):
        # Run the real installers with only the service and HTTP call replaced.
        repo = self.base / "checkout"
        for relative in ("features/cartographer/register.sh", "features/cartographer/update-manager.cfg",
                         "features/cartographer/install_prtouch_version_compat.sh",
                         "features/cartographer/k2_prtouch_version_compat.cfg",
                         "features/cartographer/k2_prtouch_version_compat.py",
                         "features/cartographer/install_touchscreen_compat.sh",
                         "features/cartographer/k2_cartographer_touchscreen.cfg",
                         "features/cartographer/k2_cartographer_touchscreen.py",
                         "scripts/ensure_included.py", "installer/lib/common.sh",
                         "installer/detect/features.sh", "installer/extras/cartographer-macros/install.sh",
                         "installer/extras/cartographer-macros/cartographer_macros.cfg"):
            target = repo / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, target)
        with (repo / "installer/lib/common.sh").open("a", newline="\n") as f:
            f.write('\nrestart_moonraker_and_wait() { test -s "$PRINTER_CFG_DIR/updates/cartographer.cfg"; }\n')
        (repo / "installer/extras/cartographer-macros/configure_fluidd_layout.py").write_text(
            'import os, sys\nsys.exit(int(os.environ["LAYOUT_STATUS"]))\n')
        klippy = self.base / "klipper/klippy"
        (klippy / "extras").mkdir(parents=True)
        (klippy / "extras/cartographer.py").touch()
        (klippy / "mcu.py").write_text("class TriggerDispatch:\n")
        (self.cfg / "printer.cfg").write_text("# preserved\n")
        (self.cfg / "moonraker.conf").write_text("[include updates/cartographer.cfg]\n")
        (self.custom / "main.cfg").write_text("[include overrides.cfg]\n")
        offsets = b"[cartographer]\nx_offset: 11.5\n"
        (self.custom / "overrides.cfg").write_bytes(offsets)
        (self.custom / "cartographer.cfg").write_text("[cartographer]\n")
        self.env["CHECKOUT"] = repo.as_posix()
        # Use a PATH shim also visible to /bin/sh child scripts.
        shim = self.base / "bin"
        shim.mkdir()
        (shim / "python3").write_bytes(b'#!/bin/sh\nexec "$TEST_PYTHON" "$@"\n')
        (shim / "python3").chmod(0o755)
        self.env["SHIM"] = shim.as_posix()
        shutil.copy(shim / "python3", shim / "python")
        script = """
export PATH="$(cd "$SHIM" && pwd):$PATH"
export HOME="$(cd "$PRINTER_CFG_DIR/../.." && pwd)"
cd "$CHECKOUT" && sh features/cartographer/register.sh
"""
        check = '. installer/detect/features.sh; is_cartographer_registered'
        self.assertNotEqual(self.shell(check).returncode, 0)
        self.env["LAYOUT_STATUS"] = "1"
        failed = self.shell(script)
        self.assertNotEqual(failed.returncode, 0)
        self.assertTrue((self.custom / ".cartographer-registration-pending").exists(), failed.stderr)
        self.assertNotEqual(self.shell(check).returncode, 0)
        self.env["LAYOUT_STATUS"] = "0"
        for attempt in range(4):
            result = self.shell(script)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(self.shell(check).returncode, 0)
            if attempt == 0:
                main = self.custom / "main.cfg"
                main.write_text(main.read_text().replace("[include k2_cartographer_touchscreen.cfg]", ""))
                self.assertNotEqual(self.shell(check).returncode, 0)
            elif attempt == 1:
                # RC2 retained the Python module but lost its config and include.
                (self.custom / "k2_prtouch_version_compat.cfg").unlink()
                main.write_text(main.read_text().replace("[include k2_prtouch_version_compat.cfg]", ""))
                self.assertNotEqual(self.shell(check).returncode, 0)
            elif attempt == 2:
                (klippy / "extras/k2_prtouch_version_compat.py").unlink()
                self.assertNotEqual(self.shell(check).returncode, 0)
        self.assertEqual((self.custom / "overrides.cfg").read_bytes(), offsets)
        includes = (self.custom / "main.cfg").read_text().splitlines()
        self.assertEqual(includes.count("[include cartographer_macros.cfg]"), 1)
        self.assertEqual(includes.count("[include k2_cartographer_touchscreen.cfg]"), 1)
        self.assertEqual(includes.count("[include k2_prtouch_version_compat.cfg]"), 1)
        self.assertEqual(includes[-1], "[include overrides.cfg]")
        self.assertEqual((self.cfg / "moonraker.conf").read_text().count("[include"), 1)
        # A later OTA can drop the include even if the migration has a receipt.
        state = self.base / "state"
        state.mkdir()
        self.env["MIGRATION_STATE_DIR"] = state.as_posix()
        (state / "completed-migrations").write_text("cartographer-ota-preparation-v1\n")
        check = """
. installer/detect/features.sh
. installer/menus/ota_review.sh
ota_component_ready cartographer-registration
"""
        self.assertEqual(self.shell(check).returncode, 0)
        compat = self.custom / "k2_prtouch_version_compat.cfg"
        compat.unlink()
        compat.write_text("# preserved\n[k2_prtouch_version_compat]\n")
        main.write_text(main.read_text().replace("[include k2_prtouch_version_compat.cfg]", ""))
        self.assertNotEqual(self.shell(check).returncode, 0)
        retried = self.shell(script)
        self.assertEqual(retried.returncode, 0, retried.stderr)
        self.assertEqual(self.shell(check).returncode, 0)
        self.assertEqual(compat.read_text(), "# preserved\n[k2_prtouch_version_compat]\n")
