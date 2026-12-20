"""Verify the dist/ output (run after packaging, or on its own).

Checks:
  1. both exes exist, and print their sizes;
  2. inspect the PYZ inside each finished exe: all app modules present, **no test_* modules**, no unittest;
  3. dist/hp20-cli.exe --selftest exits 0 and prints PASS (44/44).

Exit code 0 = all passed; non-zero = a check failed (marked [FAIL] in the output).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / 'dist'
GUI_EXE = DIST / 'HP20-Controller.exe'
CLI_EXE = DIST / 'hp20-cli.exe'
APP_MODULES = {
    'atk_hp20', 'chart', 'connection', 'framediag', 'framing', 'hp20_commands',
    'hp20_device', 'i18n', 'logs', 'proto_const', 'selftest', 'sim_device', 'transport',
}
fails: list[str] = []


def ok(msg: str) -> None:
    print(f'  [OK]   {msg}')


def bad(msg: str) -> None:
    print(f'  [FAIL] {msg}')
    fails.append(msg)


def check_files() -> None:
    for exe in (GUI_EXE, CLI_EXE):
        if not exe.is_file():
            bad(f'missing output {exe.name}')
        else:
            ok(f'{exe.name}  {exe.stat().st_size / 1048576:.2f} MB')


def check_readme() -> None:
    readme = DIST / '使用说明.txt'
    if readme.is_file():
        ok(f'{readme.name}  {readme.stat().st_size / 1024:.1f} KB')
    else:
        bad('dist is missing 使用说明.txt (the user guide; build.ps1 copies it from packaging/)')


def check_archive(exe: Path) -> None:
    try:
        from PyInstaller.archive.readers import CArchiveReader
    except Exception as exc:  # noqa: BLE001
        bad(f'cannot import the PyInstaller archive reader ({exc}); skipping inspection of {exe.name}')
        return
    try:
        arc = CArchiveReader(str(exe))
        pyz = arc.open_embedded_archive('PYZ.pyz')
        modules = set(pyz.toc.keys())
    except Exception as exc:  # noqa: BLE001
        bad(f'failed to read the PYZ of {exe.name} ({exc})')
        return
    tests = sorted(m for m in modules if m.split('.')[0].startswith('test'))
    missing = sorted(APP_MODULES - modules)
    if tests:
        bad(f'{exe.name} contains test modules: {tests[:5]}')
    else:
        ok(f'{exe.name}: {len(modules)} modules, 0 test modules')
    if 'unittest' in modules:
        bad(f'{exe.name} includes unittest (costs size and startup time)')
    if missing:
        bad(f'{exe.name} is missing app modules: {missing}')
    else:
        ok(f'{exe.name}: all {len(APP_MODULES)} app modules present')


def check_cli_selftest() -> None:
    if not CLI_EXE.is_file():
        return
    try:
        proc = subprocess.run(
            [str(CLI_EXE), '--selftest'], capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=180,
        )
    except Exception as exc:  # noqa: BLE001
        bad(f'hp20-cli.exe --selftest could not run ({exc})')
        return
    tail = (proc.stdout or '').strip().splitlines()[-1:] or ['']
    if proc.returncode == 0 and 'PASS (44/44)' in (proc.stdout or ''):
        ok(f'hp20-cli.exe --selftest: {tail[0]}')
    else:
        bad(f'hp20-cli.exe --selftest failed (exit={proc.returncode}): {tail[0]}')


def main() -> int:
    print('Verifying dist/ output:')
    check_files()
    check_readme()
    for exe in (GUI_EXE, CLI_EXE):
        if exe.is_file():
            check_archive(exe)
    check_cli_selftest()
    print()
    if fails:
        print(f'Result: FAIL ({len(fails)} checks)')
        return 1
    print('Result: PASS (all outputs present, no test modules, CLI self-test 44/44)')
    return 0


if __name__ == '__main__':
    sys.exit(main())