import copy
import unittest

import verify_fluidd_layout as verifier


def configured_namespace():
    categories = [
        {"id": "carto", "name": "Cartographer Calibration"},
        {"id": "chamber", "name": "Chamber Heating"},
        {"id": "offsets", "name": "Z Offsets"},
    ]
    stored = [
        {
            "name": name,
            "categoryId": "carto",
            "visible": name not in verifier.cartographer_layout.ORCA_SELECTOR_NAMES,
        }
        for name in verifier.CARTOGRAPHER_MACROS
    ]
    stored.extend(
        [
            {"name": "BED_ASSIST", "categoryId": "chamber"},
            {"name": "GLOBAL_Z_OFFSETS_CARTO", "categoryId": "offsets"},
            {"name": "MATERIAL_Z_OFFSETS", "categoryId": "offsets"},
        ]
    )
    namespace = verifier.camera_layout.merge_layout({"macros": {"categories": categories, "stored": stored}})
    return verifier.mesh_layout.merge_layout(namespace)


class VerifyFluiddLayoutTests(unittest.TestCase):
    def test_four_prtouch_buttons_fresh_and_upgrade(self):
        layout = verifier.mesh_layout
        for earlier in ({}, {"macros": {"categories": [{"id": "0", "name": "Uncategorized"}],
                                       "stored": [{"name": "PR_TOUCH_MESH_MODE", "visible": True},
                                                  {"name": "pr_touch_mesh_toggle", "categoryId": "0",
                                                   "visible": True}]}}):
            result = layout.merge_layout(earlier)
            self.assertEqual(result, layout.merge_layout(result))
            verifier.verify_layout(result, "prtouch-adaptive-mesh")
            stored = result["macros"]["stored"]
            self.assertEqual(len(stored), 5)
            self.assertEqual({item["categoryId"] for item in stored}, {layout.CATEGORY_ID})
            self.assertEqual({item["alias"] for item in stored if item["visible"]},
                             {"Adaptive", "Saved", "Toggle", "Status"})
            status = next(item for item in stored if item.get("alias") == "Status")
            self.assertFalse(status["disabledWhilePrinting"])
            status["disabledWhilePrinting"] = True
            with self.assertRaisesRegex(verifier.VerificationError, "availability"):
                verifier.verify_layout(result, "prtouch-adaptive-mesh")

    def test_mesh_upgrade_preserves_custom_category_and_unrelated_buttons(self):
        original = {"macros": {"categories": [{"id": "personal", "name": "My tools"}],
                               "stored": [{"name": "PR_TOUCH_MESH_TOGGLE", "categoryId": "personal",
                                           "alias": "My toggle", "visible": True, "color": "#123456"},
                                          {"name": "BED_ASSIST", "categoryId": "personal"}]}}
        before = copy.deepcopy(original)
        updated = verifier.mesh_layout.merge_layout(original)
        self.assertEqual(before, original)
        self.assertEqual(updated["macros"]["stored"][0]["categoryId"], "personal")
        self.assertEqual(updated["macros"]["stored"][0]["alias"], "My toggle")
        self.assertEqual(updated["macros"]["stored"][0]["color"], "#123456")
        self.assertEqual(updated["macros"]["stored"][1], original["macros"]["stored"][1])
        verifier.verify_layout(updated, "prtouch-adaptive-mesh")

    def test_all_slicer_modes_match_installer_layout(self):
        for mode in ("creality", "orca", "both"):
            namespace = verifier.cartographer_layout.merge_layout({}, True, mode)
            verifier.verify_layout(namespace, "cartographer-plate-workflow", mode)

    def test_accepts_all_supported_component_layouts(self):
        namespace = configured_namespace()
        for component in verifier.COMPONENT_MACROS:
            verifier.verify_layout(namespace, component)

    def test_rejects_missing_stored_metadata(self):
        with self.assertRaisesRegex(
            verifier.VerificationError, "BED_ASSIST has no stored Fluidd metadata"
        ):
            verifier.verify_layout({"macros": {}}, "macros")

    def test_rejects_orphaned_category(self):
        namespace = configured_namespace()
        target = next(
            item
            for item in namespace["macros"]["stored"]
            if item["name"] == "MATERIAL_Z_OFFSETS"
        )
        target["categoryId"] = "missing"
        with self.assertRaisesRegex(verifier.VerificationError, "no valid"):
            verifier.verify_layout(namespace, "material-z-offsets")

    def test_rejects_named_uncategorized_category(self):
        namespace = configured_namespace()
        namespace["macros"]["categories"].append(
            {"id": "generic", "name": "Uncategorized"}
        )
        target = next(
            item
            for item in namespace["macros"]["stored"]
            if item["name"] == "GLOBAL_Z_OFFSETS_CARTO"
        )
        target["categoryId"] = "generic"
        with self.assertRaisesRegex(verifier.VerificationError, "remains in Uncategorized"):
            verifier.verify_layout(namespace, "global-touch-offsets")

    def test_plate_workflow_requires_visible_named_selectors(self):
        namespace = configured_namespace()
        hidden = copy.deepcopy(namespace)
        target = next(
            item
            for item in hidden["macros"]["stored"]
            if item["name"] == "A12_CARTO_SELECT_TEXTURED_PEI"
        )
        target["visible"] = False
        verifier.verify_layout(hidden, "cartographer")
        with self.assertRaisesRegex(verifier.VerificationError, "incorrect selector visibility"):
            verifier.verify_layout(hidden, "cartographer-plate-workflow")

    def test_rejects_unknown_component(self):
        with self.assertRaisesRegex(verifier.VerificationError, "unsupported"):
            verifier.verify_layout(configured_namespace(), "unknown")


if __name__ == "__main__":
    unittest.main()
