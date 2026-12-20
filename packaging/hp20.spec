# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: one winapp code base, two targets.

  dist/HP20-Controller.exe   windowed (no console): double-click to use
  dist/hp20-cli.exe          console: --probe / --selftest / --sim / --scan-only output is visible

Build (run from the project root):
  python -m PyInstaller --noconfirm --clean packaging/hp20.spec

Notes:
- winapp/ is the only source of code; this folder only holds the entry shims;
- test_*.py is never imported, so it never ends up in the package (check build/*/Analysis-00.toc after a build);
- bleak / winrt use collect_all: the Windows BLE winrt projections are lazily loaded .pyd files
  that static analysis misses; they must be collected explicitly, or the exe starts but finds no devices.
"""
import os

from PyInstaller.utils.hooks import collect_all

_WINAPP = os.path.abspath(os.path.join(SPECPATH, "..", "winapp"))
_ENTRY_GUI = os.path.join(SPECPATH, "entry_gui.py")
_ENTRY_CLI = os.path.join(SPECPATH, "entry_cli.py")

datas, binaries, hiddenimports = [], [], []
for _pkg in ("bleak", "winrt"):
    _d, _b, _h = collect_all(_pkg)          # data + binaries (.pyd) + submodules
    datas += _d
    binaries += _b
    hiddenimports += _h

hiddenimports = list(dict.fromkeys(hiddenimports + [
    "winrt.windows.devices.bluetooth",
    "winrt.windows.devices.bluetooth.advertisement",
    "winrt.windows.devices.bluetooth.genericattributeprofile",
    "winrt.windows.devices.enumeration",
    "winrt.windows.foundation",
    "winrt.windows.foundation.collections",
    "winrt.windows.storage.streams",
    "winrt.system",
]))

# test frameworks and the packaging tools themselves stay out of the package
EXCLUDES = ["test", "unittest", "pytest", "nose2", "pip", "setuptools", "PyInstaller",
            "tkinter.test", "sqlite3"]


def _analysis(entry):
    return Analysis(
        [entry],
        pathex=[_WINAPP],
        binaries=binaries,
        datas=datas,
        hiddenimports=hiddenimports,
        hookspath=[],
        hooksconfig={},
        runtime_hooks=[],
        excludes=EXCLUDES,
        noarchive=False,
        optimize=0,
    )


# ------------------------------------------------------------------ GUI (onefile, windowed)
gui = _analysis(_ENTRY_GUI)
gui_pyz = PYZ(gui.pure, gui.zipped_data, cipher=None)
gui_exe = EXE(
    gui_pyz,
    gui.scripts,
    gui.binaries,
    gui.datas,
    [],
    name="HP20-Controller",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,                      # no console window
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)

# ------------------------------------------------------------------ CLI (onefile, console)
cli = _analysis(_ENTRY_CLI)
cli_pyz = PYZ(cli.pure, cli.zipped_data, cipher=None)
cli_exe = EXE(
    cli_pyz,
    cli.scripts,
    cli.binaries,
    cli.datas,
    [],
    name="hp20-cli",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)
