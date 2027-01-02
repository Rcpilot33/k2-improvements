"""Execute the menu's migration scan without touching printer state."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"


@unittest.skipUnless(Path(BASH).exists(), "bash required")
class PendingScanTests(unittest.TestCase):
    def run_scan(self, catalog, completed=None, installed=(), present=(),
                 snapshot=(), eligible=False, script="migration_pending_entries"):
        with tempfile.TemporaryDirectory(prefix="k2-pending-scan-") as directory:
            base = Path(directory)
            (base / "catalog").write_bytes(("\n".join(catalog) + "\n").encode("utf-8"))
            if completed is not None:
                (base / "completed-migrations").write_bytes(
                    ("\n".join(completed) + "\n").encode("utf-8"))
            for name, values in (("installed", installed), ("present", present),
                                 ("installed-before-update", snapshot)):
                (base / name).write_bytes(("\n".join(values) + "\n").encode("utf-8"))
            calls = base / "calls"
            calls.touch()
            shell = '''
set -eu
. "$UPDATE_SCRIPT"
migration_catalog() { cat "$MIGRATION_STATE_DIR/catalog"; }
migration_component_installed() {
    printf 'installed:%s\\n' "$1" >> "$CALLS"
    grep -qxF "$1" "$MIGRATION_STATE_DIR/installed"
}
migration_component_present() {
    printf 'present:%s\\n' "$1" >> "$CALLS"
    grep -qxF "$1" "$MIGRATION_STATE_DIR/present"
}
is_start_print_fast_stop_eligible() {
    printf 'eligible\\n' >> "$CALLS"
    [ "$ELIGIBLE" = 1 ]
}
_load_stock_nozzle_camera_helpers() { return 0; }
stock_nozzle_camera_is_jimmyv() {
    grep -qxF nozzle-camera-mount-compatibility "$MIGRATION_STATE_DIR/installed"
}
stock_nozzle_camera_present() { stock_nozzle_camera_is_jimmyv; }
# The scan must not reopen the completion list through this per-id helper.
migration_is_complete() {
    printf 'per-id-completion\\n' >> "$CALLS"
    return 1
}
''' + script
            result = subprocess.run(
                [BASH, "-c", shell], capture_output=True, text=True, timeout=15,
                env=dict(os.environ,
                         UPDATE_SCRIPT=(ROOT / "installer/menus/update.sh").as_posix(),
                         MIGRATION_STATE_DIR=base.as_posix(), CALLS=calls.as_posix(),
                         ELIGIBLE="1" if eligible else "0"),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.splitlines(), calls.read_text().splitlines()

    def test_current_installation_does_not_probe_completed_components(self):
        catalog = [f"done-{i}|macros|check|reason" for i in range(160)]
        output, calls = self.run_scan(
            catalog, completed=[f"done-{i}" for i in range(160)],
            installed=("macros",), script="migration_pending_component_count",
        )
        self.assertEqual(output, ["0"])
        self.assertEqual(calls, [])

    def test_each_uncompleted_component_is_probed_once_including_absent_ones(self):
        catalog = ["done|cartographer|check|done"] + [
            f"new-{i}|{component}|check|reason"
            for i, component in enumerate(("macros", "fluidd", "macros", "fluidd"))
        ]
        output, calls = self.run_scan(catalog, completed=("done",), installed=("macros",))
        self.assertEqual(output, ["new-0|macros|reason", "new-2|macros|reason"])
        self.assertEqual(calls, ["installed:macros", "installed:fluidd", "present:fluidd"])

    def test_missing_or_empty_completion_file_keeps_all_uncompleted_entries(self):
        for completed in (None, ()):
            with self.subTest(completed=completed):
                output, calls = self.run_scan(
                    ["a|macros|check|first", "b|macros|check|second|detail"],
                    completed=completed, installed=("macros",),
                )
                self.assertEqual(output, ["a|macros|first", "b|macros|second|detail"])
                self.assertEqual(calls, ["installed:macros"])

    def test_adaptive_mesh_only_repairs_opted_in_stock_printers(self):
        name = "prtouch-adaptive-mesh"
        catalog = [line for line in (ROOT / "installer/migrations/catalog.sh").read_text().splitlines()
                   if line.startswith(name + "-")]
        completed = (name + "-v1", name + "-v2", name + "-v3", name + "-v4")
        self.assertEqual([line.split("|")[0] for line in catalog], list(completed))
        for model in ("F008", "F012", "F021", "unknown"):
            script = f"K2_PRINTER_MODEL={model}; has_cartographer_configuration() {{ return 1; }}; migration_pending_components"
            wanted = [name] if model in ("F008", "F012", "F021") else []
            if model == "F021":
                unsupported = "standard_adaptive_mesh_supported() { return 1; }; " + script
                self.assertEqual(self.run_scan(catalog, script=unsupported, snapshot=(name,))[0], [])
            script = "standard_adaptive_mesh_supported() { return 0; }; " + script
            self.assertEqual(self.run_scan(catalog, script=script)[0], [])
            for state in ("installed", "present", "snapshot"):
                flags = {state: (name,)}
                self.assertEqual(self.run_scan(catalog, script=script, **flags)[0], wanted)
                self.assertEqual(self.run_scan(catalog, script=script, completed=completed[:1], **flags)[0], wanted)
                self.assertEqual(self.run_scan(catalog, script=script, completed=completed[:2], **flags)[0], wanted)
                self.assertEqual(self.run_scan(catalog, script=script, completed=completed[:3], **flags)[0], wanted)
                self.assertEqual(self.run_scan(catalog, script=script, completed=completed, **flags)[0], [])
                carto = script.replace("return 1", "return 0")
                self.assertEqual(self.run_scan(catalog, script=carto, **flags)[0], [])

    def test_mesh_update_requires_runtime_verification_before_acknowledging(self):
        component = "prtouch-adaptive-mesh"
        script = """
