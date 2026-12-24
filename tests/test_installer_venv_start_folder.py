#!/usr/bin/env python3
"""
tests/test_installer_venv_start_folder.py

Checks that the installer does not let the folder it was started from onto the module path
of a Python it starts with '-c' or '-m'. With those two forms Python puts the working folder
first on the module path, so a stray 'sysconfig.py', 'pip.py', 'venv.py', 'virtualenv.py' or
'dbus.py' there (in the folder Toshy was unpacked into, say) would be imported instead of the
real module. In install_pip_packages() the two '-c' calls that ask the venv's Python for its
build folders run with '-I', and the pip commands run from '/'. setup_python_vir_env() runs
the venv command ('-m venv', or '-m virtualenv' on AerynOS, twice on OpenMandriva) from '/'
with absolute paths. 'scripts/plasma-shortcut-keys.sh', which the installer runs for the KDE
Meta key tweak, gives '-I' to each of its 'python3 -c' lines.

install_pip_packages() runs with 'subprocess' replaced by recorders. The recorders start
the commands the installer gives them only where that is harmless: the two '-c' lines run
as given, and 'python -m pip install --upgrade pip' runs as 'python -m pip --version'. Each
runs with the test's own Python (and '-B', so no bytecode is written), in the folder the
installer asked for, or, when it asked for none, in a scratch folder of decoy modules that
stands for the folder the installer was started from. A decoy prints a marker and exits
with an error, so a call that reaches one fails the test. The other pip commands are
recorded, not run.

'setup_toshy.py' is imported as a module the same way 'tests/test_pythonpath_clear.py' does
it: the logger is stubbed first, and the environment, print(), sys.path and sys.prefix are
put back right after the import.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261223'

import os
import sys
import json
import types
import shutil
import builtins
import tempfile
import subprocess

REPO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO_DIR)
sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo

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

# Decoy modules for the folder the installer was started from: each says it was imported.
DECOY_MODULES = {
    'sysconfig.py': 'print("DECOY sysconfig imported")\nraise SystemExit(3)\n',
    'pip.py': 'print("DECOY pip imported")\nraise SystemExit(4)\n',
    'json.py': 'print("DECOY json imported")\nraise SystemExit(5)\n',
    'venv.py': 'print("DECOY venv imported")\nraise SystemExit(6)\n',
    'virtualenv.py': 'print("DECOY virtualenv imported")\nraise SystemExit(7)\n',
    'dbus.py': 'print("DECOY dbus imported")\nraise SystemExit(8)\n',
}
PIP_SELF_UPGRADE = ['-m', 'pip', 'install', '--upgrade', 'pip']


def _run_install_pip_packages():
    """Run install_pip_packages() with recording stand-ins. Returns the recorded calls as
    (kind, command, cwd, output) tuples, and the keymapper folder the installer was given."""
    scratch_dir = tempfile.mkdtemp(prefix='toshy-venv-start-folder-')
    decoy_dir = os.path.join(scratch_dir, 'unpacked-toshy')
    keymapper_dir = os.path.join(scratch_dir, 'keymapper-temp')
    os.makedirs(decoy_dir)
    os.makedirs(keymapper_dir)
    for file_name, file_text in DECOY_MODULES.items():
        with open(os.path.join(decoy_dir, file_name), 'w') as decoy_file:
            decoy_file.write(file_text)
    venv_python = os.path.join(scratch_dir, '.venv', 'bin', 'python')
    calls = []

    def real_command(cmd):
        """The installer's command with the test's own Python in place of the venv's."""
        assert cmd[0] == venv_python, cmd
        return [sys.executable, '-B'] + cmd[1:]

    def fake_check_output(cmd, *args, **kwargs):
        cwd = kwargs.get('cwd') or decoy_dir
        result = subprocess.run(real_command(cmd), cwd=cwd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True, timeout=60)
        calls.append(('check_output', cmd, kwargs.get('cwd'), result.stdout))
        assert result.returncode == 0, (cmd, result.returncode, result.stdout)
        return result.stdout

    def fake_run(cmd, *args, **kwargs):
        output = None
        if cmd[1:] == PIP_SELF_UPGRADE:
            cwd = kwargs.get('cwd') or decoy_dir
            probe = real_command(cmd)[:-3] + ['--version']
            result = subprocess.run(probe, cwd=cwd, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, universal_newlines=True,
                                    timeout=60)
            output = result.stdout
            calls.append(('run', cmd, kwargs.get('cwd'), output))
            # The test reads the output; a status of 0 lets the installer go on to the rest.
            return types.SimpleNamespace(returncode=0)
        calls.append(('run', cmd, kwargs.get('cwd'), output))
        return types.SimpleNamespace(returncode=0)

    fake_subprocess = types.SimpleNamespace(run=fake_run, check_output=fake_check_output)
    fake_cnfg = types.SimpleNamespace(venv_path=os.path.join(scratch_dir, '.venv'),
                                        no_dbus_python=False, systemctl_present=True,
                                        keymapper_tmp_path=keymapper_dir, separator='=' * 20)
    stand_ins = {
        'subprocess': fake_subprocess,
        'add_moved_header_dirs_to_C_INCLUDE_PATH': lambda *args, **kwargs: None,
        'print': lambda *args, **kwargs: None,
        'show_task_completed_msg': lambda: None,
        'safe_shutdown': lambda code: (_ for _ in ()).throw(SystemExit(code)),
        'cnfg': fake_cnfg,
    }
    saved_attrs = {name: getattr(installer, name, None) for name in stand_ins}
    saved_environ = dict(os.environ)
    try:
        for name, value in stand_ins.items():
            setattr(installer, name, value)
        installer.install_pip_packages()
    finally:
        for name, value in saved_attrs.items():
            setattr(installer, name, value)
        os.environ.clear()
        os.environ.update(saved_environ)
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return calls, keymapper_dir


