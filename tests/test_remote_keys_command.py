#!/usr/bin/env python3
"""
tests/test_remote_keys_command.py

The command 'toshy-remote-keys' ('scripts/bin/toshy-remote-keys.sh') and its unit files: what it
puts into a home and takes out again, and when it has the desktop portal started again.

The real script runs in a home of the test's own, with a stand-in 'systemctl' that writes down
each call and plays the helper and the portal by a few files. No systemd is asked.
"""
__version__ = '20261227'

import os
import re
import ast
import sys
import shutil
import pytest
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR   # noqa: E402

COMMAND = os.path.join('scripts', 'bin', 'toshy-remote-keys.sh')
UNITS_DIR = os.path.join(SHIPPED_DIR, 'systemd-user-service-units')

# 'state/' holds: 'helper' and 'portal' (their ActiveState), 'text' (the helper's status text),
# 'attaches' (a portal started while the helper is active uses it), 'broken' (the helper ends before
# it is ready, as it does after a problem and where remote control is not possible), 'environment'
# (the user manager's), and for the stand-in of the helper's start 'answers' and 'answers-status'
SYSTEMCTL = r'''#!/usr/bin/env bash
state="$STAND_IN_STATE"
echo "$*" >> "$state/calls"
marker="$XDG_RUNTIME_DIR/remotekeys/portal-attached"
start_portal() {
    [[ ! -e "$HOME/.config/systemd/user/xdg-desktop-portal.service.d/toshy-remote-keys.conf" ]] \
        || echo 'the portal starts with the drop-in' >> "$state/calls"
    echo active > "$state/portal"
    rm -f "$marker"
    if [[ -e "$state/attaches" && "$(cat "$state/helper")" == active ]]; then touch "$marker"; fi
}
case "$*" in
    '--user list-unit-files') [[ ! -e "$state/no-user-services" ]] ;;
    *'start toshy-remote-keys.service')
        if [[ -e "$state/broken" ]]; then
            echo failed > "$state/helper"
            "$HOME/.config/toshy/app/scripts/bin/toshy-remote-keys.sh" after-stop
            exit 1
        fi
        echo active > "$state/helper"
        mkdir -p "$XDG_RUNTIME_DIR/remotekeys"
        touch "$XDG_RUNTIME_DIR/remotekeys/portals.conf" ;;
    *'stop toshy-remote-keys.service')
        [[ "$(cat "$state/helper")" == active ]] || exit 0
        echo inactive > "$state/helper"
        "$HOME/.config/toshy/app/scripts/bin/toshy-remote-keys.sh" after-stop ;;
    *'try-restart xdg-desktop-portal.service')
        [[ "$(cat "$state/portal")" != active ]] || start_portal ;;
    *'restart xdg-desktop-portal.service') start_portal ;;
    *'is-active xdg-desktop-portal.service') [[ "$(cat "$state/portal")" == active ]] ;;
    *'is-active graphical-session.target') [[ ! -e "$state/no-desktop" ]] ;;
    *'show-environment') cat "$state/environment" ;;
    *'show --property=ActiveState'*)
        cat "$state/helper" ;;
    *'show --property=StatusText'*) cat "$state/text" ;;
    *'show --property=ExecStart'*'xdg-desktop-portal.service')
        echo "{ path=$state/portal-program ; argv[]=$state/portal-program ; ignore_errors=no }" ;;
esac
'''

# What 'check' asks the helper's program, with what it was given
HELPER_START = r'''#!/usr/bin/env bash
echo "helper asked: $* desktop='$XDG_CURRENT_DESKTOP' config='${XDG_CONFIG_DIRS-unset}'" >> "$STAND_IN_STATE/calls"
echo 'Toshy Remote Keys Service Version: 20261227'
cat "$STAND_IN_STATE/answers"
exit "$(cat "$STAND_IN_STATE/answers-status")"
'''

