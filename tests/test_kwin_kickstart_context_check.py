#!/usr/bin/env python3
"""
tests/test_kwin_kickstart_context_check.py

'scripts/toshy-kwin-script-kickstart.sh' shows its dialog only to make a window event for
the window context service. After its own sleep it asks the service named by its argument
('kwin' or 'wlroots') with 'busctl --user --json=short call ... GetActiveWindow':

  - a reply that holds a window (strictly parsed: the KWin service's boolean 'has_window' is
    true, or without that entry any field differs from the service's placeholder) means no
    dialog;
  - doubt (no or another argument, no tool, no answer, a hang, a placeholder reply, a reply
    that does not parse) with no start splash up means the dialog at once;
  - doubt while the start notice service is active with a status text that begins with
    'splash ' means a bounded wait for the splash to end, asking again every 2 s and once
    more after it ended; the dialog only if still doubt. Any other status text, an inactive
    unit with a stale one, an unreadable answer or a hang is no splash.

With no answer and no splash it does what the script with the new block cut out does: the
same sleeps, the same dialog call and exit status. The names it relies on (bus names,
paths, keys, placeholders, the splash unit, the callers' arguments) are held equal to the
code that defines them.

The script runs in a scratch folder with stand-ins first and alone on PATH: 'sleep'
(records, returns at once), 'busctl' and 'systemctl' (answer from scripted lists, the last
answer repeating), 'logger' and the dialog programs (record). 'timeout' is the real one.
'systemctl' answers 'show -p ActiveState -p StatusText' with one of SHOW_ANSWERS.
Replies are built the way busctl's JSON output prints a{sv} of strings and booleans: compact,
with quotes, backslashes and newlines escaped.
"""
__version__ = '20261225'

import os
import re
import ast
import sys
import json
import shutil
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

KICKSTART = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-kwin-script-kickstart.sh')
REAL_TOOLS = ('bash', 'sh', 'head', 'cat', 'timeout')
NO_WINDOW = 'the context service already holds a window; no dialog.'

STANDIN = r'''#!{python}
import os, sys, json, time
here = os.path.dirname(os.path.abspath(__file__))
name = os.path.basename(sys.argv[0])
with open(os.path.join(here, 'calls.log'), 'a', encoding='utf-8') as log_file:
    log_file.write(json.dumps([name] + sys.argv[1:]) + '\n')
if name in ('busctl', 'systemctl'):
    with open(os.path.join(here, name + '.answers'), encoding='utf-8') as answers_file:
        answers = json.load(answers_file)
    count_path = os.path.join(here, name + '.count')
    count = int(open(count_path).read()) if os.path.exists(count_path) else 0
    with open(count_path, 'w') as count_file:
        count_file.write(str(count + 1))
    answer = answers[min(count, len(answers) - 1)]
    if answer.get('hang'):
        time.sleep(30)
    sys.stdout.write(answer.get('stdout', ''))
    sys.exit(answer.get('status', 0))
if name == 'zenity' and sys.argv[1:] == ['--help-info']:
    print(open(os.path.join(here, 'zenity_help'), encoding='utf-8').read())
'''


def busctl_reply(fields):
    """A GetActiveWindow reply as 'busctl --json=short' prints it."""
    data = {key: {'type': 'b' if isinstance(value, bool) else 's', 'data': value}
            for key, value in fields}
    return json.dumps({'type': 'a{sv}', 'data': [data]}, separators=(',', ':'),
                      ensure_ascii=False) + '\n'


KWIN_EMPTY = [('caption', 'NO_DATA'), ('resource_class', 'NO_DATA'), ('resource_name', 'NO_DATA')]
KWIN_WINDOW = [('caption', 'notes.txt - Kate'), ('resource_class', 'org.kde.kate'),
               ('resource_name', 'kate')]
WLR_EMPTY = [('app_id', 'ERR_no_wlr_app_class'), ('title', 'ERR_no_wlr_wdw_title')]
WLR_WINDOW = [('app_id', 'foot'), ('title', 'foot: ~/Documents')]


