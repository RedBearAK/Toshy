#!/usr/bin/env python3
"""
tests/test_stop_earlier.py

'scripts/toshy-stop-earlier.sh': which processes the start scripts stop before they start a new
copy of a D-Bus service or of the config-only start's splash. The scripts run for real in a
scratch home with a recording 'pkill'; the recorded arguments then go to the real 'pgrep', which
only reads, against stand-in processes with the command lines of Toshy's own programs (as this
version, older ones and a Nix runtime start them) and of look-alikes. Nothing outside the
scratch folder is signalled.
"""
__version__ = '20261226'

import os
import sys
import json
import time
import types
import shutil
import signal
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402

from tests.test_setup_polo_provider import installer, _StandIn     # noqa: E402

SCRIPTS_DIR = os.path.join(SHIPPED_DIR, 'scripts')
HELPER = os.path.join(SCRIPTS_DIR, 'toshy-stop-earlier.sh')
DESKTOPS = ('cosmic', 'kwin', 'polo', 'wlroots')
NOTICE = 'scripts/toshy-config-start-notice.py'

# Notes its own command line and ends when the launcher runs it, else waits to be found.
PROGRAM = '''import os, time
note = os.environ.get('TOSHY_TEST_NOTE')
if note:
    with open('/proc/self/cmdline', 'rb') as own, open(note, 'wb') as out:
        out.write(own.read())
else:
    time.sleep(60)
'''

RECORDER = '''#!{python}
import sys, json
with open({log!r}, 'a', encoding='utf-8') as log_file:
    log_file.write(json.dumps(sys.argv[1:]) + '\\n')
sys.exit(1)
'''


