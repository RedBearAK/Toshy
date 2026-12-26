#!/usr/bin/env python3
"""
tests/test_config_folder_link.py

Checks what 'setup_toshy.py' does when the Toshy config folder '~/.config/toshy', or the
config file 'toshy_config.py' in it, is a symbolic link (as a dotfiles manager such as Home
Manager, stow or chezmoi makes them).

The folder gate: "install", "install-user-files" and "nix-install" each refuse, before the
admin question, the elevation, the backup or any write, when the folder's place holds a
symbolic link (to a writable folder, to a read-only folder, or dangling) or a plain file. Each
refusal case builds a scratch home, lists everything in the scratch folder (link targets
included, with file contents and modes) before and after the run, and asserts the two
listings are equal, the message names the path, and none of the stubbed steps that come
after the gate (admin question, elevation, backup, install) ran. A real folder and an absent
folder pass the gate: the run reaches the first stubbed step after it.

The linked config file: backup_toshy_config() and install_toshy_files() run on a scratch
home (the installer's own folder replaced by a small stand-in with a default config) with
'toshy_config.py' as a link to a writable file (relative target, as stow makes it), a link
to a read-only file in a read-only folder (absolute target, as Home Manager makes it), a
dangling link, and a regular file. The cases assert the notice after the backup and in the
closing lines, that the link's target is unchanged byte for byte, that the new config is a
regular file holding the marked customizations of the linked file, and that the backup holds
the content (or, for the dangling link, the link itself).

The closing notice: the reboot and no-reboot closing lines of "install" and "nix-install"
(finish_install_with_reboot_check()) and the end of "install-user-files" run with the heavy
steps replaced, and each must show the notice right after the shell files reminder. A source
check asserts the same pairing at every call of show_rc_files_reminder() in the installer,
so closing lines added later are held to it too.

The installer is imported through 'test_runtime_link_state.py'; the
cases put printing error() and warn() in place while they run.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261225'

import ast
import io
import os
import sys
import stat
import shutil
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import TESTS_DIR, make_shipped_dir     # noqa: E402
sys.path.insert(0, TESTS_DIR)
import test_runtime_link_state as link_cases
from tests.installer_names import whole_installer     # noqa: E402

installer = whole_installer(link_cases.installer)


class _Reached(Exception):
    """Raised by a stubbed step that comes after the gate, to stop the run there."""


# Steps that come after the folder gate in the three commands; none may run when it refuses.
STEPS_AFTER_GATE = ('ask_admin_capability', 'elevate_privileges', 'dot_Xmodmap_warning',
                    'ask_is_distro_updated', 'ask_user_files_questions',
                    'ask_barebones_question_early', 'backup_toshy_config',
                    'install_toshy_files', 'install_user_files_steps')

SEQUENCES = {
    'install':              lambda: installer.run_install_sequence,
    'install-user-files':   lambda: installer.run_user_files_sequence,
    'nix-install':          lambda: installer.run_nix_install_sequence,
}


def _listing(root_path):
    """Everything under root_path, not following links: (relative path, kind, mode, content)
    with the link target for a link and the bytes for a file."""
    entries = []
    for dir_path, dir_names, file_names in os.walk(root_path):
        for entry_name in sorted(dir_names + file_names):
            entry_path = os.path.join(dir_path, entry_name)
            entry_stat = os.lstat(entry_path)
            rel_path = os.path.relpath(entry_path, root_path)
            if stat.S_ISLNK(entry_stat.st_mode):
                entries.append((rel_path, 'link', None, os.readlink(entry_path)))
            elif stat.S_ISDIR(entry_stat.st_mode):
                entries.append((rel_path, 'dir', stat.S_IMODE(entry_stat.st_mode), None))
            else:
                with open(entry_path, 'rb') as entry_file:
                    entries.append((rel_path, 'file', stat.S_IMODE(entry_stat.st_mode),
                                    entry_file.read()))
    return sorted(entries)


def _make_writable(root_path):
    """Give the owner write access to every folder under root_path, so it can be removed."""
    for dir_path, dir_names, file_names in os.walk(root_path):
        for entry_name in dir_names:
            entry_path = os.path.join(dir_path, entry_name)
            if not os.path.islink(entry_path):
                os.chmod(entry_path, 0o755)
    os.chmod(root_path, 0o755)


class _Scratch:
    """A scratch folder with a home in it; removed (read-only folders made writable) at exit."""

    def __enter__(self):
        self.path = tempfile.mkdtemp(prefix='toshy-cfg-link-test-')
        self.home = os.path.join(self.path, 'home')
        self.config_dir = os.path.join(self.home, '.config')
        self.toshy_dir = os.path.join(self.config_dir, 'toshy')
        os.makedirs(self.config_dir)
        return self

    def __exit__(self, *exc_info):
        _make_writable(self.path)
        shutil.rmtree(self.path, ignore_errors=True)
        return False


def _make_runtime(scratch, command_name):
    """A runtime folder with an executable 'bin/python', and the environment values the
    command needs to pass its runtime gates: TOSHY_RUNTIME_DIR for "install-user-files",
    the Home Manager link at the default place for "nix-install", nothing for "install"."""
    if command_name == 'install':
        return {}
    runtime_dir = os.path.join(scratch.path, 'store', 'runtime-env')
    link_cases._make_python(runtime_dir)
    if command_name == 'install-user-files':
        return {'TOSHY_RUNTIME_DIR': runtime_dir}
    link_path = os.path.join(scratch.home, '.local', 'state', 'toshy', 'runtime')
    os.makedirs(os.path.dirname(link_path))
    os.symlink(runtime_dir, link_path)
    return {}


def _run_command(command_name, scratch, env_values, distro_id='fedora'):
    """Run the command's sequence on the scratch home with every step after the gate
    stubbed to record its name and stop the run. Returns (output text, steps reached,
    exited): exited is True when the run ended in SystemExit."""
    saved_environ = dict(os.environ)
    saved_streams = (sys.stdout, sys.stderr)
    stubbed_names = ('home_dir', 'error', 'warn', 'get_environment_info', 'env_ctx',
                     *STEPS_AFTER_GATE)
    saved_attrs = {attr_name: getattr(installer, attr_name) for attr_name in stubbed_names}
    if not hasattr(installer, 'cnfg'):
        installer.cnfg = installer.InstallerSettings()
    saved_cnfg = installer.cnfg
    out_stream = io.StringIO()
    steps_reached = []
    exited = False
    try:
        installer.home_dir = scratch.home
        installer.cnfg = installer.InstallerSettings()
        installer.cnfg.priv_elev_cmd = None
        installer.cnfg.toshy_dir_path = scratch.toshy_dir
        installer.cnfg.prep_only = False
        installer.cnfg.command_name = command_name
        installer.cnfg.nix_install = command_name == 'nix-install'
        installer.error = lambda *args, **kwargs: print('(EE)', *args)
        installer.warn = lambda *args, **kwargs: print('(WW)', *args)
        def stand_in_environment_info():
            installer.env_ctx = installer.env_ctx.replace(DISTRO_ID=distro_id)
        installer.get_environment_info = stand_in_environment_info
        for step_name in STEPS_AFTER_GATE:
            def stand_in_step(*args, step_name=step_name, **kwargs):
                steps_reached.append(step_name)
                raise _Reached(step_name)
            setattr(installer, step_name, stand_in_step)
        for env_name in ('XDG_STATE_HOME', 'TOSHY_RUNTIME_DIR'):
            os.environ.pop(env_name, None)
        os.environ.update(env_values)
        sys.stdout = out_stream
        sys.stderr = out_stream
        try:
            SEQUENCES[command_name]()(installer.cnfg)
        except SystemExit:
            exited = True
        except _Reached:
            pass
    finally:
        sys.stdout, sys.stderr = saved_streams
        os.environ.clear()
        os.environ.update(saved_environ)
        for attr_name, attr_value in saved_attrs.items():
            setattr(installer, attr_name, attr_value)
        installer.cnfg = saved_cnfg
    return out_stream.getvalue(), steps_reached, exited


# Folder builders: build_fn(scratch) puts something at the config folder's place and
# returns the text the refusal must hold besides the folder's path.

def _build_link_to_writable_folder(scratch):
    target_dir = os.path.join(scratch.path, 'dotfiles', 'toshy')
    os.makedirs(target_dir)
    with open(os.path.join(target_dir, 'toshy_config.py'), 'w') as cfg_file:
        cfg_file.write('###  SLICE_MARK_START: user_apps  ###\nmine = 1\n'
                       '###  SLICE_MARK_END: user_apps  ###\n')
    with open(os.path.join(target_dir, 'toshy_user_preferences.sqlite'), 'wb') as db_file:
        db_file.write(b'SQLite format 3\x00 not really')
    os.symlink(target_dir, scratch.toshy_dir)
    return f'to {installer.message_path(target_dir)}.'


def _build_link_to_read_only_folder(scratch):
    """Relative target, as stow makes it, into a read-only folder with a read-only file."""
    target_dir = os.path.join(scratch.path, 'nix-store', 'q8w-home-manager-files', 'toshy')
    os.makedirs(target_dir)
    cfg_path = os.path.join(target_dir, 'toshy_config.py')
    with open(cfg_path, 'w') as cfg_file:
        cfg_file.write('# managed\n###  SLICE_MARK_START: env_overrides  ###\n'
                       "OVERRIDE_DISTRO_ID = 'fedora'\n###  SLICE_MARK_END: env_overrides  ###\n")
    os.chmod(cfg_path, 0o444)
    os.chmod(target_dir, 0o555)
    relative_target = os.path.relpath(target_dir, scratch.config_dir)
    os.symlink(relative_target, scratch.toshy_dir)
    return f'to {installer.message_path(relative_target)}.'


def _build_dangling_link(scratch):
    gone_target = os.path.join(scratch.path, 'gone', 'toshy cfg')
    os.symlink(gone_target, scratch.toshy_dir)
    return f'to {installer.message_path(gone_target)}, which does not exist.'


def _build_plain_file(scratch):
    with open(scratch.toshy_dir, 'w') as plain_file:
        plain_file.write('not a folder\n')
    return 'is not a folder.'


REFUSAL_BUILDERS = {
    'link to a writable folder':    _build_link_to_writable_folder,
    'link to a read-only folder':   _build_link_to_read_only_folder,
    'dangling link':                _build_dangling_link,
    'plain file':                   _build_plain_file,
}


def _check_refusal(command_name, case_name):
    with _Scratch() as scratch:
        env_values = _make_runtime(scratch, command_name)
        detail_text = REFUSAL_BUILDERS[case_name](scratch)
        before = _listing(scratch.path)
        output_text, steps_reached, exited = _run_command(command_name, scratch, env_values)
        after = _listing(scratch.path)
        label = f'{command_name}, {case_name}'
        assert exited, f'{label}: no exit; steps {steps_reached!r}; output {output_text!r}'
        assert steps_reached == [], f'{label}: steps ran before the refusal: {steps_reached!r}'
        assert installer.message_path(scratch.toshy_dir) in output_text, (
            f'{label}: path not named: {output_text!r}')
        assert detail_text in output_text, f'{label}: no {detail_text!r} in {output_text!r}'
        assert 'Nothing was changed.' in output_text, f'{label}: {output_text!r}'
        assert 'cannot install through a link or over a file' in output_text, (
            f'{label}: {output_text!r}')
        assert before == after, f'{label}: the scratch folder changed'
    return True


def _check_pass(command_name, make_folder):
    """A real folder (with a config file and a slice folder in it) or nothing: the gate
    passes and the run reaches the first stubbed step after it."""
    expected_step = {'install': 'ask_admin_capability',
                     'install-user-files': 'dot_Xmodmap_warning',
                     'nix-install': 'dot_Xmodmap_warning'}[command_name]
    with _Scratch() as scratch:
        env_values = _make_runtime(scratch, command_name)
        if make_folder:
            os.makedirs(os.path.join(scratch.toshy_dir, 'default-toshy-config'))
            with open(os.path.join(scratch.toshy_dir, 'toshy_config.py'), 'w') as cfg_file:
                cfg_file.write('# real folder\n')
        output_text, steps_reached, exited = _run_command(command_name, scratch, env_values)
        label = f"{command_name}, {'real folder' if make_folder else 'no folder'}"
        assert not exited, f'{label}: exited: {output_text!r}'
        assert steps_reached == [expected_step], f'{label}: steps {steps_reached!r}'
        assert 'symbolic link' not in output_text, f'{label}: {output_text!r}'
    return True


def test_install_refuses_link_to_writable_folder():
    return _check_refusal('install', 'link to a writable folder')


def test_install_refuses_link_to_read_only_folder():
    return _check_refusal('install', 'link to a read-only folder')


def test_install_refuses_dangling_link():
    return _check_refusal('install', 'dangling link')


def test_install_refuses_plain_file():
    return _check_refusal('install', 'plain file')


def test_user_files_refuses_link_to_writable_folder():
    return _check_refusal('install-user-files', 'link to a writable folder')


def test_user_files_refuses_link_to_read_only_folder():
    return _check_refusal('install-user-files', 'link to a read-only folder')


def test_user_files_refuses_dangling_link():
    return _check_refusal('install-user-files', 'dangling link')


def test_user_files_refuses_plain_file():
    return _check_refusal('install-user-files', 'plain file')


def test_nix_install_refuses_link_to_writable_folder():
    return _check_refusal('nix-install', 'link to a writable folder')


def test_nix_install_refuses_link_to_read_only_folder():
    return _check_refusal('nix-install', 'link to a read-only folder')


def test_nix_install_refuses_dangling_link():
    return _check_refusal('nix-install', 'dangling link')


def test_nix_install_refuses_plain_file():
    return _check_refusal('nix-install', 'plain file')


def test_real_folder_passes():
    for command_name in SEQUENCES:
        _check_pass(command_name, make_folder=True)
    return True


def test_absent_folder_passes():
    for command_name in SEQUENCES:
        _check_pass(command_name, make_folder=False)
    return True


def test_install_on_nixos_gets_nixos_guidance_first():
    """"install" on NixOS with a linked folder: the NixOS guidance, as the runtime link gate
    gives it, not the folder refusal; still nothing ran or changed."""
    with _Scratch() as scratch:
        _build_link_to_writable_folder(scratch)
        before = _listing(scratch.path)
        output_text, steps_reached, exited = _run_command('install', scratch, {},
                                                          distro_id='nixos')
        assert exited and steps_reached == [], (steps_reached, output_text)
        assert 'cannot work on NixOS' in output_text, output_text
        assert 'symbolic link' not in output_text, output_text
        assert _listing(scratch.path) == before
    return True


def test_folder_state_kinds():
    with _Scratch() as scratch:
        assert installer.config_folder_state(scratch.toshy_dir) == ('absent', None)
        os.mkdir(scratch.toshy_dir)
        assert installer.config_folder_state(scratch.toshy_dir) == ('folder', None)
        os.rmdir(scratch.toshy_dir)
        os.symlink('elsewhere/toshy', scratch.toshy_dir)
        assert installer.config_folder_state(scratch.toshy_dir) == ('link', 'elsewhere/toshy')
        os.unlink(scratch.toshy_dir)
        os.mkfifo(scratch.toshy_dir)
        assert installer.config_folder_state(scratch.toshy_dir) == ('other', None)
    return True


# The linked config file.

DEFAULT_CONFIG_TEXT = (
    '# default config, new version\n'
    '###  SLICE_MARK_START: env_overrides  ###\n'
    '# OVERRIDE_DISTRO_ID = None\n'
    '###  SLICE_MARK_END: env_overrides  ###\n'
    'keymap_defaults = True\n'
    '###  SLICE_MARK_START: user_apps  ###\n'
    '###  SLICE_MARK_END: user_apps  ###\n'
    '###  SLICE_MARK_START: user_custom_modmaps  ###\n'
    '###  SLICE_MARK_END: user_custom_modmaps  ###\n'
)


def _linked_config_text(variant_word, extra_slice_line):
    """An old config whose slices differ per case: one with a word of the case, one with a
    line of the case's own shape, and a slice the new config has no place for."""
    return (
        '# old config\n'
        '###  SLICE_MARK_START: env_overrides  ###\n'
        f"OVERRIDE_DISTRO_ID = '{variant_word}'\n"
        '###  SLICE_MARK_END: env_overrides  ###\n'
        '###  SLICE_MARK_START: user_apps  ###\n'
        f'{extra_slice_line}\n'
        '###  SLICE_MARK_END: user_apps  ###\n'
        '###  SLICE_MARK_START: retired_slice  ###\n'
        'gone_with_the_old_version = 3\n'
        '###  SLICE_MARK_END: retired_slice  ###\n'
    )