def _splash_app_id():
    """APP_ID of 'scripts/toshy-start-splash.py': the class the splash window reports."""
    path = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-start-splash.py')
    with open(path, encoding='utf-8') as source_file:
        found = re.findall(r"^APP_ID = '([^']+)'$", source_file.read(), re.M)
    assert len(found) == 1, found
    return found[0]


SPLASH_APP_ID = _splash_app_id()
SPLASH_KWIN = [('caption', 'Toshy'), ('resource_class', SPLASH_APP_ID),
               ('resource_name', SPLASH_APP_ID)]


# The start notice service as 'systemctl --user show -p ActiveState -p StatusText' prints it.
SHOW_ANSWERS = {
    'splash': {'stdout': 'ActiveState=active\nStatusText=splash pid=4377\n', 'status': 0},
    'splash-later': {'stdout': 'StatusText=splash pid=5120\nActiveState=active\n', 'status': 0},
    'following': {'stdout': 'ActiveState=active\nStatusText=following pid=4377\n',
                  'status': 0},
    'quiet': {'stdout': 'ActiveState=active\nStatusText=quiet pid=4433\n', 'status': 0},
    'checking': {'stdout': 'ActiveState=active\nStatusText=checking pid=4377\n', 'status': 0},
    'idle': {'stdout': 'ActiveState=active\nStatusText=idle\n', 'status': 0},
    'stale': {'stdout': 'ActiveState=deactivating\nStatusText=splash pid=4377\n',
              'status': 0},
    'inactive': {'stdout': 'ActiveState=inactive\nStatusText=\n', 'status': 0},
    'not-a-prefix': {'stdout': 'ActiveState=active\nStatusText=splashing\n', 'status': 0},
    'unreadable': {'stdout': 'Failed to connect to bus: No medium found\n', 'status': 1},
    'hang': {'stdout': 'ActiveState=active\nStatusText=splash pid=4377\n', 'hang': True},
}


def answer(fields=None, stdout=None, status=0, hang=False):
    if fields is not None:
        stdout = busctl_reply(fields)
    return {'stdout': stdout or '', 'status': status, 'hang': hang}


class Scene:
    def __init__(self, root, busctl=(), states=('inactive',), dialogs=('zenity',),
                 zenity_help='  --icon=ICON', leave_out=()):
        self.root = str(root)
        self.tools = os.path.join(self.root, 'tools')
        self.home = os.path.join(self.root, 'home')
        for folder in (self.tools, self.home):
            os.makedirs(folder, mode=0o700)
        for tool_name in REAL_TOOLS:
            os.symlink(shutil.which(tool_name, path='/usr/bin:/bin'),
                       os.path.join(self.tools, tool_name))
        python = os.path.realpath(shutil.which('python3') or '/usr/bin/python3')
        for name in ('sleep', 'logger', 'busctl', 'systemctl') + tuple(dialogs):
            if name in leave_out:
                continue
            path = os.path.join(self.tools, name)
            with open(path, 'w', encoding='utf-8') as tool_file:
                tool_file.write(STANDIN.format(python=python))
            os.chmod(path, 0o755)
        self.answers('busctl', list(busctl) or [answer(status=1)])
        self.answers('systemctl', [SHOW_ANSWERS[state] for state in states])
        with open(os.path.join(self.tools, 'zenity_help'), 'w', encoding='utf-8') as help_file:
            help_file.write(zenity_help)

    def answers(self, name, answers):
        with open(os.path.join(self.tools, name + '.answers'), 'w', encoding='utf-8') as out:
            json.dump(answers, out)
        count_path = os.path.join(self.tools, name + '.count')
        if os.path.exists(count_path):
            os.remove(count_path)

    def run(self, args=('kwin',), extra_env=None, script=KICKSTART):
        env = {'HOME': self.home, 'PATH': self.tools, 'DISPLAY': ':1', 'USER': 'toshytester',
               'XDG_RUNTIME_DIR': os.path.join(self.root, 'runtime')}
        for name, value in (extra_env or {}).items():
            if value is None:
                env.pop(name, None)
            else:
                env[name] = value
        calls_path = os.path.join(self.tools, 'calls.log')
        if os.path.exists(calls_path):
            os.remove(calls_path)
        for name in ('busctl', 'systemctl'):
            count_path = os.path.join(self.tools, name + '.count')
            if os.path.exists(count_path):
                os.remove(count_path)
        proc = subprocess.run(['bash', script, *args], env=env, cwd=self.root,
                              capture_output=True, text=True, timeout=60,
                              stdin=subprocess.DEVNULL)
        calls = []
        if os.path.exists(calls_path):
            with open(calls_path, encoding='utf-8') as calls_file:
                calls = [json.loads(line) for line in calls_file]
        return proc.returncode, proc.stdout, calls