def test_sysconfig_lines_ignore_the_start_folder():
    calls, keymapper_dir = _run_install_pip_packages()
    sysconfig_calls = [call for call in calls if call[0] == 'check_output']
    assert len(sysconfig_calls) == 2, calls
    for kind, cmd, cwd, output in sysconfig_calls:
        assert 'DECOY' not in output, (cmd, output)
        assert cmd[1:3] == ['-I', '-c'], cmd
        assert output.strip(), (cmd, output)
    return True


def test_pip_runs_from_root():
    calls, keymapper_dir = _run_install_pip_packages()
    run_calls = [call for call in calls if call[0] == 'run']
    self_upgrade = [call for call in run_calls if call[1][1:] == PIP_SELF_UPGRADE]
    assert len(self_upgrade) == 1, run_calls
    kind, cmd, cwd, output = self_upgrade[0]
    assert 'DECOY' not in output, output
    assert output.startswith('pip '), output
    # Every command of the pip list runs from '/'. The keymapper install that follows names
    # its folder by an absolute path and is left as it was.
    pip_list = [call for call in run_calls if call[1][-1] != keymapper_dir]
    assert len(pip_list) == len(run_calls) - 1 and len(pip_list) >= 5, run_calls
    for kind, cmd, cwd, output in pip_list:
        assert cwd == '/', (cmd, cwd)
    return True


def _make_decoy_dir(scratch_dir):
    decoy_dir = os.path.join(scratch_dir, 'unpacked-toshy')
    os.makedirs(decoy_dir)
    for file_name, file_text in DECOY_MODULES.items():
        with open(os.path.join(decoy_dir, file_name), 'w') as decoy_file:
            decoy_file.write(file_text)
    return decoy_dir


class _QuirksWithoutPin(installer.PythonVenvQuirksHandler):
    """The venv quirks handler without its GLib check, which runs 'pkg-config'."""
    def should_pin_pygobject(self):
        return False


def _run_setup_python_vir_env(distro_id, py_interp_path):
    """Run setup_python_vir_env() with 'subprocess.run' replaced by a recorder. The venv
    command is not run as given: its '-m venv' or '-m virtualenv' runs as '-m <module>
    --help' with the test's own Python, in the folder the installer asked for, or, when it
    asked for none, in a folder of decoy modules (the folder the installer was started from).
    Nothing is created. Returns the recorded (command, cwd, output) tuples."""
    scratch_dir = tempfile.mkdtemp(prefix='toshy-venv-create-start-folder-')
    decoy_dir = _make_decoy_dir(scratch_dir)
    calls = []

    def fake_run(cmd, *args, **kwargs):
        assert cmd[1] == '-m' and cmd[2] in ('venv', 'virtualenv'), cmd
        cwd = kwargs.get('cwd') or decoy_dir
        result = subprocess.run([sys.executable, '-B', '-m', cmd[2], '--help'], cwd=cwd,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                universal_newlines=True, timeout=60)
        calls.append((cmd, kwargs.get('cwd'), result.stdout))
        return types.SimpleNamespace(returncode=0)

    fake_subprocess = types.SimpleNamespace(run=fake_run,
                                            CalledProcessError=subprocess.CalledProcessError)
    settings = object.__new__(installer.InstallerSettings)
    settings.py_interp_path = py_interp_path
    settings.py_interp_ver_str = '3.13'
    settings.venv_path = os.path.join(scratch_dir, 'toshy-config', '.venv')
    settings.separator = '=' * 20
    stand_ins = {
        'subprocess': fake_subprocess,
        'PythonVenvQuirksHandler': _QuirksWithoutPin,
        'env_ctx': installer.env_ctx.replace(DISTRO_ID=distro_id),
        'print': lambda *args, **kwargs: None,
        'error': lambda *args, **kwargs: None,
        'show_task_completed_msg': lambda: None,
        'safe_shutdown': lambda code: (_ for _ in ()).throw(SystemExit(code)),
        'cnfg': settings,
    }
    saved_attrs = {name: getattr(installer, name, None) for name in stand_ins}
    try:
        for name, value in stand_ins.items():
            setattr(installer, name, value)
        installer.setup_python_vir_env()
        assert not os.path.exists(settings.venv_path), 'a venv folder was made'
    finally:
        for name, value in saved_attrs.items():
            setattr(installer, name, value)
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return calls