def _make_source_dir(scratch):
    """A stand-in for the installer's own folder: what install_toshy_files() copies."""
    source_dir = os.path.join(scratch.path, 'toshy-source')
    shipped_dir = make_shipped_dir(source_dir)
    os.makedirs(os.path.join(shipped_dir, 'default-toshy-config'))
    for cfg_name in ('toshy_config.py', 'toshy_config_barebones.py'):
        with open(os.path.join(shipped_dir, 'default-toshy-config', cfg_name), 'w') as cfg_file:
            cfg_file.write(DEFAULT_CONFIG_TEXT)
    with open(os.path.join(shipped_dir, 'toshy_tray.py'), 'w') as tray_file:
        tray_file.write('# tray\n')
    return source_dir


def _run_backup_and_install(scratch):
    """backup_toshy_config() then install_toshy_files() on the scratch home, then the
    closing reminder. Returns the output text."""
    saved_streams = (sys.stdout, sys.stderr)
    saved_attrs = {attr_name: getattr(installer, attr_name)
                   for attr_name in ('home_dir', 'error', 'warn', 'this_file_dir',
                                     '_installer_tmp_dir')}
    if not hasattr(installer, 'cnfg'):
        installer.cnfg = installer.InstallerSettings()
    saved_cnfg = installer.cnfg
    out_stream = io.StringIO()
    tmp_dir = os.path.join(scratch.path, 'installer-tmp')
    os.makedirs(tmp_dir)
    try:
        installer.home_dir = scratch.home
        installer.this_file_dir = _make_source_dir(scratch)
        installer._installer_tmp_dir = tmp_dir
        installer.cnfg = installer.InstallerSettings()
        installer.cnfg.toshy_dir_path = scratch.toshy_dir
        installer.cnfg.db_file_path = os.path.join(scratch.toshy_dir, installer.cnfg.db_file_name)
        installer.error = lambda *args, **kwargs: print('(EE)', *args)
        installer.warn = lambda *args, **kwargs: print('(WW)', *args)
        sys.stdout = out_stream
        sys.stderr = out_stream
        installer.backup_toshy_config()
        installer.install_toshy_files()
        print('CLOSING')
        installer.show_linked_cfg_file_reminder('##')
    finally:
        sys.stdout, sys.stderr = saved_streams
        for attr_name, attr_value in saved_attrs.items():
            setattr(installer, attr_name, attr_value)
        installer.cnfg = saved_cnfg
    return out_stream.getvalue()


