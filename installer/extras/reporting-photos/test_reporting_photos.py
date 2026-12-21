"""Test with a disposable camera helper. Never open a real camera."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import manage as m


BASH = shutil.which("bash") or "C:/Program Files/Git/bin/bash.exe"


class PhotoGuard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="k2-reporting-photos-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.target = self.base / "ai_capture"
        self.rom = self.base / "factory"
        self.original = b'#!/bin/sh\nprintf "called <%s>\\n" "$@"\nexit 23\n'
        for path in (self.target, self.rom, self.base / "master-server"):
            path.write_bytes(self.original)
            path.chmod(0o755)
        digest = hashlib.sha256(self.original).hexdigest()
        settings = patch.multiple(m, BIN=self.base, FACTORY=self.rom, IMAGES=self.base,
                                  CAPTURE=digest, SERVERS={"master-server": digest})
        settings.start()
        self.addCleanup(settings.stop)
        pidof = patch.object(m.subprocess, "call", return_value=1)
        self.pidof = pidof.start()
        self.addCleanup(pidof.stop)

    def test_opt_in_update_and_restore(self):
        self.assertFalse(m.manage("update"))
        self.assertEqual(self.target.read_bytes(), self.original)
        self.assertTrue(m.manage("install"))
        self.assertEqual(self.target.read_bytes(), m.GUARD)
        with patch.object(m, "replace", side_effect=AssertionError):
            self.assertTrue(m.manage("check"))
            self.assertTrue(m.manage("update"))
            self.assertTrue(m.manage("install"))
        self.assertTrue(m.manage("remove"))
        self.assertTrue(m.manage("remove"))
        self.assertFalse(m.manage("update"))
        self.assertEqual(self.target.read_bytes(), self.original)
        self.assertEqual(self.rom.read_bytes(), self.original)

    @unittest.skipUnless(Path(BASH).is_file(), "bash required")
    def test_only_reporting_requests_stop_before_factory(self):
        m.manage("install")
        script = self.target.read_bytes().replace(b"/rom/usr/bin/ai_capture", b"./factory")
        for args in (("0", "key610_capture.bmp"), ("0", "error_capture.bmp"),
                     ("0", "main_capture.bmp"), ("0", "ai_model_capture.bmp"),
                     ("1",), ("0",), ("1", "error_capture.bmp"), ("0", "custom name.bmp")):
            result = subprocess.run([BASH, "-c", script.decode(), "ai_capture", *args],
                                    cwd=self.base, capture_output=True, text=True, timeout=5)
            if args in (("0", "key610_capture.bmp"), ("0", "error_capture.bmp")):
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stdout, "Reporting photo blocked\n")
            else:
                self.assertEqual(result.returncode, 23, result.stderr)
                self.assertEqual(result.stdout, "".join("called <%s>\n" % a for a in args))

    def test_preserves_custom_files_and_incompatible_builds(self):
        for path in (self.target, self.rom, self.base / "master-server"):
            path.write_bytes(b"custom")
            for action in ("install", "update", "remove"):
                with self.assertRaises(RuntimeError):
                    m.manage(action)
                self.assertEqual(path.read_bytes(), b"custom")
            path.write_bytes(self.original)
        m.manage("install")
        self.target.write_bytes(m.GUARD + b"# local edit\n")
        with self.assertRaises(RuntimeError):
            m.manage("remove")
        self.assertTrue(self.target.read_bytes().endswith(b"# local edit\n"))

    def test_busy_stale_or_failed_install_is_retryable(self):
        self.pidof.return_value = 0
        with self.assertRaises(RuntimeError):
            m.manage("install")
        self.pidof.return_value = 1
        for name in m.REQUESTS:
            stale = self.base / name
            stale.write_bytes(b"untouched")
            with self.assertRaises(RuntimeError):
                m.manage("install")
            self.assertEqual(stale.read_bytes(), b"untouched")
            stale.unlink()
        with patch.object(os, "replace", side_effect=OSError):
            with self.assertRaises(OSError):
                m.manage("install")
        self.assertFalse(list(self.base.glob(".reporting-photos-*")))
        self.assertEqual(self.target.read_bytes(), self.original)
        self.assertTrue(m.manage("install"))


if __name__ == "__main__":
    unittest.main()