K2_PRINTER_MODEL=F008
INSTALLER_DIR=/fixture
has_cartographer_configuration() { return 1; }
python3() {
    case "$2" in
        --prtouch-mesh) test "$ready" = yes ;;
        prtouch-adaptive-mesh) test "$grouped" = yes ;;
        *) return 1 ;;
    esac
}
ready=no
grouped=no
migration_mark_component_current prtouch-adaptive-mesh && exit 5
migration_pending_components
ready=yes
migration_mark_component_current prtouch-adaptive-mesh && exit 6
migration_pending_components
grouped=yes
migration_mark_component_current prtouch-adaptive-mesh
migration_pending_components
cat "$MIGRATION_COMPLETED"
"""
        catalog = [f"{component}-v{i}|{component}|check|reason" for i in (1, 2, 3, 4)]
        output, _ = self.run_scan(catalog, completed=tuple(component + f"-v{i}" for i in (1, 2, 3)),
                                  installed=(component,), script=script)
        self.assertEqual(output, [component, component] + [component + f"-v{i}" for i in (1, 2, 3, 4)])

    def test_standard_cancel_upgrade_retry_and_fresh_install(self):
        component = "start-print-fast-stop"
        for model, eligible in (("F021", True), ("F021", False),
                                ("F008", True), ("F012", True)):
            with self.subTest(model=model, eligible=eligible):
                script = f'''
K2_PRINTER_MODEL={model}
. "${{UPDATE_SCRIPT%/menus/update.sh}}/migrations/catalog.sh"
migration_catalog | awk -F '|' '$1 != "k2-standard-cancel-front-limit-v1" {{ print $1 }}' > "$MIGRATION_COMPLETED"
migration_pending_components
warn() {{ :; }}
migration_mark_component_current {component} || true
migration_pending_components
'''
                expected = [component] if model == "F021" and eligible else []
                # A stale snapshot cannot bypass the firmware or macros gate.
                result, _ = self.run_scan([], eligible=eligible, snapshot=(component,),
                                          script=script)
                self.assertEqual(result, expected * 2)
                result, _ = self.run_scan([], eligible=eligible, installed=(component,),
                                          script=script)
                self.assertEqual(result, expected)

        # Fresh macros install includes Fast Stop. No separate repair remains.
        result, _ = self.run_scan([], eligible=True, installed=("macros", component),
                                  script='''
K2_PRINTER_MODEL=F021
. "${UPDATE_SCRIPT%/menus/update.sh}/migrations/catalog.sh"
migration_mark_component_current macros
migration_mark_component_current macros
grep -xc k2-standard-cancel-front-limit-v1 "$MIGRATION_COMPLETED"
migration_pending_components
''')
        self.assertEqual(result, ["1"])

    def test_standard_only_updates_existing_components_and_retries(self):
        entries = (("k2-standard-single-z-fan-v1", "macros"),
                   ("k2-standard-fixed-purge-v1", "macros"),
                   ("k2-standard-carto-center-v1", "cartographer"),
                   ("k2-standard-screw-points-v1", "screws_tilt_adjust"),
                   ("k2-standard-screw-points-v2", "screws_tilt_adjust"),
                   ("k2-standard-screw-points-v3", "screws_tilt_adjust"))
        for entry, component in entries:
            for model in ("F021", "F012", "F008"):
                with self.subTest(model=model, component=component):
                    script = f'''
K2_PRINTER_MODEL={model}
. "${{UPDATE_SCRIPT%/menus/update.sh}}/migrations/catalog.sh"
migration_catalog | awk -F '|' '$1 != "{entry}" {{ print $1 }}' > "$MIGRATION_COMPLETED"
migration_pending_components
migration_mark_component_current {component} >/dev/null || true
migration_pending_components
'''
                    result, _ = self.run_scan([], installed=(component,), script=script)
                    self.assertEqual(result, [component] if model == "F021" else [])
                    result, _ = self.run_scan([], script=script)
                    self.assertEqual(result, [])
                    result, _ = self.run_scan([], present=(component,), script=script)
                    self.assertEqual(result, [component, component] if model == "F021" else [])

    def test_bed_assist_upgrade_checks_profile_and_live_editor_before_completion(self):
        for model, supported, expected in (("F021", 0, "k2-standard-bed-assist-v1"),
                                            ("F021", 1, ""), ("F012", 1, "bed-assist-mesh-soak-v1"),
                                            ("F008", 1, "bed-assist-mesh-soak-v1")):
            script = f"""