def _only_backup_dir(scratch):
    backups_dir = os.path.join(scratch.config_dir, 'toshy_config_backups')
    backup_names = os.listdir(backups_dir)
    assert len(backup_names) == 1, backup_names
    return os.path.join(backups_dir, backup_names[0])


def _check_new_config_is_regular(scratch, label):
    new_cfg_path = os.path.join(scratch.toshy_dir, 'toshy_config.py')
    assert not os.path.islink(new_cfg_path), f'{label}: new config is a link'
    assert stat.S_ISREG(os.lstat(new_cfg_path).st_mode), f'{label}: new config not a file'
    with open(new_cfg_path, encoding='utf-8') as cfg_file:
        return cfg_file.read()


def _check_linked_file_case(label, place_target):
    """place_target(scratch, text) writes the old config somewhere outside the folder and
    returns (target as the link holds it, absolute target path). The folder holds the link
    and one other file."""
    variant_words = {'writable': 'arch', 'read-only': 'öpensuse-tumbleweed'}
    extra_lines = {'writable': "user_term_apps = ['ghostty', 'wezterm', 'kitty', 'ghostty']",
                   'read-only': '    pass  # indented, irregular'}
    with _Scratch() as scratch:
        old_text = _linked_config_text(variant_words[label], extra_lines[label])
        os.makedirs(scratch.toshy_dir)
        with open(os.path.join(scratch.toshy_dir, 'notes.txt'), 'w') as notes_file:
            notes_file.write(f'{label} notes\n')
        link_target, target_path = place_target(scratch, old_text)
        os.symlink(link_target, os.path.join(scratch.toshy_dir, 'toshy_config.py'))
        with open(target_path, 'rb') as target_file:
            target_before = target_file.read()
        target_mode_before = stat.S_IMODE(os.stat(target_path).st_mode)

        output_text = _run_backup_and_install(scratch)
        backup_part, closing_part = output_text.split('CLOSING', 1)

        with open(target_path, 'rb') as target_file:
            assert target_file.read() == target_before, f'{label}: target changed'
        assert stat.S_IMODE(os.stat(target_path).st_mode) == target_mode_before
        new_text = _check_new_config_is_regular(scratch, label)
        assert f"OVERRIDE_DISTRO_ID = '{variant_words[label]}'" in new_text, new_text
        assert extra_lines[label] in new_text, new_text
        assert 'keymap_defaults = True' in new_text, new_text
        assert 'gone_with_the_old_version' not in new_text, new_text

        backup_cfg = os.path.join(_only_backup_dir(scratch), 'toshy_config.py')
        assert not os.path.islink(backup_cfg), f'{label}: backup holds a link'
        with open(backup_cfg, 'rb') as backup_file:
            assert backup_file.read() == target_before, f'{label}: backup content differs'

        target_text = installer.message_path(link_target)
        cfg_text = installer.message_path(os.path.join(scratch.toshy_dir, 'toshy_config.py'))
        assert f'(WW) The config file {cfg_text} is a symbolic link to' in backup_part, backup_part
        assert f'(WW)     {target_text}.' in backup_part, backup_part
        assert 'Its content was read and is kept in the backup.' in backup_part, backup_part
        assert 'Home Manager may refuse' in backup_part, backup_part
        assert ("##  >>  ALERT: The config file 'toshy_config.py' was a symbolic link to"
                in closing_part), closing_part
        assert f'##  >>      {target_text}.' in closing_part, closing_part
        assert 'with the marked\n##  >>  customizations carried over as usual' in closing_part, (
            closing_part)
        assert "did not change the\n##  >>  link's target." in closing_part, closing_part
        assert 'Home Manager may refuse to replace that file' in closing_part, closing_part
    return True


