#!/usr/bin/env python3
"""
tests/test_kwin_script_setup_tools.py

Checks the tool check in 'kwin-dbus-service/toshy_kwin_script_setup.py', the script that
installs the Toshy KWin script. The KWin D-Bus service starts it as its child, once, when
having KWin load the script by path did not lead to a window report. Without 'kpackagetool6'
or 'kwriteconfig6' it must log one line naming the missing program and exit with code 1 before
running anything, instead of a FileNotFoundError traceback; with both present it goes on to
run them.

The script is loaded from its file with stand-ins for its two imports (the keymapper's
logger and the environment detector), a Wayland KDE 6 environment, and a PATH holding only
stand-in programs. Signal handlers, sys.path and PYTHONPATH are put back afterwards.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261225'

import os
import sys
import types
import shutil
import signal
import tempfile
import importlib.util

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

SCRIPT_PATH = os.path.join(SHIPPED_DIR, 'kwin-dbus-service', 'toshy_kwin_script_setup.py')
sys.dont_write_bytecode = True


def _write_stub(folder, name, log_path):
    path = os.path.join(folder, name)
    with open(path, 'w') as stub_file:
        stub_file.write(f'#!/bin/sh\necho "{name} $*" >> "{log_path}"\nexit 0\n')
    os.chmod(path, 0o755)


def _load_and_run_setup(tool_names):
    """Load the script with stand-in programs for 'gdbus' and 'tool_names' only, run
    setup_kwin2dbus_script(), and return (exit code or None, logged errors, program calls)."""
    scratch = tempfile.mkdtemp(prefix='toshy-kwin-setup-test-')
    bin_dir = os.path.join(scratch, 'bin')
    os.makedirs(bin_dir)
    log_path = os.path.join(scratch, 'calls.log')
    open(log_path, 'w').close()
    for name in ['gdbus'] + list(tool_names):
        _write_stub(bin_dir, name, log_path)

    errors = []
    fake_logger = types.ModuleType('xwaykeyz.lib.logger')
    fake_logger.debug = lambda *args, **kwargs: None
    def strict_error(*args, **kwargs):
        text = ' '.join(str(arg) for arg in args)
        text.encode('utf-8')        # strict, like a real logger's output
        errors.append(text)
    fake_logger.error = strict_error
    fake_env_context = types.ModuleType('toshy_common.env_context')
    fake_env_context.detect_environment = lambda: types.SimpleNamespace(
        DESKTOP_ENV='kde', SESSION_TYPE='wayland', DE_MAJ_VER='6')
    fake_modules = {'xwaykeyz': types.ModuleType('xwaykeyz'),
                    'xwaykeyz.lib': types.ModuleType('xwaykeyz.lib'),
                    'xwaykeyz.lib.logger': fake_logger,
                    'toshy_common.env_context': fake_env_context}

    saved_modules = {name: sys.modules.get(name) for name in fake_modules}
    saved_path = list(sys.path)
    saved_environ = dict(os.environ)
    saved_handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGQUIT)}
    exit_code = None
    try:
        sys.modules.update(fake_modules)
        os.environ['PATH'] = bin_dir
        os.environ['XDG_RUNTIME_DIR'] = scratch
        spec = importlib.util.spec_from_file_location('toshy_kwin_script_setup_under_test',
                                                        SCRIPT_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        # The settling loop after the install is not part of this check.
        module.do_kwin_reconfigure = lambda: None
        module.is_kwin_script_loaded = lambda: True
        module.time = types.SimpleNamespace(sleep=lambda seconds: None)
        try:
            module.setup_kwin2dbus_script()
        except SystemExit as exit_err:
            exit_code = exit_err.code
        with open(log_path) as log_file:
            calls = [line.split()[0] for line in log_file]
        return exit_code, errors, calls
    finally:
        for name, module_obj in saved_modules.items():
            if module_obj is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module_obj
        sys.path[:] = saved_path
        os.environ.clear()
        os.environ.update(saved_environ)
        for sig, handler in saved_handlers.items():
            signal.signal(sig, handler)
        shutil.rmtree(scratch)


def test_missing_package_tool_exits_with_one_line():
    exit_code, errors, calls = _load_and_run_setup(['kwriteconfig6'])
    assert exit_code == 1, f'exit code {exit_code!r}'
    assert len(errors) == 1 and "Command 'kpackagetool6' not found" in errors[0], errors
    assert calls == [], f'programs run: {calls!r}'
    return True


def test_missing_kwriteconfig_exits_with_one_line():
    exit_code, errors, calls = _load_and_run_setup(['kpackagetool6'])
    assert exit_code == 1, f'exit code {exit_code!r}'
    assert len(errors) == 1 and "Command 'kwriteconfig6' not found" in errors[0], errors
    assert calls == [], f'programs run: {calls!r}'
    return True


def test_both_tools_present_are_run():
    exit_code, errors, calls = _load_and_run_setup(['kpackagetool6', 'kwriteconfig6'])
    assert exit_code is None and errors == [], (exit_code, errors)
    assert calls == ['kpackagetool6', 'kpackagetool6', 'kwriteconfig6'], calls
    return True


def main() -> int:
    test_fns = [
        test_missing_package_tool_exits_with_one_line,
        test_missing_kwriteconfig_exits_with_one_line,
        test_both_tools_present_are_run,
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
