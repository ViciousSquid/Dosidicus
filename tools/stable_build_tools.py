#!/usr/bin/env python3
"""Make the installed Buildozer choose the newest STABLE Android build tools.

Buildozer 1.6.0 installs the newest there are, previews included, and asks for
a preview by a name Google does not use (38.0.0rc2 for 38.0.0-rc2). So every
Android build fails from the day a preview of the next version appears until
that version is finished. Run once after installing Buildozer.
"""
import importlib.util
from pathlib import Path

CHOICE = 'sorted(available_v_build_tools)[-1]'
STABLE = 'sorted(v for v in available_v_build_tools if not v.is_prerelease)[-1]'


def patched(source):
    if STABLE in source:
        return source
    if source.count(CHOICE) != 1:
        raise SystemExit('Buildozer chooses its build tools differently now: see whether '
                         'tools/stable_build_tools.py is still needed')
    return source.replace(CHOICE, STABLE)


if __name__ == '__main__':
    package = Path(importlib.util.find_spec('buildozer').origin).parent
    target = package / 'targets' / 'android.py'
    target.write_text(patched(target.read_text(encoding='utf-8')), encoding='utf-8')
    print(f'{target}: newest stable build tools')