PORTAL_RESTARTS = ('--user restart xdg-desktop-portal.service',
                   '--user --no-block --job-mode=fail try-restart xdg-desktop-portal.service')


class Home:
    def __init__(self, folder):
        self.home = folder / 'home'
        self.runtime = folder / 'runtime'
        self.state = folder / 'state'
        tools = folder / 'tools'
        for path in (self.home, self.runtime, self.state, tools):
            path.mkdir()
        shutil.copytree(SHIPPED_DIR, self.home / '.config' / 'toshy' / 'app',
                        ignore=lambda parent, names: [] if parent != SHIPPED_DIR else
                        [name for name in names if name not in ('scripts', 'remotekeys',
                                                                'systemd-user-service-units')])
        self.units = self.home / '.config' / 'systemd' / 'user'
        self.drop_in = self.units / 'xdg-desktop-portal.service.d' / 'toshy-remote-keys.conf'
        self.links = (self.home / '.config' / 'xdg-desktop-portal' / 'gnome-portals.conf',
                      self.home / '.local' / 'share' / 'xdg-desktop-portal' / 'portals' / 'remotekeys.portal')
        systemctl = tools / 'systemctl'
        systemctl.write_text(SYSTEMCTL)
        systemctl.chmod(0o755)
        busctl = tools / 'busctl'
        busctl.write_text('#!/usr/bin/env bash\necho "busctl $*" >> "$STAND_IN_STATE/calls"\n')
        busctl.chmod(0o755)
        self.set(helper='inactive', portal='active', text='Ready.', attaches='')
        self.set_portal_version('1.20.3')
        self.environ = dict(os.environ, HOME=str(self.home), XDG_RUNTIME_DIR=str(self.runtime),
                            STAND_IN_STATE=str(self.state), XDG_SESSION_TYPE='wayland',
                            PATH=f'{tools}{os.pathsep}{os.environ["PATH"]}')
        for name in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME'):
            self.environ.pop(name, None)

    def set(self, **files):
        for name, text in files.items():
            (self.state / name).write_text(text)

    def set_portal_version(self, version):
        program = self.state / 'portal-program'
        program.write_text(f'#!/bin/sh\n[ "$*" = --version ] && echo "xdg-desktop-portal {version}"\n')
        program.chmod(0o755)

    def run(self, *words, **more):
        (self.state / 'calls').write_text('')
        return subprocess.run([str(self.home / '.config' / 'toshy' / 'app' / COMMAND), *words],
                              env=dict(self.environ, **more), capture_output=True, text=True, timeout=60)

    def calls(self):
        return (self.state / 'calls').read_text().splitlines()

    def portal_restarts(self):
        return [call for call in self.calls() if call in PORTAL_RESTARTS]

    def make_links(self):
        """As the helper does at its start."""
        for link, name in zip(self.links, ('portals.conf', 'remotekeys.portal')):
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(self.runtime / 'remotekeys' / name)

    def files(self):
        """All in the home outside Toshy's own folder."""
        found = []
        for parent, folders, names in os.walk(self.home):
            if parent == str(self.home / '.config'):
                folders.remove('toshy')
            found += [os.path.relpath(os.path.join(parent, name), self.home) for name in names]
        return sorted(found)


@pytest.fixture
def home(tmp_path):
    return Home(tmp_path)


def test_on_and_off_again_leave_the_home_as_it_was(home):
    result = home.run('on')
    assert result.returncode == 0 and 'Remote keys: ON.' in result.stdout, result
    assert home.files() == ['.config/systemd/user/toshy-remote-keys.service',
                            '.config/systemd/user/xdg-desktop-portal.service.d/toshy-remote-keys.conf']
    assert home.portal_restarts() == [PORTAL_RESTARTS[0]]
    home.make_links()
    assert home.run('status').returncode == 0
    result = home.run('off')
    assert result.returncode == 0 and 'Remote keys: OFF.' in result.stdout, result
    assert home.files() == [] and not home.drop_in.parent.exists()
    assert not [link for link in home.links if link.parent.exists()]
    assert home.portal_restarts() == [PORTAL_RESTARTS[1]]
    assert not (home.runtime / 'remotekeys' / 'portal-attached').exists()