def _place_writable_relative(scratch, old_text):
    """A writable file, linked with a relative target as stow links it."""
    target_path = os.path.join(scratch.path, 'dotfiles', 'toshy', '.config', 'toshy',
                               'toshy_config.py')
    os.makedirs(os.path.dirname(target_path))
    with open(target_path, 'w', encoding='utf-8') as target_file:
        target_file.write(old_text)
    return os.path.relpath(target_path, scratch.toshy_dir), target_path


def _place_read_only_absolute(scratch, old_text):
    """A read-only file in a read-only folder, linked with an absolute target as Home Manager
    links into the store."""
    store_dir = os.path.join(scratch.path, 'store', '7xk2-home-manager-files', 'toshy')
    os.makedirs(store_dir)
    target_path = os.path.join(store_dir, 'toshy_config.py')
    with open(target_path, 'w', encoding='utf-8') as target_file:
        target_file.write(old_text)
    os.chmod(target_path, 0o444)
    os.chmod(store_dir, 0o555)
    return target_path, target_path


def test_linked_config_writable_file():
    return _check_linked_file_case('writable', _place_writable_relative)


def test_linked_config_read_only_file():
    return _check_linked_file_case('read-only', _place_read_only_absolute)


def test_linked_config_dangling():
    """A dangling link: no crash, the backup keeps the link, the new config is the default
    one, and the notice says the target did not exist instead of claiming a carry-over."""
    with _Scratch() as scratch:
        os.makedirs(scratch.toshy_dir)
        gone_target = os.path.join(scratch.path, 'store', 'gone-generation', 'toshy_config.py')
        os.symlink(gone_target, os.path.join(scratch.toshy_dir, 'toshy_config.py'))
        output_text = _run_backup_and_install(scratch)
        backup_part, closing_part = output_text.split('CLOSING', 1)

        new_text = _check_new_config_is_regular(scratch, 'dangling')
        assert new_text == DEFAULT_CONFIG_TEXT, new_text
        backup_cfg = os.path.join(_only_backup_dir(scratch), 'toshy_config.py')
        assert os.path.islink(backup_cfg) and os.readlink(backup_cfg) == gone_target
        assert not os.path.lexists(os.path.dirname(gone_target))

        target_text = installer.message_path(gone_target)
        assert f'(WW)     {target_text}.' in backup_part, backup_part
        assert 'That target does not exist, so there are no customizations to carry' in (
            backup_part), backup_part
        assert 'Failed to copy' not in output_text, output_text
        assert f'##  >>      {target_text}.' in closing_part, closing_part
        assert 'That target did not exist, so no customizations were carried over.' in (
            closing_part), closing_part
        assert 'carried over as usual' not in output_text, output_text
    return True


