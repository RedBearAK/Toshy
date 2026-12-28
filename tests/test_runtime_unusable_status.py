#!/usr/bin/env python3
"""
tests/test_runtime_unusable_status.py

Checks exit status 79, the services' word for "the Toshy Python runtime does not start"
(the runtime helper 'scripts/toshy-runtime-env.sh' failed), kept apart from the keymapper's
78 ("no window context method for this session"):
  - Every shipped unit whose launcher sources the runtime helper lists 79 in
    'RestartPreventExitStatus' (in [Service]), and that launcher exits with 79 when the
    helper fails, on the source line itself; the installer's constant is the same number.
    The config unit lists 78 and 79, and the D-Bus units keep 'Restart=on-failure'.
  - A D-Bus launcher run with a dead runtime exits with 79 and says why; with a working
    stand-in runtime it gets past the helper (its Python stand-in runs).
  - The installer's check in this session: a 'failed' config service whose last exit was 79
    gives the runtime text (what to read, and 'toshy-reinstall' for a venv or 'home-manager
    switch' for a runtime link) and its own closing lines; 78 still gives the unsupported-
    session text; anything else (garbage, other statuses, 79 but not 'failed') the generic
    one, through the stand-in 'systemctl' harness of 'test_unsupported_environment.py'.

Launchers run with HOME, XDG_RUNTIME_DIR and PATH pointed into the test's own folder, with a
stand-in 'pkill' first on PATH, so nothing outside that folder is touched.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261222'

import os
import re
import sys
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, TESTS_DIR, make_program_dir     # noqa: E402
sys.path.insert(0, TESTS_DIR)
import test_unsupported_environment as status78_cases

installer = status78_cases.installer

UNITS_DIR = os.path.join(SHIPPED_DIR, 'systemd-user-service-units')
SEAM_NAME = 'toshy-runtime-env.sh'
RUNTIME_STATUS = 79
TIME_LIMIT_SECONDS = 30
RUNTIME_WARNING = "WARNING: Toshy's Python runtime does not start."


def _launcher_path(exec_value):
    """The repo file an 'ExecStart' value of a shipped unit runs ('%h/.config/toshy/app/...' is
    the installed copy of the repo's 'scripts/...'), or None for anything else."""
    prefix = '%h/.config/toshy/app/'
    if not exec_value.startswith(prefix):
        return None
    return os.path.join(SHIPPED_DIR, exec_value[len(prefix):].split()[0])


# The rule that selects a launcher which cannot work without the runtime: it sources the
# runtime helper as a start-up step, on a line that starts at column zero with 'source ' or
# '. ' and names the helper, outside any function body (from a 'name() {' or 'function name'
# line at column zero to the next '}' at column zero). A launcher that sources the helper only
# inside a function or a subshell (for one question, as a bash service that needs no Python
# may do) is not selected: its service must keep running when the runtime is gone.
FUNCTION_START = re.compile(r'^(function[ \t]+[A-Za-z_][A-Za-z0-9_-]*|[A-Za-z_][A-Za-z0-9_-]*'
                            r'[ \t]*\(\))')


def _top_level_seam_lines(launcher_text):
    """The lines of 'launcher_text' that source the runtime helper as a start-up step, by
    the rule above."""
    found = []
    in_function = False
    for script_line in launcher_text.splitlines():
        if in_function:
            if script_line.startswith('}'):
                in_function = False
            continue
        if FUNCTION_START.match(script_line):
            # A one-line function ('name() { ...; }') ends on its own line
            in_function = not script_line.rstrip().endswith('}')
            continue
        if script_line.startswith(('source ', '. ')) and SEAM_NAME in script_line:
            found.append(script_line.strip())
    return found


def _runtime_units():
    """{unit name: (parsed unit, launcher path, top-level seam lines)} for each shipped unit
    whose launcher sources the runtime helper as a start-up step (see the rule above)."""
    found = {}
    for unit_name in sorted(os.listdir(UNITS_DIR)):
        if not unit_name.endswith('.service'):
            continue
        sections = status78_cases._parse_unit(os.path.join(UNITS_DIR, unit_name))
        for exec_value in sections.get('Service', {}).get('ExecStart', []):
            launcher = _launcher_path(exec_value)
            if launcher is None:
                continue
            with open(launcher, encoding='utf-8') as launcher_file:
                seam_lines = _top_level_seam_lines(launcher_file.read())
            if seam_lines:
                found[unit_name] = (sections, launcher, seam_lines)
    return found


def test_selection_rule_for_launchers():
    """The rule itself, on scratch launcher texts: a top-level source line is selected;
    one inside a function, a subshell, a command substitution, an indented block or a
    comment is not."""
    seam = '"$HOME/.config/toshy/app/scripts/toshy-runtime-env.sh"'
    selected = {
        'top level': f'#!/usr/bin/env bash\nset -u\nsource {seam} || exit 79\nexec python\n',
        'dot form': f'#!/bin/bash\n. {seam} || exit 79\n',
        'after a function': (f'ask() {{\n    ( source {seam} || exit 2 )\n}}\n'
                                f'source {seam} || exit 79\n'),
        'after a one-line function': f'noop() {{ :; }}\nsource {seam} || exit 79\n',
    }
    not_selected = {
        'inside a function': (f'#!/usr/bin/env bash\nruntime_ok() {{\n'
                                f'    ( source {seam} ) || exit 2\n}}\nwhile true; do\n'
                                f'    sleep 5\ndone\n'),
        'unindented function body': f'runtime_ok()\n{{\nsource {seam} || return 2\n}}\n',
        'function keyword': f'function runtime_ok {{\nsource {seam} || return 2\n}}\n',
        'subshell': f'( source {seam} ) || exit 2\n',
        'command substitution': f'answer="$(source {seam} && echo yes)"\n',
        'indented block': f'if true; then\n    source {seam} || exit 1\nfi\n',
        'comment': f'# source {seam} || exit 79\n',
        'another helper': 'source "$HOME/.config/toshy/app/scripts/other.sh" || exit 1\n',
    }
    for label, launcher_text in selected.items():
        assert len(_top_level_seam_lines(launcher_text)) == 1, (label, launcher_text)
    for label, launcher_text in not_selected.items():
        assert _top_level_seam_lines(launcher_text) == [], (label, launcher_text)
    return True


def test_every_runtime_unit_stops_restarting_on_79():
    assert installer.runtime_unusable_status == RUNTIME_STATUS
    assert installer.keymapper_unsupported_env_status == 78
    units = _runtime_units()
    assert sorted(units) == ['toshy-config.service', 'toshy-cosmic-dbus.service',
                                'toshy-kwin-dbus.service', 'toshy-polo-dbus.service',
                                'toshy-remote-keys.service', 'toshy-start-notice.service',
                                'toshy-wlroots-dbus.service'
                                ], sorted(units)
    source_line = re.compile(r'^source "\$HOME/\.config/toshy/app/scripts/toshy-runtime-env\.sh"'
                                r' \|\| exit (\d+)$')
    for unit_name, (sections, launcher, seam_lines) in units.items():
        service = sections['Service']
        prevent_words = {word for value_text in service.get('RestartPreventExitStatus', [])
                            for word in value_text.split()}
        # The remote keys helper is started again by the desktop portal, which wants it, not by systemd
        restarts = unit_name != 'toshy-remote-keys.service'
        assert (str(RUNTIME_STATUS) in prevent_words) == restarts, (unit_name, service)
        for section_name, section in sections.items():
            if section_name != 'Service':
                assert 'RestartPreventExitStatus' not in section, (unit_name, section_name)
        assert len(seam_lines) == 1, (launcher, seam_lines)
        match = source_line.match(seam_lines[0])
        assert match and int(match.group(1)) == RUNTIME_STATUS, (launcher, seam_lines)
        # Other statuses may be listed as well (another change may add its own)
        if unit_name == 'toshy-config.service':
            assert {'78', '79'} <= prevent_words, prevent_words
            assert service.get('Restart') == ['always'], service
        else:
            assert service.get('Restart') == (['on-failure'] if restarts else None), (unit_name, service)
    return True


def _run_dbus_launcher(launcher_name, python_body):
    """Run the repo's D-Bus launcher 'launcher_name' with a stand-in home whose venv Python
    is a shell script with 'python_body'. Returns (exit status, output)."""
    scratch = tempfile.mkdtemp(prefix='toshy-runtime-79-')
    try:
        home = os.path.join(scratch, 'home')
        scripts_dir = os.path.join(make_program_dir(os.path.join(home, '.config', 'toshy')), 'scripts')
        shutil.copy(os.path.join(SHIPPED_DIR, 'scripts', SEAM_NAME), scripts_dir)
        venv_bin = os.path.join(home, '.config', 'toshy', '.venv', 'bin')
        os.makedirs(venv_bin)
        with open(os.path.join(home, '.config', 'toshy', '.venv', 'pyvenv.cfg'), 'w') as cfg:
            cfg.write('home = /usr/bin\nversion = 3.13.5\n')
        status78_cases._write_program(os.path.join(venv_bin, 'python'),
                                        '#!/bin/sh\n' + python_body + '\n')
        standin_dir = os.path.join(scratch, 'standin-bin')
        os.makedirs(standin_dir)
        status78_cases._write_program(os.path.join(standin_dir, 'pkill'), '#!/bin/sh\nexit 1\n')
        status78_cases._write_program(os.path.join(standin_dir, 'nohup'),
                                        '#!/bin/sh\nexit 0\n')
        run_env = {'HOME': home, 'USER': 'deckhand', 'LANG': 'C.UTF-8',
                    'PATH': f'{standin_dir}:/usr/bin:/bin',
                    'XDG_RUNTIME_DIR': os.path.join(scratch, 'runtime')}
        proc = subprocess.run(['bash', os.path.join(SHIPPED_DIR, 'scripts', 'bin', launcher_name)],
                                env=run_env, cwd=scratch, capture_output=True, text=True,
                                timeout=TIME_LIMIT_SECONDS, check=False)
        return proc.returncode, proc.stdout + proc.stderr
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


DEAD_BODY = ('echo "error while loading shared libraries: libpython3.13.so.1.0" >&2\n'
                'exit 127')


def test_dbus_launcher_exits_79_on_a_dead_runtime():
    for launcher_name in ('toshy-kwin-dbus-service.sh', 'toshy-wlroots-dbus-service.sh'):
        status, output = _run_dbus_launcher(launcher_name, DEAD_BODY)
        assert status == RUNTIME_STATUS, (launcher_name, status, output)
        assert 'does not start (exit status 127)' in output, output
    # A venv that now runs as another Python: the same status
    status, output = _run_dbus_launcher('toshy-polo-dbus-service.sh', 'echo "3.14 no"')
    assert status == RUNTIME_STATUS, (status, output)
    assert 'now runs as Python 3.14' in output, output
    # A working runtime gets past the helper: the stand-in Python runs the service (it prints
    # the version answer for the check, then exits 5 for the service start)
    status, output = _run_dbus_launcher(
        'toshy-cosmic-dbus-service.sh',
        'case "$*" in *sysconfig*) echo "3.13 yes"; exit 0;; esac\nexit 5')
    assert status == 5, (status, output)
    return True


# The installer's check in this session.

def _check_with(exit_props, state='failed', link_state='absent'):
    saved = installer.runtime_link_state
    installer.runtime_link_state = lambda: ('/stand/in/home/.local/state/toshy/runtime',
                                            link_state)
    try:
        return status78_cases._CheckRun(state=state, exit_props=exit_props).run()
    finally:
        installer.runtime_link_state = saved


def test_check_names_the_runtime_for_79():
    props = status78_cases._props
    check = _check_with(props(main_status='79'))
    passed, failed_text, failed_kind = check.result
    assert passed is False and failed_kind == installer.check_kind_runtime, check.result
    assert failed_text.startswith("Toshy's Python runtime does not start"), failed_text
    assert "Run 'toshy-services-log' to read the service's message" in failed_text
    assert "'toshy-reinstall'" in failed_text and 'home-manager' not in failed_text
    check = _check_with(props(main_status='79'), link_state='link')
    failed_text = check.result[1]
    assert "'home-manager switch'" in failed_text and 'toshy-reinstall' not in failed_text
    assert "'toshy-services-restart'" in failed_text, failed_text
    # 78 keeps its own text
    check = _check_with(props(main_status='78'))
    assert check.result[2] == installer.check_kind_unsupported, check.result
    assert status78_cases.UNSUPPORTED_PART in check.result[1]
    return True


def test_check_keeps_the_generic_text_for_anything_else():
    props = status78_cases._props
    cases = [
        ('status 1', 'failed', props(main_status='1')),
        ('status 7 9', 'failed', props(main_status='7 9')),
        ('status 079', 'failed', props(main_status='079')),
        ('status 79x', 'failed', props(main_status='79x')),
        ('status 790', 'failed', props(main_status='790')),
        ('79 by a signal', 'failed', props(result='signal', main_code='2', main_status='79')),
        ('79 with success', 'failed', props(result='success', main_status='79')),
        ('79 twice', 'failed', props(main_status='79') + 'ExecMainStatus=79\n'),
        ('garbage', 'failed', '\x00\xff not a unit ===\n'),
        ('nothing', 'failed', ''),
        ('79 but inactive', 'inactive', props(main_status='79')),
        ('79 but activating', 'activating', props(main_status='79')),
    ]
    for label, state, exit_props in cases:
        check = _check_with(exit_props, state=state)
        passed, failed_text, failed_kind = check.result
        assert passed is False, (label, check.result)
        assert failed_kind == installer.check_kind_service, (label, check.result)
        assert "Python runtime does not start" not in failed_text, (label, failed_text)
        assert f"is '{state}', not 'active'." in failed_text, (label, failed_text)
    return True


def test_closing_lines_for_the_runtime():
    check = _check_with(status78_cases._props(main_status='79'))
    failed_text = check.result[1]
    for show_fn in (installer.show_unconfirmed_lines, installer.show_failed_check_line):
        out_lines = status78_cases._closing_lines(show_fn, failed_text,
                                                    installer.check_kind_runtime)
        label = f'{show_fn.__name__}: {out_lines!r}'
        assert out_lines[0] == f'==  >>  {RUNTIME_WARNING}', label
        joined = ' '.join(out_line.split('>>  ', 1)[1] for out_line in out_lines[1:])
        assert joined == failed_text, label
        all_text = '\n'.join(out_lines)
        for absent_text in (status78_cases.OLD_WARNING, status78_cases.UNSUPPORTED_WARNING,
                            'Not confirmed in this session', 'Log out and back in'):
            assert absent_text not in all_text, (absent_text, label)
    return True


def main():
    tests = [
        test_selection_rule_for_launchers,
        test_every_runtime_unit_stops_restarting_on_79,
        test_dbus_launcher_exits_79_on_a_dead_runtime,
        test_check_names_the_runtime_for_79,
        test_check_keeps_the_generic_text_for_anything_else,
        test_closing_lines_for_the_runtime,
    ]
    passed = 0
    for test in tests:
        try:
            result = test()
        except AssertionError as assert_err:
            print(f'  {assert_err!a}')
            result = False
        print(f"{'PASS' if result else 'FAIL'}: {test.__name__}")
        passed += bool(result)
    print(f'\n{passed}/{len(tests)} passed')
    return 0 if passed == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
