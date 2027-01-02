"""Exercise bootstrap and the menu command update on a temporary printer tree."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(os.name == "posix", "Requires POSIX executable and link semantics")
class MenuCommandTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.repo = self.base / "mnt/UDISK/root/k2-improvements"
        self.bin = self.base / "opt/bin"
        self.bin.mkdir(parents=True)
        self.command = self.bin / "k2"
        for name in ("bootstrap/prerequisites.sh", "bootstrap/bootstrap.sh", "installer/k2.sh",
                     "installer/menus/update.sh", "installer/migrations/catalog.sh"):
            dest = self.repo / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            text = (ROOT / name).read_text()
            for prefix in ("/mnt/UDISK/", "/opt/", "/tmp/k2-"):
                text = text.replace(prefix, str(self.base) + prefix)
            dest.write_text(text)
        (self.base / "tmp").mkdir()
        (self.repo / "menu.sh").write_text('echo "opened $PWD $1"\nexit 12\n')
        (self.repo / "bootstrap/repository-refresh.sh").write_text("exit 0\n")
        with (self.repo / "bootstrap/prerequisites.sh").open("a") as helpers:
            helpers.write("""
bootstrap_entware_ready() { return 0; }
bootstrap_checkout_ready() { return 0; }
bootstrap_home_ready() { return 0; }
""")
        model = self.bin / "get_sn_mac.sh"
        model.write_text('#!/bin/sh\necho "$K2_PRINTER_MODEL"\n')
        model.chmod(0o755)

    def shell(self, body, model="F008"):
        script = r'''
set -eu
. "$INSTALLER_DIR/bootstrap/prerequisites.sh"
. "$INSTALLER_DIR/installer/migrations/catalog.sh"
. "$INSTALLER_DIR/installer/menus/update.sh"
warn() { echo "$*" >&2; }
info() { echo "$*"; }
c_green() { echo "$*"; }
migration_require_idle() { return 0; }
mkdir -p "$MIGRATION_STATE_DIR"
if [ ! -f "$MIGRATION_COMPLETED" ]; then
    migration_catalog | awk -F'|' '$2 != "menu-command" {print $1}' > "$MIGRATION_COMPLETED"
fi
''' + body
        env = dict(os.environ, PATH=f"{self.bin}:/usr/bin:/bin", INSTALLER_DIR=str(self.repo),
                   K2_PRINTER_MODEL=model, K2_BRANCH="main", MIGRATION_STATE_DIR=str(self.base / "state"))
        result = subprocess.run(["sh", "-c", script], cwd=self.base, env=env,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_fresh_bootstrap_and_launch_from_another_directory(self):
        out = self.shell(r'''
sh "$INSTALLER_DIR/bootstrap/bootstrap.sh" --no-menu
is_menu_command
test -z "$(migration_pending_components)"
cd tmp
k2 "two words" || test "$?" = 12
test "$PWD" = "$OLDPWD/tmp"
''')
        self.assertIn(f"opened {self.repo} two words", out)
        self.assertFalse((self.repo / "menu.sh").stat().st_mode & 0o111)

    def test_existing_install_and_completed_migrations_do_not_touch_extras(self):
        out = self.shell(r'''
cp "$MIGRATION_COMPLETED" previous
migration_pending_components > plan
test "$(cat plan)" = menu-command
migration_apply_components plan
is_menu_command
echo installer-menu-command-v1 >> previous
cmp previous "$MIGRATION_COMPLETED"
test -z "$(migration_pending_components)"
''', model="F012")
        self.assertIn("does not require a restart", out)
        inode = self.command.stat().st_ino
        self.shell('install_menu_command F012; test -z "$(migration_pending_components)"', model="F012")
        self.assertEqual(inode, self.command.stat().st_ino)
        self.assertEqual(sorted(p.name for p in self.bin.iterdir()), ["get_sn_mac.sh", "k2"])

    def test_standard_command_upgrade_and_repeat_setup(self):
        self.shell(r'''
migration_pending_components > plan
test "$(cat plan)" = menu-command
migration_apply_components plan
is_menu_command
test -z "$(migration_pending_components)"
install_menu_command F021
is_menu_command
''', model="F021")

    def test_conflict_preserved_and_failed_upgrade_retries(self):
        self.command.write_text("#!/bin/sh\necho custom\n")
        self.command.chmod(0o755)
        for _ in range(2):
            self.shell(r'''
migration_pending_components > plan
test "$(cat plan)" = menu-command
if migration_apply_components plan; then exit 1; fi
test "$(migration_pending_components)" = menu-command
''')
            if self.command.is_symlink():
                self.assertEqual(os.readlink(self.command), "missing")
            else:
                self.assertEqual(self.command.read_text(), "#!/bin/sh\necho custom\n")
                self.command.unlink()
                self.command.symlink_to("missing")
        self.command.unlink()
        self.shell('migration_apply_components plan; is_menu_command; test -z "$(migration_pending_components)"')

    def test_unsupported_model_and_stale_plan(self):
        self.shell(r'''
test -z "$(migration_pending_components)"
if migration_repair_component menu-command; then exit 1; fi
''', model="unsupported")
        self.assertFalse(self.command.exists())