K2_PRINTER_MODEL={model}
INSTALLER_DIR=/fixture
standard_bed_assist_supported() {{ return {supported}; }}
. "${{UPDATE_SCRIPT%/menus/update.sh}}/migrations/catalog.sh"
migration_catalog | awk -F '|' '$1 != "{expected}" {{ print $1 }}' > "$MIGRATION_COMPLETED"
migration_pending_components
"""
            self.assertEqual(self.run_scan([], script=script)[0], [])
            if model == "F021" and expected:
                script += """
python3() { test "$2" != "$fail"; }
for fail in --standard-assist macros; do
    migration_mark_component_current macros && exit 9
    migration_pending_components
done
fail=none
"""
            script += """
migration_mark_component_current macros
migration_mark_component_current macros
migration_pending_components
"""
            result, _ = self.run_scan([], installed=("macros",), script=script)
            self.assertEqual(result, ["macros"] * (3 if model == "F021" else 1) if expected else [])

    def test_standard_excludes_unsupported_hardware_even_in_old_snapshot(self):
        names = ("r3men-bed", "nozzle-camera", "nozzle-usb-cartographer",
                 "nozzle-camera-mount-compatibility")
        output, _ = self.run_scan([f"{n}-v1|{n}|check|refresh" for n in names],
                                  installed=names, snapshot=names,
                                  script="K2_PRINTER_MODEL=F021; migration_pending_components")
        self.assertEqual(output, [])

    def test_pro_updates_are_offered_once_to_existing_installs(self):
        script = '''
. "${UPDATE_SCRIPT%/menus/update.sh}/migrations/catalog.sh"
migration_catalog | awk -F '|' -v id="$ENTRY" '$1 != id { print $1 }' > "$MIGRATION_COMPLETED"
migration_pending_components
'''
        for entry, component in (
            ("screws-tilt-pro-home-before-probing-v1", "screws_tilt_adjust"),
            ("k2-pro-native-print-macros-v1", "macros"),
            ("k2-pro-stock-probe-count-v1", "macros"),
            ("k2-pro-stock-start-messages-v1", "macros"),
            ("k2-pro-shared-start-print-v1", "macros"),
        ):
            for model, installed, expected in (
                ("F012", (component,), [component]),
                ("F008", (component,), []),
                ("F012", (), []),
            ):
                with self.subTest(entry=entry, model=model, installed=installed):
                    check = f"K2_PRINTER_MODEL={model}\nENTRY={entry}\n" + script
                    if installed:
                        check += f"migration_mark_component_current {component}\nmigration_pending_components"
                    output, _ = self.run_scan([], installed=installed, script=check)
                    self.assertEqual(output, expected)

    def test_partial_install_and_pre_update_snapshot_still_offer_repairs(self):
        output, calls = self.run_scan(
            ["partial|macros|check|repair", "snapshot|cartographer|check|repair"],
            present=("macros",), snapshot=("cartographer",),
        )
        self.assertEqual(output, ["partial|macros|repair", "snapshot|cartographer|repair"])
        self.assertEqual(calls, ["installed:macros", "present:macros",
                                 "installed:cartographer", "present:cartographer"])

    def test_snapshot_cannot_bypass_fast_stop_firmware_gate(self):
        for eligible in (False, True):
            with self.subTest(eligible=eligible):
                output, calls = self.run_scan(
                    ["a|start-print-fast-stop|check|first",
                     "b|start-print-fast-stop|check|second"],
                    snapshot=("start-print-fast-stop",), eligible=eligible,
                )
                self.assertEqual(output, ["a|start-print-fast-stop|first",
                                          "b|start-print-fast-stop|second"] if eligible else [])
                self.assertEqual(calls, ["eligible"])

    def test_bridge_upgrade_is_offered_once_after_v10_v11_or_v12(self):
        script = """
