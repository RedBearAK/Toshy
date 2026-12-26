#!/usr/bin/env python3
"""
tests/test_cosmic_desktop_fallback.py

Checks that environment detection ('toshy_common/env_context.py') recognises a running COSMIC
session from this user's processes when no variable names the desktop (XDG_CURRENT_DESKTOP,
XDG_SESSION_DESKTOP and DESKTOP_SESSION all missing, as when the config starts before the
desktop's import of the environment has finished): a 'cosmic-comp' process of this user gives
the desktop 'cosmic', and then the same desktop, desktop version and window manager values as
a complete COSMIC environment ('XDG_CURRENT_DESKTOP=COSMIC'). A variable that names another
desktop still wins over the process list, and a 'cosmic-comp' running beside another
desktop's fallback processes (a nested compositor, a second session) leaves that desktop's
result as it is without 'cosmic-comp'. Without a live 'cosmic-comp' of this user (only
other COSMIC programs, a name that differs in case or length, another user's compositor, a
zombie), and with a process list that is empty or cannot be read, the desktop stays
'none_detected' and nothing raises. For COSMIC, detection runs no external command (there is
no COSMIC version lookup; its desktop version is 'no_logic_for_de').

Each case runs the detector with a fake '/proc' tree (the module's PROC_ROOT, a temporary
folder holding this test process and the crafted ones), the module's 'subprocess' replaced by
a recorder that runs nothing, its 'error' log function replaced by a recorder, the release
file reader patched (so the host's '/etc' is never read) and the desktop variables removed
from os.environ for the case and put back after it.

Runnable standalone (accumulates a score in main) and collectable by pytest (test functions
assert, and return True for the standalone score).
"""
__version__ = '20261223'

import os
import sys
import shutil
import tempfile

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from toshy_common import env_context
from toshy_common.env_context import EnvironmentInfo


OWN_UID         = os.getuid()
OTHER_UID       = OWN_UID + 1000 if OWN_UID != 0 else 1000

# Variables detection reads that would decide the desktop or the session before the process
# list does; each case removes them all and sets only what it names.
DESKTOP_VARS    = ('XDG_CURRENT_DESKTOP', 'XDG_SESSION_DESKTOP', 'DESKTOP_SESSION',
                    'WAYFIRE_SOCKET', 'WAYFIRE_CONFIG_FILE', 'KDE_SESSION_VERSION',
                    'XDG_SESSION_TYPE')

FEDORA_RELEASE  = {'/etc/os-release': [
    'NAME="Fedora Linux"',
    'VERSION="43 (COSMIC)"',
    'ID=fedora',
    'VERSION_ID=43',
    'VARIANT_ID=cosmic',
]}

# Other programs of a COSMIC session, none of which is the compositor
COSMIC_SIDE_PROGRAMS = ['cosmic-session', 'cosmic-panel', 'cosmic-bg', 'cosmic-osd',
                        'cosmic-settings-daemon', 'xdg-desktop-portal-cosmic']


class _RecordingSubprocess:
    """Stands in for the module's 'subprocess': records each command and runs none. A call
    raises FileNotFoundError, as for a command that is not installed."""

    CalledProcessError = env_context.subprocess.CalledProcessError

    def __init__(self):
        self.commands = []

    def check_output(self, command_list, *args, **kwargs):
        self.commands.append(list(command_list))
        raise FileNotFoundError(2, 'No such file or directory', command_list[0])

    run = check_output


def _write_bytes(path, data):
    with open(path, 'wb') as out_file:
        out_file.write(data)


def _fake_process(proc_root, pid, name, uid=OWN_UID, state='S (sleeping)', cmdline=None):
    """One process folder in the fake '/proc': 'status' (state and uids), 'comm' (the name
    cut to the kernel's 15 characters) and 'cmdline'."""
    pid_dir = os.path.join(proc_root, str(pid))
    os.mkdir(pid_dir)
    _write_bytes(os.path.join(pid_dir, 'status'),
                 (f"Name:\t{name}\nState:\t{state}\nTgid:\t{pid}\n"
                  f"Uid:\t{uid}\t{uid}\t{uid}\t{uid}\nGid:\t100\t100\t100\t100\n").encode())
    _write_bytes(os.path.join(pid_dir, 'comm'), name.encode()[:15] + b'\n')
    if cmdline is None:
        cmdline = ['/usr/bin/' + name]
    _write_bytes(os.path.join(pid_dir, 'cmdline'),
                 b''.join(arg.encode() + b'\0' for arg in cmdline))


