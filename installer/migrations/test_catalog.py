#!/usr/bin/env python3

import re
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parent
CATALOG = HERE / "catalog.sh"
UPDATE_MENU = HERE.parent / "menus" / "update.sh"
MAIN_MENU = HERE.parent / "menus" / "main.sh"

KNOWN_COMPONENTS = {
    "menu-command",
    "reporting-photos",
    "memory-management",
    "stock-chamber-camera",
    "3do-camera",
    "moonraker-source",
    "fluidd",
    "cartographer",
    "cartographer-preparation",
    "macros",
    "save-config-restart",
    "virtual-sdcard-guard",
    "abort_homing",
    "screws_tilt_adjust",
    "kamp-adaptive-purge",
    "r3men-bed",
    "axis-twist-removal",
    "cartographer-plate-workflow",
    "global-touch-offsets",
    "global-prtouch-offsets",
    "material-z-offsets",
    "plate-aware-mesh",
    "prtouch-adaptive-mesh",
    "memory-diagnostics",
    "better-init",
    "start-print-fast-stop",
    "nozzle-camera-mount-compatibility",
    "nozzle-camera",
    "nozzle-usb-cartographer",
}

EXPECTED_DETECTORS = {
    "menu-command": "is_menu_command",
    "reporting-photos": "is_reporting_photos_blocked",
    "memory-management": "is_memory_management",
    "stock-chamber-camera": "is_stock_chamber_camera",
    "3do-camera": "is_3do_camera_controls",
    "moonraker-source": "is_managed_moonraker",
    "fluidd": "is_fluidd",
    "cartographer": "is_cartographer",
    "cartographer-preparation": "is_cartographer_preparation",
    "macros": "is_macros",
    "save-config-restart": "is_save_config_restart",
    "virtual-sdcard-guard": "is_virtual_sdcard_guard",
    "abort_homing": "is_abort_homing",
    "screws_tilt_adjust": "is_screws_tilt",
    "kamp-adaptive-purge": "is_kamp",
    "r3men-bed": "is_r3men_bed",
    "axis-twist-removal": "is_axis_twist_removed",
    "cartographer-plate-workflow": "is_carto_plate_workflow",
    "global-touch-offsets": "is_global_touch_offsets",
    "global-prtouch-offsets": "is_global_prtouch_offsets",
    "material-z-offsets": "is_material_z_offsets",
    "plate-aware-mesh": "is_plate_aware_mesh",
    "prtouch-adaptive-mesh": "is_prtouch_adaptive_mesh",
    "memory-diagnostics": "is_memory_diagnostics",
    "better-init": "is_better_init",
    "start-print-fast-stop": "is_start_print_fast_stop",
    "nozzle-camera-mount-compatibility": "is_nozzle_camera_mount_compatible",
    "nozzle-camera": "is_nozzle_camera",
    "nozzle-usb-cartographer": "is_nozzle_usb_cartographer",
}


def entries():
    parsed = []
    for raw in CATALOG.read_text(encoding="utf-8").splitlines():
        if not re.match(r"^[a-z0-9][^|]*\|", raw):
            continue
        migration_id, component, detector, reason = raw.split("|", 3)
        parsed.append((migration_id, component, detector, reason))
    return parsed


def recommended(installed, completed=frozenset()):
    return {
        component
        for migration_id, component, _detector, _reason in entries()
        if component != "axis-twist-removal"
        and component in installed and migration_id not in completed
    }


