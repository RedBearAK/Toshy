#!/usr/bin/env python3
"""
tests/test_installer_bincommands_status.py

Tests for how install_bin_commands() in 'setup_toshy.py' handles the exit status of
'scripts/toshy-bincommands-setup.sh': 0 goes on; 3 (done, but another program changed a
shell file while the script replaced it) goes on, repeats the files the script named in
its "Needs a look:" lines in one warning and keeps them for the end-of-install summary;
every other status, and a script that cannot be started, stops the install.

The script is a stand-in in a scratch folder. 'setup_toshy.py' is imported as a module the
same way 'tests/test_installer_tmp_dir.py' does it: the logger is stubbed first, and the
environment, print(), sys.path and sys.prefix are put back right after the import.

Not run as root: importing the installer as root makes it exit at once (it refuses root).

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261213'

import io
import os
import sys
import types
import shutil
import builtins
import tempfile

REPO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO_DIR)
sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo

if 'setup_toshy' not in sys.modules:
    _fake_logger = types.ModuleType('toshy_common.logger')
    _fake_logger.debug = lambda *args, **kwargs: None
    _fake_logger.error = lambda *args, **kwargs: None
    _fake_logger.warn = lambda *args, **kwargs: None
    _fake_logger.info = lambda *args, **kwargs: None
    _fake_logger.VERBOSE = False
    _fake_logger.FLUSH = False
    sys.modules['toshy_common.logger'] = _fake_logger

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix


class _Stopped(Exception):
    """Raised by the stand-in safe_shutdown() so the test sees the install stop"""


def _run_installer_step(script_text: 'str | None', stdout_kind: str = 'ascii') -> dict:
    """Runs install_bin_commands() with a stand-in script ('None': no script at all) and
    returns what it printed, warned and errored, whether it stopped, the files kept for the
    end-of-install summary, and what reached stdout from the script ('raw'). stdout is an
    ASCII text stream with strict errors over a byte buffer ('ascii', a non-UTF-8 stdout),
    or a text stream without a byte buffer ('text')."""
    root = tempfile.mkdtemp(prefix='toshy-bincmd-status-test-')
    seen = {'printed': [], 'warned': [], 'errors': [], 'stopped': None, 'kept': None,
            'raw': None}
    saved_stdout = sys.stdout
    if stdout_kind == 'ascii':
        stdout = io.TextIOWrapper(io.BytesIO(), encoding='ascii', errors='strict')
    else:
        stdout = io.StringIO()
    saved = {name: getattr(installer, name) for name in
                ['print', 'warn', 'error', 'safe_shutdown', 'home_local_bin_in_path']}
    saved_cnfg = getattr(installer, 'cnfg', None)

    def stop(exit_code):
        seen['stopped'] = exit_code
        raise _Stopped()

    try:
        os.makedirs(os.path.join(root, 'scripts'))
        if script_text is not None:
            script_path = os.path.join(root, 'scripts', 'toshy-bincommands-setup.sh')
            with open(script_path, 'w') as file:
                file.write(script_text)
            os.chmod(script_path, 0o755)
        installer.cnfg = types.SimpleNamespace(toshy_dir_path=root, separator='-' * 8,
                                                sep_char='=', should_reboot=False,
                                                rc_files_to_check=[])
        installer.print = lambda *args, **kwargs: seen['printed'].append(' '.join(
                                                    str(arg) for arg in args))
        # The real warn() writes to stdout: the text must encode in its encoding as it is
        # (strict), so a byte from a file name that is not escaped fails here as it would there
        installer.warn = lambda text, *args, **kwargs: seen['warned'].append(
            text.encode(getattr(stdout, 'encoding', None) or 'ascii', 'strict').decode(
                getattr(stdout, 'encoding', None) or 'ascii'))
        installer.error = lambda text, *args, **kwargs: seen['errors'].append(text)
        installer.safe_shutdown = stop
        installer.home_local_bin_in_path = True
        sys.stdout = stdout
        try:
            installer.install_bin_commands()
        except _Stopped:
            pass
        finally:
            sys.stdout = saved_stdout
        stdout.flush()
        seen['raw'] = (stdout.buffer.getvalue() if stdout_kind == 'ascii'
                        else stdout.getvalue())
        seen['kept'] = list(installer.cnfg.rc_files_to_check)
        installer.show_rc_files_reminder('==')
    finally:
        for name, value in saved.items():
            setattr(installer, name, value)
        if saved_cnfg is None:
            if hasattr(installer, 'cnfg'):
                del installer.cnfg
        else:
            installer.cnfg = saved_cnfg
        shutil.rmtree(root, ignore_errors=True)
    return seen


def test_status_zero_goes_on():
    """Status 0: the script's lines are shown, nothing is warned, the install goes on"""
    seen = _run_installer_step('#!/bin/sh\necho "Added the Toshy PATH block to \'/h/.profile\'"\n')
    assert seen['stopped'] is None, seen
    assert seen['warned'] == [] and seen['errors'] == [], seen
    assert seen['raw'] == b"Added the Toshy PATH block to '/h/.profile'\n", seen
    assert seen['kept'] == [], seen
    assert not any('ALERT' in line for line in seen['printed']), seen
    return True


