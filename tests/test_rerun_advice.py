#!/usr/bin/env python3
"""
tests/test_rerun_advice.py

Checks the advice lines of 'setup_toshy.py' that tell the user to run a command again with the
options they gave: given_cli_options() collects them, given_options_text() renders them, and
nix_install_hint() and the "no" answer of "nix-install" print them.

Option values with spaces, quotes, ';', a leading dash, a newline, a TAB, an escape sequence,
'!' and bytes that are not valid UTF-8 (some followed by octal or hex digit characters) are
rendered, printed through output streams that
encode UTF-8 strictly, and the printed words are given to bash, dash and zsh (those
installed) to split as a pasted command line would be; the words that arrive must be the
options as the user gave them, each '--option=value', and the printed line must hold no
character that is not printable. The script's own path is printed the same way, checked with
a checkout path holding a byte that is not valid UTF-8, at a print site from before this
change and at the one it adds.

The installer is imported through 'test_runtime_link_state.py'; the
cases put a printing error() in place while they run.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261225'

import io
import os
import sys
import re
import shutil
import argparse
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import TESTS_DIR     # noqa: E402
sys.path.insert(0, TESTS_DIR)
import test_runtime_link_state as link_cases

installer = link_cases.installer

ODD_BYTE_VALUE = os.fsdecode(b'fed\xffora')
ODD_VALUES = ['two words', 'it\'s "quoted"', 'a;b', '-x', '$HOME`id`', ODD_BYTE_VALUE, 'Zoë',
              'a\nb', 'tab\there', 'esc\x1b[31mred', 'bang!x', '\u20ac' + os.fsdecode(b'\xfe'),
              'line end\n', '', '--', 'nl\n7seven', 'nl\n8eight', 'esc\x1bab12',
              os.fsdecode(b'\xfe') + 'cafe12', 'tab\t012']
ODD_CHECKOUT_PATH = os.fsdecode(b'/home/someone/src/t\xffoshy dir/setup_toshy.py')


def _strict_stream():
    return io.TextIOWrapper(io.BytesIO(), encoding='utf-8', errors='strict', write_through=True)


def _shell_split(shell_path, words_text):
    """The words a shell makes of words_text, as bytes."""
    run_result = subprocess.run(
        [shell_path, '-c', 'eval "set -- $1"; for word in "$@"; do printf "%s\\0" "$word"; done',
         'probe', words_text], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    assert run_result.returncode == 0, run_result.stderr
    return run_result.stdout.split(b'\0')[:-1]


def _shells():
    return [shell_path for shell_path in (shutil.which('bash'), shutil.which('dash'),
                                          shutil.which('zsh')) if shell_path]


class _Settings:
    """Sets cnfg's command and options, the output streams and error() for one case."""

    def __init__(self, command_name, given_options):
        self.command_name = command_name
        self.given_options = given_options
        self.out_stream = _strict_stream()

    def __enter__(self):
        if not hasattr(installer, 'cnfg'):
            installer.cnfg = installer.InstallerSettings()
        self.saved = (installer.cnfg, installer.error, sys.stdout, sys.stderr)
        installer.cnfg = installer.InstallerSettings()
        installer.cnfg.command_name = self.command_name
        installer.cnfg.given_options = self.given_options
        installer.cnfg.priv_elev_cmd = None
        installer.error = lambda *args, **kwargs: print('(EE)', *args)
        sys.stdout = self.out_stream
        sys.stderr = self.out_stream
        return self

    def __exit__(self, *exc_info):
        installer.cnfg, installer.error, sys.stdout, sys.stderr = self.saved
        return False

    def output(self):
        return self.out_stream.buffer.getvalue().decode('utf-8')


