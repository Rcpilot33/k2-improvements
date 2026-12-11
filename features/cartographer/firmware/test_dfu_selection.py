"""Exercise recovery selections with real image checksums and a fake USB writer."""
import os
from pathlib import Path
import shutil
import subprocess
import unittest


SCRIPT = Path(__file__).resolve().parent / "dfu/recover.sh"
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"


@unittest.skipUnless(Path(BASH).exists(), "bash required")
class RecoveryTests(unittest.TestCase):
    def run_menu(self, hardware, choice, answer="y", plugin_ok=True):
        shell = """
lsusb() { echo 'ID 0483:df11'; }
python3() {
    if [ "$2" = --check-plugin ]; then echo PLUGIN_CHECK; return "$CHECK_RESULT"; fi
    printf 'MOCK_WRITE %s\\n' "$*"
}
. "$0" <<< "$ANSWERS"
"""
        return subprocess.run([BASH, "-c", shell, SCRIPT.as_posix()],
                              capture_output=True, text=True,
                              env=dict(os.environ, ANSWERS=f"{hardware}\ny\n{choice}\n{answer}",
                                       CHECK_RESULT="0" if plugin_ok else "3"))

    def test_only_combined_image_goes_to_dfu_base(self):
        for hw, option, image in [
            (2, 1, "V4_6.2.0_USB_full"), (2, 2, "V4_6.2.0_USB_lite"),
            (2, 3, "V4_6.0.0_USB_full"), (2, 4, "V4_6.0.0_USB_lite"),
            (1, 1, "V3_6.1.0_USB_full"), (1, 2, "V3_6.1.0_USB_lite"),
            (1, 3, "V3_5.1.0_USB_full"), (1, 4, "V3_5.1.0_USB_lite"),
        ]:
            with self.subTest(image=image):
                result = self.run_menu(hw, option)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                writes = [l for l in result.stdout.splitlines() if l.startswith("MOCK_WRITE")]
                self.assertEqual(len(writes), 1, result.stdout + result.stderr)
                self.assertIn(image + "_combined.bin --address 0x08000000", writes[0])
                self.assertEqual("PLUGIN_CHECK" in result.stdout, "6.2.0" in image)

    def test_plugin_failure_or_cancel_never_writes(self):
        denied = self.run_menu(2, 1, plugin_ok=False)
        self.assertNotEqual(denied.returncode, 0)
        self.assertNotIn("MOCK_WRITE", denied.stdout)
        cancelled = self.run_menu(2, 2, answer="n")
        self.assertEqual(cancelled.returncode, 0)
        self.assertNotIn("MOCK_WRITE", cancelled.stdout)
