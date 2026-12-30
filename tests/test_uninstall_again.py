#!/usr/bin/env python3
"""
tests/test_uninstall_again.py

The uninstall ('uninstall_toshy()' in 'setup_toshy.py') run on a system where an earlier
uninstall, a partial install or a hand-removed folder took away what it uses: a second run
after a completed one, '~/.local/bin' commands gone with '~/.config/toshy' still there, the
reverse, and one command left as a dangling link. Each run must end without a traceback and
with exit status 0, say in one line for each step that has nothing to do that it had nothing
to do, and touch nothing outside its scratch home.

The uninstall runs for real against a scratch home (the installer's home paths are pointed
there), on the systemd and KDE route, which reaches the most steps. The tools it starts are
stand-ins in a scratch folder first on PATH ('pkill', 'systemctl', 'kpackagetool6',
'kwriteconfig6', 'sudo'), which log their calls; the stop and removal scripts are the real
ones (the installed copies in the scratch home, or the copies shipped beside the installer).
The desktop tweaks step ('remove_desktop_tweaks()', tested in 'test_run_unless_missing.py')
and the environment detection are replaced, the Polo helper folders are looked for in the
scratch folder, and the questions are answered with no.

'setup_toshy.py' is imported as a module the way 'test_run_unless_missing.py' does it.
"""
__version__ = '20261225'

import io
import os
import sys
import types
import shutil
import builtins
import tempfile
import contextlib

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-uninstall-again-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix

from tests.installer_names import whole_installer     # noqa: E402
installer = whole_installer(installer)
shutil.rmtree(_import_runtime_dir, ignore_errors=True)

_ABSENT = object()

# The stand-in tools. Each logs its name and arguments. 'pkill' finds nothing (status 1), as
# on a system where nothing of Toshy runs; 'kpackagetool6' says the script is not installed
# unless its folder is in the scratch home, as the real one does.
_LOGGER_LINE = 'printf "%s\\n" "$(basename "$0") $*" >> "{log}"\n'
_STANDINS = {
    'pkill':            '#!/bin/sh\n' + _LOGGER_LINE + 'exit 1\n',
    'systemctl':        '#!/bin/sh\n' + _LOGGER_LINE + 'exit 0\n',
    'kwriteconfig6':    '#!/bin/sh\n' + _LOGGER_LINE + 'exit 0\n',
    'gdbus':            '#!/bin/sh\n' + _LOGGER_LINE + 'exit 0\n',
    'sudo':             '#!/bin/sh\n' + _LOGGER_LINE + 'exit 1\n',
    'kpackagetool6':    ('#!/bin/sh\n' + _LOGGER_LINE +
                         'if [ -n "$4" ] && [ -d "$HOME/.local/share/kwin/scripts/$4" ]; then\n'
                         '    rm -rf "$HOME/.local/share/kwin/scripts/$4"; exit 0\n'
                         'fi\n'
                         'echo "Error: Plugin $4 is not installed." >&2\nexit 1\n'),
}

# The commands the install links into '~/.local/bin' that the uninstall uses or removes, and
# their targets in the Toshy folder.
_LINKED_COMMANDS = {
    'toshy-config-stop':        'scripts/bin/toshy-config-stop.sh',
    'toshy-config-start':       'scripts/bin/toshy-config-start.sh',
    'toshy-services-stop':      'scripts/bin/toshy-services-stop.sh',
    'toshy-services-restart':   'scripts/bin/toshy-services-restart.sh',
    'toshy-tray':               'scripts/bin/toshy-tray.sh',
}

_AUTOSTART_FILES = ('Toshy_Tray.desktop', 'Toshy_Config_Autostart.desktop',
                    'Toshy_KWin_DBus_Service.desktop')


