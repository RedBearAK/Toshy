#!/usr/bin/env python3
"""
tests/test_setup_nonsystemd_dbus_stop.py

Tests for the stop of this user's Toshy D-Bus services at an uninstall without systemd in
'setup_toshy.py': the pattern given to 'pkill -f' (the whole command line the launchers run,
with the script path written literally), the forms of the script path on that command line (also as a
version from before the 'app' folder started it), the handling of pkill's exit statuses, and a missing
pkill.
The installer is imported through the Polo provider setup test module, which
restores the environment the import changes.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261226'

import os
import re
import sys
import types
import contextlib
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import file_named, program_dir     # noqa: E402

from tests.test_setup_polo_provider import installer, _StandIn, _Messages     # noqa: E402


def test_regex_literal_matches_only_itself():
    """regex_literal() escapes every ERE special character, so the pattern matches the text itself
    and not a text that differs in one special character (a '.' or a ']' put elsewhere)."""
    real = '/tmp/a.b(c)d+e[f]g^h$i*j?k{l}m|n\\o/svc.py'
    decoys = [real.replace('a.b', 'aXb'), real.replace('[f]', '[f^'), real.replace('g^h', 'g]h'),
              real.replace('d+e', 'dde'), real.replace('{l}', '{l}}')]
    pattern = installer.regex_literal(real)
    assert re.search(pattern, 'python3 -u ' + real), pattern
    for decoy in decoys:
        assert not re.search(pattern, 'python3 -u ' + decoy), (pattern, decoy)
    assert pattern == ('/tmp/a\\.b\\(c\\)d\\+e\\[f]g\\^h\\$i\\*j\\?k\\{l}m\\|n\\\\o/svc\\.py'), pattern
    print('PASS test_regex_literal_matches_only_itself')
    return True


def test_stop_nonsystemd_dbus_services():
    """Uninstall without systemd stops this user's cosmic, Polo and wlroots D-Bus services, each
    by its whole command line, '<runtime>/bin/python -u <script>' with the script path written
    literally, in the form the launcher puts on the command line ("${HOME}/.config/toshy/...",
    also with a HOME ending in a slash) and in the Toshy folder's normalized form, each also where
    versions from before the 'app' folder had the script, directly in the config folder; an editor or
    another program with that path on its command line is not matched; 'no process' (status 1)
    is quiet, another status is reported, and a missing 'pkill' is reported once by
    run_unless_missing() as a skipped step naming the services (in skipped_tasks_lst, so the
    uninstall's closing line says so), with nothing more tried."""
    commands = []
    statuses = {'cosmic': 0, 'polo': 1, 'wlroots': 3}

    def fake_run(cmd_lst, **kwargs):
        commands.append(cmd_lst)
        if pkill_missing:
            raise FileNotFoundError(2, 'No such file or directory', cmd_lst[0])
        name = next(key for key in statuses if f'{key}-dbus-service' in cmd_lst[-1])
        return subprocess.CompletedProcess(cmd_lst, statuses[name], '', 'pkill: some trouble')
    fake_subprocess = types.SimpleNamespace(run=fake_run)
    home = '/home/odd.name (old)'
    fake_cnfg = types.SimpleNamespace(toshy_dir_path=home + '/.config/toshy')
    found_shutil = types.SimpleNamespace(which=lambda name, path=None: '/usr/bin/' + name)
    missing_shutil = types.SimpleNamespace(which=lambda name, path=None: None)
    saved_home = os.environ.get('HOME')
    saved_skipped = list(installer.skipped_tasks_lst)
    results = {}
    try:
        for case_name, home_env, fake_shutil in [('plain', home, found_shutil),
                                                 ('slash', home + '/', found_shutil),
                                                 ('missing', home, missing_shutil)]:
            os.environ['HOME'] = home_env
            pkill_missing = case_name == 'missing'
            del commands[:]
            messages = _Messages()
            skipped_before = len(installer.skipped_tasks_lst)
            with _StandIn(subprocess=fake_subprocess, cnfg=fake_cnfg, shutil=fake_shutil,
                          error=messages.error), contextlib.redirect_stdout(messages.printed):
                installer.stop_nonsystemd_dbus_services()
            results[case_name] = (list(commands), messages, installer.skipped_tasks_since(skipped_before))
    finally:
        installer.skipped_tasks_lst[:] = saved_skipped
        if saved_home is None:
            os.environ.pop('HOME', None)
        else:
            os.environ['HOME'] = saved_home
    uid_str = str(os.getuid())

    def patterns(prefix, name):
        config_dir = prefix + '/.config/toshy'
        return ['^(.*/bin/)?python3?( -u)? ' + installer.regex_literal(
                    f'{folder}/{name}-dbus-service/toshy_{name}_dbus_service.py') + '$'
                for folder in (program_dir(config_dir), config_dir)]

    names = ['cosmic', 'polo', 'wlroots']
    plain_commands, plain_messages, plain_skipped = results['plain']
    assert plain_skipped == [], plain_skipped
    assert [cmd[:4] for cmd in plain_commands] == [['pkill', '-u', uid_str, '-f']] * 6, plain_commands
    assert [cmd[4] for cmd in plain_commands] == [
        form for name in names for form in patterns(home, name)], plain_commands
    status_text = plain_messages.text()
    assert f"Stopped the D-Bus service '{program_dir(home + '/.config/toshy')}/cosmic-dbus-service" in status_text
    assert 'polo-dbus-service' not in status_text, status_text
    assert "(exit status 3): 'pkill: some trouble'" in status_text, status_text

    slash_commands, slash_messages, _skipped = results['slash']
    assert [cmd[4] for cmd in slash_commands] == [
        form for name in names for form in patterns(home + '/', name) + patterns(home, name)], slash_commands
    script = program_dir(home + '//.config/toshy') + '/polo-dbus-service/toshy_polo_dbus_service.py'
    launched = f'{home}/.local/state/toshy/runtime/bin/python -u {script}'
    assert re.search(slash_commands[4][4], launched), slash_commands[4]
    # Other programs with the script on their command line are not matched
    for decoy in [f'vim {script}', f'less -u {script}', f'{home}/.local/state/toshy/runtime/bin/python -m pdb {script}',
                  f'{home}/.local/state/toshy/runtime/bin/python -u {script}.orig',
                  f'{home}/.local/state/toshy/runtime/bin/python -u {script} --other']:
        assert not re.search(slash_commands[4][4], decoy), decoy
    assert slash_messages.text().count('Stopped the D-Bus service') == 1, slash_messages.text()

    missing_commands, missing_messages, missing_skipped = results['missing']
    missing_text = missing_messages.text()
    assert len(missing_commands) == 1 and missing_messages.errors == [], missing_commands
    task = ("stopping the Toshy D-Bus services " +
            ', '.join(f"'toshy_{name}_dbus_service.py'" for name in names))
    assert missing_skipped == [task], missing_skipped
    assert missing_text == f"Skipped {task}: command 'pkill' not found.\n", missing_text
    print('PASS test_stop_nonsystemd_dbus_services')
    return True


def test_services_of_both_layouts_are_matched():
    """The command lines the launchers make, with TOSHY_PROGRAM_FOLDER as it is now and as it was
    when Toshy's files were directly in the config folder: one pattern matches each. A service of
    another user or in another folder is not matched."""
    home = '/home/odd.name (old)'
    config_dir = home + '/.config/toshy'
    saved_home = os.environ.get('HOME')
    os.environ['HOME'] = home
    try:
        with _StandIn(cnfg=types.SimpleNamespace(toshy_dir_path=config_dir)):
            for script_rel_path in installer.nonsystemd_dbus_service_scripts:
                name = script_rel_path.partition('-dbus-service')[0]
                with open(file_named(f'scripts/bin/toshy-{name}-dbus-service.sh'), encoding='utf-8') as launcher:
                    words = re.search(r'^exec "\$\{TOSHY_PYTHON\}" (.*)$', launcher.read(), re.MULTILINE).group(1)
                words = words.replace('"', '').replace('${FILE_NAME}', f'toshy_{name}_dbus_service')
                patterns = [installer.nonsystemd_dbus_service_pattern(path)
                            for path in installer.nonsystemd_dbus_service_paths(script_rel_path)]
                for folder, expected in [(config_dir + '/app', 1), (config_dir, 1), (config_dir + '/apps', 0),
                                         ('/home/another/.config/toshy/app', 0), (config_dir + '/app/app', 0)]:
                    line = f'{config_dir}/.venv/bin/python ' + words.replace('${TOSHY_PROGRAM_FOLDER}', folder)
                    assert line.endswith(f'-u {folder}/{script_rel_path}'), line
                    matching = [pattern for pattern in patterns if re.search(pattern, line)]
                    assert len(matching) == expected, (line, matching)
    finally:
        if saved_home is None:
            os.environ.pop('HOME', None)
        else:
            os.environ['HOME'] = saved_home
    print('PASS test_services_of_both_layouts_are_matched')
    return True


def main():
    test_fns = [
        test_services_of_both_layouts_are_matched,
        test_regex_literal_matches_only_itself,
        test_stop_nonsystemd_dbus_services,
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