def test_venv_command_runs_from_root():
    """The plain '-m venv', AerynOS's '-m virtualenv' and OpenMandriva's two runs, with
    the interpreter path once given relative (it must reach the command absolute)."""
    cases = [
        ('arch', '/usr/bin/python3', 'venv', 1),
        ('aerynos', '/usr/bin/python3.12', 'virtualenv', 1),
        ('openmandriva', 'usr/bin/python3', 'venv', 2),
    ]
    for distro_id, py_interp_path, module_name, run_count in cases:
        calls = _run_setup_python_vir_env(distro_id, py_interp_path)
        assert len(calls) == run_count, (distro_id, calls)
        for cmd, cwd, output in calls:
            assert 'DECOY' not in output, (distro_id, cmd, output)
            assert cmd[1:4] == ['-m', module_name, '--copies'], cmd
            assert cwd == '/', (distro_id, cmd, cwd)
            assert os.path.isabs(cmd[0]) and os.path.isabs(cmd[4]), cmd
            assert cmd[0].endswith(py_interp_path), cmd
    return True


PYTHON3_WRAPPER = r'''#!{python}
import sys, json, subprocess
sys.dont_write_bytecode = True
sys.path.insert(0, {tests_dir!r})
import plasma_dbus_standins
args = sys.argv[1:]
flags = args[:args.index('-c')] if '-c' in args else args
# What 'import dbus' finds with these flags, in the folder the script was started from.
probe = subprocess.run([{python!r}, '-B'] + flags + ['-c', 'import dbus'],
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        universal_newlines=True, timeout=60)
with open({probe_log!r}, 'a') as probe_file:
    probe_file.write(json.dumps([flags, 'DECOY' in probe.stdout]) + '\n')
sys.exit(plasma_dbus_standins.run_standin('python3', args))
'''


def test_plasma_shortcut_keys_python_lines_ignore_the_start_folder():
    """The script's python3 route (no 'gdbus' or 'busctl'), started from a folder holding
    a decoy 'dbus.py'. The stand-in 'python3' (tests/plasma_dbus_standins.py) answers for the
    shortcut service; before that it checks with the test's own Python and the flags it was
    given whether 'import dbus' would reach the decoy."""
    tests_dir = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, tests_dir)
    try:
        import plasma_dbus_standins as standins
    finally:
        sys.path.remove(tests_dir)
    script_path = os.path.join(REPO_DIR, 'scripts', 'plasma-shortcut-keys.sh')
    scratch_dir = tempfile.mkdtemp(prefix='toshy-plasma-keys-start-folder-')
    try:
        decoy_dir = _make_decoy_dir(scratch_dir)
        bin_dir = standins.make_standin_bin(os.path.join(scratch_dir, 'bin'), tools=())
        probe_log = os.path.join(scratch_dir, 'probe.log')
        wrapper_path = os.path.join(bin_dir, 'python3')
        with open(wrapper_path, 'w') as wrapper_file:
            wrapper_file.write(PYTHON3_WRAPPER.format(python=sys.executable,
                                                        tests_dir=tests_dir,
                                                        probe_log=probe_log))
        os.chmod(wrapper_path, 0o755)
        state_path = os.path.join(scratch_dir, 'state.json')
        launcher = ('plasmashell', 'activate application launcher')
        switcher = ('kwin', 'Walk Through Windows of Current Application')
        standins.write_state(state_path,
                                keys={'|'.join(launcher): [[16777250, 0, 0, 0]],
                                        '|'.join(switcher): [[134217824, 0, 0, 0]]},
                                defaults={'|'.join(switcher): [[134217824, 0, 0, 0]]})
        env = standins.standin_env(bin_dir, state_path, os.path.join(scratch_dir, 'calls.log'))
        runs = [
            (['get', *launcher], 0, ['16777250,0,0,0']),
            (['get-default', *switcher], 0, ['134217824,0,0,0']),
            (['set', *launcher, '16777250', '67108864,65'], 0, None),
        ]
        for args, wanted_status, wanted_keys in runs:
            open(probe_log, 'w').close()
            proc = subprocess.run(['bash', script_path] + args, env=env, cwd=decoy_dir,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    universal_newlines=True, timeout=120)
            assert proc.returncode == wanted_status, (args, proc.returncode, proc.stderr)
            if wanted_keys is not None:
                assert proc.stdout.split() == wanted_keys, (args, proc.stdout)
            with open(probe_log) as probe_file:
                probes = [json.loads(line) for line in probe_file if line.strip()]
            # The 'import dbus' check, then one call ('set' reads the keys back: two).
            assert len(probes) >= 2, (args, probes)
            for flags, reached_decoy in probes:
                assert not reached_decoy, ('the decoy was imported', args, flags)
                assert flags == ['-I'], (args, flags)
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return True


def main() -> int:
    test_fns = [
        test_sysconfig_lines_ignore_the_start_folder,
        test_pip_runs_from_root,
        test_venv_command_runs_from_root,
        test_plasma_shortcut_keys_python_lines_ignore_the_start_folder,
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