class ScratchSystem:
    """A scratch folder with a home, the stand-in tools and an installed Toshy."""

    def __init__(self):
        self.root = tempfile.mkdtemp(prefix='toshy-uninstall-again-')
        self.home = os.path.join(self.root, 'home')
        self.bin = os.path.join(self.root, 'standin-bin')
        self.log = os.path.join(self.root, 'calls.log')
        self.toshy = os.path.join(self.home, '.config', 'toshy')
        self.local_bin = os.path.join(self.home, '.local', 'bin')
        self.autostart = os.path.join(self.home, '.config', 'autostart')
        os.makedirs(self.bin)
        for name, text in _STANDINS.items():
            path = os.path.join(self.bin, name)
            with open(path, 'w') as standin_file:
                standin_file.write(text.format(log=self.log))
            os.chmod(path, 0o755)

    def install(self):
        """The parts of an install that the uninstall looks at."""
        self.program = make_program_dir(self.toshy)
        shutil.copytree(os.path.join(SHIPPED_DIR, 'scripts'), os.path.join(self.program, 'scripts'),
                        dirs_exist_ok=True)
        os.makedirs(self.local_bin, exist_ok=True)
        for name, target in _LINKED_COMMANDS.items():
            os.symlink(os.path.join(self.program, target), os.path.join(self.local_bin, name))
        os.makedirs(self.autostart, exist_ok=True)
        for name in _AUTOSTART_FILES:
            with open(os.path.join(self.autostart, name), 'w') as entry_file:
                entry_file.write('[Desktop Entry]\n')
        apps = os.path.join(self.home, '.local', 'share', 'applications')
        os.makedirs(apps, exist_ok=True)
        with open(os.path.join(apps, 'Toshy_Tray.desktop'), 'w') as entry_file:
            entry_file.write('[Desktop Entry]\n')
        units = os.path.join(self.home, '.config', 'systemd', 'user')
        os.makedirs(units, exist_ok=True)
        with open(os.path.join(units, 'toshy-config.service'), 'w') as unit_file:
            unit_file.write('[Unit]\n')
        os.makedirs(os.path.join(self.home, '.local', 'share', 'kwin', 'scripts',
                                 'toshy-dbus-notifyactivewindow'))

    def listing(self):
        """Every path under the scratch home, with link targets."""
        found = {}
        for folder, dir_names, file_names in os.walk(self.home):
            for name in dir_names + file_names:
                path = os.path.join(folder, name)
                found[os.path.relpath(path, self.home)] = (os.readlink(path)
                                                            if os.path.islink(path) else None)
        return found

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as log_file:
            return log_file.read().splitlines()

    def close(self):
        shutil.rmtree(self.root)


class _Patched:
    """Set attributes on the installer module for one test, then put them back."""

    def __init__(self, **attrs):
        self.attrs = attrs

    def __enter__(self):
        self.saved = {name: getattr(installer, name, _ABSENT) for name in self.attrs}
        for name, value in self.attrs.items():
            setattr(installer, name, value)
        self.saved_skips = list(installer.skipped_tasks_lst)
        return self

    def __exit__(self, *exc_info):
        for name, value in self.saved.items():
            if value is _ABSENT:
                delattr(installer, name)
            else:
                setattr(installer, name, value)
        installer.skipped_tasks_lst[:] = self.saved_skips
        return False