def dialog_calls(calls):
    return [call for call in calls if call[0] in ('zenity', 'kdialog', 'xmessage')
            and call[1:] != ['--help-info']]


def logged(calls):
    return [call[-1] for call in calls if call[0] == 'logger']


def named(calls, name):
    return [call for call in calls if call[0] == name]


def test_a_window_held_means_no_dialog(tmp_path):
    cases = [
        ('kwin', KWIN_WINDOW),
        # The placeholder as part of a title is a real window.
        ('kwin', [('caption', 'notes NO_DATA.txt'), ('resource_class', 'NO_DATA'),
                  ('resource_name', 'NO_DATA')]),
        ('kwin', [('caption', 'Re: "budget" (draft), v2\nsecond line \\ end'),
                  ('resource_class', 'thunderbird'), ('resource_name', 'Mail')]),
        ('kwin', [('caption', ''), ('resource_class', 'org.kde.konsole'),
                  ('resource_name', 'konsole')]),
        ('wlroots', WLR_WINDOW),
        ('wlroots', [('app_id', 'ERR_no_wlr_app_class'),
                     ('title', 'x ERR_no_wlr_wdw_title')]),
        ('wlroots', [('title', 'Café — ünïcode, "quoted" (1)'), ('app_id', 'org.gnome.Nautilus')]),
        # The start splash itself, as the service reports it while it has the focus.
        ('kwin', SPLASH_KWIN),
        ('wlroots', [('app_id', SPLASH_APP_ID), ('title', 'Toshy')]),
    ]
    for number, (service, fields) in enumerate(cases):
        scene = Scene(tmp_path / f'scene{number}', busctl=[answer(fields)])
        status, output, calls = scene.run((service,))
        assert status == 0 and dialog_calls(calls) == [], (service, fields, output)
        assert logged(calls) == [NO_WINDOW], (service, fields)
        bus_name = 'org.toshy.Plasma' if service == 'kwin' else 'org.toshy.Wlroots'
        assert named(calls, 'busctl') == [['busctl', '--user', '--json=short', 'call',
                                           bus_name, '/' + bus_name.replace('.', '/'),
                                           bus_name, 'GetActiveWindow']]
        assert named(calls, 'systemctl') == [] and ['sleep', '3'] in calls