class _DetectionScene:
    """A 'with' block in which detection sees only what the case sets: the environment
    variables in 'env_vars' (the desktop variables otherwise removed; the session type is
    'wayland' unless 'env_vars' names one, so detection never waits for its 'ps' fallback), a fake '/proc' with this
    process and the '(pid, name, options)' entries of 'processes' (or, with 'proc_root' given,
    that folder as it is), the Fedora COSMIC release file, no Qtile, and no external command.
    Everything is put back on exit."""

    def __init__(self, processes=(), env_vars=None, proc_root=None):
        self.processes  = processes
        self.env_vars   = dict({'XDG_SESSION_TYPE': 'wayland'}, **(env_vars or {}))
        self.proc_root  = proc_root

    def __enter__(self):
        self.saved_environ      = {name: os.environ.get(name) for name in
                                    set(DESKTOP_VARS) | set(self.env_vars)}
        self.saved_root         = env_context.PROC_ROOT
        self.saved_subprocess   = env_context.subprocess
        self.saved_error        = env_context.error
        self.saved_reader       = EnvironmentInfo.__dict__['read_release_files']
        self.saved_qtile        = EnvironmentInfo.__dict__['is_qtile_running']
        self.error_lines        = []
        self.recorder           = _RecordingSubprocess()
        self.temp_dir           = tempfile.mkdtemp(prefix='toshy_test_cosmic_proc_')
        if self.proc_root is None:
            self.proc_root = self.temp_dir
            _fake_process(self.proc_root, os.getpid(), 'python3',
                          cmdline=['python3', '-m', 'pytest'])
            for pid, name, options in self.processes:
                _fake_process(self.proc_root, pid, name, **options)
        for name in self.saved_environ:
            os.environ.pop(name, None)
        os.environ.update(self.env_vars)
        env_context.PROC_ROOT               = self.proc_root
        env_context._proc_problem_logged    = ''
        env_context.subprocess              = self.recorder
        env_context.error                   = self.record_error
        EnvironmentInfo.read_release_files  = lambda detector: dict(FEDORA_RELEASE)
        EnvironmentInfo.is_qtile_running    = lambda detector: False
        return self

    def record_error(self, message, *args, **kwargs):
        self.error_lines.append(str(message))

    def __exit__(self, *exc_info):
        for name, value in self.saved_environ.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        env_context.PROC_ROOT               = self.saved_root
        env_context._proc_problem_logged    = ''
        env_context.subprocess              = self.saved_subprocess
        env_context.error                   = self.saved_error
        EnvironmentInfo.read_release_files  = self.saved_reader
        EnvironmentInfo.is_qtile_running    = self.saved_qtile
        shutil.rmtree(self.temp_dir)
        return False

    def detect(self):
        """The full detection's values ('get_env_info()')."""
        return EnvironmentInfo().get_env_info()


def _report(label, passed):
    print(f"  {'PASS' if passed else 'FAIL'}: {label}")
    return passed


def _finish(test_name, results_lst):
    assert all(results_lst), f'{test_name}: {results_lst.count(False)} check(s) failed'
    return True


# Live 'cosmic-comp' processes of this user, in sessions of different shapes, each with
# other processes around it. The third is irregular: the compositor sits between programs
# of other desktops' names that are not in the fallback, with a pid lower than the rest.
COSMIC_SESSIONS = [
    ('compositor alone', [
        (310, 'cosmic-comp', {}),
    ]),
    ('full session', [
        (1203, 'cosmic-session', {}),
        (1207, 'cosmic-comp', {'cmdline': ['cosmic-comp']}),
        (1219, 'cosmic-panel', {}),
        (1220, 'cosmic-bg', {}),
        (1388, 'xdg-desktop-portal-cosmic', {}),
        (1401, 'pipewire', {}),
    ]),
    ('compositor among unrelated programs', [
        (5120, 'labwc-helper', {}),
        (88, 'cosmic-comp', {'state': 'R (running)',
                             'cmdline': ['/usr/libexec/cosmic-comp', '--debug']}),
        (5121, 'kwin-config', {}),
        (5122, 'cosmic-osd', {}),
        (5130, 'gnome-keyring-d', {}),
    ]),
]


def test_cosmic_compositor_gives_cosmic_without_desktop_variable() -> bool:
    print('test_cosmic_compositor_gives_cosmic_without_desktop_variable')
    results_lst = []
    with _DetectionScene(processes=[(1207, 'cosmic-comp', {})],
                         env_vars={'XDG_CURRENT_DESKTOP': 'COSMIC',
                                   'XDG_SESSION_TYPE': 'wayland'}) as scene:
        complete_info = scene.detect()
    for session_name, processes in COSMIC_SESSIONS:
        with _DetectionScene(processes=processes,
                             env_vars={'XDG_SESSION_TYPE': 'wayland'}) as scene:
            info = scene.detect()
        same_as_complete = all(info[key] == complete_info[key]
                               for key in ('DESKTOP_ENV', 'DE_MAJ_VER', 'WINDOW_MGR'))
        results_lst.append(_report(
            f"{session_name}: desktop {info['DESKTOP_ENV']!r}, version {info['DE_MAJ_VER']!r}, "
            f"wm {info['WINDOW_MGR']!r}, as with 'XDG_CURRENT_DESKTOP=COSMIC' "
            f"({complete_info['DESKTOP_ENV']!r}, {complete_info['DE_MAJ_VER']!r}, "
            f"{complete_info['WINDOW_MGR']!r})",
            info['DESKTOP_ENV'] == 'cosmic' and same_as_complete))
    results_lst.append(_report("a complete COSMIC environment gives 'cosmic' and 'cosmic-comp'",
                               (complete_info['DESKTOP_ENV'], complete_info['WINDOW_MGR'])
                               == ('cosmic', 'cosmic-comp')))
    return _finish('test_cosmic_compositor_gives_cosmic_without_desktop_variable', results_lst)


