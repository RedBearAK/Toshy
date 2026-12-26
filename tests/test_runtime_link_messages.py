#!/usr/bin/env python3
"""
tests/test_runtime_link_messages.py

Checks that the installer's messages about the Home Manager runtime link can be printed when a
path in them holds a byte that is not valid in the locale's encoding (Python keeps such a byte
from XDG_STATE_HOME or TOSHY_RUNTIME_DIR as a surrogate, which a strict encode refuses).

Each case points the installer's home folder at a scratch folder, sets XDG_STATE_HOME (and in
one case TOSHY_RUNTIME_DIR) to a path with the byte 0xff, replaces sys.stdout and sys.stderr
with UTF-8 streams that encode strictly, and runs the gate of 'install', 'install-user-files'
or 'nix-install' that prints the message, up to its exit. The case passes when nothing but
SystemExit is raised and the output names the path with the byte escaped.

The installer is imported through 'test_runtime_link_state.py'; the
cases put a printing error() in place while they run. Environment detection is replaced by a
stand-in that only sets the distro ID, so no case reads or changes anything outside its
scratch folder.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261225'

import io
import os
import sys
import shutil
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import TESTS_DIR     # noqa: E402
sys.path.insert(0, TESTS_DIR)
import test_runtime_link_state as link_cases

installer = link_cases.installer

ESCAPED_BYTE = '\\udcff'


def _strict_stream():
    return io.TextIOWrapper(io.BytesIO(), encoding='utf-8', errors='strict', write_through=True)


def _run_gate(case_name, gate_fn, scratch_path, env_values):
    """Run gate_fn with the scratch home, env_values in os.environ and strict output streams.
    Returns the output text. Fails the case on any exception but SystemExit."""
    saved_environ = dict(os.environ)
    saved_streams = (sys.stdout, sys.stderr)
    saved_attrs = {attr_name: getattr(installer, attr_name)
                   for attr_name in ('home_dir', 'error', 'get_environment_info', 'env_ctx')}
    if not hasattr(installer, 'cnfg'):
        installer.cnfg = installer.InstallerSettings()
    saved_cnfg = installer.cnfg
    out_stream = _strict_stream()
    try:
        installer.cnfg = installer.InstallerSettings()
        installer.cnfg.priv_elev_cmd = None
        installer.cnfg.toshy_dir_path = os.path.join(scratch_path, 'config-toshy')
        installer.cnfg.prep_only = False
        installer.home_dir = os.path.join(scratch_path, 'home')
        installer.error = lambda *args, **kwargs: print('(EE)', *args)
        def stand_in_environment_info():
            installer.env_ctx = installer.env_ctx.replace(DISTRO_ID='fedora')
        installer.get_environment_info = stand_in_environment_info
        for env_name in ('XDG_STATE_HOME', 'TOSHY_RUNTIME_DIR'):
            os.environ.pop(env_name, None)
        os.environ.update(env_values)
        sys.stdout = out_stream
        sys.stderr = out_stream
        try:
            gate_fn(installer.cnfg)
        except SystemExit:
            pass
        except Exception as gate_err:
            raise AssertionError(f'{case_name}: {type(gate_err).__name__}: {gate_err}')
    finally:
        sys.stdout, sys.stderr = saved_streams
        os.environ.clear()
        os.environ.update(saved_environ)
        for attr_name, attr_value in saved_attrs.items():
            setattr(installer, attr_name, attr_value)
        installer.cnfg = saved_cnfg
    return out_stream.buffer.getvalue().decode('utf-8')


def _scratch_with_state_home():
    """A scratch folder with a home folder and a state folder whose name ends in byte 0xff.
    Returns (scratch path, XDG_STATE_HOME value as Python holds it, its toshy folder)."""
    scratch_path = tempfile.mkdtemp(prefix='toshy-link-messages-')
    os.makedirs(os.path.join(scratch_path, 'home'))
    state_home_bytes = os.fsencode(scratch_path) + b'/state-\xff'
    state_home = os.fsdecode(state_home_bytes)
    os.makedirs(os.path.join(state_home, 'toshy'))
    return scratch_path, state_home, os.path.join(state_home, 'toshy')


def _check(case_name, output_text, expect_text):
    assert ESCAPED_BYTE in output_text, f'{case_name}: path not shown escaped: {output_text!r}'
    assert expect_text in output_text, f'{case_name}: no {expect_text!r} in {output_text!r}'


def test_user_files_no_link():
    """install-user-files with no link: the list of places is printed."""
    scratch_path, state_home, toshy_state = _scratch_with_state_home()
    try:
        output_text = _run_gate('user-files, no link', installer.run_user_files_sequence,
                                scratch_path, {'XDG_STATE_HOME': state_home})
        _check('user-files, no link', output_text, 'No externally managed Python runtime')
    finally:
        shutil.rmtree(scratch_path, ignore_errors=True)
    return True


def test_user_files_dangling_link():
    """install-user-files with a dangling link at the XDG place: the broken-runtime lines."""
    scratch_path, state_home, toshy_state = _scratch_with_state_home()
    try:
        os.symlink(os.path.join(scratch_path, 'gone'), os.path.join(toshy_state, 'runtime'))
        output_text = _run_gate('user-files, dangling', installer.run_user_files_sequence,
                                scratch_path, {'XDG_STATE_HOME': state_home})
        _check('user-files, dangling', output_text, 'configured but broken')
    finally:
        shutil.rmtree(scratch_path, ignore_errors=True)
    return True


def test_install_refusal():
    """install with a link at the XDG place: the refusal names the link."""
    scratch_path, state_home, toshy_state = _scratch_with_state_home()
    try:
        os.symlink(os.path.join(scratch_path, 'gone'), os.path.join(toshy_state, 'runtime'))
        output_text = _run_gate('install refusal', installer.run_install_sequence,
                                scratch_path, {'XDG_STATE_HOME': state_home})
        _check('install refusal', output_text, 'Found a Toshy runtime')
    finally:
        shutil.rmtree(scratch_path, ignore_errors=True)
    return True


def test_nix_install_no_link():
    """nix-install with no link: both places are named."""
    scratch_path, state_home, toshy_state = _scratch_with_state_home()
    try:
        output_text = _run_gate('nix-install, no link', installer.run_nix_install_sequence,
                                scratch_path, {'XDG_STATE_HOME': state_home})
        _check('nix-install, no link', output_text, 'No Toshy runtime link at')
    finally:
        shutil.rmtree(scratch_path, ignore_errors=True)
    return True


def test_nix_install_dangling_link():
    """nix-install with a dangling link at the XDG place: the broken message names it."""
    scratch_path, state_home, toshy_state = _scratch_with_state_home()
    try:
        os.symlink(os.path.join(scratch_path, 'gone'), os.path.join(toshy_state, 'runtime'))
        output_text = _run_gate('nix-install, dangling', installer.run_nix_install_sequence,
                                scratch_path, {'XDG_STATE_HOME': state_home})
        _check('nix-install, dangling', output_text, 'has no usable')
    finally:
        shutil.rmtree(scratch_path, ignore_errors=True)
    return True


def test_nix_install_env_refusal():
    """nix-install with TOSHY_RUNTIME_DIR set elsewhere and no link: the refusal names both."""
    scratch_path, state_home, toshy_state = _scratch_with_state_home()
    try:
        env_runtime = os.fsdecode(os.fsencode(scratch_path) + b'/other-\xfe-runtime')
        output_text = _run_gate('nix-install, env', installer.run_nix_install_sequence,
                                scratch_path, {'XDG_STATE_HOME': state_home,
                                               'TOSHY_RUNTIME_DIR': env_runtime})
        _check('nix-install, env', output_text, 'TOSHY_RUNTIME_DIR is set')
        assert '\\udcfe' in output_text, f'nix-install, env: {output_text!r}'
    finally:
        shutil.rmtree(scratch_path, ignore_errors=True)
    return True


def test_message_path_plain():
    """A path that encodes is shown as it is, in single quotes, non-ASCII letters included."""
    saved_stdout = sys.stdout
    try:
        sys.stdout = _strict_stream()
        shown_text = installer.message_path('/home/zoë/.local/state/toshy/runtime')
    finally:
        sys.stdout = saved_stdout
    assert shown_text == "'/home/zoë/.local/state/toshy/runtime'", shown_text
    return True


def main():
    test_fns = [
        test_user_files_no_link,
        test_user_files_dangling_link,
        test_install_refusal,
        test_nix_install_no_link,
        test_nix_install_dangling_link,
        test_nix_install_env_refusal,
        test_message_path_plain,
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