def test_doubt_with_no_splash_shows_the_dialog_at_once(tmp_path):
    good = busctl_reply(KWIN_WINDOW).strip()
    cases = [
        ((), [answer(KWIN_WINDOW)], 'no context service named', ()),
        (('cosmic',), [answer(KWIN_WINDOW)], "argument 'cosmic'", ()),
        (('kwin',), [answer(KWIN_EMPTY)], "'org.toshy.Plasma' has no window yet", ()),
        (('wlroots',), [answer(WLR_EMPTY)], "'org.toshy.Wlroots' has no window yet", ()),
        (('kwin',), [answer(status=1)], "no answer from 'org.toshy.Plasma'", ()),
        (('kwin',), [answer(KWIN_WINDOW, hang=True)], 'no answer', ()),
        (('kwin',), [answer(KWIN_WINDOW)], "no 'busctl'", ('busctl',)),
        (('kwin',), [answer(stdout='{"type":"s","data":"kate"}\n')], 'not understood', ()),
        (('kwin',), [answer(KWIN_WINDOW[:2])], 'not understood', ()),
        (('kwin',), [answer(KWIN_WINDOW + [('pid', '4321')])], 'not understood', ()),
        (('kwin',), [answer(KWIN_WINDOW[:2] + [('caption', 'again')])], 'not understood', ()),
        # A key twice, written by hand (a dict cannot hold it): the second 'caption' would
        # otherwise stand in for the missing 'resource_name'.
        (('kwin',), [answer(stdout='{"type":"a{sv}","data":[{"caption":{"type":"s","data":'
                                   '"notes.txt - Kate"},"resource_class":{"type":"s","data":'
                                   '"org.kde.kate"},"caption":{"type":"s","data":"x"}}]}\n')],
         'not understood', ()),
        (('wlroots',), [answer(stdout='{"type":"a{sv}","data":[{"title":{"type":"s","data":'
                                      '"foot: ~"},"title":{"type":"s","data":"foot"}}]}\n')],
         'not understood', ()),
        (('kwin',), [answer(stdout=good.replace('"type":"s","data":"kate"',
                                                '"type":"u","data":7'))], 'not understood', ()),
        (('kwin',), [answer(stdout=good.replace('}}]}', '},}]}'))], 'not understood', ()),
        (('kwin',), [answer(stdout=good[:-9])], 'not understood', ()),
        (('kwin',), [answer(stdout='a{sv} 3 "caption" s "kate"\n')], 'not understood', ()),
        (('wlroots',), [answer(KWIN_WINDOW)], 'not understood', ()),
    ]
    for number, (args, busctl, reason, leave_out) in enumerate(cases):
        scene = Scene(tmp_path / f'scene{number}', busctl=busctl, leave_out=leave_out)
        status, output, calls = scene.run(args)
        assert status == 0 and len(dialog_calls(calls)) == 1, (args, reason, output)
        lines = logged(calls)
        assert len(lines) == 1 and lines[0].startswith('showing the dialog (') \
            and reason in lines[0], (args, reason, lines)
        assert [call for call in calls if call[0] == 'sleep'] == [['sleep', '3']], reason
        assert named(calls, 'systemctl') == [['systemctl', '--user', 'show', '-p',
                                              'ActiveState', '-p', 'StatusText',
                                              'toshy-start-notice.service']], reason


def _with_flag(fields, value, position):
    return fields[:position] + [('has_window', value)] + fields[position:]


def test_has_window_decides_at_any_position(tmp_path):
    named_no_data = [('caption', 'NO_DATA'), ('resource_class', 'NO_DATA'),
                     ('resource_name', 'NO_DATA')]
    tricky = [('resource_name', 'Mail'), ('caption', '"has_window":{"type":"b","data":false},'),
              ('resource_class', 'thunderbird')]
    for number, (fields, value) in enumerate([(KWIN_WINDOW, True), (named_no_data, True),
                                              (KWIN_EMPTY, False), (tricky, True),
                                              (KWIN_WINDOW, False)]):
        for position in range(len(fields) + 1):
            scene = Scene(tmp_path / f'scene{number}-{position}',
                          busctl=[answer(_with_flag(fields, value, position))])
            status, output, calls = scene.run()
            case = (fields, value, position, output)
            assert status == 0 and len(dialog_calls(calls)) == (0 if value else 1), case
            assert logged(calls) == [
                NO_WINDOW if value
                else "showing the dialog ('org.toshy.Plasma' has no window yet)."], case


