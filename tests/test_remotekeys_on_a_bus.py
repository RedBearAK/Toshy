#!/usr/bin/env python3
"""
tests/test_remotekeys_on_a_bus.py

Runs the program of 'app/remotekeys' on a private dbus-daemon, with stand-ins for the desktop's
back end, the portal, logind and systemd around it. Each scenario of
'tests/remotekeys_scenarios.py' is a test, in a process and on a bus of its own.

No uinput device is made (keys go to a file), and no real portal or session bus is used. The
scenarios need a Python with PyGObject and a 'dbus-daemon'; skipped without them.
"""
__version__ = '20261227'

import os
import re
import sys
import time
import shutil
import pytest
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

SCENARIOS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'remotekeys_scenarios.py')
PYTHON_CANDIDATES = (sys.executable, '/usr/bin/python3', '/usr/bin/python3.13', '/usr/bin/python3.12')

BUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:path={socket_path}</listen>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
  <limit name="max_replies_per_connection">50000</limit>
</busconfig>
"""

with open(SCENARIOS_FILE, encoding='utf-8') as scenarios_file:
    SCENARIOS = re.findall(r'^def scenario_(\w+)\(', scenarios_file.read(), re.MULTILINE)


@pytest.fixture(scope='module')
def python_with_gio():
    if shutil.which('dbus-daemon') is None:
        pytest.skip("'dbus-daemon' not found")
    for candidate in PYTHON_CANDIDATES:
        if not os.path.isfile(candidate):
            continue
        result = subprocess.run([candidate, '-I', '-B', '-c', 'from gi.repository import Gio'],
                                capture_output=True, timeout=30)
        if result.returncode == 0:
            return candidate
    pytest.skip('no Python with PyGObject')


@pytest.fixture
def bench_folder():
    """A folder with a short path, as sockets need, with a private bus in it."""
    folder = tempfile.mkdtemp(prefix='keys-')
    socket_path = os.path.join(folder, 'bus')
    config_path = os.path.join(folder, 'bus.conf')
    with open(config_path, 'w') as config_file:
        config_file.write(BUS_CONFIG.format(socket_path=socket_path))
    daemon = subprocess.Popen([shutil.which('dbus-daemon'), f'--config-file={config_path}', '--nofork',
                               '--nopidfile'], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 10
        while not os.path.exists(socket_path) and time.monotonic() < deadline and daemon.poll() is None:
            time.sleep(0.02)
        assert os.path.exists(socket_path), 'the private dbus-daemon did not start'
        yield folder
    finally:
        daemon.kill()
        daemon.wait()
        daemon.stderr.close()
        shutil.rmtree(folder, ignore_errors=True)


@pytest.mark.parametrize('scenario', SCENARIOS)
def test_scenario(python_with_gio, bench_folder, scenario):
    result = subprocess.run(
        [python_with_gio, '-B', SCENARIOS_FILE, os.path.join(SHIPPED_DIR, 'remotekeys'),
         f'unix:path={bench_folder}/bus', scenario],
        cwd=bench_folder, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, f'{result.stderr}\nThe program said:\n{result.stdout}'


@pytest.mark.skipif(sys.version_info < (3, 10), reason='needs sys.stdlib_module_names')
def test_the_folder_imports_nothing_of_toshy():
    folder = os.path.join(SHIPPED_DIR, 'remotekeys')
    own = {name[:-3] for name in os.listdir(folder) if name.endswith('.py')}
    allowed = own | {'gi', 'evdev', *sys.stdlib_module_names}
    for name in own:
        with open(os.path.join(folder, f'{name}.py'), encoding='utf-8') as source_file:
            source = source_file.read()
        imported = set(re.findall(r'^\s*(?:from|import) (\w+)', source, re.MULTILINE))
        assert imported, name
        assert imported <= allowed, name
        # Only the keyboard's name mentions it, for the user who sees that name
        others = re.sub(r'^KEYBOARD_NAME .*$', '', source, flags=re.MULTILINE)
        assert not re.search('toshy', others, re.IGNORECASE), name

# End of file #