def test_regular_config_file_no_notice():
    with _Scratch() as scratch:
        os.makedirs(scratch.toshy_dir)
        with open(os.path.join(scratch.toshy_dir, 'toshy_config.py'), 'w') as cfg_file:
            cfg_file.write(_linked_config_text('debian', 'user_term_apps = []'))
        output_text = _run_backup_and_install(scratch)
        new_text = _check_new_config_is_regular(scratch, 'regular')
        assert "OVERRIDE_DISTRO_ID = 'debian'" in new_text, new_text
        assert 'symbolic link' not in output_text, output_text
        assert output_text.split('CLOSING', 1)[1].strip() == '', output_text
    return True


# The closing notice at the places that print the closing lines: the reboot and no-reboot
# branches of finish_install_with_reboot_check() (shared by "install" and "nix-install") and
# the end of run_user_files_sequence().

CLOSING_LINK_TARGET = '/nix/store/5hq-home-manager-files/toshy/toshy_config.py'
RC_REMINDER_MARK = 'RC FILES REMINDER STAND-IN'


def _run_closing(closing_fn, scratch, stand_ins, env_values=None):
    """Run closing_fn(installer.cnfg) on the scratch home with the installer attributes in
    stand_ins replaced, the settings saying the config file was a link that was read, and
    show_rc_files_reminder() printing a marker line. Returns (output text, exit code or
    None)."""
    saved_environ = dict(os.environ)
    saved_streams = (sys.stdout, sys.stderr)

    def stand_in_shutdown(exit_code):
        raise SystemExit(exit_code)
    all_stand_ins = {
        'home_dir':                 scratch.home,
        'error':                    lambda *args, **kwargs: print('(EE)', *args),
        'warn':                     lambda *args, **kwargs: print('(WW)', *args),
        'safe_shutdown':            stand_in_shutdown,
        'show_rc_files_reminder':   lambda lb: print(f'{lb}  {RC_REMINDER_MARK}'),
        'env_ctx':                  installer.env_ctx.replace(DESKTOP_ENV='xfce',
                                                                SESSION_TYPE='x11'),
        **stand_ins,
    }
    saved_attrs = {attr_name: getattr(installer, attr_name) for attr_name in all_stand_ins}
    if not hasattr(installer, 'cnfg'):
        installer.cnfg = installer.InstallerSettings()
    saved_cnfg = installer.cnfg
    out_stream = io.StringIO()
    exit_code = None
    try:
        for attr_name, attr_value in all_stand_ins.items():
            setattr(installer, attr_name, attr_value)
        installer.cnfg = installer.InstallerSettings()
        installer.cnfg.priv_elev_cmd = None
        installer.cnfg.toshy_dir_path = scratch.toshy_dir
        installer.cnfg.autostart_tray_icon = False
        installer.cnfg.remind_extensions = False
        installer.cnfg.linked_cfg_state = 'read'
        installer.cnfg.linked_cfg_target = CLOSING_LINK_TARGET
        installer.cnfg.carried_cfg_names = ['user_apps', 'env_overrides']
        for env_name in ('XDG_STATE_HOME', 'TOSHY_RUNTIME_DIR'):
            os.environ.pop(env_name, None)
        os.environ.update(env_values or {})
        sys.stdout = out_stream
        sys.stderr = out_stream
        try:
            closing_fn(installer.cnfg)
        except SystemExit as exit_err:
            exit_code = exit_err.code
    finally:
        sys.stdout, sys.stderr = saved_streams
        os.environ.clear()
        os.environ.update(saved_environ)
        for attr_name, attr_value in saved_attrs.items():
            setattr(installer, attr_name, attr_value)
        installer.cnfg = saved_cnfg
    return out_stream.getvalue(), exit_code


