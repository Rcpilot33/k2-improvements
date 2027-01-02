import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"
ENTRIES = ("bootstrap.sh", "bootstrap/bootstrap.sh", "menu.sh")


@unittest.skipUnless(Path(BASH).is_file(), "bash required")
class ModelRoutingTests(unittest.TestCase):
    def run_entry(self, entry, model, tools, *args, branch="", structure="0", board="CR0CN200400C10"):
        # Stop at the first install operation. Exercise the real entry script,
        # including its relative paths, without running an install on this host.
        harness = """
        PATH="$(cd "$TOOLS" && pwd):/usr/bin:$PATH"
        get_sn_mac.sh() {
            case "$1" in
                model) echo "$MODEL" ;;
                board) echo "$BOARD" ;;
                structure_version) echo "$STRUCTURE" ;;
            esac
        }
        exec 3>&2
        stop_install() { echo "reached-install ${BRANCH:-}" >&3; exit 73; }
        exec() { stop_install; }
        mkdir() { stop_install; }
        rm() { stop_install; }
        mktemp() { stop_install; }
        sh() { stop_install; }
        . "$0"
        """
        return subprocess.run(
            [BASH, "-c", harness, (ROOT / entry).as_posix(), *args],
            env=dict(os.environ, MODEL=model, TOOLS=tools.as_posix(), K2_BRANCH=branch,
                     STRUCTURE=structure, BOARD=board),
            capture_output=True, text=True, timeout=10, cwd=ROOT,
        )

    def test_public_entry_points(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = Path(tmp)
            for entry in ENTRIES:
                for model in ("F008", "F012", "F021", "F099", ""):
                    with self.subTest(entry=entry, model=model):
                        result = self.run_entry(entry, model, tools)
                        if model in ("F008", "F012", "F021"):
                            expected = "reached-install" if entry == "menu.sh" else "reached-install main"
                            self.assertIn(expected, result.stderr)
                            self.assertEqual(result.returncode, 73, result.stderr)
                        else:
                            self.assertEqual(result.returncode, 1, result.stderr)
                            self.assertNotIn("reached-install", result.stderr)
                            self.assertIn(model or "unknown", result.stdout + result.stderr)

    def test_shared_release_command_selects_main_for_all_models(self):
        command = (
            "python3 -c 'import urllib.request; urllib.request.urlretrieve("
            '"https://raw.githubusercontent.com/Rcpilot33/k2-improvements/main/bootstrap.sh", '
            '"/tmp/bootstrap.sh")\' && sh /tmp/bootstrap.sh --menu'
        )
        for guide in ("README.md", "INSTALL.md", "K2-STANDARD.md"):
            with self.subTest(guide=guide):
                self.assertIn(command, (ROOT / guide).read_text(encoding="utf-8").splitlines())
        with tempfile.TemporaryDirectory() as tmp:
            for entry in ("bootstrap.sh", "bootstrap/bootstrap.sh"):
                for model in ("F021", "F012", "F008"):
                    with self.subTest(entry=entry, model=model):
                        result = self.run_entry(entry, model, Path(tmp), "--menu")
                        self.assertEqual(result.returncode, 73, result.stderr)
                        self.assertIn("reached-install main", result.stderr)

    def test_standard_bootstrap_blocks_unverified_profiles_before_entware(self):
        with tempfile.TemporaryDirectory() as tmp:
            for structure in ("1", "2", "", "00"):
                with self.subTest(structure=structure):
                    result = self.run_entry("bootstrap/bootstrap.sh", "F021", Path(tmp), structure=structure)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("structure_version 0", result.stderr)
                    self.assertNotIn("reached-install", result.stderr)
            result = self.run_entry("bootstrap/bootstrap.sh", "F021", Path(tmp), board="CR0CN240319C13")
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("CR0CN200400C10", result.stderr)

    def test_plus_menu_browse_diagnostics_and_exit(self):
        self.check_menu("F008", "K2 PLUS INSTALLER")

    def test_pro_menu_browse_diagnostics_and_exit(self):
        self.check_menu("F012", "K2 PRO INSTALLER")

    def test_standard_menu_browse_diagnostics_and_exit(self):
        self.check_menu("F021", "K2 INSTALLER")

    def test_unverified_standard_menu_only_offers_installer_refresh(self):
        result = self.run_menu("F021", structure="2")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(b"structure_version 0", result.stderr)
        self.assertIn(b"Update installer files only?", result.stdout)
        self.assertNotIn(b"Repair the listed bootstrap", result.stdout)
        self.assertNotIn(b"INSTALL OR CHANGE SETUP", result.stdout)

    def run_menu(self, model, structure="0"):
        # Run the entry point with its lock and state confined to the fixture.
        menu = (ROOT / "menu.sh").read_text().replace(
            "INSTALLER_LOCK=/tmp/k2-improvements-installer.lock",
            'INSTALLER_LOCK="$FIXTURE/menu.lock"',
        )
        with tempfile.TemporaryDirectory() as tmp:
            harness = """
            K2_MENU_LOCK_PID=$$
            get_sn_mac.sh() {
                case "$1" in
                    board) echo CR0CN200400C10 ;;
                    structure_version) echo "$STRUCTURE" ;;
                    *) echo "$MODEL" ;;
                esac
            }
            id() { echo 0; }
            clear() { :; }
            python3() {
                if [ "$1" = -B ] && [ "$2" = "$INSTALLER_DIR/scripts/printer_baseline.py" ]; then
                    echo baseline-report
                else
                    return 1
                fi
            }
            """
            return subprocess.run(
                [BASH, "-c", harness + menu, (ROOT / "menu.sh").as_posix()],
                input=b"n\n2\n0\n1\n\n0\n", capture_output=True, timeout=30,
                env=dict(os.environ, MODEL=model, STRUCTURE=structure,
                         FIXTURE=Path(tmp).as_posix(), HOME=Path(tmp).as_posix(),
                         MIGRATION_STATE_DIR=(Path(tmp) / "updates").as_posix()),
            )

    def check_menu(self, model, title):
        result = self.run_menu(model)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        output = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout.decode())
        self.assertIn(title, [line.strip() for line in output.splitlines()])
        self.assertLess(output.index(title), output.index("INSTALL OR CHANGE SETUP"))
        status = output.split("SYSTEM STATUS AND DIAGNOSTICS", 1)[1]
        self.assertNotIn("baseline-report", status)
        self.assertLess(status.index("Setup profile"), status.index(title))

    def test_standard_missing_macro_files_are_quiet(self):
        for existing in (None, "main.cfg", "m191.cfg"):
            with self.subTest(existing=existing), tempfile.TemporaryDirectory() as tmp:
                if existing:
                    custom = Path(tmp) / "custom"
                    custom.mkdir()
                    content = b"[gcode_macro _K2_STANDARD]\n" if existing == "m191.cfg" else b""
                    (custom / existing).write_bytes(content)
                result = subprocess.run(
                    [BASH, "-c", '. "$INSTALLER_DIR/installer/detect/features.sh" && is_macros'],
                    env=dict(os.environ, INSTALLER_DIR=ROOT.as_posix(),
                             K2_PRINTER_MODEL="F021", PRINTER_CFG_DIR=Path(tmp).as_posix()),
                    capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout + result.stderr, "")

    def test_fixed_purge_fresh_upgrade_and_model_scope(self):
        harness = """
        set -e
        get_sn_mac.sh() { echo "$K2_PRINTER_MODEL"; }
        python3() { "$K2_PYTHON" "$@"; }
        # Isolate Klipper extras, unrelated installers and restart markers.
        ln() {
            case "$3" in
                /usr/share/klipper/*) return 0 ;;
                */printer_data/config/custom/*) cp "$2" "$3" ;;
                *) exit 33 ;;
            esac
        }
        rm() { :; }
        touch() { :; }
        sh() { :; }
        . "$0"
        . "$INSTALLER_DIR/installer/detect/features.sh"
        is_macros
        """
        for model, upgrade in (("F021", False), ("F021", True), ("F012", False), ("F008", False)):
            with self.subTest(model=model, upgrade=upgrade), tempfile.TemporaryDirectory() as tmp:
                cfg = Path(tmp) / "printer_data/config"
                custom = cfg / "custom"
                custom.mkdir(parents=True)
                main = custom / "main.cfg"
                main.write_bytes(b"[include bed_mesh.cfg]\n[include m191.cfg]\n[include overrides.cfg]\n")
                (custom / "bed_mesh.cfg").touch()
                (custom / "m191.cfg").write_bytes(b"[gcode_macro _K2_STANDARD]\n" if model == "F021" else b"")
                (custom / "overrides.cfg").write_bytes(b"# keep my settings\n")
                if upgrade:
                    (custom / "cartographer.cfg").touch()
                    (custom / "start_print.cfg").touch()
                    with main.open("ab") as out:
                        out.write(b"[include start_print.cfg]\n[include start_print_pro.cfg]\n")
                script = ROOT / "features/macros/start_print/install.sh"
                def install():
                    return subprocess.run(
                        [BASH, "-c", harness, script.as_posix(), "--no-restart"],
                        env=dict(os.environ, HOME=Path(tmp).as_posix(), INSTALLER_DIR=ROOT.as_posix(),
                                 K2_PRINTER_MODEL=model, PRINTER_CFG_DIR=cfg.as_posix(),
                                 K2_PYTHON=Path(sys.executable).as_posix()),
                        text=True, capture_output=True, timeout=25)
                for _ in range(2):
                    result = install()
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                purge = custom / "k2_standard_purge.cfg"
                self.assertEqual(purge.exists(), model == "F021")
                self.assertEqual(main.read_text().splitlines().count("[include k2_standard_purge.cfg]"),
                                 int(model == "F021"))
                self.assertEqual((custom / "overrides.cfg").read_bytes(), b"# keep my settings\n")
                self.assertFalse((custom / "Line_Purge.cfg").exists())
                if upgrade:
                    purge.write_bytes(b"# custom content\n")
                    self.assertNotEqual(install().returncode, 0)
                    self.assertEqual(purge.read_bytes(), b"# custom content\n")

    def test_standard_assist_excludes_cartographer_and_partial_conversion(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "custom").mkdir()
            script = """
            . "$0"
            standard_trial_profile() { return 0; }
            standard_bed_assist_supported
            """
            for path, content in (("printer.cfg", "[cartographer]"),
                                  ("printer.cfg", "[mcu cartographer]"),
                                  ("custom/cartographer.cfg", ""),
                                  ("custom/.cartographer-install-pending", "")):
                with self.subTest(path=path, content=content):
                    (cfg / "printer.cfg").write_text("[prtouch_v3]")
                    (cfg / path).write_text(content)
                    result = subprocess.run(
                        [BASH, "-c", script, (ROOT / "installer/detect/printer_fw.sh").as_posix()],
                        env=dict(os.environ, PRINTER_CFG_DIR=cfg.as_posix(), K2_PRINTER_MODEL="F021"))
                    self.assertEqual(result.returncode, 1)
                    (cfg / path).unlink()

    def test_standard_fresh_and_upgrade_fan_profile(self):
        for upgrade, trial in ((False, False), (True, False), (False, True), (True, True)):
            with self.subTest(upgrade=upgrade, trial=trial), tempfile.TemporaryDirectory() as tmp:
                cfg = Path(tmp) / "printer_data/config"
                custom = cfg / "custom"
                custom.mkdir(parents=True)
                (Path(tmp) / "klipper/klippy/extras").mkdir(parents=True)
                (custom / "start_print_pro.cfg").touch()
                main = custom / "main.cfg"
                main.write_bytes(b"[include start_print_pro.cfg]\n[include user.cfg]\n")
                if upgrade:
                    with main.open("ab") as out:
                        out.write(b"[include m191_settings.cfg]\n[include k2_m141_guard.cfg]\n")
                    (custom / "m191.cfg").write_bytes(b"[gcode_macro BED_ASSIST]\n")
                    (custom / "overrides.cfg").write_bytes(
                        b"[gcode_macro _START_PRINT_VARS]\nvariable_offset_PLA: -0.12\ngcode:\n")
                harness = """
                set -e
                get_sn_mac.sh() {
                    case "$1" in
                        model) echo F021 ;;
                        board) echo CR0CN200400C10 ;;
                        structure_version) echo 0 ;;
                    esac
                }
                # Supply the installed firmware log without touching a printer.
                .() {
                    if [[ "$1" == */detect/printer_fw.sh ]]; then
                        builtin source "$1"
                        detect_installed_firmware() { echo "$FW"; }
                    else
                        builtin source "$1"
                    fi
                }
                python3() {
                    case "$1" in
                        */configure_fluidd_layout.py) test "$K2_PRINTER_MODEL" = F021 ;;
                        *) "$TEST_PYTHON" "$@" ;;
                    esac
                }
                ln() { cp "$2" "$3"; }
                sh() {
                    case "$1" in
                        */fluidd-ui-overlay/install.sh) return 0 ;;
                        *) command sh "$@" ;;
                    esac
                }
                touch() { [ "$1" = /tmp/k2-klippy-code-restart-required ] || command touch "$@"; }
                builtin source "$0"
                """
                for _ in range(2):
                    for part in ("m191", "overrides"):
                        script = ROOT / "features/macros" / part / "install.sh"
                        result = subprocess.run(
                            [BASH, "-c", harness, script.as_posix(), "--no-restart"],
                            env=dict(os.environ, HOME=Path(tmp).as_posix(), INSTALLER_DIR=ROOT.as_posix(),
                                     FW="1.1.8.3" if trial else "1.1.5.5",
                                     PRINTER_CFG_DIR=cfg.as_posix(), K2_PYTHON="python3",
                                     TEST_PYTHON=Path(sys.executable).as_posix()),
                            text=True, capture_output=True, timeout=20)
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                active = main.read_text().splitlines()
                self.assertIn("[include user.cfg]", active)
                self.assertEqual(active.count("[include m191.cfg]"), 1)
                self.assertNotIn("[include m191_settings.cfg]", active)
                self.assertNotIn("[include k2_m141_guard.cfg]", active)
                self.assertIn("[gcode_macro _K2_STANDARD]", (custom / "m191.cfg").read_text())
                overrides = (custom / "overrides.cfg").read_text()
                self.assertEqual(active.count("[include bed_assist_standard.cfg]"), int(trial))
                self.assertEqual(overrides.count("variable_bed_assist_enabled: 0"), int(trial))
                self.assertEqual(overrides.count("variable_standard_chamber_target: 0.0"), int(trial))
                self.assertEqual(overrides.count("variable_bed_assist_bed_target: 100.0"), int(trial))
                self.assertEqual(overrides.count("variable_heat_soak:"), 1)
                self.assertEqual(overrides.count("variable_bed_mesh_soak:"), 1)
                for module in ("k2_m191_settings_editor", "k2_standard_bed_assist"):
                    self.assertEqual((Path(tmp) / ("klipper/klippy/extras/" + module + ".py")).exists(), trial)
                self.assertFalse((Path(tmp) / "klipper/klippy/extras/k2_m141_guard.py").exists())
                self.assertEqual(overrides.count("probe_count:"), 1)
                if upgrade:
                    self.assertIn("variable_offset_PLA: -0.12", overrides)

    def test_standard_bootstrap_branch_selection(self):
        supported = ("main", "integration-testing", "development", "K2-standard-support",
                     "k2-standard-adaptive-mesh")
        with tempfile.TemporaryDirectory() as tmp:
            for entry in ("bootstrap.sh", "bootstrap/bootstrap.sh"):
                for branch in (*supported, "k2-pro-support", "plus-only"):
                    for args, env in ((("--branch", branch), "main"), (("--branch=" + branch,), "main"),
                                      ((), branch)):
                        with self.subTest(entry=entry, args=args, env=env):
                            result = self.run_entry(entry, "F021", Path(tmp), *args, branch=env)
                            if branch in supported:
                                self.assertEqual(result.returncode, 73, result.stderr)
                                self.assertIn(f"reached-install {branch}", result.stderr)
                            else:
                                self.assertEqual(result.returncode, 1)
                                self.assertNotIn("reached-install", result.stderr)

    def test_pro_bootstrap_branch_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            for entry in ("bootstrap.sh", "bootstrap/bootstrap.sh"):
                for requested in ("main", "integration-testing", "development", "k2-pro-support", "plus-only"):
                    for args, env_branch in ((("--branch", requested), "other"), ((), requested)):
                        with self.subTest(entry=entry, args=args, env_branch=env_branch):
                            result = self.run_entry(entry, "F012", Path(tmp), *args, branch=env_branch)
                            if requested != "plus-only":
                                self.assertEqual(result.returncode, 73)
                                self.assertIn(f"reached-install {requested}", result.stderr)
                            else:
                                self.assertEqual(result.returncode, 1)
                                self.assertNotIn("reached-install", result.stderr)

    def test_pro_conversion_reselects_installed_macros(self):
        with tempfile.TemporaryDirectory() as tmp:
            custom = Path(tmp) / "custom"
            custom.mkdir()
            (Path(tmp) / "printer.cfg").write_bytes(b"[include custom/main.cfg]\n")
            configs = ("start_print", "start_print_pro", "m191", "bed_mesh", "overrides")
            for name in configs:
                (custom / (name + ".cfg")).touch()
            includes = "".join("[include %s.cfg]\n" % name for name in configs)
            main = custom / "main.cfg"
            main.write_bytes((includes + "[include k2_prtouch_safe_xy.cfg]\n").encode("utf-8"))
            def check():
                return subprocess.run(
                    [BASH, "-c", '. "$1/installer/detect/features.sh"; is_macros',
                     "test", ROOT.as_posix()], env=dict(os.environ, K2_PRINTER_MODEL="F012",
                                                       PRINTER_CFG_DIR=Path(tmp).as_posix()),
                    timeout=10).returncode
            self.assertEqual(check(), 0)
            (custom / "cartographer.cfg").touch()
            self.assertEqual(check(), 1)
            main.write_bytes((includes + "#[include k2_prtouch_safe_xy.cfg]\n").encode("utf-8"))
            self.assertEqual(check(), 0)
