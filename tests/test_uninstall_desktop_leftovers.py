#!/usr/bin/env python3
"""
tests/test_uninstall_desktop_leftovers.py

Checks the uninstall's list of what it does not remove (print_uninstall_leftovers(), shown
after a Nix install and on SteamOS): the Home Manager item names 'flake.nix' for the Toshy
lines and 'home.nix' only for a line the user added; the udev rules file gets its own item
with the commands to remove it when it is still there (kept by the answer) and none when it
is gone; and each desktop change the uninstall leaves is listed only when it is there now:
the KWin 'applicationswitcher' script (folder, 'kwinrc' key, or both), the task switcher
settings and shortcuts, Plasma's 'SingleClick=false', the PATH block in the shell files and
the 'input' group membership. A setting a user changed back, or the same key in another
group, is not listed. On NixOS the rules and the group membership are one item that names
the NixOS module, with no command.

Each case builds a home, a config folder and a udev rules folder in the test's own scratch
folder, points the installer's 'home_dir', 'udev_rules_dir' and XDG_CONFIG_HOME there, and
replaces the runtime link check and the group lookup with fixed answers. Nothing is run and
nothing outside the scratch folder is read for these items.

'setup_toshy.py' is imported as 'tests/test_steamos_install_route.py' does it: the logger is
stubbed first, and the environment, print(), sys.path and sys.prefix are put back right after.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261223'

import os
import sys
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
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix


RULES_NAME = '70-toshy-keymapper-input.rules'
SH_BLOCK = ('# >>> Toshy: add ~/.local/bin to PATH >>>\n'
            'if [ -d "${HOME}/.local/bin" ]; then\n'
            '    case ":${PATH}:" in\n'
            '        *":${HOME}/.local/bin:"*) ;;\n'
            '        *) PATH="${HOME}/.local/bin:${PATH}"; export PATH ;;\n'
            '    esac\n'
            'fi\n'
            '# <<< Toshy: add ~/.local/bin to PATH <<<\n')
FISH_BLOCK = ('# >>> Toshy: add ~/.local/bin to PATH >>>\n'
                'if test -d "$HOME/.local/bin"\n'
                '    contains -- "$HOME/.local/bin" $PATH\n'
                '    or set -gx PATH "$HOME/.local/bin" $PATH\n'
                'end\n'
                '# <<< Toshy: add ~/.local/bin to PATH <<<\n')
# As the task switcher fixer and the switcher's install script leave 'kwinrc'
KWINRC_ALL = ('[Plugins]\napplicationswitcherEnabled=true\nhighlightwindowEnabled=false\n'
                'toshy-dbus-notifyactivewindowEnabled=true\n\n'
                '[TabBox]\nDelayTime=0\nHighlightWindows=false\nLayoutName=big_icons\n'
                'OrderMinimizedMode=1\n\n'
                '[TabBoxAlternative]\nHighlightWindows=false\nLayoutName=thumbnail_grid\n'
                'OrderMinimizedMode=1\n')
SHORTCUTS_TOSHY = ('[kwin]\nActivate Window Demanding Attention=Meta+Ctrl+A,Meta+Ctrl+A,'
                    'Activate Window Demanding Attention\n'
                    'Walk Through Windows of Current Application=none,Alt+`\\tMeta+`,'
                    'Walk Through Windows of Current Application\n'
                    'Walk Through Windows of Current Application Alternative=Alt+`,none,'
                    'Walk Through Windows of Current Application Alternative\n')
DISTRO_UNSET = object()     # distro_id for an environment record without a DISTRO_ID field


class _Leftovers:
    """A scratch home, config folder and rules folder filled by the arguments; run() prints
    the list with the distro ID and group answer given and returns the printed lines."""

    def __init__(self, distro_id='steamos', rules_kept=False, switcher_dir=False,
                    config_files=None, home_files=None, in_input_group=False):
        self.distro_id = distro_id
        self.rules_kept = rules_kept
        self.switcher_dir = switcher_dir
        self.config_files = config_files or {}
        self.home_files = home_files or {}
        self.in_input_group = in_input_group

    def __enter__(self):
        self.scratch = tempfile.mkdtemp(prefix='toshy-uninstall-leftovers-')
        self.home = os.path.join(self.scratch, 'home')
        self.config_home = os.path.join(self.scratch, 'config')
        self.rules_dir = os.path.join(self.scratch, 'rules.d')
        for folder in (self.home, self.config_home, self.rules_dir):
            os.makedirs(folder)
        self.rules_path = os.path.join(self.rules_dir, RULES_NAME)
        if self.rules_kept:
            with open(self.rules_path, 'w', encoding='utf-8') as rules_file:
                rules_file.write('KERNEL=="uinput", GROUP="input", MODE="0660"\n')
        self.switcher_path = os.path.join(self.home, '.local', 'share', 'kwin', 'scripts',
                                            'applicationswitcher')
        if self.switcher_dir:
            os.makedirs(os.path.join(self.switcher_path, 'contents'))
        for file_name, file_text in self.config_files.items():
            with open(os.path.join(self.config_home, file_name), 'w', encoding='utf-8') as cfg:
                cfg.write(file_text)
        for file_name, file_text in self.home_files.items():
            file_path = os.path.join(self.home, file_name)
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            with open(file_path, 'w', encoding='utf-8') as home_file:
                home_file.write(file_text)
        return self

    def run(self):
        printed = []
        saved_cnfg = getattr(installer, 'cnfg', None)
        saved = {name: getattr(installer, name) for name in
                    ('home_dir', 'udev_rules_dir', 'runtime_link_state', 'user_in_group_on_host',
                    'env_ctx', 'steamos_keep_list_path', 'print')}
        saved_print = builtins.print
        saved_config_env = os.environ.get('XDG_CONFIG_HOME')
        try:
            installer.cnfg = installer.InstallerSettings()
            installer.cnfg.user_name = 'deckhand'
            installer.home_dir = self.home
            installer.udev_rules_dir = self.rules_dir
            installer.steamos_keep_list_path = os.path.join(self.scratch, 'keep', 'toshy.conf')
            installer.runtime_link_state = lambda: (os.path.join(self.home, 'runtime'), 'valid')
            installer.user_in_group_on_host = (lambda group_name, user_name:
                                                group_name == 'input' and self.in_input_group)
            if self.distro_id is DISTRO_UNSET:
                # A record without the field, as an incomplete environment record would be
                installer.env_ctx = types.SimpleNamespace(DE_MAJ_VER='6')
            else:
                installer.env_ctx = installer.env_ctx.replace(DISTRO_ID=self.distro_id,
                                                                DE_MAJ_VER='6')
            os.environ['XDG_CONFIG_HOME'] = self.config_home
            builtins.print = lambda *args, **kwargs: printed.append(
                ' '.join(str(arg) for arg in args))
            installer.print = builtins.print
            installer.print_uninstall_leftovers()
        finally:
            builtins.print = saved_print
            for name, value in saved.items():
                setattr(installer, name, value)
            if saved_cnfg is None:
                del installer.cnfg
            else:
                installer.cnfg = saved_cnfg
            if saved_config_env is None:
                os.environ.pop('XDG_CONFIG_HOME', None)
            else:
                os.environ['XDG_CONFIG_HOME'] = saved_config_env
        return printed

    def __exit__(self, *exc_info):
        shutil.rmtree(self.scratch, ignore_errors=True)
        return False


def _joined(printed):
    """The printed lines as one text, wrapped lines read as one."""
    return ' '.join('\n'.join(printed).split())


def test_home_manager_item_names_home_nix_only_for_a_line_added_there():
    with _Leftovers() as place:
        text = _joined(place.run())
    assert ("The Toshy lines of your Home Manager configuration in '" in text
            and "/home-manager/flake.nix': the 'toshy' input" in text), text
    assert "/home-manager/home.nix' if you added one there)" in text, text
    return True


def test_rules_file_item_when_kept_and_not_when_removed():
    with _Leftovers(rules_kept=True) as place:
        printed = place.run()
        text = _joined(printed)
        assert f"The udev rules file '{place.rules_path}', which is still there." in text
        assert f"        sudo rm '{place.rules_path}'" in printed, printed
        assert '        sudo udevadm control --reload-rules' in printed, printed
    with _Leftovers(rules_kept=False) as place:
        printed = place.run()
        assert 'udev rules file' not in _joined(printed), printed
        assert '        sudo udevadm control --reload-rules' not in printed, printed
    # On another distro with a Nix install too
    with _Leftovers(distro_id='fedora', rules_kept=True) as place:
        printed = place.run()
        assert f"        sudo rm '{place.rules_path}'" in printed, printed
    return True


def test_every_desktop_change_present():
    with _Leftovers(switcher_dir=True, in_input_group=True,
                    config_files={'kwinrc': KWINRC_ALL, 'kglobalshortcutsrc': SHORTCUTS_TOSHY,
                                    'kdeglobals': '[General]\nColorScheme=BreezeDark\n\n'
                                                    '[KDE]\nSingleClick=false\n'},
                    home_files={'.bashrc': 'alias ll="ls -l"\n\n' + SH_BLOCK,
                                '.profile': SH_BLOCK + 'export EDITOR=nano\n'}) as place:
        printed = place.run()
        text = _joined(printed)
        kwinrc = os.path.join(place.config_home, 'kwinrc')
        assert (f"The KWin script 'applicationswitcher' (grouped window switching) in "
                f"'{place.switcher_path}', and its key 'applicationswitcherEnabled' in "
                f"'{kwinrc}'. To remove it:") in text, text
        assert '        kpackagetool6 -t KWin/Script -r applicationswitcher' in printed, printed
        assert ('        kwriteconfig6 --file kwinrc --group Plugins --key '
                'applicationswitcherEnabled --delete') in printed, printed
        assert (f"The task switcher settings in '{kwinrc}' (groups 'TabBox' and "
                "'TabBoxAlternative')") in text, text
        assert f"The desktop effect 'Highlight Window', turned off in '{kwinrc}'." in text, text
        assert ('        kwriteconfig6 --file kwinrc --group Plugins --key highlightwindowEnabled --delete'
                in printed), printed
        assert 'Window Management > Task Switcher and Keyboard > Shortcuts > KWin.' in text, text
        assert "'SingleClick=false' in group 'KDE' of '" in text, text
        assert ('        kwriteconfig6 --file kdeglobals --group KDE --key SingleClick --delete'
                in printed), printed
        assert ("The lines from '# >>> Toshy: add ~/.local/bin to PATH >>>' to "
                "'# <<< Toshy: add ~/.local/bin to PATH <<<' in "
                f"'{os.path.join(place.home, '.profile')}', "
                f"'{os.path.join(place.home, '.bashrc')}', which put") in text, text
        assert "Your membership of the 'input' group" in text, text
        assert "        sudo gpasswd -d 'deckhand' input" in printed, printed
        # Commands only on lines of their own, never run here, nothing removed by force
        assert 'rm -rf' not in text, text
    return True


def test_no_desktop_change_present():
    with _Leftovers(config_files={'kwinrc': '[Plugins]\ntoshy-dbus-notifyactivewindowEnabled=true\n',
                                    'kdeglobals': '[KDE]\nAnimationDurationFactor=0.5\n'},
                    home_files={'.bashrc': 'export PATH="$HOME/bin:$PATH"\n'}) as place:
        printed = place.run()
        text = _joined(printed)
        for marker in ('applicationswitcher', 'task switcher', 'SingleClick', '>>> Toshy',
                        "'input' group", 'gpasswd', 'udev rules file'):
            assert marker not in text, (marker, text)
        # The Nix items are still there
        assert '        home-manager switch' in printed, printed
    return True


def test_irregular_mix_of_changes():
    """The switcher's key without its folder, the task switcher found by its shortcut alone,
    SingleClick set back by the user and 'false' in another group, the PATH block only in
    the fish config and a commented copy of the marker in '.zshrc', not in the group."""
    kwinrc = '[Plugins]\napplicationswitcherEnabled=false\n\n[TabBoxAlternative]\nLayoutName=compact\n'
    kdeglobals = '[KDE]\nSingleClick=true\n\n[KDE Action Restrictions]\nSingleClick=false\n'
    with _Leftovers(config_files={'kwinrc': kwinrc, 'kglobalshortcutsrc': SHORTCUTS_TOSHY,
                                    'kdeglobals': kdeglobals},
                    home_files={os.path.join('.config', 'fish', 'config.fish'): FISH_BLOCK,
                                '.zshrc': '#  # >>> Toshy: add ~/.local/bin to PATH >>>\n'}) as place:
        printed = place.run()
        text = _joined(printed)
        kwinrc_path = os.path.join(place.config_home, 'kwinrc')
        assert (f"The KWin script 'applicationswitcher' (grouped window switching), and its "
                f"key 'applicationswitcherEnabled' in '{kwinrc_path}'. To remove it:") in text
        assert '        kpackagetool6 -t KWin/Script -r applicationswitcher' not in printed
        assert ('        kwriteconfig6 --file kwinrc --group Plugins --key '
                'applicationswitcherEnabled --delete') in printed, printed
        assert 'The task switcher settings in' in text, text
        assert 'SingleClick' not in text, text
        fish_path = os.path.join(place.home, '.config', 'fish', 'config.fish')
        assert f"in '{fish_path}', which put '~/.local/bin' in PATH." in text, text
        assert '.zshrc' not in text, text
        assert 'gpasswd' not in text, text
    return True


def test_folder_only_switcher_and_layout_only_task_switcher():
    kwinrc = '[TabBoxAlternative]\nHighlightWindows=false\nLayoutName=thumbnail_grid\n'
    with _Leftovers(distro_id='arch', switcher_dir=True,
                    config_files={'kwinrc': kwinrc}) as place:
        printed = place.run()
        text = _joined(printed)
        assert (f"The KWin script 'applicationswitcher' (grouped window switching) in "
                f"'{place.switcher_path}'. To remove it:") in text, text
        assert '        kpackagetool6 -t KWin/Script -r applicationswitcher' in printed, printed
        assert 'applicationswitcherEnabled' not in text, text
        assert 'The task switcher settings in' in text, text
    return True


NIXOS_ITEM = ("The Toshy udev rules and your membership of the 'input' group, which come "
                "from the NixOS module. They go away when 'services.toshy' is removed from your "
                "NixOS configuration and the system is rebuilt.")


def test_nixos_lists_rules_and_group_as_the_modules():
    """On NixOS the rules and the group membership come from the NixOS module: one item that
    says so, no command to remove the rules or to leave the group."""
    with _Leftovers(distro_id='nixos', rules_kept=True, in_input_group=True,
                    config_files={'kdeglobals': '[KDE]\nSingleClick=false\n'}) as place:
        printed = place.run()
        text = _joined(printed)
        assert text.count(NIXOS_ITEM) == 1, text
        for marker in ('sudo rm', 'udevadm', 'gpasswd', 'udev rules file',
                        'Your membership of the'):
            assert marker not in text, (marker, text)
        # The other items are still there
        assert "'SingleClick=false' in group 'KDE' of '" in text, text
        assert '        home-manager switch' in printed, printed
    # Only one of the two present: the item still comes, once
    for rules_kept, in_input_group in ((True, False), (False, True)):
        with _Leftovers(distro_id='nixos', rules_kept=rules_kept,
                        in_input_group=in_input_group) as place:
            text = _joined(place.run())
            assert text.count(NIXOS_ITEM) == 1, (rules_kept, in_input_group, text)
            assert 'gpasswd' not in text and 'sudo rm' not in text, text
    return True


def test_nixos_without_rules_or_group_lists_neither():
    with _Leftovers(distro_id='nixos') as place:
        printed = place.run()
        text = _joined(printed)
        for marker in ('NixOS module', 'udev', 'gpasswd', "'input' group"):
            assert marker not in text, (marker, text)
        assert '        nix-collect-garbage -d' in printed, printed
    return True


def test_rules_and_group_commands_off_nixos():
    """Another distro with a Nix install, and an environment record without a distro ID,
    keep the two items with their commands; neither names the NixOS module."""
    for distro_id in ('opensuse-tumbleweed', DISTRO_UNSET, 'steamos'):
        with _Leftovers(distro_id=distro_id, rules_kept=True, in_input_group=True) as place:
            printed = place.run()
            text = _joined(printed)
            assert f"        sudo rm '{place.rules_path}'" in printed, (distro_id, printed)
            assert '        sudo udevadm control --reload-rules' in printed, printed
            assert "        sudo gpasswd -d 'deckhand' input" in printed, printed
            assert 'NixOS module' not in text, text
    return True


def test_kde_config_value_reader():
    with _Leftovers() as place:
        file_path = os.path.join(place.scratch, 'somerc')
        with open(file_path, 'w', encoding='utf-8') as cfg:
            cfg.write('[Other]\nKey=wrong\n[Group]\nKey = first\nKeyLonger=no\n[Group][Sub]\n'
                        'Key=nested\n[Group]\nKey=second\n')
        assert installer.kde_config_value(file_path, 'Group', 'Key') == 'second'
        assert installer.kde_config_value(file_path, 'Group', 'Missing') is None
        assert installer.kde_config_value(file_path, 'Group][Sub', 'Key') == 'nested'
        assert installer.kde_config_value(os.path.join(place.scratch, 'absent'), 'Group',
                                            'Key') is None
    return True


def main():
    tests = [
        test_home_manager_item_names_home_nix_only_for_a_line_added_there,
        test_rules_file_item_when_kept_and_not_when_removed,
        test_every_desktop_change_present,
        test_no_desktop_change_present,
        test_irregular_mix_of_changes,
        test_folder_only_switcher_and_layout_only_task_switcher,
        test_nixos_lists_rules_and_group_as_the_modules,
        test_nixos_without_rules_or_group_lists_neither,
        test_rules_and_group_commands_off_nixos,
        test_kde_config_value_reader,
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