def write_file(path, text, executable=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as out_file:
        out_file.write(text)
    if executable:
        os.chmod(path, 0o755)
    return path


def service_file(desktop):
    return f'{desktop}-dbus-service/toshy_{desktop}_dbus_service.py'


class Place:
    """A scratch home (with a space, a dot and parentheses in its name) and its processes."""

    def __init__(self, root):
        self.root = str(root)
        self.home = os.path.join(self.root, 'home of.kris (old)')
        self.config = os.path.join(self.home, '.config', 'toshy')
        self.program = make_program_dir(self.config)
        self.log = os.path.join(self.root, 'pkill.log')
        self.python = os.path.join(self.config, '.venv', 'bin', 'python')
        os.makedirs(os.path.dirname(self.python))
        os.symlink(sys.executable, self.python)
        os.symlink(os.path.join(SCRIPTS_DIR, 'toshy-runtime-env.sh'),
                   os.path.join(self.program, 'scripts', 'toshy-runtime-env.sh'))
        write_file(os.path.join(self.root, 'bin', 'pkill'),
                   RECORDER.format(python=sys.executable, log=self.log), True)
        self.env = {'PATH': f'{self.root}/bin:/usr/bin:/bin', 'HOME': self.home,
                    'USER': 'toshytester', 'LANG': 'C.UTF-8'}
        self.running = []

    def launch(self, args, executable=None):
        proc = subprocess.Popen(args, executable=executable, cwd=self.root, env=self.env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        self.running.append(proc)
        return proc.pid

    def run(self, words, **env):
        return subprocess.run(words, env=dict(self.env, **env), cwd=self.root, timeout=60,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True)

    def stop_with_helper(self, call, **env):
        self.forget()
        result = self.run(['/bin/bash', '-c', f'source "$1" && {call}', 'bash', HELPER], **env)
        assert result.returncode == 1 and result.stderr == '', result
        return self.recorded()

    def forget(self):
        if os.path.exists(self.log):
            os.remove(self.log)

    def recorded(self):
        """The arguments of the one recorded 'pkill'."""
        with open(self.log, encoding='utf-8') as log_file:
            calls = [json.loads(line) for line in log_file]
        assert len(calls) == 1 and calls[0][:3] == ['-u', str(os.getuid()), '-f'], calls
        return calls[0]

    def found(self, args):
        """Which of this test's processes the real 'pgrep' finds with the arguments 'args'."""
        pgrep = shutil.which('pgrep')
        assert pgrep, 'pgrep is needed for this test'
        result = subprocess.run([pgrep] + args, capture_output=True, text=True, timeout=10)
        assert result.returncode in (0, 1), result
        for proc in self.running:
            assert proc.poll() is None, proc.args
        return {int(word) for word in result.stdout.split()} & {proc.pid for proc in self.running}

    def close(self):
        for proc in self.running:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=5)


@pytest.fixture
def place(tmp_path):
    scratch = Place(tmp_path)
    try:
        yield scratch
    finally:
        scratch.close()


def start_own_and_decoys(place, rel_path, options, arguments):
    """Start the program 'rel_path' in the forms Toshy starts it, and look-alikes; two sets of
    process ids. 'options' are the interpreter's, 'arguments' the program's."""
    now = write_file(os.path.join(place.program, rel_path), PROGRAM)
    before = write_file(os.path.join(place.config, rel_path), PROGRAM)
    nix_python = os.path.join(place.root, 'store', 'odd-python3-3.14.10-env', 'bin', 'python')
    os.makedirs(os.path.dirname(nix_python))
    os.symlink(sys.executable, nix_python)
    wrapper = write_file(os.path.join(place.root, 'state', 'runtime', 'bin', 'python'),
                         '#!/bin/bash -e\nwhile true; do sleep 1; done\n', True)
    own = {place.launch([python] + options + [path] + arguments)
           for python, path in [(place.python, now), (place.python, before), (nix_python, now),
                                (wrapper, now), (nix_python, before)]}

    # The same file name elsewhere: another folder of this home, a home whose name differs in
    # what a '.' would match, one that goes on after this home's name, another user's
    elsewhere = [os.path.join(place.config, 'apps', rel_path),
                 os.path.join(place.home, 'checkout', 'app', rel_path)]
    elsewhere += [os.path.join(place.root, name, '.config', 'toshy', 'app', rel_path)
                  for name in ('home ofXkris (old)', 'home of.kris (old)er', 'another', 'home of.kris old')]
    decoys = {place.launch([place.python] + options + [write_file(path, PROGRAM)] + arguments)
              for path in elsewhere}
    tail = shutil.which('tail')
    decoys |= {place.launch([name, '-f', path], executable=tail)
               for name, path in [('vim', now), ('/usr/bin/less', before), ('emacs', now)]}
    decoys.add(place.launch([place.python, '-c', PROGRAM] + options + [now] + arguments))
    decoys.add(place.launch([place.python] + options + [now] + arguments + ['--other']))
    decoys.add(place.launch([place.python] + options + [write_file(now + '.orig', PROGRAM)] + arguments))
    time.sleep(0.5)
    return own, decoys


@pytest.mark.parametrize('desktop', DESKTOPS)
def test_a_launcher_stops_its_own_service_and_no_look_alike(place, desktop):
    own, decoys = start_own_and_decoys(place, service_file(desktop), ['-u'], [])
    # As versions before 2025-12-20 and before 2025-02-22 started them
    before = os.path.join(place.config, service_file(desktop))
    own.add(place.launch([place.python, before]))
    own.add(place.launch(['python3', before], executable=sys.executable))
    other = next(name for name in DESKTOPS if name != desktop)
    decoys.add(place.launch([place.python, '-u', write_file(
        os.path.join(place.program, service_file(other)), PROGRAM)]))
    time.sleep(0.5)

    note = os.path.join(place.root, 'started')
    launcher = os.path.join(SCRIPTS_DIR, 'bin', f'toshy-{desktop}-dbus-service.sh')
    result = place.run([launcher], TOSHY_TEST_NOTE=note)
    assert result.returncode == 0 and result.stderr == '', result
    stop = place.recorded()
    found = place.found(stop)
    assert found == own, (stop, own - found, found & decoys)
    # What the launcher then started is what the next start looks for
    with open(note, 'rb') as note_file:
        words = note_file.read().decode().rstrip('\0').split('\0')
    assert words == [place.python, '-u', os.path.join(place.program, service_file(desktop))]


def test_the_config_start_notice_is_stopped_and_no_look_alike(place):
    own, _decoys = start_own_and_decoys(place, NOTICE, ['-I', '-u'], ['--pid=4127'])
    stop = place.stop_with_helper('toshy_stop_config_start_splash')
    found = place.found(stop)
    assert found == own, (stop, own - found, found - own)


def test_the_key_check_tool_stops_the_notice_the_same_way(place):
    wanted = place.stop_with_helper('toshy_stop_config_start_splash')
    place.forget()
    result = place.run([sys.executable, '-B', '-c', 'from toshy_common import keycheck; '
                                              'keycheck.kill_stale_keymapper_processes()'],
                       PYTHONPATH=SHIPPED_DIR)
    assert result.returncode == 0 and result.stderr == '', result
    with open(place.log, encoding='utf-8') as log_file:
        assert json.loads(log_file.readline()) == wanted


@pytest.mark.parametrize('spelling', ['slash', 'slashes', 'link'])
def test_a_home_spelled_in_another_way(place, spelling):
    """A HOME that ends in slashes or goes through a link: a service started with that HOME, and
    one started with the home's plain path, are both found."""
    rel_path = service_file('kwin')
    script = write_file(os.path.join(place.program, rel_path), PROGRAM)
    link = os.path.join(place.root, 'home.link')
    os.symlink(place.home, link)
    home = {'slash': place.home + '/', 'slashes': place.home + '///', 'link': link}[spelling]
    own = {place.launch([place.python, '-u', script]),
           place.launch([place.python, '-u', f'{home}/.config/toshy/app/{rel_path}'])}
    time.sleep(0.5)
    stop = place.stop_with_helper(f"toshy_stop_earlier_service '{rel_path}'", HOME=home)
    assert place.found(stop) == own, stop


def test_the_uninstall_finds_the_same_services(place, monkeypatch):
    """The installer's patterns, which stay in Python, find what the helper's pattern finds."""
    own, _decoys = start_own_and_decoys(place, service_file('polo'), ['-u'], [])
    own.add(place.launch([place.python, os.path.join(place.config, service_file('polo'))]))
    time.sleep(0.5)
    helper_found = place.found(place.stop_with_helper(
        f"toshy_stop_earlier_service '{service_file('polo')}'"))
    monkeypatch.setenv('HOME', place.home)
    with _StandIn(cnfg=types.SimpleNamespace(toshy_dir_path=place.config)):
        patterns = [installer.nonsystemd_dbus_service_pattern(path)
                    for path in installer.nonsystemd_dbus_service_paths(service_file('polo'))]
    # One by one, and as one pattern (the KWin step of the uninstall)
    installer_found = set()
    for pattern in patterns:
        installer_found |= place.found(['-u', str(os.getuid()), '-f', pattern])
    assert installer_found == place.found(['-u', str(os.getuid()), '-f', '|'.join(patterns)])
    assert helper_found == installer_found == own


def test_without_pkill_or_a_home_nothing_is_stopped_and_it_says_so(place):
    os.makedirs(os.path.join(place.root, 'empty'))
    call = f"source \"$1\"; toshy_stop_earlier_service '{service_file('cosmic')}'"
    words = ['/bin/bash', '-c', call, 'bash', HELPER]
    missing = place.run(words, PATH=os.path.join(place.root, 'empty'))
    assert "'pkill' command was not found" in missing.stderr, missing
    assert "'toshy_cosmic_dbus_service.py' is not stopped" in missing.stderr, missing
    for home in ('', 'relative/home'):
        no_home = place.run(words, HOME=home)
        assert f"not an absolute path: '{home}'" in no_home.stderr, no_home
    assert not os.path.exists(place.log)


# End of file #
