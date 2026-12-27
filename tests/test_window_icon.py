#!/usr/bin/env python3
"""
tests/test_window_icon.py

'toshy_common/window_icon.py': a GTK 4 window names its icon on X11 and not on Wayland, where a
named icon would take the place of the desktop entry's scalable one.

  - The rule, with stand-in windows and displays (a display whose type cannot be told counts as
    not Wayland: the icon is named).
  - The type name the rule looks for is the real GDK's (skipped without GTK 4's Wayland typelib).
  - The start splash and the preferences app go through it: no GTK 4 program of Toshy calls
    'set_icon_name' on a window itself.
"""
__version__ = '20261226'

import os
import re
import sys
import types
import pytest
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

if SHIPPED_DIR not in sys.path:
    sys.path.insert(0, SHIPPED_DIR)
from toshy_common import window_icon            # noqa: E402

GTK4_SOURCES = (('scripts', 'toshy-start-splash.py'), ('toshy_gui', 'main_gtk4.py'))


class StandInWindow:
    def __init__(self, display):
        self.display = display
        self.icon_names = []

    def get_display(self):
        return self.display

    def set_icon_name(self, icon_name):
        self.icon_names.append(icon_name)


def _display(type_name):
    return types.SimpleNamespace(__gtype__=types.SimpleNamespace(name=type_name))


@pytest.mark.parametrize('display, named', [
    (_display('GdkWaylandDisplay'), False),
    (_display('GdkX11Display'), True),
    (_display('GdkBroadwayDisplay'), True),
    (_display(None), True),
    (object(), True),
    (None, True),
])
def test_icon_is_named_except_on_wayland(display, named, monkeypatch):
    # The session's variables say the opposite: only the display's own type counts.
    monkeypatch.setenv('XDG_SESSION_TYPE', 'wayland' if named else 'x11')
    window = StandInWindow(display)
    assert window_icon.set_window_icon(window, 'toshy_app_icon_rainbow') is named
    assert window.icon_names == (['toshy_app_icon_rainbow'] if named else [])


TYPE_PROBE = """
import sys
try:
    import gi
    gi.require_version('GdkWayland', '4.0')
    from gi.repository import GdkWayland
except (ImportError, ValueError) as import_err:
    print(import_err)
    sys.exit(77)
print(GdkWayland.WaylandDisplay.__gtype__.name)
"""


def test_type_name_is_the_real_one():
    if not os.path.exists('/usr/bin/python3'):
        pytest.skip('no system Python')
    env = {name: value for name, value in os.environ.items()
           if name not in ('DISPLAY', 'WAYLAND_DISPLAY')}
    probe = subprocess.run(['/usr/bin/python3', '-I', '-B', '-c', TYPE_PROBE], env=env,
                           capture_output=True, text=True, timeout=60)
    if probe.returncode == 77:
        pytest.skip(f"no GTK 4 Wayland typelib ('{probe.stdout.strip()}')")
    assert probe.returncode == 0, probe.stderr
    assert probe.stdout.strip() == window_icon.WAYLAND_DISPLAY_TYPE


@pytest.mark.parametrize('source_parts', GTK4_SOURCES, ids=lambda parts: parts[-1])
def test_programs_go_through_it(source_parts):
    with open(os.path.join(SHIPPED_DIR, *source_parts), encoding='utf-8') as source_file:
        source = source_file.read()
    assert re.search(r'^ +set_window_icon\(', source, re.MULTILINE)
    assert not re.search(r'\bset_(default_)?icon_name\(', source)


# End of file #