def _check_closing_notice(label, output_text):
    """The linked config notice is in the closing lines, right after the shell files
    reminder and before the closing separator."""
    out_lines = output_text.splitlines()
    rc_indexes = [line_index for line_index, out_line in enumerate(out_lines)
                    if RC_REMINDER_MARK in out_line]
    alert_indexes = [line_index for line_index, out_line in enumerate(out_lines)
                        if "ALERT: The config file 'toshy_config.py' was a symbolic link to"
                        in out_line]
    assert len(rc_indexes) == 1, f'{label}: shell files reminder {rc_indexes!r}: {output_text!r}'
    assert len(alert_indexes) == 1, f'{label}: no single notice: {output_text!r}'
    assert alert_indexes[0] == rc_indexes[0] + 1, f'{label}: notice misplaced: {output_text!r}'
    assert installer.message_path(CLOSING_LINK_TARGET) in out_lines[alert_indexes[0] + 1], (
        f'{label}: target not named: {output_text!r}')
    separator_indexes = [line_index for line_index, out_line in enumerate(out_lines)
                            if out_line == installer.InstallerSettings().separator]
    assert any(line_index > alert_indexes[0] for line_index in separator_indexes), (
        f'{label}: no closing separator after the notice: {output_text!r}')


def _check_install_closing(needs_reboot):
    label = f"install closing, {'reboot' if needs_reboot else 'no reboot'}"
    stand_ins = {
        'reboot_marker_present':        lambda: needs_reboot,
        'systemd_services_in_use':      lambda: False,
        'create_reboot_marker':         lambda: None,
        'remove_reboot_marker':         lambda: None,
        'show_reboot_prompt':           lambda: print('REBOOT PROMPT STAND-IN'),
        'polo_helper_needs_relogin':    lambda: False,
    }
    with _Scratch() as scratch:
        output_text, exit_code = _run_closing(
            lambda settings: installer.finish_install_with_reboot_check(), scratch, stand_ins)
    assert exit_code is None, f'{label}: exited {exit_code!r}: {output_text!r}'
    assert ('REBOOT PROMPT STAND-IN' in output_text) == needs_reboot, f'{label}: {output_text!r}'
    _check_closing_notice(label, output_text)
    return True


