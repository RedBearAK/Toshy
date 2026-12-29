#!/usr/bin/env python3
"""
tests/test_gnome_ext_install.py

Tests for 'toshy_common/gnome_ext_install.py', the installer step that asks GNOME Shell over D-Bus
(with 'gdbus') to install the window context extensions and a tray icon extension.

- The GVariant text reader, on answers recorded from a real headless GNOME Shell 49.10 (version,
  ListExtensions with a description holding quotes and a newline, an unknown extension, an enable
  answer) and on hand-made shapes (type annotations, escapes, nested containers), and its refusals;
  nesting too deep for its recursion ends as "could not read the answer".
- The step against a fake shell that answers each 'gdbus call' the way gdbus prints it (stdout for
  an answer, the 'Error: GDBus.Error:<name>: <text>' line for an error, 'Error: Timeout was
  reached' for a timeout): installed, cancelled, timeout, incompatible (pre-check and the shell's own
  enable error with OUT_OF_DATE), already present and enabled, present and disabled (new and old
  shells, and a shell without EnableExtension), no graphical session (nothing is asked of the
  shell), the Extensions app's main switch off (nothing is done), an install or enable answered as
  successful whose extension does not run (nothing more is tried), no session bus, no 'gdbus', no
  'unzip' (not needed from GNOME Shell 51.1 on, nor on NixOS; a version that cannot be read, such
  as a superscript digit or a 5000-digit major, counts as needing it), a shell without
  InstallRemoteExtension, a state of NaN or infinity (an unknown state), mixed outcomes. An installed tray icon extension
  counts only when it runs or runs once enabled; otherwise AppIndicator is offered (over its own
  installed copy when that one cannot run). One running window context extension is enough: when one runs, the others get no
  dialog, no pre-check and no enable (one switched off stays off); when none runs, the installed
  ones are enabled in order until one runs, then the missing ones are offered in order until one
  runs. The fake shell also records every call, so a test can say which dialogs were shown.
- Look, ask, act: the step prints what runs, and only when something would be switched on or
  installed does it call 'confirm', once, with the plan (what to switch on, what to install, what
  to install only if the switched-on one does not start), before any call that changes the shell,
  any pre-check and any look for 'unzip'. Any answer but True leaves the shell as it is and the
  report keeps what the look saw; a skipped step (ssh, TTY, main switch off, no bus) never asks.
  After True the list is read again: an extension switched on or installed while the question
  waited is not switched on or installed again, and nothing at all is done when nothing is left;
  an unchanged list or a failed second read acts on the first list.
  For every mix of five shapes over five extensions, the plan is empty exactly when the step
  changes nothing, and names what the step then switches on or installs first.
- The extensions.gnome.org pre-check with a fake opener: compatible and not, 3.x keys, odd keys,
  answers of the wrong type or shape, a body at the size limit and one byte past it, a slow body, a
  redirect to another site, and request errors. Shapes that make the JSON reader or int() raise
  (deep nesting, a 5000-digit key, a superscript digit) end as "could not be read".
- The pre-check's whole-request limit with a real local server that trickles its body in uneven
  pieces, and with a request that hangs before any answer and ends late without printing.
- The pre-check's opener with real local servers: a redirect to the same scheme and host is
  followed, one to another host or scheme is refused before any request goes there.
- run_waiting() with a real child process: the status callback and the deadline.

Runnable standalone (accumulates a score in main) and collectable by pytest (bool-returning test
functions).
"""
__version__ = '20261219'

import io
import os
import sys
import json

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from toshy_common import gnome_ext_install as gei


XREMAP = 'xremap@k0kubun.com'
CALLS = 'window-calls-extended@hseliger.eu'
FOCUSED = 'focused-window-dbus@flexagoon.com'
TRAY = 'appindicatorsupport@rgcjonas.gmail.com'
UBUNTU_TRAY = 'ubuntu-appindicators@ubuntu.com'
TOPICONS = 'TopIcons@phocean.net'
WC_KIND = 'window context'
TRAY_KIND = 'tray icon'
TRAY_NAME = 'AppIndicator and KStatusNotifierItem Support'


# Answers recorded from 'gdbus call' against a headless GNOME Shell 49.10 in a Fedora 43 container.
REAL_VERSION_OUT = "(<'49.10'>,)\n"
REAL_LIST_OUT = (
    "({'probe-off@toshy.test': {'uuid': <'probe-off@toshy.test'>, 'name': <'Probe Off'>, "
    "'description': <\"Probe it's \\\"quoted\\\" text\\nline two\">, 'shell-version': <[<'49'>]>, "
    "'version': <3.0>, 'type': <2.0>, 'state': <6.0>, 'enabled': <false>, "
    "'path': <'/home/tester/.local/share/gnome-shell/extensions/probe-off@toshy.test'>, 'error': <''>, "
    "'hasPrefs': <false>, 'hasUpdate': <false>, 'canChange': <true>, 'sessionModes': <[<'user'>]>}, "
    "'probe-on@toshy.test': {'uuid': <'probe-on@toshy.test'>, 'name': <'Probe On'>, "
    "'shell-version': <[<'48'>, <'49'>]>, 'state': <1.0>, 'enabled': <true>}},)\n"
)
REAL_UNKNOWN_INFO_OUT = '(@a{sv} {},)\n'
REAL_ENABLE_UNKNOWN_OUT = '(false,)\n'
REAL_SERVICE_UNKNOWN_ERR = ('Error: GDBus.Error:org.freedesktop.DBus.Error.ServiceUnknown: The name '
                            'org.gnome.Shell was not provided by any .service files\n')
REAL_UNKNOWN_METHOD_ERR = ('Error: GDBus.Error:org.freedesktop.DBus.Error.UnknownMethod: No such method '
                            '\u201cNoSuchMethod\u201d\n')
REAL_NOT_ON_EGO_ERR = ('Error: GDBus.Error:org.gnome.Shell.Extensions.Error.InfoDownloadFailed: '
                        'Unexpected response: Not Found\n')
REAL_NO_UNZIP_ERR = ('Error: GDBus.Error:org.gnome.Shell.Extensions.Error.ExtractFailed: Failed to '
                        'execute child process \u201cunzip\u201d (No such file or directory)\n')
REAL_TIMEOUT_ERR = 'Error: Timeout was reached\n'
# What a shell before 3.36 answers for the property it does not have (GDBus's own text)
NO_PROPERTY_ERR = ('Error: GDBus.Error:org.freedesktop.DBus.Error.InvalidArgs: No such property '
                    '\u201cUserExtensionsEnabled\u201d\n')


# ---------------------------------------------------------------------------------------------
# A fake GNOME Shell behind 'gdbus call'
# ---------------------------------------------------------------------------------------------

def gv_text(value) -> 'str':
    """GVariant text the way gdbus prints it, for the shapes the shell sends (a{sv} values in
    variants, doubles with a point, strings in single quotes unless they hold one)."""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, int):
        return repr(float(value))
    if isinstance(value, str):
        if "'" in value:
            return '"' + value.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n') + '"'
        return "'" + value.replace('\\', '\\\\').replace('\n', '\\n') + "'"
    if isinstance(value, list):
        return '[' + ', '.join(f'<{gv_text(item)}>' for item in value) + ']'
    if isinstance(value, dict):
        if not value:
            return '@a{sv} {}'
        return '{' + ', '.join(f'{gv_text(key)}: <{gv_text(item)}>' for key, item in value.items()) + '}'
    raise TypeError(value)


def info_dict(uuid, state, enabled=None, name=None, error='', extra=None):
    info = {'uuid': uuid, 'name': name or uuid.split('@')[0].title(),
            'description': "It's a \"test\" extension\nwith two lines", 'shell-version': ['48', '49'],
            'state': float(state), 'error': error, 'type': 2.0}
    if enabled is not None:
        info['enabled'] = enabled
    if extra:
        info.update(extra)
    return info


class FakeShell:
    """Answers gdbus command lists. 'installed' maps UUID -> info dict. 'install_plan' maps
    UUID -> what the dialog ends in: 'successful', 'cancelled', 'timeout', 'deadline',
    'unknown-method', ('error', text, state or None), ('successful-but', state),
    ('successful-later', reads) (ENABLING until that many more GetExtensionInfo reads, then
    ACTIVE), or ('cancel-but-active',). 'enable_plan' maps UUID -> True (works), False (answers
    false), 'unknown-method', 'timeout', 'true-but-off' (answers true, the state stays) or
    ('true-later', reads). 'user_extensions' is the main switch property: True, False,
    'no-property' (a shell before 3.36) or 'timeout'."""

    def __init__(self, installed=None, version='49.10', install_plan=None, enable_plan=None,
                    version_error=None, list_error=None, status_ticks=(15, 30), user_extensions=True):
        self.installed = dict(installed or {})
        self.user_extensions = user_extensions
        self.settle_after = {}          # UUID -> GetExtensionInfo reads left before it is ACTIVE
        self.sleeps = []
        self.version = version
        self.install_plan = dict(install_plan or {})
        self.enable_plan = dict(enable_plan or {})
        self.version_error = version_error
        self.list_error = list_error
        self.status_ticks = status_ticks
        self.calls = []
        self.dialogs = []
        self.waits = []

    @staticmethod
    def answer(text):
        return 0, text.encode('utf-8'), b''

    @staticmethod
    def error(text):
        return 1, b'', text.encode('utf-8')

    def method_and_arg(self, cmd_lst):
        assert cmd_lst[1:3] == ['call', '--session'], cmd_lst
        assert '--timeout' in cmd_lst, cmd_lst
        method = cmd_lst[cmd_lst.index('--method') + 1]
        args = cmd_lst[cmd_lst.index('--method') + 2:]
        arg = args[0].strip("'") if args else None
        return method, arg, int(cmd_lst[cmd_lst.index('--timeout') + 1])

    def quick(self, cmd_lst, deadline_s):
        method, arg, timeout_s = self.method_and_arg(cmd_lst)
        assert deadline_s > timeout_s, (deadline_s, timeout_s)
        self.calls.append((method, arg))
        short = method.rsplit('.', 1)[1]
        if short == 'Get' and cmd_lst[-1] == "'UserExtensionsEnabled'":
            if self.user_extensions == 'no-property':
                return self.error(NO_PROPERTY_ERR)
            if self.user_extensions == 'timeout':
                return self.error(REAL_TIMEOUT_ERR)
            return self.answer(f'(<{gv_text(self.user_extensions)}>,)\n')
        if short == 'Get':
            if self.version_error is not None:
                return self.version_error
            return self.answer(f"(<'{self.version}'>,)\n")
        if short == 'ListExtensions':
            if self.list_error is not None:
                return self.list_error
            if not self.installed:
                return self.answer('(@a{sa{sv}} {},)\n')
            body = ', '.join(f'{gv_text(uuid)}: {gv_text(info)}' for uuid, info in self.installed.items())
            return self.answer('({' + body + '},)\n')
        if short == 'GetExtensionInfo':
            if arg in self.settle_after:
                self.settle_after[arg] -= 1
                if self.settle_after[arg] < 0:
                    del self.settle_after[arg]
                    self.installed[arg] = dict(self.installed[arg], state=1.0)
            return self.answer(f'({gv_text(self.installed.get(arg, {}))},)\n')
        if short == 'EnableExtension':
            plan = self.enable_plan.get(arg, True)
            if plan == 'unknown-method':
                return self.error(REAL_UNKNOWN_METHOD_ERR)
            if plan == 'timeout':
                return self.error(REAL_TIMEOUT_ERR)
            if plan == 'true-but-off' and arg in self.installed:
                self.installed[arg] = dict(self.installed[arg], enabled=True)
                return self.answer('(true,)\n')
            if isinstance(plan, tuple) and plan[0] == 'true-later' and arg in self.installed:
                self.installed[arg] = dict(self.installed[arg], state=8.0, enabled=True)
                self.settle_after[arg] = plan[1]
                return self.answer('(true,)\n')
            if plan is True and arg in self.installed:
                self.installed[arg] = dict(self.installed[arg], state=1.0, enabled=True)
                return self.answer('(true,)\n')
            return self.answer('(false,)\n')
        raise AssertionError(f'unexpected call {method}')

    def waiting(self, cmd_lst, deadline_s, on_wait):
        method, arg, timeout_s = self.method_and_arg(cmd_lst)
        assert method == 'org.gnome.Shell.Extensions.InstallRemoteExtension', method
        assert deadline_s > timeout_s, (deadline_s, timeout_s)
        self.calls.append((method, arg))
        self.dialogs.append(arg)
        self.waits.append(timeout_s)
        for tick in self.status_ticks:
            on_wait(tick)
        plan = self.install_plan.get(arg, 'successful')
        if plan == 'successful':
            self.installed[arg] = info_dict(arg, 1, True)
            return self.answer("('successful',)\n")
        if plan == 'cancelled':
            return self.answer("('cancelled',)\n")
        if plan == 'timeout':
            return self.error(REAL_TIMEOUT_ERR)
        if plan == 'deadline':
            return None, b'', b'deadline passed'
        if plan == 'unknown-method':
            return self.error(REAL_UNKNOWN_METHOD_ERR)
        if plan[0] == 'error':
            if plan[2] is not None:
                self.installed[arg] = info_dict(arg, plan[2], True)
            return self.error(plan[1])
        if plan[0] == 'successful-but':
            self.installed[arg] = info_dict(arg, plan[1], True)
            return self.answer("('successful',)\n")
        if plan[0] == 'successful-later':
            self.installed[arg] = info_dict(arg, 8, True)
            self.settle_after[arg] = plan[1]
            return self.answer("('successful',)\n")
        if plan[0] == 'cancel-but-active':
            self.installed[arg] = info_dict(arg, 1, True)
            return self.answer("('cancelled',)\n")
        raise AssertionError(plan)

    def bus(self):
        return gei.ShellExtensionsBus('/usr/bin/gdbus', quick_runner=self.quick, waiting_runner=self.waiting)