def test_status_three_goes_on_and_names_files():
    """Status 3: the install goes on; one warning names the files from the script's "Needs
    a look:" lines, quoted, and the end-of-install summary repeats it. A fourth file is
    counted, not named, and a line of another shape is kept as it is."""
    names = ['/home/starfish/.bashrc', '/home/starfish/my files/.zshrc',
                '/home/starfish/.profile', '/home/starfish/.config/fish/config.fish']
    script = '#!/bin/sh\necho "Another program changed a file"\n'
    for name in names:
        script += ('echo "Needs a look: \'' + name + '\' (another program changed it while '
                    'it was replaced)"\n')
    script += 'exit 3\n'
    seen = _run_installer_step(script)
    assert seen['stopped'] is None, seen
    assert seen['errors'] == [], seen
    assert len(seen['warned']) == 1, seen
    warning = seen['warned'][0]
    assert 'reason given in the lines above' in warning and 'kept beside' not in warning, warning
    for name in names[:3]:
        assert "'" + name + "'" in warning, warning
    assert names[3] not in warning and warning.endswith(' and 1 more'), warning
    assert seen['kept'] == names, seen
    assert sum('ALERT' in line and "'" + names[0] + "'" in line
                for line in seen['printed']) == 1, seen['printed']
    seen = _run_installer_step('#!/bin/sh\necho "Needs a look: odd line"\nexit 3\n')
    assert seen['stopped'] is None and seen['kept'] == ['odd line'], seen
    assert "'odd line'" in seen['warned'][0], seen
    return True


def test_other_status_stops():
    """Status 1, status 127 and a script that is not there stop the install with an error
    that names the status or the error"""
    for script, expected in [('#!/bin/sh\nexit 1\n', 'exited with status 1'),
                                ('#!/bin/sh\nexit 127\n', 'exited with status 127'),
                                ('#!/bin/sh\necho "Needs a look: \'/h/.bashrc\' (x)"\nexit 2\n',
                                    'exited with status 2'),
                                (None, 'No such file or directory')]:
        seen = _run_installer_step(script)
        assert seen['stopped'] == 1, (script, seen)
        assert len(seen['errors']) == 1 and expected in seen['errors'][0], (script, seen)
        assert seen['warned'] == [] and seen['kept'] == [], (script, seen)
    return True


def test_non_utf8_byte_in_script_output():
    """A file name with a byte that is not UTF-8 (0xE9, Latin-1 'e acute'): the script's
    line reaches a non-UTF-8 (ASCII, strict) stdout byte for byte, the kept name holds the
    byte as a surrogate, and the warning and the summary line show it as an ASCII escape.
    A stdout without a byte buffer gets the line with the byte escaped."""
    script = ('#!/bin/sh\n'
                "printf 'Needs a look: \\047/h/caf\\351/.bashrc\\047 (another program "
                "changed it while it was replaced)\\n'\n"
                'exit 3\n')
    seen = _run_installer_step(script)
    assert seen['stopped'] is None and seen['errors'] == [], seen
    assert seen['raw'] == (b"Needs a look: '/h/caf\xe9/.bashrc' (another program changed "
                            b"it while it was replaced)\n"), seen
    assert seen['kept'] == ['/h/caf\udce9/.bashrc'], seen
    assert "'/h/caf\\udce9/.bashrc'" in seen['warned'][0], seen
    assert all(line.isascii() if hasattr(line, 'isascii') else True
                for line in seen['warned']), seen
    assert any("'/h/caf\\udce9/.bashrc'" in line for line in seen['printed']), seen
    seen = _run_installer_step(script, stdout_kind='text')
    assert seen['stopped'] is None, seen
    assert "'/h/caf\\xe9/.bashrc'" in seen['raw'], seen
    return True


def main():
    test_fns = [
        test_status_zero_goes_on,
        test_status_three_goes_on_and_names_files,
        test_other_status_stops,
        test_non_utf8_byte_in_script_output,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err!a}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
