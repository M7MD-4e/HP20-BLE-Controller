"""Logs folder unified: the shadowing copy in `atk_hp20` is gone, the location doesn't depend on cwd, and an old folder gets a hint.

Before the fix: `atk_hp20.py` redefined `default_logs_dir` at line 148 (= `os.getcwd()/logs`),
shadowing the `logs.py` version (= parent of the program folder/logs), so each way of starting it used a different logs folder.
"""
import os
import tempfile
import unittest

import atk_hp20 as app_mod
import logs


class TestSingleImplementation(unittest.TestCase):
    def test_atk_hp20_no_longer_shadows_logs(self):
        self.assertIs(app_mod.default_logs_dir, logs.default_logs_dir,
                      "atk_hp20 must not have a second default_logs_dir")

    def test_dir_is_program_dir_not_cwd(self):
        """Starting from any cwd lands in the same place (double-click / shortcut / command line agree)."""
        expected = logs.default_logs_dir()
        old_cwd = os.getcwd()
        tmp = tempfile.mkdtemp(prefix="hp20_cwd_")
        try:
            os.chdir(tmp)
            self.assertEqual(logs.default_logs_dir(), expected)
        finally:
            os.chdir(old_cwd)
        self.assertTrue(expected.endswith("logs"))
        # structural assertion: logs is a sibling of the winapp package (repo folder name not hard-coded)
        winapp_dir = os.path.dirname(os.path.abspath(logs.__file__))
        self.assertEqual(os.path.dirname(expected), os.path.dirname(winapp_dir))


class TestFrozenLogsDir(unittest.TestCase):
    """When packaged as an exe (sys.frozen), logs go to logs/ next to the exe instead of guessing where winapp is."""

    def test_frozen_uses_exe_directory(self):
        import sys as _sys
        had = hasattr(_sys, "frozen")
        old_frozen = getattr(_sys, "frozen", None)
        old_exe = _sys.executable
        try:
            _sys.frozen = True
            _sys.executable = r"C:\apps\HP20\HP20-Controller.exe"
            self.assertEqual(logs.default_logs_dir(), r"C:\apps\HP20\logs")
        finally:
            if had:
                _sys.frozen = old_frozen
            else:
                del _sys.frozen
            _sys.executable = old_exe

    def test_source_mode_unchanged(self):
        self.assertFalse(getattr(__import__("sys"), "frozen", False))
        self.assertTrue(logs.default_logs_dir().endswith("logs"))


class TestLegacyHint(unittest.TestCase):
    def setUp(self):
        self.cwd = tempfile.mkdtemp(prefix="hp20_legacy_")
        self.new_dir = os.path.join(tempfile.mkdtemp(prefix="hp20_new_"), "logs")

    def test_no_old_dir_no_hint(self):
        self.assertIsNone(logs.legacy_logs_hint(self.new_dir, cwd=self.cwd))

    def test_old_dir_without_csv_no_hint(self):
        old = os.path.join(self.cwd, "logs")
        os.makedirs(old)
        open(os.path.join(old, "readme.txt"), "w").close()
        self.assertIsNone(logs.legacy_logs_hint(self.new_dir, cwd=self.cwd))

    def test_old_dir_with_csv_gives_hint(self):
        old = os.path.join(self.cwd, "logs")
        os.makedirs(old)
        open(os.path.join(old, "hp20_curve_20260101_101010.csv"), "w").close()
        hint = logs.legacy_logs_hint(self.new_dir, cwd=self.cwd)
        self.assertIsNotNone(hint)
        self.assertIn(old, hint)
        self.assertIn(self.new_dir, hint)
        self.assertTrue(hint.startswith("Found old logs folder"))

    def test_same_dir_no_hint(self):
        old = os.path.join(self.cwd, "logs")
        os.makedirs(old)
        open(os.path.join(old, "a.csv"), "w").close()
        self.assertIsNone(logs.legacy_logs_hint(old, cwd=self.cwd))


def _app_or_skip(test, patch_hint=None):
    import tkinter as tk
    try:
        root = tk.Tk()
    except Exception as exc:  # noqa: BLE001
        test.skipTest(f"no display available: {exc}")
        return None, None
    opts = app_mod.build_parser().parse_args(["--sim"])
    original_auto = app_mod.should_auto_connect
    original_hint = app_mod.legacy_logs_hint
    app_mod.should_auto_connect = lambda _o: False
    if patch_hint is not None:
        app_mod.legacy_logs_hint = patch_hint
    try:
        app = app_mod.Hp20App(root, opts)
    finally:
        app_mod.should_auto_connect = original_auto
        app_mod.legacy_logs_hint = original_hint
    root.update()
    return root, app


class TestStartupReportsLogDir(unittest.TestCase):
    """Acceptance requirement: at startup, write "the logs folder actually used" to the log/status bar."""

    def setUp(self):
        self.root, self.app = _app_or_skip(self)
        self.text = self.app.raw_text.get("1.0", "end") if self.app else ""

    def tearDown(self):
        if getattr(self, "app", None) is not None:
            try:
                self.app._on_close()
            except Exception:  # noqa: BLE001
                pass

    def test_startup_logs_real_directory(self):
        self.assertIn("Logs folder:", self.text)
        self.assertIn(logs.default_logs_dir(), self.text)


class TestStartupLegacyHint(unittest.TestCase):
    def test_hint_is_logged_when_present(self):
        root, app = _app_or_skip(self, patch_hint=lambda _d: "Found old logs folder OLD; new logs are written to NEW")
        try:
            self.assertIsNotNone(app)
            text = app.raw_text.get("1.0", "end")
            self.assertIn("Found old logs folder OLD; new logs are written to NEW", text)
        finally:
            if app is not None:
                try:
                    app._on_close()
                except Exception:  # noqa: BLE001
                    pass


if __name__ == "__main__":
    unittest.main()