def test_given_cli_options():
    """Every option the installer carries, in its order; the bootstrap-only ones left out."""
    args = argparse.Namespace(override_distro='-x', barebones_config=True, skip_native=True,
                              no_dbus_python=False, dev_keymapper='a b', fancy_pants=True,
                              polo_window_info='on;off', admin_capable='y',
                              skip_update_check=True)
    assert installer.given_cli_options(args) == [
        ('--override-distro', '-x'), ('--barebones-config', None), ('--skip-native', None),
        ('--dev-keymapper', 'a b'), ('--fancy-pants', None), ('--polo-window-info', 'on;off'),
    ], installer.given_cli_options(args)
    args = argparse.Namespace(dev_keymapper=True)
    assert installer.given_cli_options(args) == [('--dev-keymapper', None)]
    return True


def test_options_paste_back_exactly():
    """Each odd value pastes back as the same word, as '--override-distro=value'."""
    for odd_value in ODD_VALUES:
        given_options = [('--override-distro', odd_value), ('--fancy-pants', None)]
        with _Settings('install', given_options) as settings:
            options_text = installer.given_options_text('install')
            print(f'    ./setup_toshy.py install{options_text}')
        printed_line = settings.output().strip()
        assert printed_line.startswith('./setup_toshy.py install '), printed_line
        assert printed_line.isprintable(), ascii(printed_line)
        # Every escape in a $'...' word is three-digit octal: FreeBSD sh (not run here) lets
        # \\x take in the hex digit characters that follow.
        for dollar_word in re.findall(r"\$'[^']*'", printed_line):
            assert re.fullmatch(r"\$'(?:[ -&(-\[\]-~]|\\[0-7]{3})*'", dollar_word), dollar_word
        expected_words = [b'./setup_toshy.py', b'install',
                          b'--override-distro=' + os.fsencode(odd_value), b'--fancy-pants']
        for shell_path in _shells():
            pasted_words = _shell_split(shell_path, printed_line)
            assert pasted_words == expected_words, (shell_path, odd_value, pasted_words)
    return True


def test_other_command_gets_shared_options_only():
    given_options = [('--override-distro', 'fedora'), ('--barebones-config', None),
                     ('--skip-native', None), ('--fancy-pants', None)]
    with _Settings('nix-install', given_options):
        assert installer.given_options_text('nix-install') == (
            ' --override-distro=fedora --barebones-config --skip-native --fancy-pants')
        assert installer.given_options_text('install-user-files') == (
            ' --barebones-config --fancy-pants')
    return True


def test_hint_states():
    """nix_install_hint() in each state, printed strictly, with the options carried."""
    scratch_path = tempfile.mkdtemp(prefix='toshy-rerun-advice-')
    saved_home, saved_environ = installer.home_dir, dict(os.environ)
    try:
        installer.home_dir = os.path.join(scratch_path, 'home')
        link_dir = os.path.join(installer.home_dir, '.local', 'state', 'toshy')
        os.makedirs(link_dir)
        link_path = os.path.join(link_dir, 'runtime')
        os.environ.pop('XDG_STATE_HOME', None)
        os.environ.pop('TOSHY_RUNTIME_DIR', None)
        given_options = [('--barebones-config', None), ('--polo-window-info', ODD_BYTE_VALUE)]
        state_outputs = {}
        for state_name in ('absent', 'broken', 'valid', 'valid, env elsewhere'):
            if state_name == 'broken':
                os.symlink(os.path.join(scratch_path, 'gone'), link_path)
            elif state_name == 'valid':
                os.unlink(link_path)
                link_cases._make_python(os.path.join(scratch_path, 'runtime'))
                os.symlink(os.path.join(scratch_path, 'runtime'), link_path)
            elif state_name == 'valid, env elsewhere':
                os.environ['TOSHY_RUNTIME_DIR'] = os.path.join(scratch_path, 'other')
            with _Settings('install-user-files', given_options) as settings:
                installer.nix_install_hint()
            state_outputs[state_name] = settings.output()
        assert 'No runtime link was found' in state_outputs['absent'], state_outputs['absent']
        assert 'leads to a usable' in state_outputs['broken'], state_outputs['broken']
        for state_name in ('valid', 'valid, env elsewhere'):
            hint_line = state_outputs[state_name].strip().splitlines()[-1].strip()
            assert ' nix-install --barebones-config' in hint_line, hint_line
            pasted_words = _shell_split(shutil.which('bash'), hint_line)
            assert b'--polo-window-info=' + os.fsencode(ODD_BYTE_VALUE) not in pasted_words, (
                'a non-shared option was carried into another command')
        assert state_outputs['valid, env elsewhere'].strip().splitlines()[-1].strip().startswith(
            'env -u TOSHY_RUNTIME_DIR '), state_outputs['valid, env elsewhere']
        return True
    finally:
        installer.home_dir = saved_home
        os.environ.clear()
        os.environ.update(saved_environ)
        shutil.rmtree(scratch_path, ignore_errors=True)