def compat_all(verdicts=None):
    """A pre-check that answers from a dict (default COMPATIBLE) and records what it was asked."""
    asked = []

    def checker(uuid, shell_version):
        asked.append((uuid, shell_version))
        return (verdicts or {}).get(uuid, (gei.COMPATIBLE, ''))
    checker.asked = asked
    return checker


class Confirmer:
    """Stands in for the installer's acknowledgement: records each plan it is shown, with the
    shell calls, pre-checks and 'which' lookups made before it, and gives 'answer' back."""

    def __init__(self, answer=True, shell=None, checker=None, looked_for=None):
        self.answer = answer
        self.shell = shell
        self.checker = checker
        self.looked_for = looked_for
        self.plans = []
        self.calls_before = None
        self.asked_before = None
        self.looked_for_before = None
        self.lines = None
        self.lines_before = None

    def __call__(self, switch_on, install, install_if_needed):
        self.plans.append((switch_on, install, install_if_needed))
        if self.shell is not None:
            self.calls_before = list(self.shell.calls)
        if self.checker is not None:
            self.asked_before = list(self.checker.asked)
        if self.looked_for is not None:
            self.looked_for_before = list(self.looked_for)
        if self.lines is not None:
            self.lines_before = list(self.lines)
        return self.answer


def proceed(switch_on, install, install_if_needed):
    return True


def run_step(shell, session_type='wayland', verdicts=None, which=None, wait_s=120, own_session='local_display',
                confirm=None, **more):
    lines = []
    checker = compat_all(verdicts)
    which = which or (lambda name: f'/usr/bin/{name}')
    if confirm is None:
        confirm = Confirmer(True)
    if isinstance(confirm, Confirmer):
        confirm.shell, confirm.checker, confirm.lines = shell, checker, lines
    report = gei.install_gnome_extensions(session_type, own_session, confirm=confirm, out=lines.append,
                                            bus=shell.bus(), wait_s=wait_s, compat_checker=checker,
                                            which=which, sleep=shell.sleeps.append, **more)
    return report, lines, checker


def text_of(lines):
    return '\n'.join(lines)


# ---------------------------------------------------------------------------------------------
# GVariant text
# ---------------------------------------------------------------------------------------------

def test_reader_on_real_answers():
    assert gei.parse_gvariant_text(REAL_VERSION_OUT) == ('49.10',)
    listing = gei.parse_gvariant_text(REAL_LIST_OUT)[0]
    off = listing['probe-off@toshy.test']
    assert off['description'] == 'Probe it\'s "quoted" text\nline two', off['description']
    assert off['state'] == 6.0 and off['enabled'] is False and off['shell-version'] == ['49']
    assert off['sessionModes'] == ['user'] and off['error'] == ''
    assert listing['probe-on@toshy.test']['state'] == 1.0
    assert gei.parse_gvariant_text(REAL_UNKNOWN_INFO_OUT) == ({},)
    assert gei.parse_gvariant_text(REAL_ENABLE_UNKNOWN_OUT) == (False,)
    return True


def test_reader_on_other_shapes():
    cases = [
        ("(uint32 5, int64 -7, byte 0x1f, objectpath '/org/a', @as [], 2.5e-05)",
            (5, -7, 31, '/org/a', [], 2.5e-05)),
        ("({'nested': <{'deeper': <[<'x'>, <3.0>, <true>]>}>},)",
            ({'nested': {'deeper': ['x', 3.0, True]}},)),
        ("('tab\\there \\u00e9 \\U0001f600 back\\\\slash',)", ('tab\there \u00e9 \U0001f600 back\\slash',)),
        ("(@ms nothing, just 'x', b'bytes', ())", (None, 'x', 'bytes', ())),
        ("({'one', 1},)", (('one', 1),)),
        ("[010, -0, 7]", [10, 0, 7]),
    ]
    for text, expected in cases:
        got = gei.parse_gvariant_text(text)
        assert got == expected, (text, got)
    return True


def test_reader_refuses_broken_text():
    for broken in ["('open", "('a',) trailing", "{'a' 1}", "('a' 'b')", "<'a'", "(\\u12)", '', '(?)',
                    "('bad \\uZZZZ escape',)", "('ends in \\"]:
        try:
            gei.parse_gvariant_text(broken)
        except gei.GVariantTextError:
            continue
        raise AssertionError(f'accepted {broken!r}')
    return True


def test_results_from_real_errors():
    service = gei._result_from_run(1, b'', REAL_SERVICE_UNKNOWN_ERR.encode(), 10, 0.01)
    assert not service.ok and service.error_name == 'org.freedesktop.DBus.Error.ServiceUnknown'
    assert not service.timed_out
    method = gei._result_from_run(1, b'', REAL_UNKNOWN_METHOD_ERR.encode(), 10, 0.01)
    assert method.unknown_method and 'NoSuchMethod' in method.error_text
    ego = gei._result_from_run(1, b'', REAL_NOT_ON_EGO_ERR.encode(), 120, 0.8)
    assert ego.error_text == 'Unexpected response: Not Found' and not ego.timed_out
    timeout = gei._result_from_run(1, b'', REAL_TIMEOUT_ERR.encode(), 4, 4.0)
    assert timeout.timed_out and not timeout.error_name
    # A translated timeout line still counts, by the time it took; a quick unnamed error does not
    translated = gei._result_from_run(1, b'', 'Fehler: Zeit\u00fcberschreitung\n'.encode(), 30, 30.2)
    assert translated.timed_out
    connect = gei._result_from_run(1, b'', b'Error connecting: Could not connect: No such file or directory\n', 10, 0.0)
    assert not connect.timed_out and 'Could not connect' in connect.error_text
    deadline = gei._result_from_run(None, b'', b'deadline passed', 10, 15.0)
    assert deadline.timed_out
    # gdbus that cannot start is not a timeout, even when starting took long
    no_start = gei._result_from_run(None, b'', b"[Errno 13] Permission denied: '/usr/bin/gdbus'", 10, 12.0)
    assert not no_start.timed_out and 'Permission denied' in no_start.error_text
    garbled = gei._result_from_run(0, b"('unterminated,)\n", b'', 10, 0.1)
    assert not garbled.ok and 'could not read the answer' in garbled.error_text
    return True