def test_has_window_in_another_shape_is_not_understood(tmp_path):
    flag = '"has_window":{"type":"b","data":true}'
    first = busctl_reply(_with_flag(KWIN_WINDOW, True, 0)).strip()
    middle = busctl_reply(_with_flag(KWIN_WINDOW, True, 2)).strip()
    last = busctl_reply(_with_flag(KWIN_WINDOW, True, 3)).strip()
    assert all(reply.count(flag) == 1 for reply in (first, middle, last))
    cases = [
        ('wlroots', busctl_reply(_with_flag(WLR_WINDOW, True, 2))),
        ('wlroots', busctl_reply(_with_flag(WLR_WINDOW, False, 0))),
        ('kwin', middle.replace(flag, flag + ',' + flag)),
        ('kwin', first.replace('}}]}', '},"has_window":{"type":"b","data":false}}]}')),
        ('kwin', busctl_reply(_with_flag(KWIN_WINDOW, 'true', 1))),
        ('kwin', last.replace(flag, '"has_window":{"type":"i","data":1}')),
        ('kwin', middle.replace(flag, '"has_window":{"type":"b","data":"true"}')),
        ('kwin', first.replace(flag, '"has_window":{"type":"b","data":1}')),
        ('kwin', middle.replace(flag, '"has_windows":{"type":"b","data":true}')),
        ('kwin', last.replace(flag, flag + ',')),
        ('kwin', first.replace(flag + ',', flag)),
        # It does not stand in for a field
        ('kwin', busctl_reply(_with_flag(KWIN_WINDOW[:2], True, 1))),
        ('kwin', busctl_reply([('has_window', True)])),
    ]
    for number, (service, stdout) in enumerate(cases):
        scene = Scene(tmp_path / f'scene{number}', busctl=[answer(stdout=stdout)])
        status, output, calls = scene.run((service,))
        assert status == 0 and len(dialog_calls(calls)) == 1, (stdout, output)
        assert 'not understood' in logged(calls)[0], (stdout, output)


def test_only_a_splash_status_means_a_wait(tmp_path):
    for number, state in enumerate(['idle', 'following', 'inactive', 'quiet', 'stale',
                                    'checking', 'not-a-prefix', 'unreadable', 'hang']):
        scene = Scene(tmp_path / f'state{number}', states=[state], busctl=[answer(KWIN_EMPTY)])
        status, output, calls = scene.run()
        assert status == 0 and len(dialog_calls(calls)) == 1, (state, output)
        assert named(calls, 'sleep') == [['sleep', '3']], state
        assert len(named(calls, 'systemctl')) == 1, state
        assert not [line for line in logged(calls) if line.startswith('waiting')], state


def test_waits_for_a_running_splash(tmp_path):
    # The service gains a window during the wait: no dialog, stopped as soon as it holds one.
    scene = Scene(tmp_path / 'gains', states=['splash'],
                  busctl=[answer(KWIN_EMPTY)] * 4 + [answer(KWIN_WINDOW)])
    status, output, calls = scene.run()
    assert dialog_calls(calls) == [], output
    assert named(calls, 'sleep') == [['sleep', '3']] + [['sleep', '2']] * 4
    lines = logged(calls)
    assert lines[0].startswith("waiting for the start splash ('toshy-start-notice.service')")
    assert lines[-1] == 'the context service holds a window after 8 s; no dialog.'
    # The splash ends and the service holds a window after the settle: no dialog.
    scene = Scene(tmp_path / 'settle', states=['splash', 'splash-later', 'idle'],
                  busctl=[answer(KWIN_EMPTY)] * 2 + [answer(KWIN_WINDOW)])
    status, output, calls = scene.run()
    assert dialog_calls(calls) == []
    assert named(calls, 'sleep') == [['sleep', '3'], ['sleep', '2'], ['sleep', '1']]
    assert logged(calls)[-1] == ('the context service holds a window after the start splash; '
                                 'no dialog.')
    # The splash ends and it is still a placeholder: the dialog, after the settle.
    scene = Scene(tmp_path / 'ends', states=['splash', 'splash', 'following', 'splash'],
                  busctl=[answer(WLR_EMPTY)])
    status, output, calls = scene.run(('wlroots',))
    assert len(dialog_calls(calls)) == 1
    assert named(calls, 'sleep')[-1] == ['sleep', '1']
    assert logged(calls)[-1] == "showing the dialog ('org.toshy.Wlroots' has no window yet)."