def test_off_forgets_the_drop_in_before_the_portal_starts_again(home):
    home.run('on')
    home.run('off')
    calls = home.calls()
    assert calls.index('--user daemon-reload') < calls.index('--user stop toshy-remote-keys.service') \
        < calls.index(PORTAL_RESTARTS[1])
    assert 'the portal starts with the drop-in' not in calls


def test_a_portal_that_does_not_run_is_not_started(home):
    home.set(portal='inactive')
    result = home.run('on')
    assert result.returncode == 0 and 'does not run yet' in result.stdout
    home.run('off')
    assert home.portal_restarts() == []


def test_on_twice_does_not_disturb_the_portal(home):
    home.run('on')
    assert home.run('on').returncode == 0
    assert home.portal_restarts() == []


def test_helper_that_does_not_start_leaves_it_off(home):
    home.set(broken='', text='Not possible here: this desktop has no remote control.')
    result = home.run('on')
    assert result.returncode == 1 and 'Not possible here' in result.stdout
    assert home.files() == [] and home.portal_restarts() == []


def test_x11_session_changes_nothing(home):
    result = home.run('on', XDG_SESSION_TYPE='x11')
    assert result.returncode == 1 and 'X11' in result.stdout
    assert home.files() == [] and not [call for call in home.calls() if 'start' in call]


def test_desktop_that_systemd_does_not_know_changes_nothing(home):
    home.set(**{'no-desktop': ''})
    result = home.run('on')
    assert result.returncode == 1 and "'graphical-session.target' is not active" in result.stdout
    assert home.files() == [] and not [call for call in home.calls() if 'start' in call]


@pytest.mark.parametrize('version, too_old', [
    ('1.16.0', True), ('1.9.2', True), ('0.11', True), ('1.17.0', False), ('1.18.4', False), ('2.1', False),
    ('unknown', False)])
def test_portal_that_is_too_old_changes_nothing(home, version, too_old):
    home.set_portal_version(version)
    result = home.run('on')
    assert ('needs version 1.17' in result.stdout) == too_old and 'sudo' not in result.stdout
    assert result.returncode == int(too_old) and bool(home.files()) != too_old
    assert bool([call for call in home.calls() if 'start' in call]) != too_old


def test_portal_that_does_not_take_the_helper(home):
    (home.state / 'attaches').unlink()
    result = home.run('on')
    assert result.returncode == 1 and 'does not use the helper' in result.stdout
    assert 'sudo install' in result.stdout
    home.set(text="Not in use: add this line to 'x', below [preferred]: y")
    result = home.run('status')
    assert result.returncode == 1 and 'add this line' in result.stdout


def test_files_of_the_users_own_stay(home):
    home.run('on')
    home.make_links()
    own_conf = home.links[0].with_name('portals.conf')
    own_conf.write_text('[preferred]\ndefault=gtk\n')
    own_link = home.links[0].with_name('kde-portals.conf')
    own_link.symlink_to(home.home / 'dotfiles' / 'portals.conf')
    own_drop_in = home.drop_in.with_name('mine.conf')
    own_drop_in.write_text('[Service]\n')
    home.links[1].unlink()
    home.links[1].write_text('[portal]\n')
    home.run('off')
    left = [os.path.relpath(path, home.home) for path in (own_conf, own_link, own_drop_in, home.links[1])]
    assert home.files() == sorted(left)


def test_refresh_renews_only_what_is_there(home):
    assert home.run('refresh').returncode == 0
    assert home.files() == []
    home.run('on')
    (home.units / 'toshy-remote-keys.service').write_text('an older one')
    home.drop_in.unlink()
    result = home.run('refresh')
    assert result.returncode == 0 and 'next login' in result.stdout
    assert 'remotekeys' not in (home.units / 'toshy-remote-keys.service').read_text().split('[Unit]')[0]
    assert (home.units / 'toshy-remote-keys.service').read_text().startswith('[Unit]') and home.drop_in.exists()
    assert not [call for call in home.calls() if 'start' in call or 'stop' in call]


