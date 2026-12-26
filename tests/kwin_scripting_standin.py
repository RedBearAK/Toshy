#!/usr/bin/env python3
"""
tests/kwin_scripting_standin.py

A stand-in for KWin's scripting on a private bus, run as a child process by
'tests/test_kwin_load_by_path.py' (it needs 'dbus' and 'gi', not pytest). It owns
'org.kde.KWin' and serves '/Scripting' the way KWin 5.27 and 6.x do ('scripting.cpp', and
guests on 5.27 and 6.8):

  - unloadScript(name) answers at once, but the script is gone only when the event loop has
    worked off the calls that were already there: a load of that name sent along is refused;
  - loadScript(path, name) answers -1 for a name that is loaded, and otherwise an id, also for
    a file that does not exist;
  - start() unloads the loaded scripts whose installed package is disabled, loads the enabled
    installed one when nothing of its name is loaded, and has what does not run yet read by
    another thread. So its reply comes first; then a script whose file cannot be read is
    dropped, and any other runs and sends its report (NotifyActiveWindow to
    'org.toshy.Plasma', the caption naming where it was loaded from).

Commands come as JSON lines on stdin, each with a "do":
  own / release     take or give up the bus name (the connection stays)
  publish           serve '/Scripting' (before that, callers get UnknownMethod)
  start             what KWin does by itself on a reconfigure: the work of start()
  unload            drop the script "name", as another caller's unloadScript would
  report            the running scripts report again
  answer            send the oldest answer that is held back (see "delays")
  set               change the settings below
Settings: "window" (False: a script finds no active window and reports nothing), "package"
(None, "enabled" or "disabled"), "report_after" (0: right after start()'s reply; seconds: that
long after it; None: before it, the other order), "refusals" (that many loadScript calls answer
-1), "delays" (method -> list, one item for each call to come: seconds, None for a call that is
never answered, "held" for one that the command 'answer' answers), "unknown" (True: every call
is answered with UnknownObject and not counted as served).
'KWIN_STANDIN_SLOW_S' in the environment makes each call block the process that long first, to
see whether the tests hold on a slow machine.
Each call served, each script run, each report sent and each command done is one JSON line on
stdout.
"""
__version__ = '20261225'

import os
import sys
import json
import time

import dbus
import dbus.service
import dbus.mainloop.glib

from gi.repository import GLib

IFACE           = 'org.kde.kwin.Scripting'
PACKAGE_NAME    = 'toshy-dbus-notifyactivewindow'
SLOW_S          = float(os.environ.get('KWIN_STANDIN_SLOW_S') or 0)
LATER           = GLib.PRIORITY_DEFAULT_IDLE    # after all calls that have come in already
AFTER_ANSWERS   = LATER + 10

settings    = {'window': True, 'package': None, 'report_after': 0, 'refusals': 0, 'delays': {},
               'unknown': False}
scripts     = {}        # name -> Script
held        = []        # answers that wait for the command 'answer'


class Script:
    def __init__(self, path):
        self.path, self.started, self.runs = path, False, False


def say(**fields):
    print(json.dumps(fields), flush=True)


class Scripting(dbus.service.Object):

    def served(self, method, args, work, answer, fail):
        """Do the call's work now and answer it now, later or never. A reply that comes after
        its caller gave up is sent all the same."""
        time.sleep(SLOW_S)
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

        def answer_now():
            answer(*values)
            say(answered=method)
            return False
        if delay == 'held':
            held.append(answer_now)
        elif delay:
            GLib.timeout_add(int(delay * 1000), answer_now)
        elif delay is not None:
            # After the drops this call led to. KWin answers before them, but does them before
            # any call that is sent after the answer, which comes to the same for the caller
            GLib.idle_add(answer_now, priority=LATER)

    @dbus.service.method(IFACE, in_signature='s', out_signature='b',
                            async_callbacks=('answer', 'fail'))
    def unloadScript(self, name, answer, fail):
        self.served('unloadScript', (name,), lambda: unload(str(name)), answer, fail)

    @dbus.service.method(IFACE, in_signature='ss', out_signature='i',
                            async_callbacks=('answer', 'fail'))
    def loadScript(self, path, name, answer, fail):
        def work():
            if settings['refusals'] > 0:
                settings['refusals'] -= 1
                return -1
            if str(name) in scripts:
                return -1
            scripts[str(name)] = Script(str(path))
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


def unload(name):
    script = scripts.get(name)
    if script is None:
        return False

    def drop():
        if scripts.get(name) is script:
            del scripts[name]
        return False
    GLib.idle_add(drop, priority=LATER)
    return True


def start_scripts():
    if settings['package'] == 'disabled':
        unload(PACKAGE_NAME)
    elif settings['package'] == 'enabled' and PACKAGE_NAME not in scripts:
        scripts[PACKAGE_NAME] = Script('installed')
    for name, script in list(scripts.items()):
        if script.started:
            continue
        script.started = True
        if settings['report_after'] is None:
            run(name, script)
        else:
            GLib.timeout_add(int(settings['report_after'] * 1000), run, name, script,
                                priority=AFTER_ANSWERS)


def run(name, script):
    """What the script's file being read leads to, when the script is still there"""
    if scripts.get(name) is script:
        if script.path == 'installed' or os.path.isfile(script.path):
            script.runs = True
            report(name, script)
            say(ran=name)
        else:
            unload(name)
    return False


def report(name, script):
    if settings['window'] and script.runs:
        bus.call_async('org.toshy.Plasma', '/org/toshy/Plasma', 'org.toshy.Plasma',
                        'NotifyActiveWindow', 'sss',
                        (f'{name} from {script.path}', 'standin.app', 'standin'), None, None)
        say(reported=name)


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
    elif verb == 'unload':
        unload(order['name'])
    elif verb == 'report':
        for name, script in scripts.items():
            report(name, script)
    elif verb == 'answer':
        held.pop(0)()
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