def test_the_wait_is_bounded(tmp_path):
    scene = Scene(tmp_path, states=['splash'], busctl=[answer(KWIN_EMPTY)])
    status, output, calls = scene.run()
    assert status == 0 and len(dialog_calls(calls)) == 1
    sleeps = named(calls, 'sleep')
    assert sleeps == [['sleep', '3']] + [['sleep', '2']] * 40 + [['sleep', '1']]
    lines = logged(calls)
    still = [line for line in lines if line.startswith('still waiting')]
    assert len(still) == 8 and '(80 of up to 80 s;' in still[-1], still[-1]
    assert 'stopped waiting for the start splash after 80 s.' in lines
    assert lines[-1].startswith('showing the dialog (')


def _without_the_check(tmp_path):
    """The script with the new block cut out: the script before it was added."""
    with open(KICKSTART, encoding='utf-8') as script_file:
        text = script_file.read()
    start = text.index('# ---- No dialog when the window context service already holds')
    end_marker = 'kickstart_log "showing the dialog (${context_reason})."\n'
    end = text.index(end_marker) + len(end_marker)
    cut = os.path.join(str(tmp_path), 'kickstart-before.sh')
    with open(cut, 'w', encoding='utf-8') as cut_file:
        cut_file.write(text[:start] + text[end:].lstrip('\n'))
    return cut


def test_with_no_service_and_no_splash_it_behaves_as_before(tmp_path):
    cut = _without_the_check(tmp_path)
    with open(cut, encoding='utf-8') as cut_file:
        assert 'busctl' not in cut_file.read()
    setups = [(('zenity',), '  --icon=ICON', {}, ()),
              (('zenity',), '  --icon-name=ICON-NAME', {}, ('busctl',)),
              (('zenity', 'kdialog'), 'no icon option', {'DISPLAY': None}, ()),
              (('kdialog', 'xmessage'), '', {}, ('busctl', 'systemctl')),
              (('xmessage',), '', {'DISPLAY': None, 'WAYLAND_DISPLAY': 'wayland-0'}, ()),
              ((), '', {'DISPLAY': None}, ('systemctl',))]
    for number, (dialogs, zenity_help, extra_env, leave_out) in enumerate(setups):
        scene = Scene(tmp_path / f'scene{number}', dialogs=dialogs, zenity_help=zenity_help,
                      leave_out=leave_out)
        before = scene.run(('kwin',), extra_env, script=cut)
        after = scene.run(('kwin',), extra_env)
        assert after[0] == before[0], dialogs
        kept = ('sleep', 'zenity', 'kdialog', 'xmessage')
        assert [call for call in after[2] if call[0] in kept] == \
            [call for call in before[2] if call[0] in kept], dialogs
        lines = logged(after[2])
        assert len(lines) == 1 and lines[0].startswith('showing the dialog ('), lines
        assert after[1] == f'Toshy KWin script kickstart: {lines[0]}\n' + before[1], dialogs


def _assignments(path):
    with open(path, encoding='utf-8') as source_file:
        tree = ast.parse(source_file.read())
    return {target.id: node.value.value for node in tree.body if isinstance(node, ast.Assign)
            for target in node.targets if isinstance(target, ast.Name)
            and isinstance(node.value, ast.Constant)}


def _shell_value(path, name):
    with open(path, encoding='utf-8') as script_file:
        found = re.findall(rf"^{name}='([^']*)'$", script_file.read(), re.M)
    assert len(found) == 1, (path, name, found)
    return found[0]