@pytest.mark.parametrize('attached', [True, False])
def test_portal_that_used_the_helper_starts_again_after_its_end(home, attached):
    folder = home.runtime / 'remotekeys'
    folder.mkdir()
    for name in ('portals.conf', 'remotekeys.portal', *(['portal-attached'] if attached else [])):
        (folder / name).write_text('')
    assert home.run('after-stop').returncode == 0
    assert home.portal_restarts() == ([PORTAL_RESTARTS[1]] if attached else [])
    assert list(folder.iterdir()) == []


def test_sessions_left_by_a_crash_are_closed_at_the_desktop(home):
    folder = home.runtime / 'remotekeys'
    folder.mkdir()
    (folder / 'sessions').write_text('org.example.One /a/first\norg.example.One /a/second\n')
    assert home.run('after-stop').returncode == 0
    closed = [call for call in home.calls() if call.startswith('busctl')]
    assert [call.split()[-4:] for call in closed] == [
        ['org.example.One', path, 'org.freedesktop.impl.portal.Session', 'Close'] for path in ('/a/first', '/a/second')]
    assert list(folder.iterdir()) == []


def test_ended_helper_is_shown_with_its_last_message(home):
    home.run('on')
    home.set(helper='failed', text="Could not start: 'x'")
    result = home.run('status')
    assert result.returncode == 1 and 'does not run' in result.stdout
    assert "last message: Could not start: 'x'" in result.stdout
    assert 'toshy-remote-keys on' in result.stdout and home.run('on').returncode == 0
    assert home.portal_restarts() == []                 # the stand-in portal uses it already


# --- check

LABELS = ('Distro and desktop', 'Wayland session', 'systemd user session', 'Desktop portal version',
          'Remote control in the portal', 'Virtual keyboard possible', "Extra 'sudo' step needed")


@pytest.fixture
def checked(home):
    """check() gives the exit status, the answers by their labels and the last lines."""
    program = home.home / '.config' / 'toshy' / 'app'
    for path, text in ((program / 'scripts' / 'tshysvc-remote-keys', HELPER_START),
                       (program / 'scripts' / 'bin' / 'toshy-env.sh', '#!/bin/sh\ncat "$STAND_IN_STATE/env"\n')):
        path.unlink()
        path.write_text(text)
        path.chmod(0o755)
    home.set(environment='LANG=C\nXDG_CURRENT_DESKTOP=GNOME\nXDG_SESSION_TYPE=wayland\nHOME=/home/someone\n',
             answers='remote-control: yes (GNOME)\n', uinput='',
             env="(EV) Toshy:\n\t\t DISTRO_NAME     = 'fedora'\n\t\t DISTRO_VER      = '45'\n"
                 "\t\t DESKTOP_ENV     = 'gnome'\n\t\t DE_MAJ_VER      = '50'\n",
             **{'answers-status': '0'})
    command = program / COMMAND
    text = command.read_text()
    for name, path in (('UINPUT_DEVICE', 'uinput'), ('SYSTEM_PORTAL_FILE', 'system.portal')):
        text, count = re.subn(f"^{name}='.*'$", f"{name}='{home.state / path}'", text, flags=re.MULTILINE)
        assert count == 1
    command.write_text(text)

    def everything():
        found = {}
        for top in (home.home, home.runtime):
            for parent, folders, names in os.walk(top):
                for name in folders + names:
                    path = os.path.join(parent, name)
                    found[path] = os.lstat(path).st_mtime_ns
        return found

    def check(**more):
        before = everything()
        result = home.run('check', **more)
        assert everything() == before, 'check changed something'
        assert not [call for call in home.calls() if re.search('start|stop|reload|reset|enable', call)]
        assert not result.stderr and str(home.home) not in result.stdout
        table, _empty, verdict = result.stdout.partition('...\n\n')[2].partition('\n\n')
        rows = dict(re.split(r':\s+', line, maxsplit=1) for line in table.splitlines())
        assert tuple(rows)[:len(LABELS)] == LABELS
        assert len({line.index(value) for line, value in zip(table.splitlines(), rows.values())}) == 1
        return result.returncode, rows, verdict
    return check


