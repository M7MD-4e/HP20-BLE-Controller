# packaging/ — packaging and automated builds

This folder holds only **packaging-related** files; the app code is still in `winapp/`.

## Everyday: one command builds the exe

    # Run from the project root (unit tests and the self-test run first; it only packages if everything is green)
    powershell -ExecutionPolicy Bypass -File packaging\build.ps1

Or just double-click `packaging\build.bat` (same thing, with a pause at the end so you can read the result).

Output:

| File | Type | Use |
|---|---|---|
| `dist\HP20-Controller.exe` | no console | double-click to use |
| `dist\hp20-cli.exe` | console | `--probe` / `--selftest` / `--sim` / `--scan-only` |

## Common parameters

| Parameter | Effect |
|---|---|
| `-SkipTests` | skip the unit tests (for a quick repackage after changing only UI text) |
| `-SkipTests -SkipSelftest` | skip all checks and package straight away |
| `-NoClean` | don't delete `build/` and `dist/` (faster incremental builds, but watch out for stale output) |
| `-VerifyOnly` | don't build; only verify the output already in `dist/` |
| `-Python <path>` | interpreter to use (default: python on PATH; if not found, the DSH-bundled Python) |

## What the script does

1. Picks the interpreter
2. Installs PyInstaller if it's missing (retries once on failure)
3. Continues only if `unittest` is all green
4. Continues only if all 44 `--selftest` steps pass
5. Cleans up + `PyInstaller packaging/hp20.spec`
6. Verifies the output with `packaging/verify_dist.py` (sizes, PYZ inspection, CLI self-test)
7. Prints the list of outputs

Any failing step is shown in red and **aborts** the build, so it never produces an exe that only "looks successful".

## Recommended workflow for adding features / fixing bugs

    1. Change the code in winapp/ (put new logic in pure functions where possible: Tk-free modules such as hp20_commands.py / framediag.py / chart.py)
    2. Add or update tests in winapp/test_*.py      <- the build script runs the tests first; red tests mean no package
    3. powershell ... -SkipSelftest                  <- while iterating quickly, run only the unit tests
    4. powershell ...                                <- run the full set before delivering
    5. dist\hp20-cli.exe --probe <address>           <- read-only confirmation on the real device

## Why two exes

In a windowed (no console) exe, `print` has nowhere to go, so `--probe` / `--selftest` would "run but show no output at all".
Rather than putting `AttachConsole`-style tricks in the app code, the same code builds two targets: the GUI for everyday use, the CLI for troubleshooting.

## Packaging pitfalls (learned the hard way; read before changing the spec)

1. **`winrt` needs `collect_all`**: it is a namespace package whose projection `.pyd` files load lazily, so static analysis misses them. The symptom is "the exe starts but finds no BLE devices". The acceptance test is that `hp20-cli.exe --scan-only` lists devices, not that "packaging succeeded".
2. **If the build machine has no `USERPROFILE`/`HOME`**, PyInstaller crashes outright (this only affects building, not the exe).
3. **Logs folder**: `logs.default_logs_dir()` has a `sys.frozen` branch, so once packaged the logs go to **`logs\` next to the exe**; source runs behave as before, guarded by two tests. If you change this, check by hand once that logs really land in `dist\logs\`.
4. **Test files stay out of the package**: `test_*.py` is never imported, so normally it isn't included; `verify_dist.py` reads the PYZ of the finished exe and asserts "0 test_* modules", so don't delete it.

## Known gaps

- No icon (the spec doesn't use `--icon`);
- No code signing: on first run SmartScreen warns about an "unknown publisher"; click "More info → Run anyway".