def test_names_match_the_code_that_defines_them():
    with open(KICKSTART, encoding='utf-8') as script_file:
        script = script_file.read()
    # The start notice service: its unit, its status text and its limit.
    notice_path = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-start-notice.py')
    notice = _assignments(notice_path)
    assert _shell_value(KICKSTART, 'START_NOTICE_UNIT') == notice['NOTICE_UNIT']
    with open(notice_path, encoding='utf-8') as notice_file:
        assert "return f'splash pid={state.seq_pid}'" in notice_file.read()
    # The wait outlasts a sequence that ends in "did not start" ('failed' is the longest
    # outcome the window shows), with a margin, and stays well under a minute and a half.
    wait_max = re.findall(r'^SPLASH_WAIT_MAX_SECS=(\d+) ', script, re.M)
    assert len(wait_max) == 1
    assert notice['LIMIT_SECS'] + notice['FAILED_SHOW_SECS'] + 15 <= int(wait_max[0]) <= 90
    with open(os.path.join(SHIPPED_DIR, 'scripts', 'toshy-start-splash.py'),
              encoding='utf-8') as splash_file:
        close_after = re.findall(r"^CLOSE_AFTER_MS = \{'ready': (\d+), 'failed': (\d+)\}$",
                                 splash_file.read(), re.M)
    assert close_after and int(close_after[0][1]) == notice['FAILED_SHOW_SECS'] * 1000
    assert int(close_after[0][0]) <= int(close_after[0][1])
    assert f"(class '{SPLASH_APP_ID}')" in script
    # KWin: bus name and path, keys and placeholder.
    kwin_path = os.path.join(SHIPPED_DIR, 'kwin-dbus-service', 'toshy_kwin_dbus_service.py')
    kwin = _assignments(kwin_path)
    assert kwin['TOSHY_KWIN_DBUS_SVC_IFACE'] == 'org.toshy.Plasma'
    assert kwin['TOSHY_KWIN_DBUS_SVC_PATH'] == '/org/toshy/Plasma'
    with open(kwin_path, encoding='utf-8') as source_file:
        kwin_source = source_file.read()
    for key in ('caption', 'resource_class', 'resource_name'):
        assert f'self.{key:<18} = "NO_DATA"' in kwin_source.replace("'", '"'), key
        assert f"'{key}':" in kwin_source, key
    assert "'has_window':" in kwin_source and '"has_window":' in script
    assert "keys=(caption resource_class resource_name)" in script
    assert "placeholders=(NO_DATA NO_DATA NO_DATA)" in script
    # wlroots.
    wlr_path = os.path.join(SHIPPED_DIR, 'wlroots-dbus-service', 'toshy_wlroots_dbus_service.py')
    wlr = _assignments(wlr_path)
    assert wlr['TOSHY_WLR_DBUS_SVC_IFACE'] == 'org.toshy.Wlroots'
    assert wlr['TOSHY_WLR_DBUS_SVC_PATH'] == '/org/toshy/Wlroots'
    assert "keys=(app_id title)" in script
    assert (f"placeholders=({wlr['ERR_NO_WLR_APP_CLASS']} {wlr['ERR_NO_WLR_WDW_TITLE']})"
            in script)
    with open(wlr_path, encoding='utf-8') as source_file:
        wlr_source = source_file.read()
    assert "return {'app_id':   text_or_placeholder(wl_client.active_app_class, " \
        "ERR_NO_WLR_APP_CLASS)," in wlr_source
    # The callers name their service.
    assert "subprocess.Popen([kickstart_cmd, 'wlroots'], stderr=DEVNULL, stdout=DEVNULL)" \
        in wlr_source
    with open(os.path.join(SHIPPED_DIR, 'kwin-dbus-service', 'toshy_kwin_script_setup.py'),
              encoding='utf-8') as source_file:
        assert "subprocess.Popen([kickstart_cmd, 'kwin'], stderr=DEVNULL, stdout=DEVNULL)" \
            in source_file.read()

# End of File #
