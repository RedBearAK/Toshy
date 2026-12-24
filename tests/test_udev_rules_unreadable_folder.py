#!/usr/bin/env python3
"""
tests/test_udev_rules_unreadable_folder.py

Checks install_udev_rules() in 'setup_toshy.py' when the user may not read the udev rules
folder or the rules file. antiX 26.1 ships '/etc/udev/rules.d' as 'drwx------ root root':
the user cannot even see whether the file is there, so the check before the write and the
check after it read the file through the privilege command instead. A file that cannot be
read even so is never taken as "the content is right". The privileged check is a 'cmp'
of the wanted content (on stdin) with the file, so a notice the privilege command prints on
stdout (a first-use lecture, say) cannot make the right file look wrong.

The rules folder is a scratch folder (the installer's 'udev_rules_dir' points there). A
locked folder is mode 000, so the installer's own open() really fails with "permission
denied". The privilege command is a stand-in 'sudo' first on PATH: it records its
arguments, opens the locked folder or file for the length of one call (as root would see
it), runs its own 'true', 'tee', 'cmp' and 'udevadm', and locks them again. 'tee' can be
told to fail, to write other content, or to write nothing, and the stand-in can print a
notice on stdout before each command, as some privilege commands do. Each case asserts the outcome,
the messages and the privileged calls in order.

'setup_toshy.py' is imported as a module, the same way 'test_group_file_route.py' does it
(its install sequence runs only under "__main__"); the environment, print(), sys.path and
sys.prefix are put back right after the import.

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
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-udev-rules-test-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix
shutil.rmtree(_import_runtime_dir, ignore_errors=True)

RULES_NAME = '70-toshy-keymapper-input.rules'
SETFACL_PATH = '/usr/bin/setfacl'
RIGHT_CONTENT = (
    'SUBSYSTEM=="input", GROUP="input", MODE="0660", TAG+="uaccess"\n'
    'KERNEL=="uinput", SUBSYSTEM=="misc", GROUP="input", MODE="0660", '
    f'TAG+="uaccess", RUN+="{SETFACL_PATH} -m g::rw /dev/uinput"\n'
)
# Three shapes of wrong: an older rule, the right rule without its last line, and bytes
# that are not even text.
WRONG_CONTENTS = [
    'KERNEL=="uinput", GROUP="input", MODE="0660"\n',
    RIGHT_CONTENT.split('\n')[0] + '\n',
    '\x00\x01 rules\n',
]

# The stand-in privilege command. "Root" here is: the locked paths are opened (mode 700
# for a folder, 600 for a file) for one call and locked again (mode 000) after it.
STANDIN_SUDO = r'''#!{python}
import os, sys, json
config = json.load(open({config!r}))
args = sys.argv[1:]
with open(config['log'], 'a') as log_file:
    log_file.write(json.dumps(args) + '\n')
if args[:1] == ['-n']:
    args = args[1:]
if config['notice']:
    sys.stdout.write('Notice: the administrator has been told about this command.\n')
    sys.stdout.flush()
locked = [path for path in config['locked'] if os.path.lexists(path)]
for path in locked:
    os.chmod(path, 0o700 if os.path.isdir(path) else 0o600)
status = 0
try:
    if args == ['true']:
        pass
    elif args[:1] == ['tee'] and len(args) == 2:
        data = sys.stdin.buffer.read()
        mode = config['tee_mode']
        if mode == 'fail':
            sys.stderr.write('tee: ' + args[1] + ': Read-only file system\n')
            status = 1
        elif mode != 'vanish':
            with open(args[1], 'wb') as target:
                target.write(data if mode == 'normal' else b'KERNEL=="uinput"\n')
            sys.stdout.buffer.write(data)
    elif args[:2] == ['cmp', '-'] and len(args) == 3:
        wanted = sys.stdin.buffer.read()
        try:
            with open(args[2], 'rb') as source:
                found = source.read()
        except OSError as os_err:
            sys.stderr.write('cmp: ' + args[2] + ': ' + os_err.strerror + '\n')
            status = 2
        else:
            if found != wanted:
                sys.stdout.write('- ' + args[2] + ' differ: byte 1, line 1\n')
                status = 1
    elif args[:1] == ['udevadm']:
        pass
    else:
        sys.stderr.write('stand-in sudo: unexpected command\n')
        status = 98
finally:
    for path in reversed(locked):
        if os.path.lexists(path):
            os.chmod(path, 0o000)
sys.exit(status)
'''

NOPASS = ['-n', 'true']


class _ShutilWithSetfacl:
    """The installer's 'shutil', with 'setfacl' found at a fixed path whatever the host has,
    so the expected rules text does not depend on the machine the tests run on."""
    def which(self, name, *args, **kwargs):
        if name == 'setfacl':
            return SETFACL_PATH
        return shutil.which(name, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(shutil, name)


def _raise_exit(code):
    raise SystemExit(code)


class _Scene:
    """A scratch rules folder, the stand-in 'sudo' ahead on PATH, and the installer's
    globals pointed at them for one call of install_udev_rules()."""
    def __init__(self, file_content=None, lock_folder=False, lock_file=False,
                    tee_mode='normal', notice=False):
        self.scratch = tempfile.mkdtemp(prefix='toshy-udev-rules-test-')
        self.rules_dir = os.path.join(self.scratch, 'rules.d')
        self.rules_path = os.path.join(self.rules_dir, RULES_NAME)
        self.bin_dir = os.path.join(self.scratch, 'bin')
        self.log_path = os.path.join(self.scratch, 'sudo-calls.log')
        os.makedirs(self.rules_dir)
        os.makedirs(self.bin_dir)
        # An unrelated rules file the installer must leave alone.
        self.other_path = os.path.join(self.rules_dir, '60-other-device.rules')
        with open(self.other_path, 'w') as other_file:
            other_file.write('# another package\n')
        if file_content is not None:
            with open(self.rules_path, 'w') as rules_file:
                rules_file.write(file_content)
        locked = []
        if lock_folder:
            locked.append(self.rules_dir)
        if lock_file:
            locked.append(self.rules_path)
        config_path = os.path.join(self.scratch, 'config.json')
        with open(config_path, 'w') as config_file:
            json.dump({'log': self.log_path, 'locked': locked, 'tee_mode': tee_mode,
                        'notice': notice}, config_file)
        sudo_path = os.path.join(self.bin_dir, 'sudo')
        with open(sudo_path, 'w') as sudo_file:
            sudo_file.write(STANDIN_SUDO.format(python=sys.executable, config=config_path))
        os.chmod(sudo_path, 0o755)
        open(self.log_path, 'w').close()
        # Lock the file first, then the folder above it.
        for path in reversed(locked):
            os.chmod(path, 0o000)
        self.locked = locked
        self.messages = []
        self.exit_code = None

    def run(self):
        def record(prefix):
            return lambda *args, **kwargs: self.messages.append(
                prefix + ' '.join(str(arg) for arg in args))
        values = dict(
            udev_rules_dir=self.rules_dir, shutil=_ShutilWithSetfacl(),
            cnfg=types.SimpleNamespace(priv_elev_cmd='sudo', unprivileged_user=False,
                                        separator='-' * 20),
            print=record(''), error=record('ERR: '), warn=record('WARN: '),
            safe_shutdown=_raise_exit,
            enable_prompt_for_reboot=lambda reason_word: self.messages.append(
                f'(reboot prompt: {reason_word})'))
        saved = {name: getattr(installer, name, None) for name in values}
        saved_path = os.environ.get('PATH', os.defpath)
        os.environ['PATH'] = self.bin_dir + os.pathsep + saved_path
        try:
            for name, value in values.items():
                setattr(installer, name, value)
            installer.install_udev_rules()
        except SystemExit as exit_err:
            self.exit_code = exit_err.code
        finally:
            os.environ['PATH'] = saved_path
            for name, value in saved.items():
                setattr(installer, name, value)
        return self

    def calls(self):
        """The privileged calls in order, the scratch folder written as '<rules>'."""
        with open(self.log_path) as log_file:
            lines = [json.loads(line) for line in log_file if line.strip()]
        return [[word.replace(self.rules_dir, '<rules>') for word in call] for call in lines]

    def content(self):
        """The rules file as it stands (opened for the read), or None when missing."""
        for path in self.locked:
            os.chmod(path, 0o700 if os.path.isdir(path) else 0o600)
        try:
            with open(self.rules_path) as rules_file:
                return rules_file.read()
        except FileNotFoundError:
            return None
        finally:
            for path in reversed(self.locked):
                os.chmod(path, 0o000)

    def other_untouched(self):
        for path in self.locked:
            os.chmod(path, 0o700 if os.path.isdir(path) else 0o600)
        try:
            with open(self.other_path) as other_file:
                return other_file.read() == '# another package\n'
        finally:
            for path in reversed(self.locked):
                os.chmod(path, 0o000)

    def close(self):
        for path in self.locked:
            if os.path.lexists(path):
                os.chmod(path, 0o700 if os.path.isdir(path) else 0o600)
        shutil.rmtree(self.scratch)


TEE = ['tee', f'<rules>/{RULES_NAME}']
CMP = ['cmp', '-', f'<rules>/{RULES_NAME}']
RELOAD = [NOPASS, ['udevadm', 'control', '--reload-rules'], ['udevadm', 'trigger']]
INSTALLED_MSG = 'Toshy "udev" rules file successfully installed.'
IN_PLACE_MSG = 'Correct "udev" rules already in place.'
FAILED_MSG = 'ERR: Toshy "udev" rules file install failed.'
TEE_FAILED_MSG = 'ERR: ERROR: Problem while installing "udev" rules file for keymapper.\n'
RELOADED_MSG = 'Reloaded the "udev" rules successfully.'


def _skip_if_root():
    """Mode 000 does not stop root, so the locked cases mean nothing when run as root."""
    if os.geteuid() == 0:
        import pytest
        pytest.skip('a mode 000 folder does not lock out root')


def _check(scene, expected_calls, expected_content, expected_exit, wanted_msgs,
            unwanted_msgs=()):
    try:
        scene.run()
        calls = scene.calls()
        assert calls == expected_calls, f'privileged calls: {calls}'
        assert scene.exit_code == expected_exit, f'exit: {scene.exit_code}, {scene.messages}'
        content = scene.content()
        assert content == expected_content, f'content: {content!r}'
        for message in wanted_msgs:
            assert message in scene.messages, f'missing {message!r} in {scene.messages}'
        for message in unwanted_msgs:
            assert message not in scene.messages, f'unexpected {message!r}'
        assert scene.other_untouched(), 'the unrelated rules file changed'
        for path in scene.locked:
            mode = os.stat(path).st_mode & 0o777
            assert mode == 0, f'{path!r} left with mode {oct(mode)}'
    finally:
        scene.close()
    return True


# ---- The folder the user can read: behaviour and privileged calls as before the fix ----

def test_readable_folder_no_file():
    return _check(_Scene(), [NOPASS, TEE] + RELOAD, RIGHT_CONTENT, None,
                    [INSTALLED_MSG, RELOADED_MSG], [FAILED_MSG])


def test_readable_folder_right_file():
    return _check(_Scene(file_content=RIGHT_CONTENT), [], RIGHT_CONTENT, None,
                    [IN_PLACE_MSG], [INSTALLED_MSG])


def test_readable_folder_wrong_files():
    for wrong in WRONG_CONTENTS:
        _check(_Scene(file_content=wrong), [NOPASS, TEE] + RELOAD, RIGHT_CONTENT, None,
                [INSTALLED_MSG, RELOADED_MSG], [IN_PLACE_MSG, FAILED_MSG])
    return True


# ---- The folder only root may search (antiX 26.1): read through the privilege command ----

def test_locked_folder_no_file():
    _skip_if_root()
    return _check(_Scene(lock_folder=True),
                    [NOPASS, CMP, NOPASS, TEE, NOPASS, CMP] + RELOAD, RIGHT_CONTENT, None,
                    [INSTALLED_MSG, RELOADED_MSG], [FAILED_MSG])


def test_locked_folder_right_file():
    _skip_if_root()
    return _check(_Scene(file_content=RIGHT_CONTENT, lock_folder=True),
                    [NOPASS, CMP], RIGHT_CONTENT, None, [IN_PLACE_MSG], [INSTALLED_MSG])


def test_locked_folder_wrong_files():
    _skip_if_root()
    for wrong in WRONG_CONTENTS:
        _check(_Scene(file_content=wrong, lock_folder=True),
                [NOPASS, CMP, NOPASS, TEE, NOPASS, CMP] + RELOAD, RIGHT_CONTENT, None,
                [INSTALLED_MSG, RELOADED_MSG], [IN_PLACE_MSG, FAILED_MSG])
    return True


def test_locked_file_in_readable_folder():
    """A rules file only root may read, in a folder the user may search."""
    _skip_if_root()
    _check(_Scene(file_content=RIGHT_CONTENT, lock_file=True),
            [NOPASS, CMP], RIGHT_CONTENT, None, [IN_PLACE_MSG], [INSTALLED_MSG])
    return _check(_Scene(file_content=WRONG_CONTENTS[1], lock_file=True),
                    [NOPASS, CMP, NOPASS, TEE, NOPASS, CMP] + RELOAD, RIGHT_CONTENT, None,
                    [INSTALLED_MSG, RELOADED_MSG], [IN_PLACE_MSG, FAILED_MSG])


# ---- A notice on stdout from the privilege command does not change the answer ----

def test_notice_with_right_file_locked_folder():
    """The right file stays as it is: the notice is not taken for part of its content."""
    _skip_if_root()
    return _check(_Scene(file_content=RIGHT_CONTENT, lock_folder=True, notice=True),
                    [NOPASS, CMP], RIGHT_CONTENT, None, [IN_PLACE_MSG],
                    [INSTALLED_MSG, FAILED_MSG])


def test_notice_with_wrong_file_locked_folder():
    _skip_if_root()
    return _check(_Scene(file_content=WRONG_CONTENTS[0], lock_folder=True, notice=True),
                    [NOPASS, CMP, NOPASS, TEE, NOPASS, CMP] + RELOAD, RIGHT_CONTENT, None,
                    [INSTALLED_MSG, RELOADED_MSG], [IN_PLACE_MSG, FAILED_MSG])


# ---- A write that fails still ends in the existing errors ----

def test_tee_fails_readable_folder():
    return _check(_Scene(file_content=WRONG_CONTENTS[0], tee_mode='fail'),
                    [NOPASS, TEE], WRONG_CONTENTS[0], 1,
                    [TEE_FAILED_MSG, 'ERR: ERROR: Toshy install failed.'], [INSTALLED_MSG])


def test_tee_fails_locked_folder():
    _skip_if_root()
    return _check(_Scene(lock_folder=True, tee_mode='fail'),
                    [NOPASS, CMP, NOPASS, TEE], None, 1,
                    [TEE_FAILED_MSG, 'ERR: ERROR: Toshy install failed.'], [INSTALLED_MSG])


def test_other_content_after_write_readable_folder():
    return _check(_Scene(tee_mode='other'), [NOPASS, TEE], 'KERNEL=="uinput"\n', 1,
                    [FAILED_MSG], [INSTALLED_MSG, RELOADED_MSG])


def test_other_content_after_write_locked_folder():
    _skip_if_root()
    return _check(_Scene(file_content=WRONG_CONTENTS[2], lock_folder=True, tee_mode='other'),
                    [NOPASS, CMP, NOPASS, TEE, NOPASS, CMP], 'KERNEL=="uinput"\n', 1,
                    [FAILED_MSG], [INSTALLED_MSG, RELOADED_MSG])


def test_nothing_written_locked_folder():
    """'tee' says it worked but no file is there: the read-back fails and that is a
    failed install, never "the content is right"."""
    _skip_if_root()
    scene = _Scene(lock_folder=True, tee_mode='vanish')
    rules_path = scene.rules_path
    _check(scene, [NOPASS, CMP, NOPASS, TEE, NOPASS, CMP], None, 1,
            [FAILED_MSG], [INSTALLED_MSG, RELOADED_MSG])
    read_back = [message for message in scene.messages if message.startswith(
                    f"ERR: Could not read '{rules_path}' back with 'sudo':")]
    assert len(read_back) == 1, f'read-back message: {scene.messages}'
    assert 'No such file or directory' in read_back[0], read_back[0]
    return True


def main() -> int:
    test_fns = [
        test_readable_folder_no_file,
        test_readable_folder_right_file,
        test_readable_folder_wrong_files,
        test_locked_folder_no_file,
        test_locked_folder_right_file,
        test_locked_folder_wrong_files,
        test_locked_file_in_readable_folder,
        test_notice_with_right_file_locked_folder,
        test_notice_with_wrong_file_locked_folder,
        test_tee_fails_readable_folder,
        test_tee_fails_locked_folder,
        test_other_content_after_write_readable_folder,
        test_other_content_after_write_locked_folder,
        test_nothing_written_locked_folder,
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
