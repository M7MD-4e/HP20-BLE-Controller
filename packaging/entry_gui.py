"""Packaging entry point: GUI (windowed, no console window).

It does only two things: (1) put winapp/ on sys.path (for source runs; once packaged the modules are inside the package);
(2) in windowed mode stdout/stderr are None, so point them at the null device so no print can crash.
No app logic lives here; all of it is still provided by winapp/atk_hp20.py.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_WINAPP = os.path.join(os.path.dirname(_HERE), "winapp")
if os.path.isdir(_WINAPP) and _WINAPP not in sys.path:
    sys.path.insert(0, _WINAPP)

for _name in ("stdout", "stderr"):
    if getattr(sys, _name, None) is None:          # --windowed has no console
        setattr(sys, _name, open(os.devnull, "w", encoding="utf-8"))


def main() -> int:
    import atk_hp20
    return atk_hp20.main(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