CAN, CANNOT = 'This system can use the remote keys helper.\n', 'This system cannot use'


def test_check_of_a_system_that_can(home, checked):
    status, rows, verdict = checked()
    assert (status, verdict) == (0, CAN)
    assert list(rows.values()) == ['fedora 45 gnome 50', 'yes', 'yes', '1.20.3', 'yes (GNOME)', 'yes', 'no']
    text = (home.state / 'env').read_text()
    home.set(env=text.replace("'45'", "'arch_btw'").replace("'gnome'", "'sway'").replace("'50'", "'no_logic_for_de'"))
    assert checked()[1]['Distro and desktop'] == 'fedora sway'
    home.set(env='')
    assert checked()[1]['Distro and desktop'] == 'not known'
    # As the user manager has it, which starts the helper, not as this terminal has it
    checked(XDG_CURRENT_DESKTOP='Other', XDG_CONFIG_DIRS='/of/this/terminal')
    assert "helper asked: check desktop='GNOME' config='unset'" in home.calls()


@pytest.mark.parametrize('label, answer, change', [
    ('Wayland session', 'no (this is an X11 session)', {'XDG_SESSION_TYPE': 'x11'}),
    ('Remote control in the portal', "no (remote control is switched off in '~/x')",
     {'answers': "remote-control: no (remote control is switched off in '~/x')\n"}),
    ('Desktop portal version', 'no (1.16.0 is too old, 1.17 or later is needed)', {'version': '1.16.0'}),
    ('Virtual keyboard possible', 'no (there is no ', {'uinput': None}),
    ('Virtual keyboard possible', 'no (no write access to ', {'uinput': 0o444}),
])
def test_check_names_what_is_missing_and_on_refuses_too(home, checked, label, answer, change):
    environ = {name: value for name, value in change.items() if name.startswith('XDG')}
    if 'answers' in change:
        home.set(answers=change['answers'], broken='')
    if 'version' in change:
        home.set_portal_version(change['version'])
    if 'uinput' in change:
        device = home.state / 'uinput'
        device.unlink() if change['uinput'] is None else device.chmod(change['uinput'])
        home.set(broken='')
        if os.access(device, os.W_OK):
            pytest.skip('this user may write to everything')
    status, rows, verdict = checked(**environ)
    assert status == 1 and verdict.startswith(CANNOT)
    assert rows[label].startswith(answer), rows
    others = {name: text for name, text in rows.items() if name != label}
    assert not [text for name, text in others.items() if text.startswith('no (') or text == 'not known']
    result = home.run('on', **environ)
    assert result.returncode == 1 and home.files() == []
    assert result.stdout.endswith('missing:  toshy-remote-keys check\n')


def test_check_without_the_desktop_or_systemd(home, checked):
    home.set(**{'no-desktop': ''})
    status, rows, verdict = checked()
    assert status == 1 and verdict.startswith(CANNOT)
    assert "'graphical-session.target' is not active" in rows['systemd user session']
    assert rows['Remote control in the portal'] == 'not known (no desktop to ask)'
    assert not [call for call in home.calls() if 'helper asked' in call]
    assert rows['Virtual keyboard possible'] == 'yes' and rows['Desktop portal version'] == '1.20.3'
    home.set(**{'no-user-services': ''})
    status, rows, verdict = checked()
    assert status == 1 and rows['systemd user session'] == 'no (no systemd user services)'