def test_reader_nesting_too_deep():
    # Nesting deeper than the reader's recursion can follow raises RecursionError, which ends as
    # "could not read the answer" like any other unreadable text, never as a traceback.
    depth = sys.getrecursionlimit() * 3
    shapes = [
        ('arrays', '[' * depth + ']' * depth),
        ('variants', '(' + '<' * depth + "'deep'" + '>' * depth + ',)'),
        ('mixed, one dict among them', '(' + '[<' * (depth // 2) + "{'key': 7}" + '>]' * (depth // 2) + ',)'),
    ]
    for label, text in shapes:
        try:
            gei.parse_gvariant_text(text)
            raise AssertionError(f'{label}: no RecursionError at depth {depth}')
        except RecursionError:
            pass
        result = gei._result_from_run(0, (text + '\n').encode(), b'', 10, 0.1)
        assert not result.ok and not result.timed_out, label
        assert 'could not read the answer' in result.error_text, (label, result.error_text)
        assert result.error_text.endswith('nested too deeply'), (label, result.error_text[-60:])
    # A shallow version of the same shapes still reads
    assert gei.parse_gvariant_text('(' + '[<' * 5 + "{'key': 7}" + '>]' * 5 + ',)') == ([[[[[{'key': 7}]]]]],)
    return True


def test_command_lines():
    bus = gei.ShellExtensionsBus('/usr/bin/gdbus')
    cmd_lst = bus.command('org.gnome.Shell.Extensions.InstallRemoteExtension', ["'xremap@k0kubun.com'"], 120)
    assert cmd_lst == ['/usr/bin/gdbus', 'call', '--session', '--dest', 'org.gnome.Shell',
                        '--object-path', '/org/gnome/Shell', '--timeout', '120',
                        '--method', 'org.gnome.Shell.Extensions.InstallRemoteExtension',
                        "'xremap@k0kubun.com'"], cmd_lst
    for bad in ("it's", 'back\\slash'):
        try:
            gei._quoted_arg(bad)
        except ValueError:
            continue
        raise AssertionError(f'quoted {bad!r}')
    assert gei.gdbus_env()['LC_ALL'] == 'C'
    return True


# ---------------------------------------------------------------------------------------------
# The step
# ---------------------------------------------------------------------------------------------

def test_fresh_installs_succeed():
    # Nothing installed, on three shell versions; one shell also has an unrelated extension. The
    # first window context extension runs after its dialog, so the other two are not asked for.
    for version, installed in (('49.10', {}), ('46.2', {'other@toshy.test': info_dict('other@toshy.test', 1, True)}),
                                ('3.38.4', {})):
        shell = FakeShell(installed=installed, version=version)
        confirm = Confirmer(True)
        report, lines, checker = run_step(shell, confirm=confirm)
        assert confirm.plans == [([], [(WC_KIND, 'Xremap'), (TRAY_KIND, TRAY_NAME)], [])], confirm.plans
        assert report.ran and report.shell_version == version and not report.declined
        assert shell.dialogs == [XREMAP, TRAY], shell.dialogs
        assert shell.waits == [120, 120]
        assert report.outcomes == {XREMAP: 'installed', TRAY: 'installed'}, report.outcomes
        assert report.window_context_active and report.tray_active
        assert [uuid for uuid, _sv in checker.asked] == [XREMAP, TRAY]
        assert all(sv == version for _uuid, sv in checker.asked)
        text = text_of(lines)
        assert 'Installed and enabled: \'Xremap\' (\'xremap@k0kubun.com\').' in text, text
        assert ("Not asking for 'Window Calls Extended', 'Focused Window D-Bus': 'Xremap' is running, "
                "and Toshy needs only one window context extension.") in text, text
        assert "click Install to add it, or Cancel to skip it" in text
        assert 'The wait ends when you click Install or Cancel, or after 120 s.' in text
        assert "Still waiting for your answer in GNOME Shell's dialog for 'Xremap' (105 s left)" in text
        assert "(90 s left)" in text
        assert text.index('Asking extensions.gnome.org') < text.index('Asking GNOME Shell to install')
        # every install was checked with GetExtensionInfo after the call
        infos = [arg for method, arg in shell.calls if method.endswith('GetExtensionInfo')]
        assert infos == [XREMAP, TRAY], infos
    # The shell answers 'successful' but the extension is in ERROR, a reason of its own: not
    # counted as installed, and the next one is offered
    shell = FakeShell(install_plan={XREMAP: ('successful-but', 3)})
    report, lines, _checker = run_step(shell)
    assert report.outcomes == {XREMAP: 'not-running', CALLS: 'installed', TRAY: 'installed'}, report.outcomes
    assert shell.dialogs == [XREMAP, CALLS, TRAY], shell.dialogs
    assert "GNOME Shell answered 'successful', but 'Xremap'" in text_of(lines)
    assert report.window_context_active and shell.sleeps == []
    assert 'no more extensions' not in text_of(lines)
    return True


def test_cancelled():
    # A cancel moves on to the next window context extension; the first one that runs ends it
    cases = [
        ({XREMAP: 'cancelled'}, [XREMAP, CALLS, TRAY], [XREMAP], CALLS),
        ({CALLS: 'cancelled', XREMAP: 'cancelled'}, [XREMAP, CALLS, FOCUSED, TRAY], [XREMAP, CALLS], FOCUSED),
        ({TRAY: 'cancelled', CALLS: 'cancelled'}, [XREMAP, TRAY], [TRAY], XREMAP),
    ]
    for plan, dialogs, cancelled, installed in cases:
        shell = FakeShell(install_plan=plan)
        report, lines, _checker = run_step(shell)
        assert shell.dialogs == dialogs, shell.dialogs
        for uuid in cancelled:
            assert report.outcomes[uuid] == 'cancelled', report.outcomes
        assert report.outcomes[installed] == 'installed', report.outcomes
        assert 'was cancelled' in text_of(lines)
    assert not report.tray_active and report.window_context_active
    # All window context dialogs cancelled: none running
    shell = FakeShell(install_plan={XREMAP: 'cancelled', CALLS: 'cancelled', FOCUSED: 'cancelled'})
    report, lines, _checker = run_step(shell)
    assert shell.dialogs == [XREMAP, CALLS, FOCUSED, TRAY], shell.dialogs
    assert not report.window_context_active and report.tray_active
    assert 'Toshy needs only one' not in text_of(lines)
    # 'cancelled' but running after all (the state decides), and that ends the asking
    shell = FakeShell(install_plan={XREMAP: ('cancel-but-active',)})
    report, lines, _checker = run_step(shell)
    assert report.outcomes == {XREMAP: 'installed', TRAY: 'installed'}, report.outcomes
    assert "answer was not 'successful', but 'Xremap'" in text_of(lines)
    return True


def test_timeout_stops_further_dialogs():
    cases = [
        ({XREMAP: 'timeout'}, [XREMAP], [CALLS, FOCUSED, TRAY]),
        ({XREMAP: 'cancelled', CALLS: 'deadline'}, [XREMAP, CALLS], [FOCUSED, TRAY]),
        ({CALLS: 'cancelled', FOCUSED: 'timeout', XREMAP: 'cancelled'}, [XREMAP, CALLS, FOCUSED], [TRAY]),
        ({TRAY: 'timeout'}, [XREMAP, TRAY], []),
    ]
    for plan, dialogs, not_asked in cases:
        shell = FakeShell(install_plan=plan, status_ticks=(15, 30, 45, 119))
        report, lines, _checker = run_step(shell)
        assert shell.dialogs == dialogs, shell.dialogs
        assert report.outcomes[dialogs[-1]] == 'no-answer', report.outcomes
        for later in not_asked:
            assert report.outcomes[later] == 'not-asked', report.outcomes
        text = text_of(lines)
        assert 'No answer within 120 s' in text and 'clicking Install there still installs it' in text
        assert '(1 s left)' in text and '(75 s left)' in text
        if not_asked:
            assert "got no answer." in text
    return True


def test_incompatible():
    # The pre-check says no: no dialog for it, and the next one is offered
    cases = [
        ({XREMAP: (gei.NOT_COMPATIBLE, '')}, [CALLS, TRAY], [XREMAP, CALLS, TRAY]),
        ({CALLS: (gei.NOT_COMPATIBLE, ''), XREMAP: (gei.NOT_COMPATIBLE, '')}, [FOCUSED, TRAY],
            [XREMAP, CALLS, FOCUSED, TRAY]),
        ({FOCUSED: (gei.NOT_COMPATIBLE, '')}, [XREMAP, TRAY], [XREMAP, TRAY]),
        ({XREMAP: (gei.NOT_COMPATIBLE, ''), CALLS: (gei.NOT_COMPATIBLE, ''),
          FOCUSED: (gei.NOT_COMPATIBLE, ''), TRAY: (gei.NOT_COMPATIBLE, '')}, [], [XREMAP, CALLS, FOCUSED, TRAY]),
    ]
    for verdicts, dialogs, asked in cases:
        shell = FakeShell(version='3.36.9')
        report, lines, checker = run_step(shell, verdicts=verdicts)
        assert shell.dialogs == dialogs, shell.dialogs
        assert [uuid for uuid, _sv in checker.asked] == asked, checker.asked
        for uuid in verdicts:
            if uuid in asked:
                assert report.outcomes[uuid] == 'not-compatible', report.outcomes
        assert (("supports GNOME Shell 3.36.9, so no dialog was shown for it." in text_of(lines))
                == any(uuid in asked for uuid in verdicts))
    assert not report.window_context_active and not report.tray_active
    # Pre-check unknown: the dialog is shown, and the shell's own enable error with OUT_OF_DATE
    # is reported as such
    shell = FakeShell(version='52.0', install_plan={
        FOCUSED: ('error', 'Error: GDBus.Error:org.gnome.Shell.Extensions.Error.EnableFailed: '
                            'Cannot enable focused-window-dbus@flexagoon.com\n', 4)})
    report, lines, _checker = run_step(shell, verdicts={XREMAP: (gei.NOT_COMPATIBLE, ''),
                                                        CALLS: (gei.NOT_COMPATIBLE, ''),
                                                        FOCUSED: (gei.COMPAT_UNKNOWN, 'the answer is not JSON')})
    text = text_of(lines)
    assert shell.dialogs == [FOCUSED, TRAY], shell.dialogs
    assert report.outcomes[FOCUSED] == 'out-of-date', report.outcomes
    assert "Could not read whether 'Focused Window D-Bus' supports GNOME Shell 52.0: the answer is not JSON." in text
    assert 'Cannot enable focused-window-dbus@flexagoon.com' in text
    assert 'does not support GNOME Shell 52.0 yet' in text
    return True


def test_shell_errors():
    shell = FakeShell(install_plan={XREMAP: ('error', REAL_NO_UNZIP_ERR, None),
                                    CALLS: ('error', REAL_NOT_ON_EGO_ERR, None),
                                    TRAY: ('error', 'Error: GDBus.Error:org.gnome.Shell.Extensions.Error.'
                                                    'NotAllowed: Extension installation is not allowed\n', None)})
    report, lines, _checker = run_step(shell)
    assert report.outcomes == {XREMAP: 'failed', CALLS: 'failed', FOCUSED: 'installed', TRAY: 'failed'}
    text = text_of(lines)
    assert 'Failed to execute child process \u201cunzip\u201d' in text
    assert 'Unexpected response: Not Found' in text
    assert 'Extension installation is not allowed' in text
    return True


def test_already_present_and_enabled():
    # One running window context extension is enough: no dialog and no request for the others
    cases = [
        # all three plus the tray, new-shell shape
        ({XREMAP: info_dict(XREMAP, 1, True), CALLS: info_dict(CALLS, 1, True),
          FOCUSED: info_dict(FOCUSED, 1, True), TRAY: info_dict(TRAY, 1, True)}, TRAY, '', [XREMAP, CALLS, FOCUSED]),
        # one, old-shell shape (no 'enabled'), and Ubuntu's own tray extension
        ({CALLS: info_dict(CALLS, 1), UBUNTU_TRAY: info_dict(UBUNTU_TRAY, 1, name='Ubuntu AppIndicators')},
            UBUNTU_TRAY, "Not asking for 'Xremap', 'Focused Window D-Bus': 'Window Calls Extended' is running",
            [CALLS]),
        # a returning user with Window Calls Extended and the tray extension running
        ({TRAY: info_dict(TRAY, 1, True), CALLS: info_dict(CALLS, 1, True)}, TRAY,
            "Not asking for 'Xremap', 'Focused Window D-Bus': 'Window Calls Extended' is running", [CALLS]),
        # a distro copy of the tray extension running beside a disabled user one
        ({FOCUSED: info_dict(FOCUSED, 1, True), TRAY: info_dict(TRAY, 2, False),
          UBUNTU_TRAY: info_dict(UBUNTU_TRAY, 1, True)}, UBUNTU_TRAY,
            "Not asking for 'Xremap', 'Window Calls Extended': 'Focused Window D-Bus' is running", [FOCUSED]),
    ]
    for installed, tray_uuid, not_needed_line, handled in cases:
        shell = FakeShell(installed=installed)
        report, lines, checker = run_step(shell)
        assert shell.dialogs == [], shell.dialogs
        assert checker.asked == [], checker.asked
        assert report.outcomes == dict({uuid: 'active' for uuid in handled}, **{tray_uuid: 'active'}), report.outcomes
        assert report.tray_active and report.window_context_active
        assert not any(method.endswith('EnableExtension') for method, _arg in shell.calls)
        text = text_of(lines)
        assert 'is installed and enabled.' in text
        assert 'extensions.gnome.org' not in text
        assert not_needed_line in text, text
        assert ('Toshy needs only one' in text) == bool(not_needed_line)
    return True


def test_present_but_disabled():
    # 49's shape for never-enabled (INITIALIZED, enabled false), an old shell's DISABLED, and a
    # tray extension switched off: all enabled, and then nothing is missing that needs a dialog
    shell = FakeShell(installed={XREMAP: info_dict(XREMAP, 6, False), CALLS: info_dict(CALLS, 2),
                                 TOPICONS: info_dict(TOPICONS, 2, False, name='TopIcons Plus')})
    report, lines, checker = run_step(shell)
    assert report.outcomes == {XREMAP: 'enabled', CALLS: 'left-alone', TOPICONS: 'enabled'}, report.outcomes
    assert shell.dialogs == [] and checker.asked == [], shell.dialogs  # the present tray extension is enabled, not replaced
    enabled = [arg for method, arg in shell.calls if method.endswith('EnableExtension')]
    assert enabled == [XREMAP, TOPICONS], enabled
    text = text_of(lines)
    assert "'TopIcons Plus' ('TopIcons@phocean.net') is installed but disabled." in text, text
    assert "Enabled: 'Xremap' ('xremap@k0kubun.com')." in text
    assert ("Leaving 'Window Calls Extended' ('window-calls-extended@hseliger.eu') as it is (disabled): "
            "'Xremap' is running") in text, text
    assert "Not asking for 'Focused Window D-Bus': 'Xremap' is running" in text, text
    # A shell without EnableExtension (3.32), one that answers false, one that times out: none
    # runs, none is missing, so only the tray extension gets a dialog
    shell = FakeShell(version='3.32.2', installed={XREMAP: info_dict(XREMAP, 2), CALLS: info_dict(CALLS, 2),
                                                    FOCUSED: info_dict(FOCUSED, 2)},
                        enable_plan={XREMAP: 'unknown-method', CALLS: False, FOCUSED: 'timeout'})
    report, lines, _checker = run_step(shell)
    assert report.outcomes[XREMAP] == 'disabled'
    assert report.outcomes[CALLS] == 'not-running' and report.outcomes[FOCUSED] == 'not-running'
    assert not report.window_context_active
    assert shell.dialogs == [TRAY], shell.dialogs
    text = text_of(lines)
    assert 'no method to enable it from here' in text
    assert 'It is not running (state: disabled).' in text
    assert f'did not answer within {gei.QUICK_CALL_SECONDS} s' in text
    # Switched on but broken: reported, not enabled again, not reinstalled; the missing one is
    # offered because none runs
    shell = FakeShell(installed={XREMAP: info_dict(XREMAP, 4, True), CALLS: info_dict(CALLS, 3, True, error='boom')})
    report, lines, _checker = run_step(shell)
    assert report.outcomes == {XREMAP: 'not-running', CALLS: 'not-running', FOCUSED: 'installed',
                                TRAY: 'installed'}, report.outcomes
    assert shell.dialogs == [FOCUSED, TRAY], shell.dialogs
    text = text_of(lines)
    assert '(state: out of date)' in text and 'Extension Manager can update it' not in text
    assert ('The installed release does not support GNOME Shell 49.10. If its author has published a '
            'release that does, Extension Manager or extensions.gnome.org can install it.') in text, text
    assert '(state: error: boom)' in text
    # A disabled one beside a running one: the running one is enough, the disabled one is not
    # touched
    shell = FakeShell(installed={FOCUSED: info_dict(FOCUSED, 2, False), CALLS: info_dict(CALLS, 1, True),
                                 TRAY: info_dict(TRAY, 1, True)}, enable_plan={FOCUSED: False})
    report, lines, checker = run_step(shell)
    assert report.outcomes == {CALLS: 'active', FOCUSED: 'left-alone', TRAY: 'active'}, report.outcomes
    assert shell.dialogs == [] and checker.asked == []
    assert not any(method.endswith('EnableExtension') for method, _arg in shell.calls)
    return True


def test_running_one_leaves_switched_off_alone():
    # When a window context extension runs, the others stay exactly as they are; when none runs,
    # the installed ones are enabled in list order until one runs, and the rest are left alone.
    cases = [
        # a switched-off one before the running one in list order, one missing
        ({XREMAP: info_dict(XREMAP, 2, False), FOCUSED: info_dict(FOCUSED, 1, True)}, {},
            {XREMAP: 'left-alone', FOCUSED: 'active'}, [],
            ["Leaving 'Xremap' ('xremap@k0kubun.com') as it is (disabled): 'Focused Window D-Bus' is running",
             "Not asking for 'Window Calls Extended': 'Focused Window D-Bus' is running"]),
        # never enabled (49's INITIALIZED) and out of date beside the running one
        ({XREMAP: info_dict(XREMAP, 6, False), CALLS: info_dict(CALLS, 1, True), FOCUSED: info_dict(FOCUSED, 4, True)},
            {}, {XREMAP: 'left-alone', CALLS: 'active', FOCUSED: 'left-alone'}, [],
            ["Leaving 'Xremap' ('xremap@k0kubun.com') as it is (initialized): 'Window Calls Extended' is running",
             "Leaving 'Focused Window D-Bus' ('focused-window-dbus@flexagoon.com') as it is (out of date): "
             "'Window Calls Extended' is running"]),
        # two running: both reported, the first in list order is named, the disabled one stays off
        ({FOCUSED: info_dict(FOCUSED, 1, True), XREMAP: info_dict(XREMAP, 2, False), CALLS: info_dict(CALLS, 1)},
            {}, {XREMAP: 'left-alone', CALLS: 'active', FOCUSED: 'active'}, [],
            ["Leaving 'Xremap' ('xremap@k0kubun.com') as it is (disabled): 'Window Calls Extended' is running"]),
        # none running: an out-of-date one is reported, the next disabled one is enabled and ends it,
        # the one after it stays off
        ({XREMAP: info_dict(XREMAP, 4, True), CALLS: info_dict(CALLS, 2, False), FOCUSED: info_dict(FOCUSED, 6, False)},
            {}, {XREMAP: 'not-running', CALLS: 'enabled', FOCUSED: 'left-alone'}, [CALLS],
            ["Leaving 'Focused Window D-Bus' ('focused-window-dbus@flexagoon.com') as it is (initialized): "
             "'Window Calls Extended' is running"]),
        # none running: the first enable is refused (false), the second works, the missing one is
        # not offered
        ({XREMAP: info_dict(XREMAP, 2, False), CALLS: info_dict(CALLS, 2)}, {XREMAP: False},
            {XREMAP: 'not-running', CALLS: 'enabled'}, [XREMAP, CALLS],
            ["Not asking for 'Focused Window D-Bus': 'Window Calls Extended' is running"]),
    ]
    for installed, enable_plan, outcomes, enables, phrases in cases:
        installed = dict(installed, **{TRAY: info_dict(TRAY, 1, True)})
        shell = FakeShell(installed=installed, enable_plan=enable_plan)
        report, lines, checker = run_step(shell)
        assert report.outcomes == dict(outcomes, **{TRAY: 'active'}), report.outcomes
        assert shell.dialogs == [] and checker.asked == [], shell.dialogs
        assert [arg for method, arg in shell.calls if method.endswith('EnableExtension')] == enables, shell.calls
        assert report.window_context_active
        text = text_of(lines)
        for phrase in phrases:
            assert phrase in text, (phrase, text)
        for uuid, outcome in outcomes.items():
            if outcome == 'left-alone':
                assert state_now(shell, uuid) == installed[uuid]['state'], uuid
    return True


def state_now(shell, uuid):
    return shell.installed[uuid]['state']


def test_main_switch_off():
    # The Extensions app's main switch off ('UserExtensionsEnabled' false): no dialog, no enable,
    # not even the listing; one line names the switch, and the caller's own checks run instead
    for installed in ({}, {CALLS: info_dict(CALLS, 2, False), TRAY: info_dict(TRAY, 6, False)},
                        {FOCUSED: info_dict(FOCUSED, 4, True)}):
        shell = FakeShell(installed=installed, user_extensions=False)
        report, lines, checker = run_step(shell)
        assert not report.ran and shell.dialogs == [] and checker.asked == []
        assert [method.rsplit('.', 1)[1] for method, _arg in shell.calls] == ['Get', 'Get'], shell.calls
        assert lines == ["Not asking GNOME Shell to install extensions: extensions are switched off in GNOME "
                            "(the main switch in the Extensions app, or the 'disable-user-extensions' setting). "
                            "Switch them on and run the installer again to get the extensions Toshy uses."], lines
    # Switched on, or not readable (a shell before 3.36, or no answer in time): the step runs as usual
    for user_extensions in (True, 'no-property', 'timeout'):
        shell = FakeShell(version='3.34.5' if user_extensions == 'no-property' else '48.4',
                            user_extensions=user_extensions)
        report, lines, _checker = run_step(shell)
        assert report.ran and shell.dialogs == [XREMAP, TRAY], (user_extensions, shell.dialogs)
        assert 'switched off' not in text_of(lines)
    return True


def test_successful_but_not_running_stops():
    # A shell that cannot say its main switch is off (before 3.36): an install or enable it answers
    # as successful leaves the extension not running. After a short wait for the state to settle,
    # that one is reported honestly and nothing more is enabled or asked for.
    shell = FakeShell(version='3.34.5', user_extensions='no-property',
                        install_plan={XREMAP: ('successful-but', 6)})
    report, lines, checker = run_step(shell)
    assert shell.dialogs == [XREMAP], shell.dialogs
    assert report.outcomes == {XREMAP: 'not-running', CALLS: 'not-asked', FOCUSED: 'not-asked',
                                TRAY: 'not-asked'}, report.outcomes
    assert shell.sleeps == [gei.SETTLE_EVERY_SECONDS] * gei.SETTLE_CHECKS, shell.sleeps
    assert [uuid for uuid, _sv in checker.asked] == [XREMAP]
    text = text_of(lines)
    assert "Waiting up to 3 s for GNOME Shell to start 'Xremap'..." in text, text
    assert "GNOME Shell answered 'successful', but 'Xremap' ('xremap@k0kubun.com') is not running (state: initialized)" in text
    assert "So no more extensions are enabled or asked for in this run." in text
    assert ("Not asking for 'AppIndicator and KStatusNotifierItem Support' ('appindicatorsupport@rgcjonas.gmail.com'): "
            "GNOME Shell reported 'Xremap' as installed, but it is not running.") in text, text
    # The same through an enable: the next disabled one is not enabled, nothing is offered
    shell = FakeShell(user_extensions='timeout',
                        installed={CALLS: info_dict(CALLS, 2, False), FOCUSED: info_dict(FOCUSED, 6, False),
                                    TOPICONS: info_dict(TOPICONS, 2, False, name='TopIcons Plus')},
                        enable_plan={CALLS: 'true-but-off'})
    report, lines, checker = run_step(shell)
    assert [arg for method, arg in shell.calls if method.endswith('EnableExtension')] == [CALLS], shell.calls
    assert report.outcomes == {CALLS: 'not-running', FOCUSED: 'not-asked', XREMAP: 'not-asked',
                                TOPICONS: 'not-asked', TRAY: 'not-asked'}, report.outcomes
    assert shell.dialogs == [] and checker.asked == []
    text = text_of(lines)
    assert ("Not enabling 'Focused Window D-Bus' ('focused-window-dbus@flexagoon.com'): GNOME Shell reported "
            "'Window Calls Extended' as enabled, but it is not running.") in text, text
    assert len(shell.sleeps) == gei.SETTLE_CHECKS
    # A state that settles within the wait counts as running, and the step goes on
    shell = FakeShell(install_plan={XREMAP: ('successful-later', 2)},
                        installed={TOPICONS: info_dict(TOPICONS, 2, False)}, enable_plan={TOPICONS: ('true-later', 4)})
    report, lines, _checker = run_step(shell)
    assert report.outcomes == {XREMAP: 'installed', TOPICONS: 'enabled'}, report.outcomes
    assert len(shell.sleeps) == 2 + 4, shell.sleeps
    assert 'no more extensions' not in text_of(lines)
    # An error or out-of-date state is final and the extension's own: no wait, and the step goes
    # on to the next one
    for broken_state in (3, 4):
        shell = FakeShell(install_plan={CALLS: ('successful-but', broken_state), XREMAP: 'cancelled'})
        report, lines, _checker = run_step(shell)
        assert shell.dialogs == [XREMAP, CALLS, FOCUSED, TRAY] and shell.sleeps == [], (shell.dialogs, shell.sleeps)
        assert report.outcomes[FOCUSED] == report.outcomes[TRAY] == 'installed', report.outcomes
        assert 'no more extensions' not in text_of(lines)
    return True


def test_tray_extension_that_cannot_run():
    # An installed tray extension counts only when it runs, or is disabled and runs once enabled.
    # Otherwise AppIndicator is offered, with its pre-check and dialog.
    cases = [
        # an old TopIcons, out of date: not enabled, AppIndicator installed
        ({TOPICONS: info_dict(TOPICONS, 4, True, name='TopIcons Plus')}, {}, {},
            {TOPICONS: 'not-running', TRAY: 'installed'}, [TRAY], []),
        # the same switched off (49's shape): still not enabled, as it could not run
        ({TOPICONS: info_dict(TOPICONS, 4, False, name='TopIcons Plus')}, {}, {},
            {TOPICONS: 'not-running', TRAY: 'installed'}, [TRAY], []),
        # Ubuntu's in ERROR and a disabled TopIcons that does not come up: AppIndicator offered
        ({UBUNTU_TRAY: info_dict(UBUNTU_TRAY, 3, True, error='boom'), TOPICONS: info_dict(TOPICONS, 2, False)},
            {TOPICONS: False}, {}, {UBUNTU_TRAY: 'not-running', TOPICONS: 'not-running', TRAY: 'installed'},
            [TRAY], [TOPICONS]),
        # AppIndicator itself out of date: its release for this shell is installed over it
        ({TRAY: info_dict(TRAY, 4, True)}, {}, {}, {TRAY: 'installed'}, [TRAY], []),
        # AppIndicator out of date and no release for this shell: no dialog
        ({TRAY: info_dict(TRAY, 4, True), TOPICONS: info_dict(TOPICONS, 3, False)}, {},
            {TRAY: (gei.NOT_COMPATIBLE, '')}, {TOPICONS: 'not-running', TRAY: 'not-compatible'}, [], []),
        # a disabled one that runs once enabled: nothing offered, the later out-of-date one in
        # list order is not reached
        ({TOPICONS: info_dict(TOPICONS, 4, True), UBUNTU_TRAY: info_dict(UBUNTU_TRAY, 2, False)}, {}, {},
            {UBUNTU_TRAY: 'enabled'}, [], [UBUNTU_TRAY]),
        # an out-of-date one earlier in list order, then a disabled one that runs once enabled
        ({'zorin-appindicator@zorinos.com': info_dict('zorin-appindicator@zorinos.com', 4, True),
          TOPICONS: info_dict(TOPICONS, 6, False)}, {}, {},
            {'zorin-appindicator@zorinos.com': 'not-running', TOPICONS: 'enabled'}, [], [TOPICONS]),
        # a running one: the out-of-date and disabled ones are not touched, nothing offered
        ({TOPICONS: info_dict(TOPICONS, 4, True), TRAY: info_dict(TRAY, 2, False),
          'zorin-appindicator@zorinos.com': info_dict('zorin-appindicator@zorinos.com', 1, True)}, {}, {},
            {'zorin-appindicator@zorinos.com': 'active'}, [], []),
        # AppIndicator disabled, the enable answered false: not installed again
        ({TRAY: info_dict(TRAY, 2, False)}, {TRAY: False}, {}, {TRAY: 'not-running'}, [], [TRAY]),
    ]
    for tray_installed, enable_plan, verdicts, tray_outcomes, dialogs, enables in cases:
        installed = dict(tray_installed, **{CALLS: info_dict(CALLS, 1, True)})
        shell = FakeShell(installed=installed, enable_plan=enable_plan)
        report, lines, checker = run_step(shell, verdicts=verdicts)
        outcomes = {uuid: word for uuid, word in report.outcomes.items() if uuid not in (CALLS,)}
        assert outcomes == tray_outcomes, (tray_installed.keys(), outcomes)
        assert shell.dialogs == dialogs, shell.dialogs
        assert [arg for method, arg in shell.calls if method.endswith('EnableExtension')] == enables, shell.calls
        assert report.tray_active == any(word in gei.RUNNING_OUTCOMES for word in tray_outcomes.values())
        text = text_of(lines)
        assert 'Extension Manager can update it' not in text
        if TRAY in dialogs and is_present_in(tray_installed, TRAY):
            assert ("Asking GNOME Shell to install the release of 'Appindicatorsupport' "
                    "('appindicatorsupport@rgcjonas.gmail.com') for GNOME Shell 49.10 over the installed one, "
                    "which cannot run.") in text, text
        if tray_outcomes.get(TRAY) == 'not-compatible':
            assert ("'Appindicatorsupport' ('appindicatorsupport@rgcjonas.gmail.com') cannot run here. No release "
                    "of it on extensions.gnome.org supports GNOME Shell 49.10") in text, text
        if dialogs:
            assert [uuid for uuid, _sv in checker.asked] == [TRAY], checker.asked
    return True


def is_present_in(installed, uuid):
    return uuid in installed


def test_no_session_bus_or_tools():
    cases = [
        (FakeShell(version_error=FakeShell.error(REAL_SERVICE_UNKNOWN_ERR)), 'GNOME Shell is not running on this session bus'),
        (FakeShell(version_error=FakeShell.error('Error connecting: Could not connect: No such file or directory\n')),
            'could not be reached on the session bus (Error connecting: Could not connect: No such file or directory)'),
        (FakeShell(version_error=(None, b'', b'deadline passed')), 'no answer from the session bus'),
        (FakeShell(version_error=FakeShell.answer('(<3.0>,)\n')), 'no version in its answer'),
        (FakeShell(list_error=FakeShell.error(REAL_UNKNOWN_METHOD_ERR)), 'did not list its extensions'),
    ]
    for shell, reason in cases:
        report, lines, checker = run_step(shell)
        assert not report.ran and reason in report.skip_reason, (report.skip_reason, reason)
        assert len(lines) == 1 and lines[0].startswith('Not asking GNOME Shell to install extensions: ')
        assert shell.dialogs == [] and checker.asked == []
    # No gdbus at all: nothing is run
    lines = []
    report = gei.install_gnome_extensions('wayland', 'local_display', confirm=proceed, out=lines.append,
                                            which=lambda name: None,
                                            compat_checker=compat_all())
    assert not report.ran and "'gdbus' command" in lines[0] and len(lines) == 1
    return True


def test_no_graphical_session():
    # Over ssh or on a TTY: nothing is asked of the shell, not even its version, and nothing is
    # enabled, though a disabled extension is installed. The session type plays no part.
    cases = [
        ('over_ssh', 'wayland', "the installer is running over ssh ('SSH_CONNECTION', 'SSH_CLIENT' or "
                                "'SSH_TTY' is set)"),
        ('over_ssh', 'x11', 'running over ssh'),
        ('no_display', 'wayland', "the installer has no display of its own (neither 'WAYLAND_DISPLAY' "
                                    "nor 'DISPLAY' is set, as on a TTY)"),
        ('no_display', 'tty', 'no display of its own'),
        ('', 'wayland', 'no display of its own'),
    ]
    for own_session, session_type, seen in cases:
        shell = FakeShell(installed={CALLS: info_dict(CALLS, 2, False)})
        report, lines, checker = run_step(shell, session_type=session_type, own_session=own_session)
        assert not report.ran and shell.calls == [] and checker.asked == [], shell.calls
        assert len(lines) == 1, lines
        assert lines[0].startswith('Not asking GNOME Shell to install extensions: '), lines[0]
        assert seen in lines[0], (seen, lines[0])
        assert lines[0].endswith(", so nobody here could answer GNOME Shell's dialogs. To get them, run the "
                                    "installer again from a terminal inside the GNOME session."), lines[0]
    # A display of its own: the step runs, whatever the session type says
    for session_type in ('wayland', 'x11', 'tty'):
        report, _lines, _checker = run_step(FakeShell(), session_type=session_type)
        assert report.ran, session_type
    # No bus given: not even 'gdbus' is looked for
    looked_for = []
    report = gei.install_gnome_extensions('wayland', 'over_ssh', confirm=proceed, out=lambda line: None,
                                            compat_checker=compat_all(),
                                            which=lambda name: looked_for.append(name))
    assert not report.ran and looked_for == []
    return True


def test_no_unzip():
    no_unzip = lambda name: None if name == 'unzip' else f'/usr/bin/{name}'
    # A disabled one is enabled; the tray extension would need a dialog, which needs 'unzip'
    shell = FakeShell(installed={CALLS: info_dict(CALLS, 2, False)})
    report, lines, checker = run_step(shell, which=no_unzip)
    assert shell.dialogs == [] and checker.asked == []
    assert report.outcomes == {CALLS: 'enabled', TRAY: 'not-asked'}, report.outcomes
    assert text_of(lines).count("The 'unzip' command was not found") == 1
    # Nothing installed: every one is not asked for, with one note
    shell = FakeShell()
    report, lines, checker = run_step(shell, which=no_unzip)
    assert shell.dialogs == [] and checker.asked == []
    assert report.outcomes == {XREMAP: 'not-asked', CALLS: 'not-asked', FOCUSED: 'not-asked',
                                TRAY: 'not-asked'}, report.outcomes
    assert text_of(lines).count("The 'unzip' command was not found") == 1
    # Nothing needs a dialog: no note about 'unzip'
    shell = FakeShell(installed={FOCUSED: info_dict(FOCUSED, 1, True), TOPICONS: info_dict(TOPICONS, 1, True)})
    report, lines, _checker = run_step(shell, which=no_unzip)
    assert report.outcomes == {FOCUSED: 'active', TOPICONS: 'active'}, report.outcomes
    assert 'unzip' not in text_of(lines)
    # Shells from 51.1 on unpack with gnome-autoar, and NixOS's shell calls 'unzip' by its store
    # path: no 'unzip' on PATH is needed, the dialogs are shown
    for version, full_path, needs in (('51.1', False, False), ('52.beta', False, False), ('51.0', False, True),
                                        ('51.rc', False, True), ('49.4', True, False), ('3.38.6', False, True),
                                        ('51.12', False, False), ('49.10', False, True)):
        shell = FakeShell(version=version)
        looked_for = []

        def which(name):
            looked_for.append(name)
            return no_unzip(name)
        report = gei.install_gnome_extensions('wayland', 'local_display', confirm=proceed, out=lambda line: None,
                                                bus=shell.bus(),
                                                compat_checker=compat_all(), which=which, sleep=shell.sleeps.append,
                                                unzip_by_full_path=full_path)
        assert (shell.dialogs == []) == needs, (version, full_path, shell.dialogs)
        assert ('unzip' in looked_for) == needs, (version, full_path, looked_for)
        assert gei.unpacks_with_unzip(version) == (needs or full_path), version
    assert gei.unpacks_with_unzip('junk') and gei.unpacks_with_unzip('')
    return True


READ_ONLY_METHODS = ('org.freedesktop.DBus.Properties.Get', 'org.gnome.Shell.Extensions.ListExtensions')


def test_no_prompt_when_nothing_to_do():
    # One of each kind runs, or nothing can be done for a kind that does not: no question, and
    # nothing is switched on or installed. Varied: which ones run, a switched-off one left alone,
    # extensions that cannot run, a tray extension switched on but not running.
    cases = [
        ({XREMAP: info_dict(XREMAP, 1, True), TRAY: info_dict(TRAY, 1, True)}, 'wayland'),
        ({FOCUSED: info_dict(FOCUSED, 1, True), CALLS: info_dict(CALLS, 2, False),
            UBUNTU_TRAY: info_dict(UBUNTU_TRAY, 1, True), TRAY: info_dict(TRAY, 6, False)}, 'x11'),
        ({XREMAP: info_dict(XREMAP, 4, True), CALLS: info_dict(CALLS, 3, False, error='SyntaxError'),
            FOCUSED: info_dict(FOCUSED, 4, False), TOPICONS: info_dict(TOPICONS, 1, True)}, 'wayland'),
        ({CALLS: info_dict(CALLS, 1, True), TRAY: info_dict(TRAY, 2, True)}, 'wayland'),
        ({XREMAP: info_dict(XREMAP, 1, True), CALLS: info_dict(CALLS, 1, True), TRAY: info_dict(TRAY, 1, True),
            TOPICONS: info_dict(TOPICONS, 2, False)}, 'wayland'),
    ]
    for installed, session_type in cases:
        shell = FakeShell(installed=installed)
        confirm = Confirmer(False)
        report, lines, checker = run_step(shell, session_type=session_type, confirm=confirm)
        assert confirm.plans == [], (sorted(installed), confirm.plans)
        assert report.ran and not report.declined
        assert shell.dialogs == [] and checker.asked == []
        assert not any(method.endswith('EnableExtension') for method, _arg in shell.calls), shell.calls
        assert 'Leaving the GNOME Shell extensions as they are' not in text_of(lines)
        assert gei.plan_changes(installed).is_empty()
    return True


def test_prompt_names_the_plan():
    # (installed, switch on, install, install if needed). Varied: a fresh shell, a disabled
    # window context extension with the tray missing, one that cannot run with a disabled distro
    # tray extension, several switched off (not in list order) with no missing one, a broken
    # AppIndicator, a running tray with two window context extensions missing.
    ubuntu_name = 'Ubuntu-Appindicators'
    cases = [
        ({}, [], [(WC_KIND, 'Xremap'), (TRAY_KIND, TRAY_NAME)], []),
        ({CALLS: info_dict(CALLS, 2, False)},
            [(WC_KIND, 'Window Calls Extended')], [(TRAY_KIND, TRAY_NAME)], [(WC_KIND, 'Xremap')]),
        ({XREMAP: info_dict(XREMAP, 4, True), UBUNTU_TRAY: info_dict(UBUNTU_TRAY, 6, False)},
            [(TRAY_KIND, ubuntu_name)], [(WC_KIND, 'Window Calls Extended')], [(TRAY_KIND, TRAY_NAME)]),
        ({FOCUSED: info_dict(FOCUSED, 2, False), CALLS: info_dict(CALLS, 3, True), XREMAP: info_dict(XREMAP, 2),
            TOPICONS: info_dict(TOPICONS, 1, True)},
            [(WC_KIND, 'Xremap')], [], []),
        ({XREMAP: info_dict(XREMAP, 1, True), TRAY: info_dict(TRAY, 4, True, name='AppIndicator Support')},
            [], [(TRAY_KIND, 'AppIndicator Support')], []),
        ({FOCUSED: info_dict(FOCUSED, 3, False, error='TypeError'), TRAY: info_dict(TRAY, 1, True)},
            [], [(WC_KIND, 'Xremap')], []),
    ]
    for installed, switch_on, install, install_if_needed in cases:
        assert installed == {} or not gei.plan_changes(installed).is_empty()
        shell = FakeShell(installed=installed)
        looked_for = []

        def which(name):
            looked_for.append(name)
            return f'/usr/bin/{name}'
        confirm = Confirmer(True, looked_for=looked_for)
        report, lines, checker = run_step(shell, which=which, confirm=confirm)
        assert confirm.plans == [(switch_on, install, install_if_needed)], (sorted(installed), confirm.plans)
        # Before the answer: only read-only calls, no pre-check, no look for 'unzip'
        assert {method for method, _arg in confirm.calls_before} <= set(READ_ONLY_METHODS), confirm.calls_before
        assert confirm.asked_before == [] and confirm.looked_for_before == [], (confirm.asked_before,
                                                                                confirm.looked_for_before)
        # The look came first and says what runs
        before = text_of(confirm.lines_before)
        assert 'Checking the GNOME Shell extensions Toshy uses (GNOME Shell 49.10).' in before
        assert 'Window context extension running: ' in before and 'Tray icon extension running: ' in before
        assert 'Asking' not in before and 'Window context extensions (' not in before, before
        assert report.ran and not report.declined
    # What the look prints, for one of each kind running and for none
    shell = FakeShell(installed={FOCUSED: info_dict(FOCUSED, 1, True), CALLS: info_dict(CALLS, 1, True),
                                    TOPICONS: info_dict(TOPICONS, 1, True, name='TopIcons Plus')})
    _report, lines, _checker = run_step(shell)
    assert ("  Window context extension running: 'Window Calls Extended', 'Focused Window D-Bus'."
            in lines), lines
    assert "  Tray icon extension running: 'TopIcons Plus'." in lines, lines
    _report, lines, _checker = run_step(FakeShell())
    assert lines[1:3] == ['  Window context extension running: none.', '  Tray icon extension running: none.'], lines
    return True


def test_plan_matches_what_the_step_does():
    # Every mix of five shapes for three window context extensions and two tray extensions, with
    # enabling that works and enabling that answers false: the plan is empty exactly when the step
    # neither enables nor installs, and names the first extension of each kind it enables or
    # installs (an 'install_if_needed' one only once the switched-on one did not start).
    import itertools
    shapes = {
        'absent': None,
        'running': lambda uuid: info_dict(uuid, 1, True),
        'off': lambda uuid: info_dict(uuid, 2, False),
        'broken': lambda uuid: info_dict(uuid, 3, True, error='ReferenceError'),
        'stuck': lambda uuid: info_dict(uuid, 6, True),
    }
    uuids = (XREMAP, CALLS, FOCUSED, UBUNTU_TRAY, TRAY)
    names = dict(gei.WINDOW_CONTEXT_EXTENSIONS)
    checked = 0
    for combo in itertools.product(sorted(shapes), repeat=len(uuids)):
        installed = {uuid: shapes[shape](uuid) for uuid, shape in zip(uuids, combo) if shape != 'absent'}
        plan = gei.plan_changes(installed)

        def name_of(uuid):
            return names.get(uuid) or gei.tray_name(uuid, installed.get(uuid))
        for enable_works in (True, False):
            shell = FakeShell(installed=installed, enable_plan={uuid: enable_works for uuid in uuids})
            report, _lines, _checker = run_step(shell, confirm=Confirmer(True))
            changes = [(method.rsplit('.', 1)[1], arg) for method, arg in shell.calls
                        if method.endswith(('EnableExtension', 'InstallRemoteExtension'))]
            assert plan.is_empty() == (changes == []), (combo, changes)
            for kind, kind_uuids in ((WC_KIND, (XREMAP, CALLS, FOCUSED)), (TRAY_KIND, (UBUNTU_TRAY, TRAY))):
                kind_changes = [(call, arg) for call, arg in changes if arg in kind_uuids]
                switch = [name for plan_kind, name in plan.switch_on if plan_kind == kind]
                install = [name for plan_kind, name in plan.install + plan.install_if_needed if plan_kind == kind]
                if switch:
                    assert kind_changes[0][0] == 'EnableExtension', (combo, kind_changes)
                    assert name_of(kind_changes[0][1]) == switch[0], (combo, kind_changes)
                    dialogs = [arg for call, arg in kind_changes if call == 'InstallRemoteExtension']
                    if enable_works:
                        assert dialogs == [], (combo, kind_changes)
                    elif dialogs:
                        assert install and name_of(dialogs[0]) == install[0], (combo, kind_changes)
                elif install:
                    assert kind_changes[0][0] == 'InstallRemoteExtension', (combo, kind_changes)
                    assert name_of(kind_changes[0][1]) == install[0], (combo, kind_changes)
                else:
                    assert kind_changes == [], (combo, kind_changes)
            checked += 1
    assert checked == 2 * 5 ** 5, checked
    return True


def test_skip_leaves_shell_untouched():
    # Each answer that is not True leaves the shell as it is; the report keeps what the look saw
    cases = [
        ({}, False, False, False),
        ({FOCUSED: info_dict(FOCUSED, 1, True)}, None, True, False),
        ({UBUNTU_TRAY: info_dict(UBUNTU_TRAY, 1, True), CALLS: info_dict(CALLS, 2, False)}, 'yes', False, True),
        ({XREMAP: info_dict(XREMAP, 4, True), TRAY: info_dict(TRAY, 3, True), CALLS: info_dict(CALLS, 6, False)},
            0, False, False),
    ]
    for installed, answer, wc_seen, tray_seen in cases:
        shell = FakeShell(installed=installed)
        confirm = Confirmer(answer)
        report, lines, checker = run_step(shell, confirm=confirm)
        assert len(confirm.plans) == 1, confirm.plans
        assert {method for method, _arg in shell.calls} <= set(READ_ONLY_METHODS), shell.calls
        assert shell.dialogs == [] and checker.asked == [] and shell.sleeps == []
        assert report.ran and report.declined and report.outcomes == {}, report.outcomes
        assert report.window_context_active is wc_seen and report.tray_active is tray_seen, (answer, report.__dict__)
        assert lines[len(confirm.lines_before):] == [
            'Leaving the GNOME Shell extensions as they are. To get them later, run the installer again.'], lines
        assert shell.installed == FakeShell(installed=installed).installed
    return True


def test_skipped_step_shows_no_prompt():
    # ssh, a TTY, the main switch off, no bus, no 'gdbus': no question, though much is missing
    shells = [
        (FakeShell(installed={CALLS: info_dict(CALLS, 2, False)}), 'over_ssh'),
        (FakeShell(), 'no_display'),
        (FakeShell(user_extensions=False), 'local_display'),
        (FakeShell(version_error=FakeShell.error(REAL_SERVICE_UNKNOWN_ERR)), 'local_display'),
        (FakeShell(list_error=FakeShell.error(REAL_UNKNOWN_METHOD_ERR)), 'local_display'),
    ]
    for shell, own_session in shells:
        confirm = Confirmer(True)
        report, _lines, _checker = run_step(shell, own_session=own_session, confirm=confirm)
        assert not report.ran and confirm.plans == [], (own_session, report.skip_reason)
    confirm = Confirmer(True)
    report = gei.install_gnome_extensions('wayland', 'local_display', confirm=confirm, out=lambda line: None,
                                            which=lambda name: None, compat_checker=compat_all())
    assert not report.ran and confirm.plans == []
    return True


class ChangingConfirmer(Confirmer):
    """A Confirmer that, while its question waits, lets 'change(shell)' do what a user could do in
    the Extensions app (switch one on, install one) before it answers."""

    def __init__(self, change, answer=True):
        super().__init__(answer)
        self.change = change

    def __call__(self, switch_on, install, install_if_needed):
        result = super().__call__(switch_on, install, install_if_needed)
        self.change(self.shell)
        return result


def changes_made(shell):
    return [(method.rsplit('.', 1)[1], arg) for method, arg in shell.calls
            if method.endswith(('EnableExtension', 'InstallRemoteExtension'))]


def test_list_read_again_after_the_answer():
    # The user switches another window context extension on while the question waits: nothing
    # else is switched on, and no line calls the one now running disabled
    def switch_focused_on(shell):
        shell.installed[FOCUSED] = info_dict(FOCUSED, 1, True)
    shell = FakeShell(installed={CALLS: info_dict(CALLS, 2, False), FOCUSED: info_dict(FOCUSED, 6, False),
                                    TOPICONS: info_dict(TOPICONS, 1, True)})
    confirm = ChangingConfirmer(switch_focused_on)
    report, lines, checker = run_step(shell, confirm=confirm)
    assert confirm.plans == [([(WC_KIND, 'Window Calls Extended')], [], [(WC_KIND, 'Xremap')])], confirm.plans
    assert changes_made(shell) == [] and checker.asked == [], (shell.calls, checker.asked)
    assert report.ran and not report.declined and report.outcomes == {}, report.outcomes
    assert report.window_context_active and report.tray_active
    assert lines[len(confirm.lines_before):] == ['The extensions Toshy uses run now, so nothing is changed.'], lines
    # The same while the tray icon extension is still missing: only that one is offered, and the
    # one switched off is left as it is, named with its state now
    shell = FakeShell(installed={CALLS: info_dict(CALLS, 2, False), FOCUSED: info_dict(FOCUSED, 6, False)})
    confirm = ChangingConfirmer(switch_focused_on)
    report, lines, checker = run_step(shell, confirm=confirm)
    assert changes_made(shell) == [('InstallRemoteExtension', TRAY)], shell.calls
    assert report.outcomes == {FOCUSED: 'active', CALLS: 'left-alone', TRAY: 'installed'}, report.outcomes
    text = text_of(lines[len(confirm.lines_before):])
    assert "Leaving 'Focused Window D-Bus'" not in text, text
    assert "Leaving 'Window Calls Extended' ('window-calls-extended@hseliger.eu') as it is (disabled)" in text, text
    # The user installs the missing one meanwhile: no pre-check, no dialog
    def install_xremap(shell):
        shell.installed[XREMAP] = info_dict(XREMAP, 1, True)
    shell = FakeShell(installed={TRAY: info_dict(TRAY, 1, True), 'other@toshy.test': info_dict('other@toshy.test', 2, False)})
    confirm = ChangingConfirmer(install_xremap)
    report, lines, checker = run_step(shell, confirm=confirm)
    assert confirm.plans == [([], [(WC_KIND, 'Xremap')], [])], confirm.plans
    assert changes_made(shell) == [] and shell.dialogs == [] and checker.asked == [], (shell.calls, checker.asked)
    assert report.window_context_active and report.tray_active and report.outcomes == {}
    # Something changed but nothing is left to do while a kind still does not run (the tray one
    # cannot run): the line does not say the extensions run
    def install_broken_tray(shell):
        shell.installed[TRAY] = info_dict(TRAY, 3, True, error='SyntaxError')
    shell = FakeShell(installed={CALLS: info_dict(CALLS, 1, True)}, install_plan={TRAY: 'cancelled'})
    confirm = ChangingConfirmer(install_broken_tray)
    report, lines, checker = run_step(shell, confirm=confirm)
    assert confirm.plans == [([], [(TRAY_KIND, TRAY_NAME)], [])], confirm.plans
    # (AppIndicator in ERROR is still offered over its copy, so the plan is not empty here)
    assert changes_made(shell) == [('InstallRemoteExtension', TRAY)], shell.calls
    def install_ubuntu_tray_off(shell):
        shell.installed[UBUNTU_TRAY] = info_dict(UBUNTU_TRAY, 6, True)
        shell.installed[TRAY] = info_dict(TRAY, 6, True)
    shell = FakeShell(installed={CALLS: info_dict(CALLS, 1, True)})
    confirm = ChangingConfirmer(install_ubuntu_tray_off)
    report, lines, checker = run_step(shell, confirm=confirm)
    assert changes_made(shell) == [] and shell.dialogs == [], shell.calls
    assert report.window_context_active and not report.tray_active
    assert lines[len(confirm.lines_before):] == [
        'The extensions changed while the question waited, and nothing is left to switch on or install '
        'now, so nothing is changed.'], lines
    return True


def test_list_unchanged_or_unreadable_after_the_answer():
    # The list does not change, or the second read fails: the step acts on the first list, the
    # same either way; the list is read twice (once before the question, once after it)
    installed = {CALLS: info_dict(CALLS, 2, False), UBUNTU_TRAY: info_dict(UBUNTU_TRAY, 4, True),
                    'other@toshy.test': info_dict('other@toshy.test', 1, True)}
    results = []
    for change in (lambda shell: None,
                    lambda shell: setattr(shell, 'list_error', FakeShell.error(REAL_TIMEOUT_ERR)),
                    lambda shell: setattr(shell, 'list_error', FakeShell.error(REAL_UNKNOWN_METHOD_ERR))):
        shell = FakeShell(installed=installed)
        confirm = ChangingConfirmer(change)
        report, lines, _checker = run_step(shell, confirm=confirm)
        lists = [method for method, _arg in shell.calls if method.endswith('ListExtensions')]
        assert len(lists) == 2, shell.calls
        assert report.outcomes == {CALLS: 'enabled', UBUNTU_TRAY: 'not-running', TRAY: 'installed'}, report.outcomes
        results.append((changes_made(shell), report.outcomes, lines[len(confirm.lines_before):]))
    assert results[0] == results[1] == results[2], results
    assert results[0][0] == [('EnableExtension', CALLS), ('InstallRemoteExtension', TRAY)], results[0][0]
    return True


def test_odd_numbers_do_not_raise():
    # Version strings whose parts are digits to str.isdigit() but not to int(), or too long for
    # it: the version cannot be read, so GNOME Shell is taken to need 'unzip'
    for version in ('\u00b2.4', '51.\u00b2', '9' * 5000, '51.' + '7' * 5000, '\u0664\u0669.1', '51.\u0661',
                    '1234567.0', ' 51.1 ', '51.1.\u00b3'):
        expected = version.strip().startswith('51.1')
        assert gei.unpacks_with_unzip(version) is (not expected), version[:20]
    assert gei.version_number('51') == 51 and gei.version_number('000049') == 49
    for text in ('', '\u00b2', '1234567', '4 9', '-3', '+5', '\u0665'):
        assert gei.version_number(text) is None, text
    # A state that is not a finite number is an unknown state, and does not stop the step
    for state, expected in ((float('nan'), 0), (float('inf'), 0), (float('-inf'), 0), (1.0, 1),
                            (2, 2), (99.0, 99), (True, 0), ('1', 0), (1e30, int(1e30))):
        assert gei.state_of({'state': state}) == expected, state
    for word in ('nan', 'inf', '-inf'):
        info = gei.parse_gvariant_text(f"({{'state': <{word}>, 'enabled': <false>}},)")[0]
        assert gei.state_of(info) == 0 and gei.state_text(info) == 'state 0', word
    # The shell lists one window context extension with a NaN state, one with an infinite one
    shell = FakeShell(installed={XREMAP: info_dict(XREMAP, 1, True), CALLS: info_dict(CALLS, 2, False),
                                    TRAY: info_dict(TRAY, 1, True)})
    shell.installed[XREMAP]['state'] = float('nan')
    shell.installed[CALLS]['state'] = float('inf')
    report, lines, _checker = run_step(shell)
    assert report.ran and report.tray_active, report.outcomes
    assert report.outcomes[CALLS] == 'enabled', report.outcomes
    return True


def test_shell_without_install_method():
    shell = FakeShell(version='3.26.2', install_plan={XREMAP: 'unknown-method'})
    report, lines, _checker = run_step(shell)
    assert shell.dialogs == [XREMAP]
    assert report.outcomes[XREMAP] == 'no-method'
    assert report.outcomes[CALLS] == report.outcomes[FOCUSED] == report.outcomes[TRAY] == 'not-asked'
    assert 'no method to install extensions from here' in text_of(lines)
    return True


def test_mixed_outcomes_with_tray():
    # On X11: one out of date (switched on), one cancelled, one not compatible, a distro tray
    # extension switched off
    shell = FakeShell(installed={CALLS: info_dict(CALLS, 4, True), ('zorin-appindicator@zorinos.com'):
                                    info_dict('zorin-appindicator@zorinos.com', 2, False)},
                        install_plan={XREMAP: 'cancelled'})
    report, lines, _checker = run_step(shell, session_type='x11', verdicts={FOCUSED: (gei.NOT_COMPATIBLE, '')})
    assert report.outcomes == {XREMAP: 'cancelled', CALLS: 'not-running', FOCUSED: 'not-compatible',
                                'zorin-appindicator@zorinos.com': 'enabled'}, report.outcomes
    assert shell.dialogs == [XREMAP]
    assert not report.window_context_active and report.tray_active
    assert 'One is offered now so that a Wayland login works too' in text_of(lines)
    # On X11 with nothing installed, one window context extension is offered as on Wayland
    shell = FakeShell()
    report, _lines, _checker = run_step(shell, session_type='x11')
    assert shell.dialogs == [XREMAP, TRAY], shell.dialogs
    # One out of date, then a timeout on the tray
    shell = FakeShell(installed={FOCUSED: info_dict(FOCUSED, 4, True)}, install_plan={TRAY: 'timeout'})
    report, _lines, _checker = run_step(shell)
    assert report.outcomes == {XREMAP: 'installed', FOCUSED: 'not-running', TRAY: 'no-answer'}, report.outcomes
    assert report.window_context_active and not report.tray_active
    return True


# ---------------------------------------------------------------------------------------------
# extensions.gnome.org pre-check
# ---------------------------------------------------------------------------------------------

class FakeResponse:

    def __init__(self, body: 'bytes', url, clock=None, delay_per_read=0.0):
        self.stream = io.BytesIO(body)
        self.url = url
        self.clock = clock
        self.delay_per_read = delay_per_read
        self.closed = False

    def geturl(self):
        return self.url

    def read(self, size):
        if self.clock is not None:
            self.clock.now += self.delay_per_read
        return self.stream.read(size)

    def close(self):
        self.closed = True


def ego_body(uuid=XREMAP, version_map=None, extra=None):
    answer = {'uuid': uuid, 'name': 'Xremap', 'pk': 5060, 'description': 'x',
                'shell_version_map': version_map if version_map is not None else
                {'3.36': {'pk': 1, 'version': 1}, '3.38': {'pk': 2, 'version': 2},
                 '40.beta': {'pk': 3, 'version': 3}, '41': {'pk': 4, 'version': 4},
                 '49': {'pk': 9, 'version': 16}, '45': {'pk': 5, 'version': 9}}}
    answer.update(extra or {})
    return json.dumps(answer).encode('utf-8')


def checked(body, shell_version='49.10', uuid=XREMAP, url=None, clock=None, delay_per_read=0.0, raises=None):
    seen = {}

    def opener(request_url, timeout_s):
        seen['url'] = request_url
        seen['timeout'] = timeout_s
        if raises is not None:
            raise raises
        seen['response'] = FakeResponse(body, url or request_url, clock, delay_per_read)
        return seen['response']
    verdict = gei.check_compatibility(uuid, shell_version, opener=opener)
    if 'response' in seen:
        assert seen['response'].closed
    return verdict, seen


def test_version_rules():
    assert gei.version_parts('49.10') == ('49', '') == gei.version_parts('49.alpha') == gei.version_parts('49')
    assert gei.version_parts('3.38.4') == ('3', '38') == gei.version_parts('3.38')
    assert gei.version_parts('GNOME') is None and gei.version_parts('') is None and gei.version_parts('3') is None
    version_map = {'3.36': {}, '40.beta': {}, '42': {}, 'odd': {}, '3.7.92': {}}
    for shell_version, expected in (('40.0', True), ('42.9', True), ('41.1', False), ('3.36.9', True),
                                    ('3.38.1', False), ('50.rc', False), ('3.7.91', True), ('junk', False)):
        assert gei.map_supports(version_map, shell_version) is expected, shell_version
    return True


def test_precheck_answers():
    verdict, seen = checked(ego_body())
    assert verdict == (gei.COMPATIBLE, ''), verdict
    assert seen['url'] == ('https://extensions.gnome.org/extension-info/'
                            '?uuid=xremap%40k0kubun.com&shell_version=49.10'), seen['url']
    assert seen['timeout'] == gei.EGO_DEADLINE_SECONDS
    for shell_version, expected in (('52.0', gei.NOT_COMPATIBLE), ('3.38.4', gei.COMPATIBLE),
                                    ('40.0', gei.COMPATIBLE), ('3.20.1', gei.NOT_COMPATIBLE)):
        assert checked(ego_body(), shell_version)[0][0] == expected, shell_version
    unknown_cases = [
        (b'[1, 2, 3]', 'not a JSON object'),
        (b'{"uuid": "xremap@k0kubun.com"', 'not JSON'),
        (b'\xff\xfe junk', 'not JSON'),
        (b'<html>404</html>', 'not JSON'),
        (ego_body(version_map={}), "no 'shell_version_map'"),
        (ego_body(extra={'shell_version_map': ['49']}), "no 'shell_version_map'"),
        (ego_body(version_map={'49': 9, '48': {'pk': 1}}), 'not in the expected form'),
        (ego_body(uuid='other@toshy.test'), 'about another extension'),
        (b'null', 'not a JSON object'),
    ]
    for body, reason in unknown_cases:
        verdict, _seen = checked(body)
        assert verdict[0] == gei.COMPAT_UNKNOWN and reason in verdict[1], (body[:40], verdict)
    return True


def test_precheck_size_limit():
    limit = gei.EGO_MAX_ANSWER_BYTES
    body = ego_body()
    at_limit = body[:-1] + b' ' * (limit - len(body)) + b'}'
    assert len(at_limit) == limit
    assert checked(at_limit)[0] == (gei.COMPATIBLE, '')
    past_limit = body[:-1] + b' ' * (limit - len(body) + 1) + b'}'
    assert len(past_limit) == limit + 1
    verdict = checked(past_limit)[0]
    assert verdict[0] == gei.COMPAT_UNKNOWN and 'larger than' in verdict[1], verdict
    huge = b'{"uuid": "' + b'x' * (limit * 3) + b'"}'
    assert checked(huge)[0][0] == gei.COMPAT_UNKNOWN
    return True


def test_precheck_network_shapes():
    class Clock:
        now = 1000.0
    clock = Clock()
    saved_time = gei.time

    class FakeTime:
        @staticmethod
        def monotonic():
            return clock.now
    gei.time = FakeTime
    try:
        slow = checked(ego_body() + b' ' * (gei.EGO_READ_CHUNK_BYTES * 4), clock=clock,
                        delay_per_read=gei.EGO_DEADLINE_SECONDS / 3.0)[0]
    finally:
        gei.time = saved_time
    assert slow[0] == gei.COMPAT_UNKNOWN and 'no full answer within' in slow[1], slow
    elsewhere = checked(ego_body(), url='https://example.org/extension-info/')[0]
    assert elsewhere[0] == gei.COMPAT_UNKNOWN and 'another site' in elsewhere[1]
    plain_http = checked(ego_body(), url='http://extensions.gnome.org/extension-info/')[0]
    assert plain_http[0] == gei.COMPAT_UNKNOWN
    import urllib.error
    import socket
    for error in (urllib.error.URLError('Name or service not known'), socket.timeout('timed out'),
                  urllib.error.HTTPError('https://extensions.gnome.org/', 404, 'Not Found', {}, None),
                  OSError('Network is unreachable')):
        verdict = checked(b'', raises=error)[0]
        assert verdict[0] == gei.COMPAT_UNKNOWN and 'the request failed' in verdict[1], verdict
    return True


def test_precheck_answer_shapes():
    # Shapes under the size cap that the JSON reader or int() refuse with an exception: each ends
    # as "could not be read", never as a traceback.
    nested = b'{"uuid": "xremap@k0kubun.com", "deep": ' + b'[' * 60000 + b']' * 60000 + b'}'
    assert len(nested) < gei.EGO_MAX_ANSWER_BYTES
    long_key_map = {'45': {'pk': 5}, '9' * 5000: {'pk': 1}, '3.38': {}, '49': {'pk': 9}}
    superscript_map = {'3.36': {'pk': 1}, '\u00b2': {'pk': 2}, '47': {}, '49': {'pk': 9}}
    cases = [
        ('nested arrays', nested, '49.10'),
        ('5000-digit key', ego_body(version_map=long_key_map), '49.10'),
        ('5000-digit key, 3.x shell', ego_body(version_map=long_key_map), '3.38.4'),
        ('superscript digit key', ego_body(version_map=superscript_map), '46.1'),
        ('superscript digit shell version', ego_body(), '\u00b2.4'),
    ]
    for label, body, shell_version in cases:
        verdict = checked(body, shell_version)[0]
        assert verdict[0] == gei.COMPAT_UNKNOWN, (label, verdict)
        assert verdict[1].startswith('the answer could not be read ('), (label, verdict)
    # A long key after the matching one is not reached, and a long JSON number is not JSON
    assert checked(ego_body(version_map={'49': {}, '9' * 5000: {}}))[0] == (gei.COMPATIBLE, '')
    assert checked(b'{"uuid": ' + b'7' * 5000 + b'}')[0] == (gei.COMPAT_UNKNOWN, 'the answer is not JSON')
    return True


class _SlowServer:
    """A real HTTP server on 127.0.0.1 that sends its headers at once and then the body in
    pieces of uneven size with uneven gaps, until the body is sent or it is told to stop."""

    PIECES = ((3, 0.05), (1, 0.31), (7, 0.12), (2, 0.42), (5, 0.07), (1, 0.26), (11, 0.38), (4, 0.19))

    def __init__(self, body: 'bytes'):
        import socket
        import threading
        self.body = body
        self.stop = threading.Event()
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        conn, _addr = self.listener.accept()
        try:
            conn.recv(4096)
            conn.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n'
                            b'Content-Length: %d\r\nConnection: close\r\n\r\n' % len(self.body))
            sent = 0
            piece_index = 0
            while sent < len(self.body) and not self.stop.is_set():
                size, gap = self.PIECES[piece_index % len(self.PIECES)]
                conn.sendall(self.body[sent:sent + size])
                sent += size
                piece_index += 1
                self.stop.wait(gap)
        except OSError:
            pass
        finally:
            conn.close()
            self.listener.close()

    def opener(self, url, timeout_s):
        import urllib.request
        server = self

        class SameSite:
            def __init__(self, response):
                self.response = response

            def geturl(self):
                return url

            def read(self, size):
                return self.response.read(size)

            def close(self):
                self.response.close()
        return SameSite(urllib.request.urlopen(f'http://127.0.0.1:{server.port}/', timeout=timeout_s))


def _wait_for_precheck_threads(limit_s=10.0):
    """Wait (at most limit_s) until no pre-check thread runs; True when none is left."""
    import threading
    import time
    started = time.monotonic()
    while time.monotonic() - started < limit_s:
        if not any(thread.name == 'toshy-ego-precheck' for thread in threading.enumerate()):
            return True
        time.sleep(0.05)
    return False


def test_precheck_whole_request_deadline():
    import threading
    import time
    limit_s = 1.0
    margin_s = 0.6
    # A body that trickles in: every gap is far below the socket timeout, the whole body would
    # take about 6 s
    server = _SlowServer(ego_body())
    started = time.monotonic()
    verdict = gei.check_compatibility(XREMAP, '49.10', opener=server.opener, deadline_s=limit_s)
    elapsed_s = time.monotonic() - started
    server.stop.set()
    assert verdict == (gei.COMPAT_UNKNOWN, f'no full answer within {limit_s} s'), verdict
    assert limit_s <= elapsed_s < limit_s + margin_s, elapsed_s
    # A request that hangs before any answer (as a name lookup can, which no socket timeout
    # bounds); when it ends late, with an error no 'except Exception' takes, nothing is printed
    release = threading.Event()
    hooked = []

    class LateEnd(BaseException):
        pass

    def stuck_opener(url, timeout_s):
        release.wait(10)
        raise LateEnd('the late request ended')
    saved_hook = threading.excepthook
    threading.excepthook = hooked.append
    try:
        started = time.monotonic()
        verdict = gei.check_compatibility(XREMAP, '49.10', opener=stuck_opener, deadline_s=0.7)
        elapsed_s = time.monotonic() - started
        assert verdict == (gei.COMPAT_UNKNOWN, 'no full answer within 0.7 s'), verdict
        assert 0.7 <= elapsed_s < 0.7 + margin_s, elapsed_s
        release.set()
        assert _wait_for_precheck_threads(), 'a pre-check thread is still running'
    finally:
        release.set()
        threading.excepthook = saved_hook
    assert hooked == [], hooked
    # A quick answer still comes back with its verdict, and an error the request does not
    # handle still reaches the caller when it comes in time
    assert gei.check_compatibility(XREMAP, '49.10', opener=lambda url, timeout_s:
                                    FakeResponse(ego_body(), url)) == (gei.COMPATIBLE, '')

    def failing_opener(url, timeout_s):
        raise LateEnd('in time')
    try:
        gei.check_compatibility(XREMAP, '49.10', opener=failing_opener, deadline_s=2)
        raise AssertionError('the error did not reach the caller')
    except LateEnd:
        pass
    assert _wait_for_precheck_threads(), 'a pre-check thread is still running'
    server.thread.join(5)
    assert not server.thread.is_alive()
    return True


def test_redirect_refused_before_it_is_followed():
    # A real local server that redirects. The opener takes the scheme and host it allows as
    # parameters (here 'http' and '127.0.0.1'); a redirect elsewhere is refused before any request
    # goes there, which a second server reached as 'localhost' records.
    import http.server
    import threading

    trap_paths = []

    class Trap(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            trap_paths.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'trap')

        def log_message(self, *args):
            pass

    trap = http.server.HTTPServer(('127.0.0.1', 0), Trap)
    trap_port = trap.server_address[1]

    class Origin(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            port = self.server.server_address[1]
            targets = {
                '/relative': '/final?step=one',
                '/absolute-same': f'http://127.0.0.1:{port}/final?step=two',
                '/other-host': f'http://localhost:{trap_port}/final',
                '/other-scheme': f'https://127.0.0.1:{port}/final',
                '/odd-scheme': f'ftp://127.0.0.1:{port}/final',
            }
            if self.path in targets:
                self.send_response(301 if self.path == '/absolute-same' else 302)
                self.send_header('Location', targets[self.path])
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            body = b'{"final": "' + self.path.encode() + b'"}'
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    origin = http.server.HTTPServer(('127.0.0.1', 0), Origin)
    origin_port = origin.server_address[1]
    threads = [threading.Thread(target=server.serve_forever, daemon=True) for server in (trap, origin)]
    for thread in threads:
        thread.start()
    try:
        def local_open(path):
            return gei.ego_open(f'http://127.0.0.1:{origin_port}{path}', 5,
                                allowed_scheme='http', allowed_host='127.0.0.1')
        for path, final in (('/relative', '/final?step=one'), ('/absolute-same', '/final?step=two')):
            response = local_open(path)
            try:
                assert response.geturl() == f'http://127.0.0.1:{origin_port}{final}', response.geturl()
                assert json.loads(response.read(1024).decode()) == {'final': final}
            finally:
                response.close()
        for path in ('/other-host', '/other-scheme', '/odd-scheme'):
            try:
                local_open(path).close()
                raise AssertionError(f'followed the redirect of {path}')
            except gei.RedirectRefused as refused:
                assert 'refused a redirect to another site' in str(refused), refused
        assert trap_paths == [], trap_paths
        # The production values stay: https and extensions.gnome.org
        import inspect
        defaults = inspect.signature(gei.ego_open).parameters
        assert defaults['allowed_scheme'].default == 'https'
        assert defaults['allowed_host'].default == gei.EGO_HOST == 'extensions.gnome.org'
    finally:
        for server in (trap, origin):
            server.shutdown()
            server.server_close()
        for thread in threads:
            thread.join(5)
    # A refused redirect in the pre-check ends as "the request failed"
    def refusing_opener(url, timeout_s):
        raise gei.RedirectRefused("refused a redirect to another site ('http://example.org/')")
    verdict = gei.check_compatibility(XREMAP, '49.10', opener=refusing_opener)
    assert verdict[0] == gei.COMPAT_UNKNOWN and 'refused a redirect' in verdict[1], verdict
    return True


# ---------------------------------------------------------------------------------------------
# Real child processes
# ---------------------------------------------------------------------------------------------

def test_run_waiting_deadline_and_status():
    ticks = []
    child = [sys.executable, '-c', 'import time; time.sleep(5)']
    returncode, _out, err = gei.run_waiting(child, 1.3, ticks.append, status_every_s=0.4)
    assert returncode is None and err == b'deadline passed', (returncode, err)
    assert len(ticks) >= 2, ticks
    ticks = []
    child = [sys.executable, '-c', 'import sys; print("(\'cancelled\',)"); sys.exit(0)']
    returncode, out, _err = gei.run_waiting(child, 10, ticks.append, status_every_s=5)
    assert returncode == 0 and out.strip() == b"('cancelled',)" and ticks == []
    missing = gei.run_waiting(['/nonexistent/toshy-test-gdbus'], 5, ticks.append)
    assert missing[0] is None and missing[2]
    quick = gei.run_quick([sys.executable, '-c', 'import time; time.sleep(5)'], 0.5)
    assert quick[0] is None
    return True


def test_bridge_only_where_one_can_run():
    # 3.36 is the oldest GNOME one of them has a release for. A version that cannot be read is left to the site.
    versions = [('3.32.2', False), ('3.34.4', False), ('3.36.9', True), ('3.4', False), ('3.38', True), ('40.10', True),
                ('54.1', True), ('51', True), ('52.alpha', True), ('3.\u00b2', True), ('', True)]
    installed = [({}, False), ({XREMAP: info_dict(XREMAP, 2, False)}, True), ({CALLS: info_dict(CALLS, 4, True)}, False),
                    ({XREMAP: info_dict(XREMAP, 3, True), FOCUSED: info_dict(FOCUSED, 6)}, True), ({TRAY: info_dict(TRAY, 2)}, False)]
    for version, new_enough in versions:
        for listing, can_switch in installed:
            assert gei.bridge_possible(version, listing) is (new_enough or can_switch), (version, listing)
    return True


def test_tray_icon_only():
    """Where Toshy's own extension has the windows, the step for the others leaves theirs alone in
    every state, and does for the tray icon what it does otherwise."""
    off, running, broken = (2, False), (1, True), (4, True)
    for window_states in ({}, {CALLS: off}, {XREMAP: running, FOCUSED: off}, {XREMAP: broken, CALLS: off, FOCUSED: broken}):
        for tray_states in ({}, {TRAY: running}, {UBUNTU_TRAY: off}, {TRAY: broken}, {TOPICONS: broken, TRAY: off}):
            results = {}
            for window_context in (False, True):
                states = dict(window_states, **tray_states)
                shell = FakeShell({uuid: info_dict(uuid, *state) for uuid, state in states.items()})
                confirm = Confirmer(True)
                report, lines, _checker = run_step(shell, confirm=confirm, window_context=window_context)
                changes = [call for call in shell.calls if call[0].endswith(('EnableExtension', 'InstallRemoteExtension'))]
                results[window_context] = [call for call in changes if call[1] not in (XREMAP, CALLS, FOCUSED)]
                assert report.ran and report.tray_active, (states, lines)
                if not window_context:
                    assert results[False] == changes, (states, changes)
                    assert 'indow context' not in text_of(lines) and 'Xremap' not in text_of(lines), lines
                    assert all(kind == TRAY_KIND for plan in confirm.plans for part in plan for kind, _name in part)
                    assert len(confirm.plans) == (0 if tray_states == {TRAY: running} else 1), confirm.plans
                    assert report.window_context_active is (XREMAP in states and states[XREMAP] == running)
            assert results[False] == results[True], (window_states, tray_states, results)
    return True


def main():
    test_fns = [
        test_bridge_only_where_one_can_run,
        test_tray_icon_only,
        test_reader_on_real_answers,
        test_reader_on_other_shapes,
        test_reader_refuses_broken_text,
        test_results_from_real_errors,
        test_reader_nesting_too_deep,
        test_command_lines,
        test_fresh_installs_succeed,
        test_cancelled,
        test_timeout_stops_further_dialogs,
        test_incompatible,
        test_shell_errors,
        test_already_present_and_enabled,
        test_present_but_disabled,
        test_running_one_leaves_switched_off_alone,
        test_main_switch_off,
        test_successful_but_not_running_stops,
        test_tray_extension_that_cannot_run,
        test_no_session_bus_or_tools,
        test_no_graphical_session,
        test_no_unzip,
        test_no_prompt_when_nothing_to_do,
        test_prompt_names_the_plan,
        test_plan_matches_what_the_step_does,
        test_skip_leaves_shell_untouched,
        test_skipped_step_shows_no_prompt,
        test_list_read_again_after_the_answer,
        test_list_unchanged_or_unreadable_after_the_answer,
        test_odd_numbers_do_not_raise,
        test_shell_without_install_method,
        test_mixed_outcomes_with_tray,
        test_version_rules,
        test_precheck_answers,
        test_precheck_size_limit,
        test_precheck_network_shapes,
        test_precheck_answer_shapes,
        test_precheck_whole_request_deadline,
        test_redirect_refused_before_it_is_followed,
        test_run_waiting_deadline_and_status,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
