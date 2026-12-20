"""Packaging entry point: CLI (console, output is visible).

For `--probe` / `--selftest` / `--sim` / `--scan-only`; same winapp code as the GUI.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_WINAPP = os.path.join(os.path.dirname(_HERE), "winapp")
if os.path.isdir(_WINAPP) and _WINAPP not in sys.path:
    sys.path.insert(0, _WINAPP)


def main() -> int:
    import atk_hp20
    return atk_hp20.main(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
