"""Run the real camera migration planner against a disposable receipt directory."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"

@unittest.skipUnless(Path(BASH).is_file(), "bash required")
class RetiredCamera(unittest.TestCase):
    def test_stale_receipts_never_select_or_repair_pacing(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([BASH, "-ec", r"""
. installer/detect/features.sh
. installer/migrations/catalog.sh
. installer/menus/update.sh
echo stock-chamber-camera > "$MIGRATION_INSTALLED_SNAPSHOT"
migration_catalog | grep '|stock-chamber-camera|' > "$MIGRATION_STATE_DIR/entries"
migration_catalog() { cat "$MIGRATION_STATE_DIR/entries"; }
test -z "$(migration_pending_entries)"
if migration_component_applicable stock-chamber-camera; then exit 1; fi
if migration_repair_component stock-chamber-camera; then exit 2; fi
"""], cwd=ROOT, env=dict(os.environ, MIGRATION_STATE_DIR=tmp, K2_PRINTER_MODEL="F008"),
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
