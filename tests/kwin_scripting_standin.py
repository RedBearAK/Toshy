#!/usr/bin/env python3
"""
tests/kwin_scripting_standin.py

A stand-in for KWin's scripting on a private bus, run as a child process by
'tests/test_kwin_load_by_path.py' (it needs 'dbus' and 'gi', not pytest). It owns
'org.kde.KWin' and serves '/Scripting' the way KWin 5.27 and 6.8 were seen to behave:

  - loadScript(path, name) answers -1 for a name that is loaded, and otherwise an id, also for
    a file that does not exist;
  - start() unloads the loaded scripts whose installed package is disabled, loads the enabled
    installed one when nothing of its name is loaded, and runs what does not run yet. A script
    that runs sends its report (NotifyActiveWindow to 'org.toshy.Plasma', the caption naming
    where it was loaded from) before start() is answered.

Commands come as JSON lines on stdin, each with a "do":
  own / release     take or give up the bus name (the connection stays)
  publish           serve '/Scripting' (before that, callers get UnknownMethod)
  start             what KWin does by itself on a reconfigure: the work of start()
  report            the running scripts report again
  set               change the settings below
Settings: "window" (False: a script finds no active window and reports nothing), "package"
(None, "enabled" or "disabled"), "refusals" (that many loadScript calls answer -1), "delays"
(method -> list of seconds, one for each call to come; None: that call is never answered),
"unknown" (True: every call is answered with UnknownObject and not counted as served).
Each call served and each command done is one JSON line on stdout.
"""
__version__ = '20261224'

import os
import sys
import json

import dbus
import dbus.service
import dbus.mainloop.glib

from gi.repository import GLib

IFACE           = 'org.kde.kwin.Scripting'
PACKAGE_NAME    = 'toshy-dbus-notifyactivewindow'

settings    = {'window': True, 'package': None, 'refusals': 0, 'delays': {}, 'unknown': False}
scripts     = {}        # name -> [path, runs]


def say(**fields):
    print(json.dumps(fields), flush=True)


class Scripting(dbus.service.Object):

    def served(self, method, args, work, answer, fail):
        """Do the call's work now and answer it now, later or never. A reply that comes after
        its caller gave up is sent all the same."""
        if settings['unknown']:
            fail(dbus.DBusException('No such object path',
                                    name='org.freedesktop.DBus.Error.UnknownObject'))
            return
        result = work()
        say(call=method, args=[str(arg) for arg in args],
            result=None if result is None else int(result))
        delays = settings['delays'].get(method) or [0]
        delay = delays.pop(0)
        values = () if result is None else (result,)
        if delay is None:
            return

        def answer_now():
            answer(*values)
            say(answered=method)
            return False
        if delay:
            GLib.timeout_add(int(delay * 1000), answer_now)
        else:
            answer(*values)

    @dbus.service.method(IFACE, in_signature='s', out_signature='b',
                            async_callbacks=('answer', 'fail'))
    def unloadScript(self, name, answer, fail):
        self.served('unloadScript', (name,),
                    lambda: scripts.pop(str(name), None) is not None, answer, fail)

    @dbus.service.method(IFACE, in_signature='ss', out_signature='i',
                            async_callbacks=('answer', 'fail'))
    def loadScript(self, path, name, answer, fail):
        def work():
            if settings['refusals'] > 0:
                settings['refusals'] -= 1
                return -1
            if str(name) in scripts:
                return -1
            scripts[str(name)] = [str(path), False]
            return len(scripts) - 1
        self.served('loadScript', (path, name), work, answer, fail)

    @dbus.service.method(IFACE, in_signature='', out_signature='',
                            async_callbacks=('answer', 'fail'))
    def start(self, answer, fail):
        self.served('start', (), start_scripts, answer, fail)

    @dbus.service.method(IFACE, in_signature='s', out_signature='b',
                            async_callbacks=('answer', 'fail'))
    def isScriptLoaded(self, name, answer, fail):
        self.served('isScriptLoaded', (name,), lambda: str(name) in scripts, answer, fail)


def start_scripts():
    if settings['package'] == 'disabled':
        scripts.pop(PACKAGE_NAME, None)
    elif settings['package'] == 'enabled' and PACKAGE_NAME not in scripts:
        scripts[PACKAGE_NAME] = ['installed', False]
    for name, script in scripts.items():
        if not script[1]:
            script[1] = True
            report(name, script[0])


def report(name, path):
    if not settings['window'] or not (path == 'installed' or os.path.isfile(path)):
        return
    bus.call_async('org.toshy.Plasma', '/org/toshy/Plasma', 'org.toshy.Plasma',
                    'NotifyActiveWindow', 'sss', (f'{name} from {path}', 'standin.app', 'standin'),
                    None, None)


def command(order):
    verb = order.pop('do')
    if verb == 'own':
        bus.request_name('org.kde.KWin', dbus.bus.NAME_FLAG_DO_NOT_QUEUE)
    elif verb == 'release':
        bus.release_name('org.kde.KWin')
    elif verb == 'publish':
        scripting.add_to_connection(bus, '/Scripting')
    elif verb == 'start':
        start_scripts()
    elif verb == 'report':
        for name, script in scripts.items():
            report(name, script[0])
    elif verb == 'set':
        settings.update(order)
    say(done=verb)


def on_stdin(channel, condition):
    line = sys.stdin.readline()
    if not line:
        loop.quit()
        return False
    command(json.loads(line))
    return True


dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
bus         = dbus.SessionBus()
scripting   = Scripting()
loop        = GLib.MainLoop()
sys.stdin   = os.fdopen(0, 'r', buffering=1)
GLib.io_add_watch(0, GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP, on_stdin)
say(up=bus.get_unique_name())
loop.run()

# End of file #