@pytest.mark.parametrize('answers, exit_status, reason', [
    ("remote-control: not known (the desktop's back end 'kde' does not answer)\n", 0,
     "not known (the desktop's back end 'kde' does not answer)"),
    ('', 79, "not known (Toshy's Python does not start)"),
    ('', 124, 'not known (no answer within 15 s)'), ('Traceback\n', 1, 'not known (the question failed)')])
def test_check_without_an_answer(home, checked, answers, exit_status, reason):
    home.set(answers=answers, **{'answers-status': str(exit_status)})
    status, rows, verdict = checked()
    assert status == 1 and verdict.startswith('It is not known whether')
    assert rows['Remote control in the portal'] == reason


def test_check_of_a_portal_that_does_not_tell_its_version(home, checked):
    home.set_portal_version('unknown')
    status, rows, verdict = checked()
    assert rows['Desktop portal version'] == rows["Extra 'sudo' step needed"] == 'not known'
    assert (status, verdict) == (0, CAN) and home.run('on').returncode == 0


def test_over_ssh_the_user_manager_is_asked_for_the_session(home, checked):
    assert checked(XDG_SESSION_TYPE='tty')[:1] == (0,)
    home.set(environment='XDG_SESSION_TYPE=x11\n')
    assert checked(XDG_SESSION_TYPE='tty')[1]['Wayland session'] == 'no (this is an X11 session)'
    result = home.run('on', XDG_SESSION_TYPE='tty')
    assert result.returncode == 1 and 'X11 session' in result.stdout and home.files() == []
    home.set(environment='LANG=C\n')
    status, rows, verdict = checked(XDG_SESSION_TYPE='')
    assert rows['Wayland session'].startswith('not known') and verdict.startswith('It is not known')
    assert status == 1


@pytest.mark.parametrize('version, step', [('1.17.0', True), ('1.18.4', True), ('1.20', True), ('1.20.0', True),
                                           ('1.20.1', False), ('1.21', False), ('1.100.2', False), ('2.0', False)])
def test_check_tells_of_the_step_with_sudo(home, checked, version, step):
    home.set_portal_version(version)
    status, rows, verdict = checked()
    assert status == 0 and rows["Extra 'sudo' step needed"].startswith('yes' if step else 'no')
    assert ('after a step' in verdict) == step
    (home.state / 'system.portal').write_text('')
    status, rows, verdict = checked()
    assert (status, verdict) == (0, CAN)


def test_check_tells_of_the_users_own_settings_file(home, checked):
    home.set(answers='remote-control: yes (KDE)\nown-settings: no\n')
    status, rows, verdict = checked()
    assert status == 0 and rows['Your own portal settings file'] == 'needs one more line'
    assert 'after a step' in verdict


def test_check_while_it_is_on(home, checked):
    home.run('on')
    home.make_links()
    status, rows, verdict = checked()
    assert status == 0 and verdict.startswith(CAN) and 'turned on already' in verdict


def test_wrong_usage_and_no_user_services(home):
    assert [home.run(*words).returncode for words in ((), ('maybe',), ('on', 'off'))] == [2, 2, 2]
    home.set(**{'no-user-services': ''})
    for word in ('on', 'off', 'status', 'refresh'):
        result = home.run(word)
        assert result.returncode == 1 and 'systemd user services' in result.stdout
    assert home.files() == []


def unit_text(name):
    with open(os.path.join(UNITS_DIR, name), encoding='utf-8') as unit_file:
        return unit_file.read()


def test_units_name_files_that_exist():
    unit = unit_text('toshy-remote-keys.service')
    paths = re.findall(r'^Exec\w+=%h/\.config/toshy/(\S+)', unit, re.MULTILINE)
    assert len(paths) == 3
    for path in paths:
        assert os.access(os.path.join(SHIPPED_DIR, path), os.X_OK), path
    # The portal brings it back, not systemd, and systemd's limit comes before the portal's own (5 in 10 s)
    assert '\nRestart=' not in unit and '\nStartLimitBurst=3\n' in unit
    # Ready only when the program says so; an end to one that hangs, and to the portal's wait for
    # it; and no start before the desktop, which would fail and count
    for line in ('Type=notify', 'WatchdogSec=8', 'TimeoutStartSec=12', 'Requisite=graphical-session.target',
                 'After=graphical-session.target'):
        assert f'\n{line}\n' in unit, line
    assert '\nWants=toshy-remote-keys.service\nAfter=toshy-remote-keys.service\n' \
        in unit_text('toshy-remote-keys-portal.conf')