. "${UPDATE_SCRIPT%/menus/update.sh}/migrations/catalog.sh"
migration_catalog | cut -d '|' -f 1 | grep -Evx "$PENDING" > "$MIGRATION_COMPLETED"
grep -qxF fluidd-stable-build-verification-v10 "$MIGRATION_COMPLETED"
migration_pending_components
migration_mark_component_current fluidd
grep -qxF fluidd-filament-bridge-v11 "$MIGRATION_COMPLETED"
grep -qxF fluidd-bridge-notifications-v12 "$MIGRATION_COMPLETED"
grep -qxF fluidd-bridge-on-demand-v13 "$MIGRATION_COMPLETED"
migration_pending_components
"""
        latest = 'fluidd-bridge-on-demand-v13'
        for pending in ('fluidd-filament-bridge-v11|fluidd-bridge-notifications-v12|' + latest,
                        'fluidd-bridge-notifications-v12|' + latest, latest):
            with self.subTest(pending=pending):
                output, _ = self.run_scan([], installed=('fluidd',),
                                          script=f"PENDING='{pending}'\n" + script)
                self.assertEqual(output, ['fluidd'])

    def test_on_demand_bridge_skips_absent_fluidd_and_completed_upgrades(self):
        script = """
. "${UPDATE_SCRIPT%/menus/update.sh}/migrations/catalog.sh"
migration_catalog | cut -d '|' -f 1 | grep -Evx "$PENDING" > "$MIGRATION_COMPLETED"
migration_pending_components
"""
        for installed, pending in (((), 'fluidd-bridge-on-demand-v13'),
                                   (('fluidd',), 'nothing-pending')):
            with self.subTest(installed=installed):
                output, calls = self.run_scan([], installed=installed,
                                              script=f"PENDING='{pending}'\n" + script)
                self.assertEqual(output, [])
                self.assertTrue(all(call.endswith(':fluidd') for call in calls))

    def test_fluidd_precedes_dependent_components_and_count_stays_unique(self):
        catalog = ["f|fluidd|check|reason", "m|macros|check|reason",
                   "c|cartographer|check|reason", "m2|macros|check|reason"]
        for command, expected in (
            ("migration_pending_components", ["fluidd", "cartographer", "macros"]),
            ("migration_pending_component_count", ["3"]),
        ):
            with self.subTest(command=command):
                output, calls = self.run_scan(
                    catalog, installed=("fluidd", "macros", "cartographer"), script=command,
                )
                self.assertEqual(output, expected)
                self.assertEqual(calls, ["installed:fluidd", "installed:macros",
                                         "installed:cartographer"])

    def test_fluidd_runs_after_moonraker_and_before_all_settings_dependents(self):
        components = ('global-touch-offsets', 'material-z-offsets', 'macros',
                      'global-prtouch-offsets', 'fluidd', 'moonraker-source')
        output, _ = self.run_scan(
            [f'future-{c}|{c}|check|reason' for c in components],
            installed=components, script='migration_pending_components',
        )
        self.assertEqual(output[:2], ['moonraker-source', 'fluidd'])
        self.assertEqual(set(output[2:]), set(components) - {'moonraker-source', 'fluidd'})

    def test_applicability_and_completion_are_refreshed_on_every_scan(self):
        output, calls = self.run_scan(
            ["a|macros|check|reason"], script='''
migration_pending_component_count
printf 'macros\\n' > "$MIGRATION_STATE_DIR/installed"
migration_pending_component_count
printf 'a\\n' > "$MIGRATION_COMPLETED"
migration_pending_component_count
''',
        )
        self.assertEqual(output, ["0", "1", "0"])
        self.assertEqual(calls, ["installed:macros", "present:macros", "installed:macros"])

    def test_real_catalog_pending_results_match_previous_selection_rules(self):
        catalog = [
            line for line in (ROOT / "installer/migrations/catalog.sh").read_text().splitlines()
            if line.count("|") >= 3 and not line.startswith("#")
        ]
        ids = {line.split("|", 1)[0] for line in catalog}
        installed = ("macros", "cartographer", "fluidd", "kamp-adaptive-purge")
        for completed in (None, (), tuple(sorted(ids)[::2]), tuple(ids)):
            with self.subTest(completed_count=None if completed is None else len(completed)):
                expected = []
                for line in catalog:
                    migration_id, component, _detector, reason = line.split("|", 3)
                    if component in installed and migration_id not in (completed or ()):
                        expected.append(f"{migration_id}|{component}|{reason}")
                output, calls = self.run_scan(catalog, completed=completed, installed=installed)
                self.assertEqual(output, expected)
                probed = [call for call in calls if call.startswith("installed:")]
                self.assertEqual(len(probed), len(set(probed)))

    def test_firmware_eligibility_is_not_cached_between_scans(self):
        output, calls = self.run_scan(
            ["a|start-print-fast-stop|check|reason"], script='''
migration_pending_component_count
ELIGIBLE=1
migration_pending_component_count
''',
        )
        self.assertEqual(output, ["0", "1"])
        self.assertEqual(calls, ["eligible", "eligible"])


if __name__ == "__main__":
    unittest.main()