# Other desktops' fallback processes, each with a 'cosmic-comp' of this user beside them (a
# nested compositor, a second session). The last is irregular: one 'cosmic-comp' with a pid
# below the others and one above, an unrelated near name between them, and a helper of the
# other desktop that is not in the fallback.
OTHER_DESKTOPS_WITH_COSMIC = [
    ('KDE Plasma', [
        (900, 'kwin_wayland', {}),
        (911, 'plasmashell', {}),
    ], [
        (310, 'cosmic-comp', {}),
    ]),
    ('GNOME', [
        (1200, 'gnome-shell', {}),
        (1300, 'pipewire', {}),
    ], [
        (1277, 'cosmic-comp', {'cmdline': ['cosmic-comp']}),
    ]),
    ('Sway', [
        (40, 'sway', {}),
        (4200, 'foot', {}),
    ], [
        (4100, 'cosmic-comp', {'cmdline': ['cosmic-comp']}),
    ]),
    ('Sway with a compositor listed before and after', [
        (2050, 'sway', {'cmdline': ['/usr/bin/sway', '--unsupported-gpu']}),
        (2061, 'swaybg', {}),
    ], [
        (17, 'cosmic-comp', {}),
        (2055, 'cosmic-compositor', {}),
        (6900, 'cosmic-comp', {'state': 'R (running)',
                               'cmdline': ['/usr/libexec/cosmic-comp', '--debug']}),
    ]),
]


def test_cosmic_compositor_beside_another_desktop_keeps_its_result() -> bool:
    print('test_cosmic_compositor_beside_another_desktop_keeps_its_result')
    results_lst = []
    keys = ('DESKTOP_ENV', 'DE_MAJ_VER', 'WINDOW_MGR')
    for desktop_name, desktop_processes, cosmic_processes in OTHER_DESKTOPS_WITH_COSMIC:
        with _DetectionScene(processes=desktop_processes):
            alone_info = EnvironmentInfo().get_env_info()
        with _DetectionScene(processes=desktop_processes + cosmic_processes):
            beside_info = EnvironmentInfo().get_env_info()
        alone_values = tuple(alone_info[key] for key in keys)
        beside_values = tuple(beside_info[key] for key in keys)
        results_lst.append(_report(
            f"{desktop_name} with 'cosmic-comp' gives {beside_values}, "
            f"as without it {alone_values}",
            beside_values == alone_values and alone_values[0] not in ('cosmic', 'none_detected')))
    return _finish('test_cosmic_compositor_beside_another_desktop_keeps_its_result',
                   results_lst)


def test_desktop_variable_wins_over_cosmic_processes() -> bool:
    print('test_desktop_variable_wins_over_cosmic_processes')
    results_lst = []
    full_session = COSMIC_SESSIONS[1][1]
    cases = [
        ({'XDG_CURRENT_DESKTOP': 'KDE'}, 'kde'),
        ({'XDG_SESSION_DESKTOP': 'gnome'}, 'gnome'),
        ({'DESKTOP_SESSION': 'sway'}, 'sway'),
        ({'XDG_CURRENT_DESKTOP': 'X-Cinnamon:GNOME'}, 'cinnamon'),
        ({'XDG_CURRENT_DESKTOP': 'Regolith'}, 'regolith'),     # a name not in the table
    ]
    for env_vars, expected in cases:
        with _DetectionScene(processes=full_session, env_vars=env_vars):
            env_getter = EnvironmentInfo()
            env_getter._get_desktop_environment()
        results_lst.append(_report(f"{env_vars} with COSMIC running gives "
                                   f"{env_getter.DESKTOP_ENV!r}",
                                   env_getter.DESKTOP_ENV == expected))
    return _finish('test_desktop_variable_wins_over_cosmic_processes', results_lst)