def test_launcher_loads_nothing_from_the_folder_it_is_started_in(home, tmp_path):
    program = home.home / '.config' / 'toshy' / 'app'
    (home.home / '.config' / 'toshy' / 'scripts').symlink_to(program / 'scripts')
    runtime = home.home / '.config' / 'toshy' / '.venv' / 'bin'
    runtime.mkdir(parents=True)
    (runtime / 'python').write_text(f'#!/bin/sh\nexec \'{sys.executable}\' "$@"\n')
    (runtime / 'python').chmod(0o755)
    for name in ('remotekeys', 'portal_check'):
        (program / 'remotekeys' / f'{name}.py').write_text(
            'import os, sys, json, socket, traceback\n'
            f'print([{name!r}, os.getcwd(), sys.argv[1:],'
            ' [module.__file__ for module in (json, socket, traceback)]])\n')
    decoys = tmp_path / 'typed here'
    decoys.mkdir()
    for name in ('json', 'socket', 'traceback', 'gi'):
        (decoys / f'{name}.py').write_text(f"raise SystemExit('the decoy {name} was imported')\n")
    for words, started in (([], 'remotekeys'), (['check'], 'portal_check')):
        result = subprocess.run([str(program / 'scripts' / 'tshysvc-remote-keys'), *words], cwd=decoys,
                                capture_output=True, text=True, timeout=60,
                                env=dict(home.environ, PYTHONPATH=str(decoys)))
        assert result.returncode == 0, result
        name, folder, arguments, modules = ast.literal_eval(result.stdout.splitlines()[-1])
        assert (name, folder, arguments) == (started, '/', [])
        assert not [path for path in modules if str(decoys) in path]


def test_nothing_turns_it_on_and_the_uninstall_turns_it_off():
    for name in ('toshy-systemd-setup.sh', 'toshy-systemd-setup-debug.sh', 'toshy-systemd-remove.sh'):
        with open(os.path.join(SHIPPED_DIR, 'scripts', 'bin', name), encoding='utf-8') as script_file:
            lines = [line for line in script_file if not line.lstrip().startswith('#')]
        calls = re.findall(r'(?:toshy-remote-keys\.sh|REMOTE_KEYS_SCRIPT)" ([a-z]+)$', ''.join(lines), re.MULTILINE)
        assert calls == ([] if 'remove' in name else ['refresh']), name
        assert 'toshy-remote-keys.service' not in ''.join(lines), name
    with open(os.path.join(REPO_DIR, 'setup_toshy.py'), encoding='utf-8') as installer_file:
        installer = installer_file.read()
    uninstall = installer[installer.index('\ndef uninstall_toshy('):]
    assert re.findall(r"\[remote_keys_cmd, '(\w+)'\]", installer) == ['off']
    assert uninstall.index("[remote_keys_cmd, 'off']") < uninstall.index('[sysd_rm_cmd]')


def test_readme_names_the_keyboard_as_it_is():
    with open(os.path.join(SHIPPED_DIR, 'remotekeys', 'virtual_keyboard.py'), encoding='utf-8') as source_file:
        name = re.search(r"^KEYBOARD_NAME\s+= '(.+)'$", source_file.read(), re.MULTILINE).group(1)
    with open(os.path.join(REPO_DIR, 'README.md'), encoding='utf-8') as readme_file:
        readme = readme_file.read()
    assert f'The virtual keyboard is named `{name}`' in readme and f"'{name}': 'Apple'," in readme

# End of file #
