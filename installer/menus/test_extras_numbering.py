"""Exercise the displayed optional extras and their actions without a printer."""
from itertools import product
import os
from pathlib import Path
import re
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"
MENU = r"""
set -eu
. "$INSTALLER_DIR/installer/detect/features.sh"
. "$INSTALLER_DIR/installer/menus/extras.sh"
clear() { :; }
ui_heading() { :; }
ui_menu_item() { printf 'ITEM %s %s\n' "$1" "$2"; }
read_prompt() { read -r "$1"; printf '\n'; }
is_cartographer() { test "$CARTO" = 1; }
has_legacy_axis_twist() { test "$LEGACY" = 1; }
is_nozzle_usb_cartographer() { return 1; }
state_not_installed() { :; }
extra_state() { :; }
carto_plate_workflow_state() { :; }
chamber_camera_action() { test "$1" = state; }
detect_installed_firmware() { echo 1.1.8.0; }
reporting_photos_action() { test "$1" = state; }
c_yellow() { :; }
run_extra_name() { echo "ACTION $1"; }
menu_3do_camera() { run_extra_name 3do-camera; }
menu_stock_chamber_camera() { run_extra_name stock-chamber-camera; }
menu_reporting_photos() { run_extra_name reporting-photos; }
run_axis_twist_removal() { run_extra_name axis-twist-removal; }
run_carto_plate_workflow() { run_extra_name cartographer-plate-workflow; }
show_feature_readme() { run_extra_name "$1"; }
migration_require_idle() { return 1; }
run_extras_batch() { run_extra_name batch; }
menu_extras
"""


@unittest.skipUnless(Path(BASH).is_file(), "bash required")
class ExtrasNumbering(unittest.TestCase):
    def test_visible_numbers_and_action_order(self):
        for model, carto, legacy in product(("F008", "F012"), ("0", "1"), ("0", "1")):
            with self.subTest(model=model, carto=carto, legacy=legacy):
                actions = ["r3men-bed", "nozzle-camera", "3do-camera"]
                if model == "F008":
                    actions += ["stock-chamber-camera", "reporting-photos"]
                actions.append("kamp-adaptive-purge")
                if legacy == "1":
                    actions.append("axis-twist-removal")
                if carto == "1":
                    actions += ["cartographer-plate-workflow", "global-touch-offsets"]
                else:
                    actions += ["plate-aware-mesh", "global-prtouch-offsets"]
                actions += ["material-z-offsets", "secure-auth"]
                if carto == "1":
                    actions.append("nozzle-usb-cartographer")
                actions.append("batch")
                numbers = [str(i) for i in range(1, len(actions) + 1)]
                choices = numbers + [str(len(actions) + 1), "0"]
                run = subprocess.run([BASH, "-c", MENU], cwd=ROOT,
                                     env=dict(os.environ, INSTALLER_DIR=ROOT.as_posix(),
                                              CARTO=carto, LEGACY=legacy, K2_PRINTER_MODEL=model),
                                     input=("\n".join(choices) + "\n").encode(),
                                     capture_output=True, timeout=60)
                self.assertEqual(run.returncode, 0, run.stderr.decode())
                output = run.stdout.decode()
                self.assertEqual(re.findall(r"ITEM (\d+) ", output), numbers * len(choices))
                self.assertEqual(output.count(f"Select [0-{len(actions)}]"), len(choices))
                self.assertEqual(re.findall(r"ACTION (\S+)", output), actions)