class MigrationCatalogTests(unittest.TestCase):
    def test_update_reasons_do_not_label_fixes_as_validated(self):
        for migration_id, _, _, reason in entries():
            self.assertNotRegex(reason, r"(?i)\bvalidated\b", migration_id)

    def test_dashboard_subscription_upgrade_after_completed_fork_migration(self):
        migration = "moonraker-dashboard-subscriptions-v1"
        ids = {entry[0] for entry in entries()}
        previous = ids - {migration}
        self.assertIn("moonraker-maintained-fork-v1", previous)
        self.assertEqual(recommended({"moonraker-source"}, previous), {"moonraker-source"})
        self.assertEqual(recommended({"moonraker-source"}, ids), set())
        self.assertEqual(recommended({"fluidd", "cartographer", "macros"}, previous), set())

    def test_moonraker_fork_migration_is_once_and_moonraker_restart_only(self):
        migration = "moonraker-maintained-fork-v1"
        ids = {entry[0] for entry in entries()}
        self.assertIn(migration, ids)
        self.assertEqual(recommended({"moonraker-source"}, ids - {migration}),
                         {"moonraker-source"})
        self.assertEqual(recommended({"moonraker-source"}, ids), set())
        self.assertEqual(recommended({"macros"}, ids - {migration}), set())
        text = UPDATE_MENU.read_text(encoding="utf-8")
        self.assertIn('moonraker-source|fluidd)\n            echo moonraker', text)

    def test_stationary_scan_motion_wait_is_offered_once_to_cartographer_only(self):
        update_id = "cartographer-stationary-probe-motion-wait-v1"
        ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, ids)
        self.assertEqual(recommended({"cartographer"}, ids - {update_id}),
                         {"cartographer"})
        self.assertEqual(recommended({"cartographer"}, ids), set())
        self.assertEqual(recommended(set(), ids - {update_id}), set())
        self.assertEqual(recommended({"macros", "screws_tilt_adjust"},
                                     ids - {update_id}), set())

    def test_registration_update_reaches_core_macros_with_or_without_editor(self):
        migration = "material-z-registration-core-v1"
        completed = {row[0] for row in entries()}
        for installed in ({"macros"}, {"macros", "material-z-offsets"}):
            self.assertEqual(recommended(installed, completed - {migration}), {"macros"})
            self.assertEqual(recommended(installed, completed), set())

    def test_native_final_z_fix_is_offered_once_to_installed_macros(self):
        update_id = "prtouch-final-z-after-tilt-v1"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        self.assertEqual(recommended({"macros"}, catalog_ids - {update_id}),
                         {"macros"})
        self.assertEqual(recommended({"macros"}, catalog_ids), set())
        self.assertEqual(recommended(set(), catalog_ids - {update_id}), set())
        self.assertEqual(recommended({"cartographer", "plate-aware-mesh"},
                                     catalog_ids - {update_id}), set())

    def test_stock_plate_picker_and_native_editor_slicer_updates_are_tracked_separately(self):
        updates = {"plate-aware-mesh-slicer-choice-v1": "plate-aware-mesh",
                   "global-prtouch-offsets-slicer-choice-v4": "global-prtouch-offsets"}
        ids = {entry[0] for entry in entries()}
        self.assertTrue(set(updates) <= ids)
        completed = ids - set(updates)
        for component in updates.values():
            self.assertEqual(recommended({component}, completed), {component})
            self.assertEqual(recommended({component}, ids), set())
        self.assertEqual(recommended({"cartographer", "cartographer-plate-workflow"}, completed), set())

    def test_installed_native_global_v2_receives_initial_default_update(self):
        update_id = "global-prtouch-offsets-initial-default-v3"
        ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, ids)
        completed = ids - {update_id}
        self.assertIn("global-prtouch-offsets-compact-ui-v2", completed)
        self.assertEqual(recommended({"global-prtouch-offsets"}, completed), {"global-prtouch-offsets"})
        self.assertEqual(recommended({"global-prtouch-offsets"}, ids), set())
        self.assertEqual(recommended({"macros", "cartographer", "plate-aware-mesh"}, completed), set())

    def test_installed_native_global_v1_receives_compact_ui_update(self):
        update_id = "global-prtouch-offsets-compact-ui-v2"
        ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, ids)
        completed = ids - {update_id}
        self.assertIn("global-prtouch-offsets-editor-v1", completed)
        self.assertEqual(recommended({"global-prtouch-offsets"}, completed), {"global-prtouch-offsets"})
        self.assertEqual(recommended({"global-prtouch-offsets"}, ids), set())
        self.assertEqual(recommended({"macros", "cartographer", "plate-aware-mesh"}, completed), set())

    def test_native_global_editor_is_opt_in_and_tracked_once(self):
        update_id = "global-prtouch-offsets-editor-v1"
        ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, ids)
        completed = ids - {update_id}
        self.assertEqual(recommended({"global-prtouch-offsets"}, completed), {"global-prtouch-offsets"})
        self.assertEqual(recommended({"global-prtouch-offsets"}, ids), set())
        self.assertEqual(recommended({"macros", "cartographer", "plate-aware-mesh"}, completed), set())
    def test_jimmyv_mesh_front_guard_is_offered_once_to_cartographer_only(self):
        update_id = "cartographer-jimmyv-mesh-front-travel-v1"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        self.assertEqual(recommended({"cartographer"}, catalog_ids - {update_id}),
                         {"cartographer"})
        self.assertEqual(recommended({"cartographer"}, catalog_ids), set())
        self.assertEqual(recommended({"macros"}, catalog_ids - {update_id}), set())
    def test_nozzle_usb_boot_fix_is_offered_after_v1_and_only_once(self):
        update_id = "nozzle-usb-cartographer-boot-dependencies-v2"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        self.assertIn("nozzle-usb-cartographer-protection-v1", catalog_ids)
        self.assertEqual(recommended({"nozzle-usb-cartographer"}, catalog_ids - {update_id}),
                         {"nozzle-usb-cartographer"})
        self.assertEqual(recommended({"nozzle-usb-cartographer"}, catalog_ids), set())
        self.assertEqual(recommended(set(), catalog_ids - {update_id}), set())

    def test_final_z_mode_updates_are_offered_once(self):
        update_ids = {
            "cartographer-final-z-mode-macros-v1": "macros",
            "cartographer-final-z-mode-plate-v1": "cartographer-plate-workflow",
            "cartographer-scan-only-load-v1": "cartographer-plate-workflow",
        }
        catalog_ids = {entry[0] for entry in entries()}
        self.assertTrue(set(update_ids) <= catalog_ids)
        for update_id, component in update_ids.items():
            previously_completed = catalog_ids - {update_id}
            self.assertEqual(recommended({component}, previously_completed), {component})
            self.assertEqual(recommended({component}, catalog_ids), set())

    def test_save_and_managed_backup_fixes_are_offered_exactly_once(self):
        expected = {
            "save-config-cxsave-retention-v1": "save-config-restart",
            "start-print-managed-backups-v1": "cartographer-plate-workflow",
            "material-z-managed-backups-v1": "material-z-offsets",
        }
        catalog_ids = {entry[0] for entry in entries()}
        self.assertTrue(set(expected) <= catalog_ids)
        for update_id, component in expected.items():
            with self.subTest(update_id=update_id):
                previously_completed = catalog_ids - {update_id}
                self.assertEqual(
                    recommended({component}, previously_completed), {component}
                )
                self.assertEqual(recommended({component}, catalog_ids), set())

    def test_start_print_fast_stop_is_offered_exactly_once(self):
        update_ids = {
            "start-print-fast-stop-1155-v1",
            "start-print-fast-stop-m191-handoff-v1",
            "start-print-fast-stop-waits-v1",
            "start-print-fast-stop-stock-soaks-v1",
            "start-print-fast-stop-stock-mesh-v1",
        }
        catalog_ids = {entry[0] for entry in entries()}
        self.assertTrue(update_ids <= catalog_ids)
        for update_id in update_ids:
            previously_completed = catalog_ids - {update_id}
            self.assertEqual(
                recommended({"start-print-fast-stop"}, previously_completed),
                {"start-print-fast-stop"},
            )
        self.assertEqual(
            recommended({"start-print-fast-stop"}, catalog_ids), set()
        )

    def test_improved_init_polling_fix_is_offered_exactly_once(self):
        update_id = "better-init-provider-polling-v1"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        previously_completed = catalog_ids - {update_id}
        self.assertEqual(
            recommended({"better-init"}, previously_completed), {"better-init"}
        )
        self.assertEqual(recommended({"better-init"}, catalog_ids), set())

    def test_first_layer_footprint_upgrade_is_offered_exactly_once(self):
        ids = {entry[0] for entry in entries()}
        updates = {"kamp-first-layer-footprint-carto-v1",
                   "kamp-first-layer-footprint-kamp-v1"}
        self.assertTrue(updates <= ids)
        completed = ids - updates
        for component in ("cartographer", "kamp-adaptive-purge"):
            self.assertEqual(recommended({component}, completed), {component})
            self.assertEqual(recommended({component}, ids), set())
        self.assertEqual(recommended({"macros"}, completed), set())

    def test_cfs_wipe_exit_upgrade_is_offered_only_for_installed_kamp(self):
        migration = "kamp-cfs-wipe-exit-v1"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(migration, catalog_ids)
        completed = catalog_ids - {migration}
        self.assertEqual(recommended({"kamp-adaptive-purge"}, completed),
                         {"kamp-adaptive-purge"})
        self.assertEqual(recommended({"kamp-adaptive-purge"}, catalog_ids), set())
        self.assertEqual(recommended({"cartographer", "macros"}, completed), set())
        self.assertEqual(next(row[2] for row in entries() if row[0] == migration),
                         "is_kamp")

    def test_mesh_bounds_report_is_offered_exactly_once(self):
        ids = {entry[0] for entry in entries()}
        updates = {"kamp-mesh-bounds-report-carto-v1",
                   "kamp-mesh-bounds-report-kamp-v1",
                   "kamp-mesh-bounds-report-macros-v1"}
        self.assertTrue(updates <= ids)
        completed = ids - updates
        for component in ("cartographer", "kamp-adaptive-purge", "macros"):
            self.assertEqual(recommended({component}, completed), {component})
            self.assertEqual(recommended({component}, ids), set())
        self.assertEqual(recommended({"abort_homing"}, completed), set())

    def test_scan_timer_reload_is_offered_exactly_once(self):
        ids = {entry[0] for entry in entries()}
        updates = {"prime-tower-scan-timer-carto-v1",
                   "prime-tower-scan-timer-kamp-v1"}
        self.assertTrue(updates <= ids)
        completed = ids - updates
        for component in ("cartographer", "kamp-adaptive-purge"):
            self.assertEqual(recommended({component}, completed), {component})
            self.assertEqual(recommended({component}, ids), set())
        self.assertEqual(recommended({"macros"}, completed), set())

    def test_slicer_color_upgrade_is_offered_exactly_once(self):
        migration = "cartographer-slicer-colors-v1"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(migration, catalog_ids)
        completed = catalog_ids - {migration}
        self.assertEqual(recommended({"cartographer-plate-workflow"}, completed),
                         {"cartographer-plate-workflow"})
        self.assertEqual(recommended({"cartographer-plate-workflow"}, catalog_ids), set())
        self.assertEqual(recommended({"cartographer", "macros"}, completed), set())
        self.assertEqual(next(row[2] for row in entries() if row[0] == migration),
                         "is_carto_plate_workflow")

    def test_dual_slicer_workflow_is_offered_exactly_once(self):
        migration = "cartographer-dual-slicer-plates-v1"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(migration, catalog_ids)
        completed = catalog_ids - {migration}
        self.assertEqual(recommended({"cartographer-plate-workflow"}, completed),
                         {"cartographer-plate-workflow"})
        self.assertEqual(recommended({"cartographer-plate-workflow"}, catalog_ids), set())
        self.assertEqual(recommended({"cartographer", "macros", "plate-aware-mesh"}, completed), set())
        self.assertEqual(next(row[2] for row in entries() if row[0] == migration),
                         "is_carto_plate_workflow")

    def test_serious_audit_repairs_are_offered_once(self):
        catalog_ids = {entry[0] for entry in entries()}
        cases = {
            "audit-cartographer-config-runtime-safety-v1": "cartographer",
            "audit-memory-diagnostics-worker-v1": "memory-diagnostics",
            "audit-abort-homing-patcher-safety-v1": "abort_homing",
        }
        for update_id, component in cases.items():
            with self.subTest(update_id=update_id):
                self.assertIn(update_id, catalog_ids)
                previously_completed = catalog_ids - {update_id}
                self.assertEqual(
                    recommended(set(cases.values()), previously_completed),
                    {component},
                )
                self.assertEqual(recommended({component}, catalog_ids), set())

    def test_critical_audit_repairs_are_offered_once(self):
        catalog_ids = {entry[0] for entry in entries()}
        cases = {
            "audit-cartographer-install-safety-v1": "cartographer",
            "audit-macro-motion-heater-safety-v1": "macros",
        }
        for update_id, component in cases.items():
            with self.subTest(update_id=update_id):
                self.assertIn(update_id, catalog_ids)
                previously_completed = catalog_ids - {update_id}
                self.assertEqual(
                    recommended(set(cases.values()), previously_completed),
                    {component},
                )
                self.assertEqual(recommended({component}, catalog_ids), set())

    def test_missing_scan_model_homing_guard_is_offered_once(self):
        update_id = "cartographer-scan-model-homing-guard-v1"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        previously_completed = catalog_ids - {update_id}
        self.assertEqual(
            recommended({"cartographer", "macros"}, previously_completed),
            {"cartographer"},
        )

    def test_cartographer_mesh_defaults_override_is_offered_once(self):
        update_id = "cartographer-mesh-defaults-override-v1"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        previously_completed = catalog_ids - {update_id}
        self.assertEqual(
            recommended({"cartographer", "macros"}, previously_completed),
            {"cartographer"},
        )

    def test_cartographer_mesh_grid_defaults_are_offered_once(self):
        update_id = "cartographer-mesh-grid-defaults-v2"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        previously_completed = catalog_ids - {update_id}
        self.assertEqual(
            recommended({"cartographer", "macros"}, previously_completed),
            {"cartographer"},
        )
        self.assertEqual(recommended({"macros"}, previously_completed), set())
        self.assertEqual(recommended({"cartographer"}, catalog_ids), set())

    def test_optional_kamp_override_order_is_offered_once(self):
        update_id = "cartographer-optional-kamp-order-v2"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        previously_completed = catalog_ids - {update_id}
        self.assertEqual(
            recommended({"cartographer", "macros"}, previously_completed),
            {"cartographer"},
        )

    def test_fluidd_namespace_bootstrap_is_offered_once(self):
        catalog_ids = {entry[0] for entry in entries()}
        cases = {
            "cartographer-fluidd-namespace-bootstrap-v1": "cartographer",
            "macros-fluidd-namespace-bootstrap-v1": "macros",
            "global-touch-offsets-fluidd-namespace-bootstrap-v1": "global-touch-offsets",
            "material-z-offsets-fluidd-namespace-bootstrap-v1": "material-z-offsets",
        }
        for update_id, component in cases.items():
            with self.subTest(update_id=update_id):
                self.assertIn(update_id, catalog_ids)
                previously_completed = catalog_ids - {update_id}
                self.assertEqual(
                    recommended(set(cases.values()), previously_completed),
                    {component},
                )

    def test_material_editor_zero_seed_is_offered_once(self):
        update_id = "material-z-offsets-zero-new-material-v3"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        previously_completed = catalog_ids - {update_id}
        self.assertEqual(
            recommended({"material-z-offsets"}, previously_completed),
            {"material-z-offsets"},
        )

    def test_live_offset_saves_are_offered_to_installed_editors(self):
        catalog_ids = {entry[0] for entry in entries()}
        cases = {
            "global-touch-offsets-live-save-v5": "global-touch-offsets",
            "global-carto-scan-offsets-v1": "global-touch-offsets",
            "material-z-offsets-live-save-v4": "material-z-offsets",
            "material-z-offsets-pending-global-discard-v5": "material-z-offsets",
        }
        for update_id, component in cases.items():
            with self.subTest(update_id=update_id):
                self.assertIn(update_id, catalog_ids)
                previously_completed = catalog_ids - {update_id}
                self.assertEqual(
                    recommended({component}, previously_completed),
                    {component},
                )

    def test_bed_assist_live_save_is_offered_to_installed_macros(self):
        update_id = "m191-bed-assist-live-save-v3"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        previously_completed = catalog_ids - {update_id}
        self.assertEqual(recommended({"macros"}, previously_completed), {"macros"})

    def test_deformation_preflight_case_fan_fix_is_offered_once(self):
        update_id = "case-fan-deformation-preflight-v7"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        previously_completed = catalog_ids - {update_id}
        self.assertEqual(
            recommended({"macros"}, previously_completed), {"macros"}
        )

    def test_inherited_case_fan_output_clear_is_offered_once(self):
        update_id = "case-fan-inherited-output-clear-v8"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        previously_completed = catalog_ids - {update_id}
        self.assertEqual(
            recommended({"macros"}, previously_completed), {"macros"}
        )

    def test_preflight_chamber_fan_target_restore_is_offered_once(self):
        update_id = "case-fan-restore-preflight-target-v9"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        previously_completed = catalog_ids - {update_id}
        self.assertEqual(
            recommended({"macros"}, previously_completed), {"macros"}
        )

    def test_chamber_fan_output_resync_is_offered_once(self):
        update_id = "chamber-fan-output-resync-v1"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        previously_completed = catalog_ids - {update_id}
        self.assertEqual(
            recommended({"macros"}, previously_completed), {"macros"}
        )
        self.assertEqual(recommended({"macros"}, catalog_ids), set())

    def test_safe_move_trigger_cleanup_is_offered_once(self):
        update_id = "cartographer-safe-move-trigger-cleanup-v1"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        previously_completed = catalog_ids - {update_id}
        self.assertEqual(
            recommended({"cartographer", "macros"}, previously_completed),
            {"cartographer"},
        )
        self.assertEqual(recommended({"macros"}, previously_completed), set())
        self.assertEqual(recommended({"cartographer"}, catalog_ids), set())

    def test_current_cartographer_mcu_api_fix_is_offered_once(self):
        update_id = "cartographer-current-mcu-api-v1"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        previously_completed = catalog_ids - {update_id}
        self.assertEqual(
            recommended({"cartographer", "macros"}, previously_completed),
            {"cartographer"},
        )
        self.assertEqual(recommended({"macros"}, previously_completed), set())
        self.assertEqual(recommended({"cartographer"}, catalog_ids), set())

    def test_ids_are_unique_and_entries_are_complete(self):
        catalog = entries()
        self.assertGreater(len(catalog), 20)
        ids = [item[0] for item in catalog]
        self.assertEqual(len(ids), len(set(ids)))
        for migration_id, component, detector, reason in catalog:
            self.assertTrue(migration_id)
            self.assertIn(component, KNOWN_COMPONENTS)
            self.assertEqual(detector, EXPECTED_DETECTORS[component])
            self.assertTrue(reason)

    def test_cartographer_legacy_install_filters_absent_extras(self):
        installed = {
            "cartographer",
            "macros",
            "save-config-restart",
            "abort_homing",
            "screws_tilt_adjust",
            "kamp-adaptive-purge",
            "r3men-bed",
        }
        self.assertEqual(recommended(installed), installed)
        self.assertNotIn("axis-twist-removal", recommended(installed))
        self.assertNotIn("cartographer-plate-workflow", recommended(installed))
        self.assertNotIn("global-touch-offsets", recommended(installed))
        self.assertNotIn("plate-aware-mesh", recommended(installed))

    def test_stock_install_includes_only_stock_applicable_extras(self):
        installed = {
            "macros",
            "save-config-restart",
            "abort_homing",
            "screws_tilt_adjust",
            "kamp-adaptive-purge",
            "plate-aware-mesh",
        }
        self.assertEqual(recommended(installed), installed)
        self.assertNotIn("cartographer", recommended(installed))
        self.assertNotIn("cartographer-plate-workflow", recommended(installed))

    def test_completed_ids_are_not_recommended_again(self):
        macro_ids = {
            migration_id
            for migration_id, component, _detector, _reason in entries()
            if component == "macros"
        }
        installed = {"macros", "save-config-restart"}
        self.assertEqual(
            recommended(installed, completed=macro_ids), {"save-config-restart"}
        )

    def test_plugin_runtime_artifact_fix_reopens_cartographer_once(self):
        migration_id = "cartographer-plugin-runtime-artifacts-v2"
        cartographer_ids = {
            item_id
            for item_id, component, _detector, _reason in entries()
            if component == "cartographer"
        }
        self.assertIn(migration_id, cartographer_ids)
        self.assertEqual(
            recommended(
                {"cartographer"},
                completed=cartographer_ids - {migration_id},
            ),
            {"cartographer"},
        )
        self.assertEqual(
            recommended({"cartographer"}, completed=cartographer_ids),
            set(),
        )

    def test_plugin_main_promotion_reopens_only_installed_cartographer_once(self):
        migration_id = "cartographer-plugin-main-promotion-v1"
        cartographer_ids = {
            item_id
            for item_id, component, _detector, _reason in entries()
            if component == "cartographer"
        }
        completed_before_promotion = cartographer_ids - {migration_id}

        self.assertIn(migration_id, cartographer_ids)
        self.assertEqual(
            recommended(
                {"cartographer"},
                completed=completed_before_promotion,
            ),
            {"cartographer"},
        )
        self.assertEqual(
            recommended(set(), completed=completed_before_promotion),
            set(),
        )
        self.assertEqual(
            recommended({"cartographer"}, completed=cartographer_ids),
            set(),
        )

    def test_post_restart_fluidd_repairs_are_tracked_per_installed_component(self):
        expected = {
            "cartographer-fluidd-post-restart-layout-v2": "cartographer",
            "macros-fluidd-post-restart-layout-v2": "macros",
            "cartographer-plate-fluidd-post-restart-layout-v2": "cartographer-plate-workflow",
            "global-touch-offsets-fluidd-post-restart-layout-v2": "global-touch-offsets",
            "material-z-offsets-fluidd-post-restart-layout-v2": "material-z-offsets",
        }
        actual = {
            migration_id: component
            for migration_id, component, _detector, _reason in entries()
            if migration_id in expected
        }
        self.assertEqual(actual, expected)

    def test_component_completion_waits_for_post_restart_verification(self):
        menu = UPDATE_MENU.read_text(encoding="utf-8")
        self.assertIn("migration_reconcile_fluidd_layout()", menu)
        apply_body = menu.split("migration_apply_components() {", 1)[1].split(
            "\nmenu_update_results()", 1
        )[0]
        restart = apply_body.index('sh "$restart_script"')
        reconcile = apply_body.index('migration_reconcile_fluidd_layout "$component"')
        complete = apply_body.index('migration_mark_component_current "$component"')
        self.assertLess(restart, reconcile)
        self.assertLess(reconcile, complete)
        self.assertIn("post-restart verification failed", apply_body)

    def test_integration_promotion_recommends_only_installed_changed_components(self):
        installed = {
            "cartographer",
            "macros",
            "save-config-restart",
            "abort_homing",
            "screws_tilt_adjust",
            "kamp-adaptive-purge",
            "r3men-bed",
        }
        completed_before_promotion = {
            migration_id
            for migration_id, _component, _detector, _reason in entries()
            if not migration_id.startswith("main-b0c7efe-")
        }
        self.assertEqual(
            recommended(installed, completed=completed_before_promotion),
            {
                "cartographer",
                "macros",
                "save-config-restart",
                "abort_homing",
                "screws_tilt_adjust",
                "kamp-adaptive-purge",
            },
        )

    def test_release_catalog_does_not_reuse_test_branch_ids(self):
        self.assertFalse(
            any(migration_id.startswith("integration-") for migration_id, *_ in entries())
        )

    def test_installer_tracks_motor_ready_restart_update(self):
        self.assertIn(
            "installer-protected-motor-ready-v1",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "save-config-restart"
            },
        )

    def test_every_catalog_component_has_a_direct_dispatch_and_label(self):
        menu = UPDATE_MENU.read_text(encoding="utf-8")
        for component in KNOWN_COMPONENTS:
            self.assertIn(component, menu)

    def test_main_menu_surfaces_pending_update_actions(self):
        menu = MAIN_MENU.read_text(encoding="utf-8")
        self.assertIn("migration_pending_component_count", menu)
        self.assertIn("ACTION(S) PENDING", menu)
        self.assertIn("INSTALLER UPDATE AVAILABLE", menu)
        self.assertIn("UP TO DATE", menu)
        self.assertIn("NOT CHECKED", menu)
        self.assertIn("CHECK FAILED", menu)
        self.assertIn("Check for installer updates", menu)
        self.assertIn("ls-remote --heads origin", menu)
        self.assertIn("Update installer / apply updates", menu)

    def test_update_plan_keeps_terminal_input_available_to_installers(self):
        menu = UPDATE_MENU.read_text(encoding="utf-8")
        self.assertIn("read -r component <&3", menu)
        self.assertIn('done 3< "$components_file"', menu)

    def test_macros_repairs_explicitly_require_a_code_restart(self):
        menu = UPDATE_MENU.read_text(encoding="utf-8")
        restart_case = re.search(
            r"migration_component_restart_kind\(\) \{(.*?)\n\}",
            menu,
            re.DOTALL,
        )
        self.assertIsNotNone(restart_case)
        self.assertRegex(
            restart_case.group(1),
            r"(?:^|\|)macros(?:\||\))[^\n]*\n\s*echo code",
        )

    def test_fluidd_metadata_repair_only_requires_moonraker(self):
        menu = UPDATE_MENU.read_text(encoding="utf-8")
        restart_case = re.search(
            r"migration_component_restart_kind\(\) \{(.*?)\n\}",
            menu,
            re.DOTALL,
        )
        self.assertIsNotNone(restart_case)
        self.assertRegex(
            restart_case.group(1),
            r"fluidd\)[^\n]*\n\s*echo moonraker",
        )
        self.assertIn("migration_restart_moonraker", menu)
        self.assertIn("moonraker_restart_required=1", menu)

    def test_stale_fluidd_release_cache_reset_is_offered_once(self):
        update_id = "fluidd-stale-update-cache-v2"
        catalog_ids = {entry[0] for entry in entries()}
        self.assertIn(update_id, catalog_ids)
        previously_completed = catalog_ids - {update_id}
        self.assertEqual(recommended({"fluidd"}, previously_completed), {"fluidd"})

    def test_fluidd_cache_reset_restores_updater_before_final_restart(self):
        menu = UPDATE_MENU.read_text(encoding="utf-8")
        reset = re.search(
            r"migration_reset_fluidd_update_cache\(\) \((.*?)\n\)",
            menu,
            re.DOTALL,
        )
        self.assertIsNotNone(reset)
        body = reset.group(1)
        self.assertLess(body.index('disable "$config"'), body.index("migration_restart_moonraker"))
        self.assertLess(body.index("check-absent"), body.index('restore "$config" || return 1'))
        self.assertIn("trap", body)
        self.assertIn("migration_restart_moonraker || warn", body)
        self.assertIn('migration_reset_fluidd_update_cache \\', menu)
        self.assertIn("if ! migration_is_complete fluidd-stale-update-cache-v2; then", menu)

    def test_fluidd_metadata_verification_does_not_run_macro_layout_verifier(self):
        menu = UPDATE_MENU.read_text(encoding="utf-8")
        reconcile = re.search(
            r"migration_reconcile_fluidd_layout\(\) \{(.*?)\n\}",
            menu,
            re.DOTALL,
        )
        self.assertIsNotNone(reconcile)
        self.assertRegex(
            reconcile.group(1),
            r'(?s)fluidd\).*?release\.get\("project_owner"\).*?\nPY\n'
            r'\s*\[ "\$\?" -eq 0 \] \|\| return 1\n'
            r'\s*if ! migration_is_complete fluidd-stale-update-cache-v2; then\n'
            r'\s*python3 .*? check-fresh \|\| return 1\n'
            r'\s*fi\n(?:\s*#[^\n]*\n)*\s*return 0\n\s*;;',
        )

    def test_updater_can_back_up_and_restore_tracked_local_edits(self):
        menu = UPDATE_MENU.read_text(encoding="utf-8")
        self.assertIn("migration_restore_tracked_checkout", menu)
        self.assertIn("status --porcelain --untracked-files=no", menu)
        self.assertIn("diff --binary HEAD --", menu)
        self.assertIn("reset --hard HEAD", menu)
        self.assertIn("Untracked files are kept", menu)
        self.assertIn("migration_restore_tracked_checkout || return 1", menu)

    def test_updater_can_confirm_and_recover_a_diverged_checkout(self):
        menu = UPDATE_MENU.read_text(encoding="utf-8")
        self.assertIn('git pull --ff-only origin "$branch"', menu)
        self.assertIn("migration_replace_diverged_checkout", menu)
        self.assertIn("repository-refresh.sh", menu)
        self.assertIn("Any previous repository recovery backup will be deleted", menu)
        self.assertIn("including Git history and local files", menu)
        self.assertIn('migration_replace_diverged_checkout "$branch"', menu)

    def test_cartographer_refresh_records_shared_python_dependencies(self):
        menu = UPDATE_MENU.read_text(encoding="utf-8")
        self.assertIn("migration_record_refreshed_component", menu)
        self.assertIn(
            "dependencies='save-config-restart virtual-sdcard-guard'", menu
        )

    def test_virtual_sdcard_guard_is_a_direct_component(self):
        self.assertIn(
            "virtual-sdcard-upload-boundary-v1",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "virtual-sdcard-guard"
            },
        )

    def test_macros_track_demand_aware_case_fan_release(self):
        self.assertIn(
            "case-fan-demand-aware-release-v1",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_macros_track_managed_overrides_cleanup(self):
        self.assertIn(
            "managed-overrides-cleanup-v1",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_macros_track_1152_case_fan_release(self):
        self.assertIn(
            "case-fan-1152-release-v1",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_macros_track_passive_chamber_no_wait_update(self):
        self.assertIn(
            "test-low-chamber-no-wait-v1",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_macros_track_low_chamber_target_policy_update(self):
        self.assertIn(
            "test-low-chamber-target-policy-v2",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_macros_track_case_fan_firmware_scope_update(self):
        self.assertIn(
            "case-fan-firmware-scope-v1",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_macros_track_bed_assist_tolerance_update(self):
        self.assertIn(
            "m191-bed-assist-tolerance-v1",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_material_offsets_track_start_print_handoff_update(self):
        self.assertIn(
            "material-z-offsets-start-print-bridge-v2",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "material-z-offsets"
            },
        )

    def test_macros_track_surface_wrapper_preservation(self):
        self.assertIn(
            "macros-preserve-carto-surface-wrapper-v1",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_macros_track_firmware_independent_case_fan_release(self):
        self.assertIn(
            "case-fan-runtime-state-v2",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_macros_track_any_nonzero_case_fan_release(self):
        self.assertIn(
            "case-fan-any-direct-request-v3",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_macros_track_configurable_m191_settings(self):
        self.assertIn(
            "m191-configurable-settings-v1",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_macros_track_m191_circulation_cycle(self):
        self.assertIn(
            "m191-circulation-cycle-v3",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_macros_track_m191_chamber_temperature_report(self):
        self.assertIn(
            "m191-chamber-temperature-report-v1",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_m191_bed_move_wait_is_offered_once_to_installed_macros(self):
        update_id = "m191-circulation-bed-move-wait-v1"
        self.assertIn(
            (update_id, "macros", "is_macros"),
            {entry[:3] for entry in entries()},
        )
        catalog_ids = {entry[0] for entry in entries()}
        self.assertEqual(
            recommended({"macros"}, catalog_ids - {update_id}), {"macros"}
        )
        self.assertEqual(recommended({"macros"}, catalog_ids), set())
        self.assertEqual(recommended(set(), catalog_ids - {update_id}), set())

    def test_macros_track_immediate_case_fan_release(self):
        self.assertIn(
            "case-fan-immediate-start-release-v5",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_macros_track_prtouch_safe_xy_cleanup_pass_through(self):
        self.assertIn(
            "prtouch-safe-xy-cleanup-pass-through-v4",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_macros_track_prtouch_safe_xy_followup_preservation(self):
        self.assertIn(
            "prtouch-safe-xy-followup-preserve-v5",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "macros"
            },
        )

    def test_axis_twist_tracks_manual_removal_but_never_recommends_it(self):
        self.assertIn(
            "axis-twist-stock-restoration-v1",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "axis-twist-removal"
            },
        )

        self.assertFalse(any(component == "axis_twist_compensation" for _, component, _, _ in entries()))
        self.assertEqual(sum(component == "axis-twist-removal" for _, component, _, _ in entries()), 1)
        self.assertEqual(recommended({"axis-twist-removal"}), set())

    def test_screws_tilt_tracks_probe_aware_points(self):
        self.assertIn(
            "screws-tilt-probe-aware-points-v1",
            {
                migration_id
                for migration_id, component, _detector, _reason in entries()
                if component == "screws_tilt_adjust"
            },
        )

if __name__ == "__main__":
    unittest.main()