def test_install_closing_notice_with_reboot():
    return _check_install_closing(needs_reboot=True)


def test_install_closing_notice_without_reboot():
    return _check_install_closing(needs_reboot=False)


def test_user_files_closing_notice():
    """The whole "install-user-files" sequence on a scratch home with a real config folder
    and a runtime from TOSHY_RUNTIME_DIR; the questions and install steps are stand-ins."""
    steps_run = []
    stand_ins = {
        'dot_Xmodmap_warning':          lambda: steps_run.append('dot_Xmodmap_warning'),
        'get_environment_info':         lambda: steps_run.append('get_environment_info'),
        'ask_user_files_questions':     lambda: steps_run.append('ask_user_files_questions'),
        'install_user_files_steps':     lambda: steps_run.append('install_user_files_steps'),
        'warn_if_missing_input_group':  lambda: False,
    }
    with _Scratch() as scratch:
        os.makedirs(scratch.toshy_dir)
        env_values = _make_runtime(scratch, 'install-user-files')
        output_text, exit_code = _run_closing(installer.run_user_files_sequence, scratch,
                                                stand_ins, env_values)
    label = 'user-files closing'
    assert exit_code == 0, f'{label}: exit code {exit_code!r}: {output_text!r}'
    assert steps_run == ['get_environment_info', 'dot_Xmodmap_warning',
                         'ask_user_files_questions', 'install_user_files_steps'], steps_run
    assert 'Toshy user-files setup complete.' in output_text, output_text
    _check_closing_notice(label, output_text)
    return True


