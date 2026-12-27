#!/usr/bin/env python3
__version__ = '20261227'

# remotekeys/portal_check.py
#
# Would 'remotekeys.py' find a desktop here whose remote control it can stand in front of? Asks
# what that program asks at its start, with the same code, and prints the answers. It makes no
# file, link, bus name or keyboard. The one thing that may start is the desktop's own back end, by
# the bus: a portal that is not running would start it as well, and one that does not run cannot
# say whether it has remote control.
#
# Prints one or two lines, meant to be read by a script and shown to the user. The home folder is
# written as '~' in them, as users paste this into reports.
#   remote-control: yes (GNOME) | no (<reason>) | not known (<reason>)
#   own-settings: no            a settings file of the user's own does not name this program yet

import os
import sys

# Started by path, also with 'python3 -I', which leaves out the program's own folder
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from gi.repository import Gio, GLib                                     # noqa: E402

from portal_face import NOT_THERE_YET, ask_remote_properties            # noqa: E402
from portal_files import NotPossible, OWN_NAME, PortalSettings          # noqa: E402
from remotekeys import BACK_END_LIMIT_MS                                # noqa: E402


def remote_control(settings: 'PortalSettings') -> 'str':
    try:
        back_end = settings.back_end()
    except NotPossible as reason:
        return f'no ({reason})'
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error:
        return 'not known (no session bus)'
    try:
        ask_remote_properties(bus, back_end, BACK_END_LIMIT_MS)
    except NotPossible as reason:
        return f'no ({reason})'
    except GLib.Error as problem:
        if Gio.DBusError.get_remote_error(problem) in NOT_THERE_YET:
            return f"no (the desktop's back end '{back_end.name}' does not offer it)"
        return f"not known (the desktop's back end '{back_end.name}' does not answer)"
    return f'yes ({back_end.name.upper()})'


def main() -> 'int':
    settings = PortalSettings(os.environ, os.path.join(os.environ.get('XDG_RUNTIME_DIR', ''), OWN_NAME))
    home = os.environ.get('HOME') or os.path.expanduser('~')
    answer = remote_control(settings).replace(settings.config_home, '~/.config').replace(home, '~')
    lines = [f'remote-control: {answer}']
    if settings.user_file_problem():
        lines.append('own-settings: no')
    # Bytes, so that a name in no encoding of the terminal's cannot end this
    sys.stdout.buffer.write(('\n'.join(lines) + '\n').encode(errors='backslashreplace'))
    return 0


if __name__ == '__main__':
    sys.exit(main())

# End of file #