def test_nix_install_no_admin_message():
    """The "no" answer of nix-install: nothing changed, the install-user-files line with the
    shared options, printed strictly, and it exits."""
    given_options = [('--override-distro', ODD_BYTE_VALUE), ('--barebones-config', None),
                     ('--fancy-pants', None)]
    with _Settings('nix-install', given_options) as settings:
        installer.cnfg.nix_install = True
        installer.cnfg.admin_capable_answer = 'n'
        try:
            installer.ask_admin_capability()
            raise AssertionError('no exit after the "no" answer')
        except SystemExit as exit_err:
            assert exit_err.code == 1, exit_err.code
    output_text = settings.output()
    assert 'Nothing was' in output_text, output_text
    command_line = [line for line in output_text.splitlines() if 'install-user-files' in line][-1]
    pasted_words = _shell_split(shutil.which('bash'), command_line.strip())
    assert pasted_words[1:] == [b'install-user-files', b'--barebones-config', b'--fancy-pants'], (
        pasted_words)
    return True


def test_checkout_path_with_odd_byte():
    """The script's path, holding a byte that is not valid UTF-8, printed strictly at a print
    site from before this change (nix_install_hint()) and at the one this change adds (the
    "no" answer of nix-install), pastes back through bash as the same path."""
    saved_path = installer.this_file_path
    scratch_path = tempfile.mkdtemp(prefix='toshy-rerun-advice-')
    saved_home, saved_environ = installer.home_dir, dict(os.environ)
    try:
        installer.this_file_path = ODD_CHECKOUT_PATH
        installer.home_dir = os.path.join(scratch_path, 'home')
        os.environ.pop('XDG_STATE_HOME', None)
        os.environ.pop('TOSHY_RUNTIME_DIR', None)
        link_dir = os.path.join(installer.home_dir, '.local', 'state', 'toshy')
        os.makedirs(link_dir)
        link_cases._make_python(os.path.join(scratch_path, 'runtime'))
        os.symlink(os.path.join(scratch_path, 'runtime'), os.path.join(link_dir, 'runtime'))
        with _Settings('install-user-files', []) as settings:
            installer.nix_install_hint()
        hint_line = settings.output().strip().splitlines()[-1].strip()
        with _Settings('nix-install', []) as settings:
            installer.cnfg.nix_install = True
            installer.cnfg.admin_capable_answer = 'n'
            try:
                installer.ask_admin_capability()
            except SystemExit:
                pass
        no_admin_line = [line for line in settings.output().splitlines()
                         if 'install-user-files' in line][-1].strip()
        for printed_line, command_word in ((hint_line, b'nix-install'),
                                           (no_admin_line, b'install-user-files')):
            pasted_words = _shell_split(shutil.which('bash'), printed_line)
            assert pasted_words == [os.fsencode(ODD_CHECKOUT_PATH), command_word], pasted_words
        return True
    finally:
        installer.this_file_path = saved_path
        installer.home_dir = saved_home
        os.environ.clear()
        os.environ.update(saved_environ)
        shutil.rmtree(scratch_path, ignore_errors=True)