def test_no_live_cosmic_compositor_of_this_user() -> bool:
    print('test_no_live_cosmic_compositor_of_this_user')
    results_lst = []
    cases = [
        ('other COSMIC programs only', [
            (400 + index, name, {}) for index, name in enumerate(COSMIC_SIDE_PROGRAMS)]),
        ('names close to the compositor', [
            (501, 'Cosmic-Comp', {}),
            (502, 'cosmic-compositor', {}),
            (503, 'cosmic-com', {}),
            (509, 'xcosmic-comp', {}),
        ]),
        ("another user's compositor (a greeter or a leftover session)", [
            (601, 'cosmic-comp', {'uid': OTHER_UID}),
            (602, 'cosmic-session', {}),
        ]),
        ('a zombie compositor', [
            (701, 'cosmic-comp', {'state': 'Z (zombie)'}),
        ]),
    ]
    for case_name, processes in cases:
        with _DetectionScene(processes=processes):
            env_getter = EnvironmentInfo()
            env_getter._get_desktop_environment()
        results_lst.append(_report(f"{case_name}: {env_getter.DESKTOP_ENV!r}",
                                   env_getter.DESKTOP_ENV == 'none_detected'))
    return _finish('test_no_live_cosmic_compositor_of_this_user', results_lst)


def test_empty_and_unreadable_process_list() -> bool:
    print('test_empty_and_unreadable_process_list')
    results_lst = []
    with _DetectionScene() as scene:
        info = scene.detect()
    results_lst.append(_report(f"only this process listed: desktop {info['DESKTOP_ENV']!r}",
                               info['DESKTOP_ENV'] == 'none_detected'))
    # Each of these holds a live 'cosmic-comp' of this user that detection cannot see
    roots_dir = tempfile.mkdtemp(prefix='toshy_test_cosmic_roots_')
    try:
        missing_root = os.path.join(roots_dir, 'missing')
        locked_root = os.path.join(roots_dir, 'locked')
        hiding_root = os.path.join(roots_dir, 'hiding')     # lists others, not this process
        for proc_root in (locked_root, hiding_root):
            os.mkdir(proc_root)
            _fake_process(proc_root, 1207, 'cosmic-comp')
        os.chmod(locked_root, 0o000)
        locked_readable = os.access(locked_root, os.R_OK)  # True only with root's rights
        for root_name, proc_root, problem_word in (
                ('missing', missing_root, 'Cannot list the processes'),
                ('unreadable', locked_root, 'Cannot list the processes'),
                ('hiding this process', hiding_root, 'does not show this process')):
            if proc_root == locked_root and locked_readable:
                print("  SKIP: running with root's rights, a mode 000 folder can be listed")
                continue
            with _DetectionScene(proc_root=proc_root) as scene:
                info = scene.detect()
                logged = list(scene.error_lines)
            results_lst.append(_report(
                f"{root_name} '/proc': desktop {info['DESKTOP_ENV']!r}, "
                f"wm {info['WINDOW_MGR']!r}, the problem logged",
                info['DESKTOP_ENV'] == 'none_detected'
                and info['WINDOW_MGR'] == 'wm_unidentified_by_logic'
                and any(problem_word in line for line in logged)))
    finally:
        os.chmod(os.path.join(roots_dir, 'locked'), 0o700)
        shutil.rmtree(roots_dir)
    return _finish('test_empty_and_unreadable_process_list', results_lst)


def test_cosmic_detection_runs_no_external_command() -> bool:
    print('test_cosmic_detection_runs_no_external_command')
    results_lst = []
    for env_vars in ({'XDG_SESSION_TYPE': 'wayland'},
                     {'XDG_SESSION_TYPE': 'wayland', 'XDG_CURRENT_DESKTOP': 'COSMIC'}):
        with _DetectionScene(processes=COSMIC_SESSIONS[1][1], env_vars=env_vars) as scene:
            info = scene.detect()
            commands = list(scene.recorder.commands)
            logged = list(scene.error_lines)
        results_lst.append(_report(
            f"{env_vars}: desktop version {info['DE_MAJ_VER']!r}, commands run {commands}, "
            f"no missing-command line logged",
            info['DE_MAJ_VER'] == 'no_logic_for_de' and commands == []
            and not any(word in line.casefold() for line in logged
                        for word in ("command '", 'command not found', 'dpkg'))))
    return _finish('test_cosmic_detection_runs_no_external_command', results_lst)


def main():
    results_lst = []
    for test_func in (test_cosmic_compositor_gives_cosmic_without_desktop_variable,
                      test_cosmic_compositor_beside_another_desktop_keeps_its_result,
                      test_desktop_variable_wins_over_cosmic_processes,
                      test_no_live_cosmic_compositor_of_this_user,
                      test_empty_and_unreadable_process_list,
                      test_cosmic_detection_runs_no_external_command):
        try:
            results_lst.append(test_func())
        except AssertionError as assert_err:
            print(f'  {assert_err}')
            results_lst.append(False)
    print(f'{results_lst.count(True)} of {len(results_lst)} tests passed')
    return 0 if all(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