_ENV_NAMES = ('HOME', 'USER', 'PATH', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_DATA_HOME')


def run_uninstall(system, desktop_env='kde', window_mgr='kwin_wayland', later_answer='n', settings=None):
    """Run uninstall_toshy() against 'system' and return (output, error texts, exit code,
    exception text or None). Every answer is 'later_answer' after the first 'y'. 'settings' are
    more values for 'cnfg'."""
    answers = iter(['y'])
    errors = []
    printed = io.StringIO()
    tweaks_calls = []

    def fake_shutdown(code):
        raise SystemExit(code)

    polo_paths = {'libexec_dir': os.path.join(system.root, 'polo', 'libexec'),
                  'lib_dir': os.path.join(system.root, 'polo', 'lib'),
                  'site_dir': os.path.join(system.root, 'polo', 'lib', 'site'),
                  'provider_path': os.path.join(system.root, 'polo', 'libexec', 'x')}
    stubs = dict(
        home_dir=system.home,
        home_local_bin=system.local_bin,
        autostart_dir_path=system.autostart,
        cnfg=types.SimpleNamespace(separator='=' * 8, systemctl_present=True,
                                   init_system='systemd', toshy_dir_path=system.toshy,
                                   user_name='toshytester', valid_KDE_vers=['6', '5', '4', '3'],
                                   barebones_config=False, priv_elev_cmd='sudo', **(settings or {})),
        env_ctx=types.SimpleNamespace(DESKTOP_ENV=desktop_env, DE_MAJ_VER='6', SESSION_TYPE='wayland',
                                      WINDOW_MGR=window_mgr,
                                      DISTRO_ID='opensuse-tumbleweed'),
        get_environment_info=lambda: None,
        remove_desktop_tweaks=lambda: tweaks_calls.append('called'),
        polo_install_paths=lambda prefix=None: polo_paths,
        error=lambda *args, **kwargs: errors.append(' '.join(str(arg) for arg in args)),
        safe_shutdown=fake_shutdown,
    )
    saved_env = {name: os.environ.get(name) for name in _ENV_NAMES}
    saved_input = builtins.input
    exit_code = None
    crash = None
    try:
        os.environ.update(HOME=system.home, USER='toshytester',
                          PATH=os.pathsep.join([system.bin, '/usr/bin', '/bin']),
                          XDG_CONFIG_HOME=os.path.join(system.home, '.config'),
                          XDG_DATA_HOME=os.path.join(system.home, '.local', 'share'))
        os.environ.pop('XDG_STATE_HOME', None)
        builtins.input = lambda prompt='': (printed.write(prompt + '\n'), next(answers, later_answer))[1]
        with _Patched(**stubs), contextlib.redirect_stdout(printed):
            try:
                installer.uninstall_toshy()
                exit_code = 0
            except SystemExit as exit_err:
                exit_code = exit_err.code
            except Exception as run_err:        # the crash this module looks for
                import traceback
                crash = traceback.format_exc()
                del run_err
    finally:
        builtins.input = saved_input
        for name, value in saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    assert tweaks_calls == ['called'], tweaks_calls
    return printed.getvalue(), errors, exit_code, crash


def _clean_run_lines(output, errors, exit_code, crash):
    """What every run must show: no traceback, status 0, no error() text."""
    assert crash is None, crash
    assert exit_code == 0, (exit_code, output)
    assert 'Traceback' not in output, output
    assert errors == [], errors


_GSETTINGS = """#!/bin/sh
# Keeps each key of the one schema in a file beside this one
store="{root}/gsettings"
echo "$*" >> "$store/calls"
case "$1" in
    list-keys)  ls "$store" ;;
    get)        cat "$store/$3" ;;
    set)        printf '%s\\n' "$4" > "$store/$3" ;;
esac
"""


def test_the_gnome_extension_goes():
    """On GNOME, and on another desktop when it was left behind there; a neighbour stays."""
    for desktop_env in ('gnome', 'xfce'):
        system = ScratchSystem()
        try:
            system.install()
            store = os.path.join(system.root, 'gsettings')
            os.makedirs(store)
            for key, text in (('enabled-extensions', "['dash@example.org', 'window-info@toshy.app']"),
                              ('disabled-extensions', '@as []'), ('favorite-apps', "['window-info@toshy.app']")):
                with open(os.path.join(store, key), 'w') as key_file:
                    key_file.write(text + '\n')
            with open(os.path.join(system.bin, 'gsettings'), 'w') as standin_file:
                standin_file.write(_GSETTINGS.format(root=system.root))
            os.chmod(os.path.join(system.bin, 'gsettings'), 0o755)
            extensions = os.path.join(system.home, '.local', 'share', 'gnome-shell', 'extensions')
            for uuid in ('dash@example.org', 'window-info@toshy.app'):
                os.makedirs(os.path.join(extensions, uuid))
            output, errors, exit_code, crash = run_uninstall(system, desktop_env, 'other')
            _clean_run_lines(output, errors, exit_code, crash)
            assert "Removed Toshy's own GNOME Shell extension, 'Toshy Window Info'." in output, output
            assert os.listdir(extensions) == ['dash@example.org']
            texts = {}
            for key in ('enabled-extensions', 'disabled-extensions', 'favorite-apps'):
                with open(os.path.join(store, key)) as key_file:
                    texts[key] = key_file.read().strip()
            assert texts == {'enabled-extensions': "['dash@example.org']", 'disabled-extensions': '@as []',
                             'favorite-apps': "['window-info@toshy.app']"}, texts
        finally:
            system.close()


def _outside_home_untouched(system):
    """Nothing was made beside the scratch home but the stand-ins and their log, and no Polo
    folder was looked for elsewhere than in the scratch folder."""
    assert sorted(os.listdir(system.root)) in (['home', 'standin-bin'],
                                               ['calls.log', 'home', 'standin-bin']), \
        os.listdir(system.root)


_NOT_RUNNING_LINES = ('The Toshy KWin D-Bus service script was not running.',
                      'The tray icon process was not running.')

# The calls of the stop script ('toshy-config-stop'), installed or shipped copy.
_STOP_SCRIPT_CALL = 'pkill -f /bin/xwaykeyz'


def test_a_second_uninstall_finds_nothing_and_says_so():
    system = ScratchSystem()
    try:
        system.install()
        first = run_uninstall(system)
        _clean_run_lines(*first)
        assert 'Successfully removed the Toshy D-Bus NotifyActiveWindow KWin script.' in first[0]
        assert 'Found no Toshy commands' not in first[0], first[0]
        after_first = system.listing()
        assert not [path for path in after_first if path.startswith('.local/bin/toshy-')]
        kept_script = os.path.join(system.program, 'scripts', 'bin', 'toshy-config-stop.sh')
        assert os.path.relpath(kept_script, system.home) in after_first
        os.remove(system.log)
        output, errors, exit_code, crash = run_uninstall(system)
        _clean_run_lines(output, errors, exit_code, crash)
        assert ('Found no Toshy commands, launchers, autostart entries, services, KWin '
                'script or GNOME extension in this home (already uninstalled?). The steps below make sure.'
                in output), output
        assert 'The Toshy KWin script is not installed: nothing to remove.' in output, output
        for line in _NOT_RUNNING_LINES:
            assert line in output, (line, output)
        assert ('Toshy uninstall complete: nothing of Toshy was left in this home to remove.'
                in output), output
        assert 'Problem' not in output, output
        assert system.listing() == after_first
        assert _STOP_SCRIPT_CALL in system.calls(), system.calls()
        _outside_home_untouched(system)
    finally:
        system.close()


def test_commands_gone_with_the_toshy_folder_still_there():
    system = ScratchSystem()
    try:
        system.install()
        shutil.rmtree(system.local_bin)
        output, errors, exit_code, crash = run_uninstall(system)
        _clean_run_lines(output, errors, exit_code, crash)
        # The autostart entries and the rest were still there: an ordinary closing.
        assert 'Found no Toshy commands' not in output, output
        assert 'Toshy uninstall complete. Reboot if indicated' in output, output
        assert _STOP_SCRIPT_CALL in system.calls(), system.calls()
        left = system.listing()
        assert not [path for path in left if path.startswith('.config/autostart/')], left
        assert '.local/share/kwin/scripts/toshy-dbus-notifyactivewindow' not in left, left
        _outside_home_untouched(system)
    finally:
        system.close()


def test_the_toshy_folder_gone_with_the_commands_still_linked():
    """The reverse: '~/.config/toshy' removed by hand, its command links left dangling. The
    stop and removal scripts come from beside the installer, and the links are removed."""
    system = ScratchSystem()
    try:
        system.install()
        shutil.rmtree(system.toshy)
        output, errors, exit_code, crash = run_uninstall(system)
        _clean_run_lines(output, errors, exit_code, crash)
        assert 'Found no Toshy commands' not in output, output
        assert 'Toshy uninstall complete. Reboot if indicated' in output, output
        assert _STOP_SCRIPT_CALL in system.calls(), system.calls()
        left = system.listing()
        assert not [path for path in left if path.startswith('.local/bin/toshy-')], left
        assert not [path for path in left if path.startswith('.config/toshy')], left
        _outside_home_untouched(system)
    finally:
        system.close()


def test_one_command_left_as_a_dangling_link():
    """'toshy-config-stop' points at a script that is gone, the rest is installed: the stop
    runs from the shipped copy, and the next run finds nothing."""
    system = ScratchSystem()
    try:
        system.install()
        os.remove(os.path.join(system.program, 'scripts', 'bin', 'toshy-config-stop.sh'))
        output, errors, exit_code, crash = run_uninstall(system)
        _clean_run_lines(output, errors, exit_code, crash)
        assert 'Toshy uninstall complete. Reboot if indicated' in output, output
        assert _STOP_SCRIPT_CALL in system.calls(), system.calls()
        assert not os.path.lexists(os.path.join(system.local_bin, 'toshy-config-stop'))
        output, errors, exit_code, crash = run_uninstall(system)
        _clean_run_lines(output, errors, exit_code, crash)
        assert 'nothing of Toshy was left in this home to remove.' in output, output
        _outside_home_untouched(system)
    finally:
        system.close()


def test_the_scan_sees_a_dangling_command_link_and_the_startup_block():
    """toshy_pieces_in_home() counts a dangling 'toshy-*' link and an antiX startup script
    that holds the Toshy block, and not the kept '~/.config/toshy' folder."""
    system = ScratchSystem()
    saved_config_home = os.environ.pop('XDG_CONFIG_HOME', None)     # it names another home's folder
    try:
        os.makedirs(system.toshy)
        with _Patched(home_dir=system.home, home_local_bin=system.local_bin,
                      autostart_dir_path=system.autostart):
            assert installer.toshy_pieces_in_home() == []
            os.makedirs(system.local_bin)
            dangling = os.path.join(system.local_bin, 'toshy-gui')
            os.symlink(os.path.join(system.root, 'gone', 'toshy-gui.sh'), dangling)
            assert installer.toshy_pieces_in_home() == [dangling]
            os.remove(dangling)
            startup = os.path.join(system.home, '.desktop-session', 'startup')
            os.makedirs(os.path.dirname(startup))
            with open(startup, 'w') as startup_file:
                startup_file.write('volumeicon &\n')
            assert installer.toshy_pieces_in_home() == []
            with open(startup, 'a') as startup_file:
                startup_file.write('# >>> Toshy autostart (added by the Toshy installer)\n')
            assert installer.toshy_pieces_in_home() == [startup]
            tray_icon = os.path.join(system.home, '.local', 'share', 'icons', 'hicolor', 'scalable', 'apps',
                                     'toshy_tray_active-symbolic.svg')
            os.makedirs(os.path.dirname(tray_icon))
            open(tray_icon, 'w').close()
            assert installer.toshy_pieces_in_home() == [tray_icon, startup]
    finally:
        if saved_config_home is not None:
            os.environ['XDG_CONFIG_HOME'] = saved_config_home
        system.close()

# End of file #