def test_more_print_sites_with_odd_path():
    """The other run-again lines with the script's path, holding a byte that is not valid
    UTF-8, printed strictly: the NixOS guidance of the distro check, the venv and no-runtime
    refusals of install-user-files, and nix-install on NixOS (the distro value it reads is
    stubbed). Each pastes back through bash with the path as one word."""
    saved_path, saved_dir = installer.this_file_path, installer.this_file_dir
    saved_env_info, saved_env_ctx = installer.get_environment_info, installer.env_ctx
    scratch_path = tempfile.mkdtemp(prefix='toshy-rerun-advice-')
    saved_home, saved_environ = installer.home_dir, dict(os.environ)
    odd_dir = os.path.dirname(ODD_CHECKOUT_PATH)
    try:
        installer.this_file_path = ODD_CHECKOUT_PATH
        installer.this_file_dir = odd_dir
        installer.home_dir = os.path.join(scratch_path, 'home')
        os.makedirs(installer.home_dir)
        for env_name in ('XDG_STATE_HOME', 'TOSHY_RUNTIME_DIR'):
            os.environ.pop(env_name, None)
        venv_toshy_dir = os.path.join(scratch_path, 'with-venv', 'toshy')
        os.makedirs(os.path.join(venv_toshy_dir, '.venv'))
        plain_toshy_dir = os.path.join(scratch_path, 'plain', 'toshy')
        os.makedirs(plain_toshy_dir)

        def nixos_environment_info():
            installer.env_ctx = installer.env_ctx.replace(DISTRO_ID='nixos')

        site_items = [
            ('NixOS guidance', 'install-user-files', None,
             lambda: installer.exit_with_nixos_guidance(), [b'install-user-files']),
            ('venv refusal', 'install-user-files', venv_toshy_dir,
             lambda: installer.run_user_files_sequence(installer.cnfg), [b'install']),
            ('no-runtime refusal', 'install-user-files', plain_toshy_dir,
             lambda: installer.run_user_files_sequence(installer.cnfg), [b'install']),
            ('nix-install on NixOS', 'nix-install', plain_toshy_dir,
             lambda: installer.run_nix_install_sequence(installer.cnfg), None),
        ]
        installer.get_environment_info = nixos_environment_info
        for site_name, command_name, toshy_dir, site_fn, expected_rest in site_items:
            with _Settings(command_name, []) as settings:
                if toshy_dir is not None:
                    installer.cnfg.toshy_dir_path = toshy_dir
                try:
                    site_fn()
                    raise AssertionError(f'{site_name}: no exit')
                except SystemExit:
                    pass
            output_text = settings.output()
            if expected_rest is None:
                command_line = [line for line in output_text.splitlines()
                                if line.strip().startswith('bash ')][-1].strip()
                pasted_words = _shell_split(shutil.which('bash'), command_line)
                assert pasted_words == [b'bash', os.fsencode(os.path.join(
                    odd_dir, 'nix', 'install-user-files.sh'))], (site_name, pasted_words)
                continue
            command_line = [line for line in output_text.splitlines()
                            if line.rstrip().endswith(' ' + expected_rest[0].decode())][-1]
            command_line = command_line.split('with:', 1)[-1].strip()
            pasted_words = _shell_split(shutil.which('bash'), command_line)
            assert pasted_words == [os.fsencode(ODD_CHECKOUT_PATH)] + expected_rest, (
                site_name, pasted_words)
        return True
    finally:
        installer.this_file_path, installer.this_file_dir = saved_path, saved_dir
        installer.get_environment_info, installer.env_ctx = saved_env_info, saved_env_ctx
        installer.home_dir = saved_home
        os.environ.clear()
        os.environ.update(saved_environ)
        shutil.rmtree(scratch_path, ignore_errors=True)


def main():
    test_fns = [
        test_given_cli_options,
        test_options_paste_back_exactly,
        test_other_command_gets_shared_options_only,
        test_hint_states,
        test_nix_install_no_admin_message,
        test_checkout_path_with_odd_byte,
        test_more_print_sites_with_odd_path,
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
