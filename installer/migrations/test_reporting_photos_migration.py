"""Exercise the menu and migration with a local substitute camera."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"


@unittest.skipUnless(Path(BASH).is_file(), "bash required")
class ReportingPhotoMigration(unittest.TestCase):
    def test_opt_in_and_retry(self):
        with tempfile.TemporaryDirectory(prefix="k2-photo-update-") as tmp:
            base = Path(tmp)
            for name in ("detect/features.sh", "menus/extras.sh", "menus/update.sh",
                         "migrations/catalog.sh", "extras/reporting-photos/manage.py"):
                path = base / "installer" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((ROOT / "installer" / name).read_bytes()
                                 .replace(b"/usr/bin/ai_capture", b"./capture")
                                 .replace(b"/tmp/k2-", b"./k2-"))
            for carto in ("yes", "no"):
                with self.subTest(carto=carto):
                    work = base / carto
                    work.mkdir()
                    run = subprocess.run([BASH, "-c", SCRIPT], cwd=work, capture_output=True,
                                         text=True, timeout=60, env=dict(os.environ,
                                         CARTO=carto, INSTALLER_DIR=base.as_posix()))
                    self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


SCRIPT = r'''
set -eu
MIGRATION_STATE_DIR=$PWD
. "$INSTALLER_DIR/installer/detect/features.sh"
. "$INSTALLER_DIR/installer/menus/extras.sh"
. "$INSTALLER_DIR/installer/migrations/catalog.sh"
. "$INSTALLER_DIR/installer/menus/update.sh"
K2_PRINTER_MODEL=F008
fw=1.1.8.0
detect_installed_firmware() { echo "$fw"; }
is_cartographer() { test "$CARTO" = yes; }
migration_require_idle() { test "$busy" = no; }
warn() { echo "$*" >&2; }
info() { echo "$*"; }
confirm() { test "$answer" = yes; }
press_enter() { :; }
c_green() { echo "$*"; }
sh() { exit 99; }
busy=no answer=yes verify=yes
K2_PYTHON=fake_camera
fake_camera() {
    case "$3" in
        state) cat state ;;
        install) echo '# k2-improvements reporting photos v1' > capture; echo BLOCKED > state ;;
        remove) echo FACTORY > capture; echo FACTORY > state ;;
        check) test "$(cat state)" = BLOCKED && test "$verify" = yes ;;
        update) echo updated >> calls; verify=$after ;;
        *) exit 98 ;;
    esac
}
migration_catalog | awk -F'|' '$2=="reporting-photos"' > rows
test "$(wc -l < rows)" -eq 1
migration_catalog() { cat rows; }
id=k2-plus-reporting-photos-v1
echo previous > "$MIGRATION_COMPLETED"
echo reporting-photos > "$MIGRATION_INSTALLED_SNAPSHOT"
echo reporting-photos > plan
fake_camera -B helper remove
test -z "$(migration_pending_components)"
if migration_repair_component reporting-photos; then exit 11; fi
answer=no
menu_reporting_photos
answer=yes busy=yes
if menu_reporting_photos; then exit 12; fi
test "$(cat state)" = FACTORY
busy=no
menu_reporting_photos
is_reporting_photos_blocked
grep -qx "$id" "$MIGRATION_COMPLETED"
test -z "$(migration_pending_components)"
echo previous > "$MIGRATION_COMPLETED"
for pair in F012:1.1.8.0 F021:1.1.8.0 F008:unknown F008:1.1.5.5; do
    K2_PRINTER_MODEL=${pair%:*}
    fw=${pair#*:}
    if reporting_photos_supported; then exit 13; fi
    test -z "$(migration_pending_components)"
    if migration_repair_component reporting-photos; then exit 14; fi
done
test ! -e calls
K2_PRINTER_MODEL=F008 fw=1.1.8.0
test "$(migration_pending_components)" = reporting-photos
after=no
if migration_apply_components plan; then exit 15; fi
if grep -qx "$id" "$MIGRATION_COMPLETED"; then exit 16; fi
verify=yes after=yes
test "$(migration_pending_components)" = reporting-photos
migration_apply_components plan
migration_mark_component_current reporting-photos
test "$(grep -cx "$id" "$MIGRATION_COMPLETED")" = 1
grep -qx previous "$MIGRATION_COMPLETED"
test -z "$(migration_pending_components)"
menu_reporting_photos
test "$(cat state)" = FACTORY
echo previous > "$MIGRATION_COMPLETED"
test -z "$(migration_pending_components)"
if migration_repair_component reporting-photos; then exit 17; fi
test "$(wc -l < calls)" -eq 2
'''