def _called_name(statement):
    """The name called by a statement that is a bare call of a plain name, else None."""
    if (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call)
            and isinstance(statement.value.func, ast.Name)):
        return statement.value.func.id
    return None


def test_every_closing_site_shows_the_notice():
    """A fence for closing lines added later: in 'setup_toshy.py', every call of
    show_rc_files_reminder() is followed at once by show_linked_cfg_file_reminder() with the
    same argument, and the notice is not called anywhere else."""
    with open(installer.__file__, encoding='utf-8') as source_file:
        source_tree = ast.parse(source_file.read())
    rc_sites = []
    paired_sites = []
    notice_calls = 0
    for node in ast.walk(source_tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == 'show_linked_cfg_file_reminder'):
            notice_calls += 1
        for field_name in ('body', 'orelse', 'finalbody'):
            statements = getattr(node, field_name, None)
            if not isinstance(statements, list):
                continue
            for statement_index, statement in enumerate(statements):
                if _called_name(statement) != 'show_rc_files_reminder':
                    continue
                rc_sites.append(statement.lineno)
                next_statement = (statements[statement_index + 1]
                                    if statement_index + 1 < len(statements) else None)
                if (next_statement is not None
                        and _called_name(next_statement) == 'show_linked_cfg_file_reminder'
                        and [ast.dump(arg) for arg in next_statement.value.args]
                        == [ast.dump(arg) for arg in statement.value.args]):
                    paired_sites.append(statement.lineno)
    assert len(rc_sites) >= 3, f'fewer closing sites than expected: lines {rc_sites!r}'
    unpaired = sorted(set(rc_sites) - set(paired_sites))
    assert unpaired == [], f'no linked config notice right after the reminder at lines {unpaired!r}'
    assert notice_calls == len(rc_sites), (
        f'{notice_calls} notice calls for {len(rc_sites)} closing sites')
    return True


def main() -> int:
    test_fns = [
        test_install_refuses_link_to_writable_folder,
        test_install_refuses_link_to_read_only_folder,
        test_install_refuses_dangling_link,
        test_install_refuses_plain_file,
        test_user_files_refuses_link_to_writable_folder,
        test_user_files_refuses_link_to_read_only_folder,
        test_user_files_refuses_dangling_link,
        test_user_files_refuses_plain_file,
        test_nix_install_refuses_link_to_writable_folder,
        test_nix_install_refuses_link_to_read_only_folder,
        test_nix_install_refuses_dangling_link,
        test_nix_install_refuses_plain_file,
        test_real_folder_passes,
        test_absent_folder_passes,
        test_install_on_nixos_gets_nixos_guidance_first,
        test_folder_state_kinds,
        test_linked_config_writable_file,
        test_linked_config_read_only_file,
        test_linked_config_dangling,
        test_regular_config_file_no_notice,
        test_install_closing_notice_with_reboot,
        test_install_closing_notice_without_reboot,
        test_user_files_closing_notice,
        test_every_closing_site_shows_the_notice,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
        except KeyboardInterrupt:
            raise
        except SystemExit as exit_err:
            print(f'FAIL {test_fn.__name__}: ended in SystemExit with exit code {exit_err.code!r}')
            results_lst.append(False)
        except BaseException as test_exc:
            print(f'FAIL {test_fn.__name__}: raised {type(test_exc).__name__}: {test_exc}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
