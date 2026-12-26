#!/usr/bin/env python3
"""
tests/test_standard_reinstall.py

Checks 'scripts/bin/toshy-reinstall.sh': the question that offers a standard and a custom way,
and '--standard' and '--custom', which choose without it. The standard way gives the setup script the
same arguments and branch as the usual answers to the questions of 'scripts/bootstrap.sh', which
the custom way asks, and leaves the setup script's own questions to the terminal. Also where the
standard way refuses and what each refusal advises, Ctrl+C at the question, during the download and
at the password prompt on NixOS, and '--help' and unknown arguments of both scripts.

The scripts run as copies in a scratch folder, in which '/etc/os-release' and the system flake
name scratch files, with HOME in that folder and stand-ins for curl, wget, sudo, nix and
nixos-rebuild first on PATH. The stand-in 'curl' records the URL and copies a tarball that holds
a stand-in 'setup_toshy.py', which records its arguments and reads one answer. Answers and
Ctrl+C come through a pseudo-terminal, the controlling terminal of a session of its own.
Nothing is downloaded or installed.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261225'

import os
import pty
import sys
import time
import fcntl
import shutil
import select
import tarfile
import termios
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR, make_program_dir     # noqa: E402

REINSTALL_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-reinstall.sh')
BOOTSTRAP_PATH = os.path.join(REPO_DIR, 'scripts', 'bootstrap.sh')

STANDARD_TEXT = 'Reinstalling Toshy: the main branch, no install options.'
QUESTION = "Type 'standard' or 'custom' to reinstall"
BOOTSTRAP_QUESTIONS = ('run admin commands', 'Options (or Enter', 'Continue? [Y/e/q]',
                        'Branch [1-3')
CANCEL_TEXT = 'Toshy reinstall canceled.'
USUAL_ANSWERS = 'y\n\n\n\n'
MAIN_URL = 'https://codeload.github.com/RedBearAK/toshy/tar.gz/main'


def _write_file(file_path, file_text, mode=0o644):
    os.makedirs(os.path.dirname(file_path), exist_ok=True)
    with open(file_path, 'w', encoding='utf-8') as out_file:
        out_file.write(file_text)
    os.chmod(file_path, mode)


class Scene:
    """A scratch home with a Toshy install, the script copies and the stand-ins."""

    def __init__(self, os_id='fedora', version_id='43'):
        self.path = tempfile.mkdtemp(prefix='toshy-standard-reinstall-')
        self.home = os.path.join(self.path, 'home')
        self.config_dir = os.path.join(self.home, '.config', 'toshy')
        self.config_file = os.path.join(self.config_dir, 'toshy_config.py')
        self.bootstrap = os.path.join(make_program_dir(self.config_dir), 'scripts', 'bootstrap.sh')
        self.reinstall = os.path.join(self.path, 'toshy-reinstall-copy.sh')
        self.loose_bootstrap = os.path.join(self.path, 'bootstrap-copy.sh')
        self.call_log = os.path.join(self.path, 'calls.log')
        self.stand_in_bin = os.path.join(self.path, 'stand-in-bin')
        os_release = os.path.join(self.path, 'etc', 'os-release')
        flake = os.path.join(self.path, 'etc', 'nixos', 'flake.nix')
        _write_file(os_release, f'NAME=Something\nID="{os_id}"\nVERSION_ID="{version_id}"\n')
        _write_file(flake, '{ inputs.toshy.url = "github:RedBearAK/toshy/main"; }\n')
        _write_file(self.config_file, '# the config of the existing install\n')
        for source, copies in ((REINSTALL_PATH, (self.reinstall,)),
                                (BOOTSTRAP_PATH, (self.bootstrap, self.loose_bootstrap))):
            with open(source, 'r', encoding='utf-8') as script_file:
                script_text = script_file.read()
            assert '/etc/os-release' in script_text, source
            script_text = script_text.replace('/etc/os-release', os_release)
            script_text = script_text.replace('/etc/nixos/flake.nix', flake)
            for script_copy in copies:
                _write_file(script_copy, script_text, 0o755)
        setup_path = os.path.join(self.path, 'toshy-main', 'setup_toshy.py')
        _write_file(setup_path, '#!/bin/sh\n'
                                f'echo "setup $*" >> \'{self.call_log}\'\n'
                                'read -r reply\n'
                                f'echo "answer $reply" >> \'{self.call_log}\'\n', 0o755)
        tarball = os.path.join(self.path, 'source.tar.gz')
        with tarfile.open(tarball, 'w:gz') as tar_file:
            tar_file.add(os.path.dirname(setup_path), arcname='toshy-main')
        # The bootstrap calls: curl -fL ... -o <dest> <url>
        _write_file(os.path.join(self.stand_in_bin, 'curl'),
                    '#!/bin/sh\n'
                    'while [ $# -gt 1 ]; do\n'
                    '    if [ "$1" = "-o" ]; then dest="$2"; shift; fi\n'
                    '    shift\n'
                    'done\n'
                    f'echo "curl $1" >> \'{self.call_log}\'\n'
                    f'cp \'{tarball}\' "$dest"\n', 0o755)
        for tool_name in ('wget', 'sudo', 'nix', 'nixos-rebuild'):
            _write_file(os.path.join(self.stand_in_bin, tool_name),
                        f'#!/bin/sh\necho "{tool_name} $*" >> \'{self.call_log}\'\nexit 1\n', 0o755)

    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        shutil.rmtree(self.path, ignore_errors=True)

    def run(self, script, *args, answers='', terminal=True, interrupt_at=None,
            in_deleted_folder=False):
        """Run a script copy. Returns (exit status, output). With 'interrupt_at', Ctrl+C is
        typed once that text is in the output. 'in_deleted_folder': as from a terminal whose folder
        was replaced."""
        start_folder = os.path.join(self.path, 'start-folder')
        os.makedirs(start_folder, exist_ok=True)

        def prepare_child():
            if terminal:
                fcntl.ioctl(0, termios.TIOCSCTTY, 0)
            if in_deleted_folder:
                os.rmdir(start_folder)

        shell = 'bash' if script == self.reinstall else '/bin/sh'
        env = {'PATH': f'{self.stand_in_bin}:/usr/bin:/bin', 'HOME': self.home,
                'USER': 'deckhand', 'LC_ALL': 'C', 'TERM': 'dumb'}
        master_fd, slave_fd = pty.openpty()
        read_fd, write_fd = os.pipe()
        output, exit_limit = b'', time.monotonic() + 60
        try:
            os.write(master_fd, answers.encode())
            process = subprocess.Popen(
                [shell, script, *args], stdin=slave_fd if terminal else subprocess.DEVNULL,
                stdout=write_fd, stderr=write_fd, env=env, cwd=start_folder, start_new_session=True,
                preexec_fn=prepare_child)
            os.close(write_fd)
            write_fd = None
            try:
                while True:
                    assert time.monotonic() < exit_limit, ('no end in time', output)
                    if not select.select([read_fd], [], [], 0.2)[0]:
                        continue
                    chunk = os.read(read_fd, 65536)
                    if not chunk:
                        break
                    output += chunk
                    if interrupt_at is not None and interrupt_at.encode() in output:
                        interrupt_at = None
                        time.sleep(0.3)     # until the program behind the text waits
                        os.write(master_fd, b'\x03')
                status = process.wait(timeout=10)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        finally:
            for open_fd in (read_fd, write_fd, slave_fd, master_fd):
                if open_fd is not None:
                    os.close(open_fd)
        assert interrupt_at is None, ('the text to interrupt at never came', output)
        return status, output.decode('utf-8', 'replace')

    def calls(self):
        """The recorded calls since the last look, one string each."""
        if not os.path.exists(self.call_log):
            return []
        with open(self.call_log, 'r', encoding='utf-8') as log_file:
            calls_lst = [' '.join(call.split()) for call in log_file.read().splitlines()]
        os.remove(self.call_log)
        return calls_lst


def _write_venv_python(scene, exit_status):
    """A stand-in venv python that ends its module check with 'exit_status'."""
    _write_file(os.path.join(scene.config_dir, '.venv', 'bin', 'python'),
                f'#!/bin/sh\nexit {exit_status}\n', 0o755)


def test_all_ways_lead_to_the_same_install():
    """Standard and custom, chosen by the question or by the option: same download and setup
    arguments, and the last answer typed reaches the setup script each time."""
    for args, choice, is_standard in (((), 'standard\n', True), ((), 'Standard\n', True), (('--standard',), '', True),
                                    ((), ' custom \n', False), (('--custom',), '', False)):
        with Scene() as scene:
            answers = choice + ('' if is_standard else USUAL_ANSWERS) + 'reply\n'
            status, output = scene.run(scene.reinstall, *args, answers=answers)
            assert status == 0, (args, choice, output)
            assert scene.calls() == [f'curl {MAIN_URL}', 'setup install --admin-capable yes',
                                        'answer reply'], (args, choice, output)
            assert (QUESTION in output) == (not args), output
            assert (STANDARD_TEXT in output) == is_standard, output
            for question in BOOTSTRAP_QUESTIONS:
                assert (question in output) == (not is_standard), (question, output)
    return True


def test_other_branch_with_custom():
    with Scene() as scene:
        status, output = scene.run(scene.reinstall, answers='custom\ny\n--skip-native\n\n2\nreply\n')
        assert status == 0, output
        assert scene.calls() == [f"curl {MAIN_URL.replace('/main', '/dev_beta')}",
                                    'setup install --skip-native --admin-capable yes',
                                    'answer reply'], output
    return True


def test_terminal_in_a_deleted_folder():
    """As after an install, for a terminal that was in Toshy's folder: one line of bash's own, then
    an explanation, and no further complaint from what the script starts."""
    for args, answers in (((), 'standard\nreply\n'), (('--custom',), USUAL_ANSWERS + 'reply\n'),
                            (('--standard',), 'reply\n')):
        with Scene() as scene:
            status, output = scene.run(scene.reinstall, *args, answers=answers, in_deleted_folder=True)
            assert status == 0, (args, output)
            assert scene.calls()[-1] == 'answer reply', (args, output)
            assert output.count('has been deleted or replaced') == 1, (args, output)
            assert 'getcwd' not in output.split('has been deleted or replaced')[1], (args, output)
    with Scene() as scene:
        status, output = scene.run(scene.reinstall, answers='standard\nreply\n')
        assert 'deleted or replaced' not in output and 'getcwd' not in output, output
    return True


def test_words_that_are_no_option_are_asked_again():
    """A 'y' at the options prompt went to the setup script, which stopped after the download."""
    for typed, option in (('y\nnone\n\n', ''), ('Y\n  --skip-native\n', '--skip-native '),
                            ('--skip-native\ne\nyes\n--fancy-pants\n', '--fancy-pants ')):
        with Scene() as scene:
            status, output = scene.run(scene.reinstall, answers=f'custom\ny\n{typed}\n\nreply\n')
            assert status == 0, (typed, output)
            assert 'is not an option' in output, (typed, output)
            assert scene.calls() == [f'curl {MAIN_URL}', f'setup install {option}--admin-capable yes',
                                        'answer reply'], (typed, output)
    return True


def test_other_answers_cancel():
    with Scene() as scene:
        # The last one is Ctrl+D, the end of the input
        for answers in ('\n', 'n\n', 'y\n', 'q\n', 'c\n', 'standard custom\n', '\x04'):
            status, output = scene.run(scene.reinstall, answers=answers)
            assert status == 0, (answers, status, output)
            assert f'{CANCEL_TEXT} Nothing was changed.' in output, (answers, output)
            assert output.count(QUESTION) == 1 and scene.calls() == [], (answers, output)
    return True


def test_refusals_advise():
    """Each reason stops the standard way before anything happens, with advice of its own. A missing
    install is found before the question."""
    def no_folder(scene):
        shutil.rmtree(scene.config_dir)

    def no_bootstrap(scene):
        os.remove(scene.bootstrap)

    def no_config_file(scene):
        os.remove(scene.config_file)

    def linked_folder(scene):
        moved_dir = os.path.join(scene.home, 'dotfiles-toshy')
        os.rename(scene.config_dir, moved_dir)
        os.symlink(moved_dir, scene.config_dir)

    def without_dbus(scene):
        _write_venv_python(scene, 3)

    custom_advice = 'toshy-reinstall --custom'
    wiki_advice = 'How-to-install-Toshy-with-a-single-command'
    for change, reason, advice in (
            (no_folder, 'There is no Toshy install', wiki_advice),
            (no_bootstrap, 'There is no Toshy install', wiki_advice),
            (no_config_file, "has no 'toshy_config.py'", custom_advice),
            (linked_folder, 'is a symbolic link', 'real folder in its place'),
            (without_dbus, "installed with '--no-dbus-python'", custom_advice)):
        with Scene() as scene:
            change(scene)
            for args in ((), ('--standard',)):
                status, output = scene.run(scene.reinstall, *args, answers='standard\n')
                assert status == 1, (reason, status, output)
                assert reason in output and advice in output, (reason, output)
                assert (custom_advice in output) == (advice == custom_advice), output
                assert 'Nothing was changed.' in output, output
                assert STANDARD_TEXT not in output, (reason, output)
                assert (QUESTION in output) == (not args and advice != wiki_advice), output
                assert scene.calls() == [], reason
            assert not os.path.exists(os.path.join(scene.home, 'Downloads')), reason
    return True


def test_input_that_is_no_terminal():
    with Scene() as scene:
        for args in ((), ('--standard',)):
            status, output = scene.run(scene.reinstall, *args, terminal=False)
            assert status == 1 and 'The input is not a terminal' in output, (status, output)
            assert "'toshy-reinstall' directly in a terminal" in output, output
            assert QUESTION not in output, output
            assert scene.calls() == [], output
    return True


def test_dbus_check_stops_only_that_install():
    """No stop for a python that is missing, fails or hangs, nor on CentOS 7, where the
    installer leaves the package out by itself; CentOS 8 has no such rule."""
    for exit_status in (0, 1, 127):
        with Scene() as scene:
            _write_venv_python(scene, exit_status)
            status, output = scene.run(scene.reinstall, '--standard', answers='reply\n')
            assert status == 0 and len(scene.calls()) == 3, (exit_status, output)
    for version_id, expected_status in (('7', 0), ('7.9', 0), ('8', 1), ('70', 1)):
        with Scene(os_id='centos', version_id=version_id) as scene:
            _write_venv_python(scene, 3)
            status, output = scene.run(scene.reinstall, '--standard', answers='reply\n')
            assert status == expected_status, (version_id, output)
    return True


def test_dbus_check_with_a_real_python():
    """The check's own code: 'dbus' missing counts only next to the keymapper, so a venv whose
    python lost all its packages (a new Python version) is no reason to stop."""
    for modules, expected_status in ((('xwaykeyz',), 1), (('xwaykeyz', 'dbus'), 0),
                                        (('unrelated',), 0), ((), 0)):
        with Scene() as scene:
            bin_dir = os.path.join(scene.config_dir, '.venv', 'bin')
            os.makedirs(bin_dir)
            real_python = os.path.realpath(sys.executable)
            os.symlink(real_python, os.path.join(bin_dir, 'python'))
            _write_file(os.path.join(scene.config_dir, '.venv', 'pyvenv.cfg'),
                        f'home = {os.path.dirname(real_python)}\n'
                        'include-system-site-packages = false\n')
            packages_dir = os.path.join(scene.config_dir, '.venv', 'lib',
                                        f'python{sys.version_info[0]}.{sys.version_info[1]}',
                                        'site-packages')
            os.makedirs(packages_dir)
            for module_name in modules:
                _write_file(os.path.join(packages_dir, module_name, '__init__.py'), '')
            # Not looked at: a module in the folder the command is run from
            _write_file(os.path.join(scene.path, 'dbus.py'), '')
            status, output = scene.run(scene.reinstall, '--standard', answers='reply\n')
            assert status == expected_status, (modules, status, output)
    return True


def test_python_that_hangs():
    """The check says what it waits for and gives up; Ctrl+C there stops the reinstall."""
    with Scene() as scene:
        _write_file(os.path.join(scene.config_dir, '.venv', 'bin', 'python'),
                    '#!/bin/sh\nexec sleep 30\n', 0o755)
        waiting_text = 'Waiting up to 4 seconds for'
        status, output = scene.run(scene.reinstall, '--standard', answers='reply\n')
        assert status == 0 and output.count(waiting_text) == 1, (status, output)
        assert len(scene.calls()) == 3, output

        status, output = scene.run(scene.reinstall, answers='standard\n', interrupt_at=waiting_text)
        assert status == 130 and CANCEL_TEXT in output, (status, output)
        assert STANDARD_TEXT not in output and scene.calls() == [], output
    return True


def test_linked_config_file_is_an_install():
    """A config file kept elsewhere by a dotfiles manager, also with its target gone (the
    installer handles and reports both)."""
    with Scene() as scene:
        os.remove(scene.config_file)
        os.symlink(os.path.join(scene.home, 'gone', 'toshy_config.py'), scene.config_file)
        status, output = scene.run(scene.reinstall, '--standard', answers='reply\n')
        assert status == 0 and 'setup install --admin-capable yes' in scene.calls(), output
    return True


def test_ctrl_c():
    """At the question nothing has happened; during the download the setup script never runs."""
    with Scene() as scene:
        status, output = scene.run(scene.reinstall, interrupt_at=QUESTION)
        assert status != 0 and 'Bootstrap Installer' not in output, (status, output)
        assert scene.calls() == [], output

        _write_file(os.path.join(scene.stand_in_bin, 'curl'),
                    f'#!/bin/sh\necho "curl" >> \'{scene.call_log}\'\n'
                    'echo "download runs"\nexec sleep 20\n', 0o755)
        status, output = scene.run(scene.reinstall, '--standard', interrupt_at='download runs')
        assert status != 0 and STANDARD_TEXT in output, (status, output)
        assert scene.calls() == ['curl'], output
    return True


def _write_nix_runtime(scene):
    _write_file(os.path.join(scene.home, '.local', 'state', 'toshy', 'runtime', 'bin', 'python'),
                '#!/bin/sh\nexit 1\n', 0o755)


def test_nixos():
    """One question, none with '--standard', a refusal of '--custom'. The stand-in sudo fails,
    which ends the run at its first use."""
    question = 'Refresh the flake-managed Toshy install?'
    with Scene(os_id='nixos') as scene:
        _write_nix_runtime(scene)
        status, output = scene.run(scene.reinstall, '--standard')
        assert status == 1 and question not in output, (status, output)
        assert 'This will update the pinned Toshy flake input' in output, output
        assert any(call.startswith('sudo nix') for call in scene.calls()), output

        status, output = scene.run(scene.reinstall, answers='n\n')
        assert status == 0 and question in output and scene.calls() == [], (status, output)

        status, output = scene.run(scene.reinstall, '--standard', terminal=False)
        assert status == 1 and 'The input is not a terminal' in output, (status, output)
        assert scene.calls() == [], output

        status, output = scene.run(scene.reinstall, '--custom', answers='y\n')
        assert status == 1 and "'--custom' does not apply on NixOS" in output, (status, output)
        assert question not in output and scene.calls() == [], output
    return True


def test_nixos_ctrl_c_at_the_password():
    """sudo ends with status 1 at Ctrl+C in its prompt (seen with sudo 1.9.17), as after any
    failure; the script must not go on to the second spelling of the update."""
    with Scene(os_id='nixos') as scene:
        _write_nix_runtime(scene)
        _write_file(os.path.join(scene.stand_in_bin, 'sudo'),
                    f'#!/bin/sh\necho "sudo $*" >> \'{scene.call_log}\'\n'
                    'trap "exit 1" INT\necho "password for deckhand:"\nread -r password\n', 0o755)
        status, output = scene.run(scene.reinstall, '--standard',
                                    interrupt_at='password for deckhand:')
        assert status == 130 and CANCEL_TEXT in output, (status, output)
        assert 'Retrying' not in output and len(scene.calls()) == 1, output
    return True


def test_nix_route_prints_its_steps():
    with Scene() as scene:
        runtime_link = os.path.join(scene.home, '.local', 'state', 'toshy', 'runtime')
        os.makedirs(os.path.dirname(runtime_link))
        os.symlink(os.path.join(scene.path, 'nowhere'), runtime_link)
        plain_run = scene.run(scene.reinstall, answers='y\n')
        plain_calls = scene.calls()
        assert plain_run[0] == 1 and 'Found a Toshy runtime link' in plain_run[1], plain_run
        for option in ('--standard', '--custom'):
            assert scene.run(scene.reinstall, option, answers='y\n') == plain_run, option
            assert scene.calls() == plain_calls, option
    return True


def test_help_and_wrong_arguments():
    with Scene() as scene:
        for script, options in ((scene.reinstall, ('--standard', '--custom')),
                                (scene.loose_bootstrap, ('--usual-answers',))):
            for help_args in (('--help',), ('-h',), (options[0], '--help')):
                status, output = scene.run(script, *help_args)
                assert status == 0 and 'Usage:' in output, output
                assert all(f'  {option} ' in output for option in options), output
            for wrong_args in (('--force',), (options[0], 'dev_beta'), ('--standard=yes',), ('',)):
                status, output = scene.run(script, *wrong_args, answers='y\n')
                assert status == 2 and 'Usage:' in output, (wrong_args, status, output)
                assert f"Unknown argument: '{wrong_args[-1]}'" in output, (wrong_args, output)
        for both_args in (('--standard', '--custom'), ('--custom', '--standard', '--standard')):
            status, output = scene.run(scene.reinstall, *both_args, answers='y\n')
            assert status == 2 and 'cannot be used together' in output, (status, output)
        assert scene.calls() == []
    return True


def main():
    tests = [
        test_all_ways_lead_to_the_same_install,
        test_other_branch_with_custom,
        test_terminal_in_a_deleted_folder,
        test_words_that_are_no_option_are_asked_again,
        test_other_answers_cancel,
        test_refusals_advise,
        test_input_that_is_no_terminal,
        test_dbus_check_stops_only_that_install,
        test_dbus_check_with_a_real_python,
        test_python_that_hangs,
        test_linked_config_file_is_an_install,
        test_ctrl_c,
        test_nixos,
        test_nixos_ctrl_c_at_the_password,
        test_nix_route_prints_its_steps,
        test_help_and_wrong_arguments,
    ]
    score = 0
    for test_func in tests:
        try:
            if test_func():
                score += 1
                print(f'PASS: {test_func.__name__}')
        except AssertionError as assert_err:
            print(f'FAIL: {test_func.__name__}: {assert_err}')
    print(f'{score}/{len(tests)} passed')
    return 0 if score == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
