#!/usr/bin/env python3
"""
tests/test_toshy_tweaks_command.py

Tests for 'scripts/bin/toshy-tweaks.sh', the menu of scripts that change settings, and for
'scripts/plasma-fixer-main.sh', which runs four of them. Copies of the two run in a scratch
folder where every tweak is a stand-in that only writes a line to a log, with a PATH that
holds a stand-in 'sudo', stand-in 'kwriteconfig' commands and a few plain tools; no real
tweak runs. The menu they share is tested in 'test_toshy_tools_command.py'.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261229'

import os
import sys
import shlex
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, TESTS_DIR     # noqa: E402
sys.path.insert(0, TESTS_DIR)
sys.dont_write_bytecode = True

import test_toshy_tools_command as tools_test     # noqa: E402

SCRIPTS_DIR = os.path.join(SHIPPED_DIR, 'scripts')
SCRIPT_PATH = os.path.join(SCRIPTS_DIR, 'bin', 'toshy-tweaks.sh')
FIXER_MAIN = 'plasma-fixer-main.sh'
FIXERS = ['plasma-dolphin-fixer.sh', 'plasma-konsole-fixer.sh', 'plasma-krunner-fixer.sh',
            'plasma-task-switcher-fixer.sh']
PLAIN_TOOLS = ('bash', 'cat', 'env', 'readlink', 'stty')

PLASMA_TWEAKS = ('plasma-all', 'dolphin', 'konsole', 'krunner', 'task-switcher', 'app-windows')
QUESTION = 'now? [y/N]: '


def _table_rows() -> 'list[tuple[str, str]]':
    with open(SCRIPT_PATH, 'r', encoding='utf-8') as script_file:
        table_text = script_file.read().split('\nTWEAKS=(\n', 1)[1].split('\n)\n', 1)[0]
    rows = [line.strip().strip('"') for line in table_text.splitlines()]
    return [tuple(part.strip() for part in row.split('|')[:2])
            for row in rows if not row.startswith('=')]


class _Scratch:
    """'command' starts the copy of 'toshy-tweaks' with an environment of its own."""

    def __init__(self, kde_version: str = '6', desktop: str = 'Cutefish'):
        self.kde_version = kde_version
        self.desktop = desktop

    def __enter__(self):
        self.root = tempfile.mkdtemp(prefix='toshy-tweaks-command-')
        self.scripts_dir = os.path.join(self.root, 'moved install', 'scripts')
        self.start_dir = os.path.join(self.root, 'start')
        self.log_path = os.path.join(self.root, 'log')
        tool_dir = os.path.join(self.root, 'tools')
        bin_dir = os.path.join(self.scripts_dir, 'bin')
        for folder in (bin_dir, self.start_dir, tool_dir):
            os.makedirs(folder)
        shutil.copy2(SCRIPT_PATH, bin_dir)
        shutil.copy2(tools_test.MENU_PATH, self.scripts_dir)
        for _name, file_name in _table_rows():
            self.stand_in(os.path.join(bin_dir, file_name))
        for tool in PLAIN_TOOLS:
            os.symlink(shutil.which(tool), os.path.join(tool_dir, tool))
        for tool in ('sudo', 'kwriteconfig5', 'kwriteconfig6', 'kwriteconfig7'):
            self.stand_in(os.path.join(tool_dir, tool))

        self.env_words = ['env', '-i', f'PATH={tool_dir}', f'HOME={self.root}', 'TERM=dumb']
        if self.kde_version:
            self.env_words.append(f'KDE_SESSION_VERSION={self.kde_version}')
        if self.desktop:
            self.env_words.append(f'XDG_CURRENT_DESKTOP={self.desktop}')
        self.command = os.path.join(self.root, 'toshy-tweaks')
        self._write(self.command, '#!/bin/sh\nexec ' + shlex.join(
            [*self.env_words, os.path.join(bin_dir, 'toshy-tweaks.sh')]) + ' "$@"\n')
        return self

    def __exit__(self, *_exc_info):
        shutil.rmtree(self.root, ignore_errors=True)

    @staticmethod
    def _write(file_path: str, text: str):
        with open(file_path, 'w', encoding='utf-8') as script_file:
            script_file.write(text)
        os.chmod(file_path, 0o755)

    def stand_in(self, file_path: str, status: int = 0):
        """A script that logs its own name and arguments, and changes nothing."""
        self._write(file_path, '#!/bin/sh\n'
                    f'echo "${{0##*/}} $*" >> {shlex.quote(self.log_path)}\nexit {status}\n')

    def run(self, *args: str, typed: str = '') -> 'subprocess.CompletedProcess':
        return subprocess.run([self.command, *args], cwd=self.start_dir, timeout=20,
                              input=typed, capture_output=True, text=True)

    def log(self) -> 'list[str]':
        """The lines logged since the last call."""
        if not os.path.exists(self.log_path):
            return []
        with open(self.log_path, 'r', encoding='utf-8') as log_file:
            lines = [line.strip() for line in log_file]
        os.remove(self.log_path)
        return lines


def test_every_row_has_its_file_and_its_text():
    rows = _table_rows()
    assert len({name for name, _file in rows}) == len(rows) > 5, rows
    with _Scratch() as scratch:
        for name, file_name in rows:
            file_path = os.path.join(SCRIPTS_DIR, 'bin', file_name)
            assert os.path.isfile(file_path) and os.access(file_path, os.X_OK), (name, file_path)
            result = scratch.run(name)
            assert 'undo' in result.stdout.lower(), (name, result)
            assert (result.returncode, scratch.log()) == (1, []), (name, result)
    return True


def test_direct_run_only_after_yes():
    with _Scratch() as scratch:
        for typed in ('', '\n', 'n\n', 'maybe y\n', 'yesterday\n'):
            result = scratch.run('konsole', typed=typed)
            assert (result.returncode, scratch.log()) == (1, []), (typed, result)
            assert 'Nothing was changed.' in result.stdout, (typed, result)
        for typed in ('y\n', 'YES\n', ' y \n'):
            result = scratch.run('konsole', typed=typed)
            assert result.returncode == 0, (typed, result)
            assert scratch.log() == ['plasma-konsole-fixer.sh'], typed
        scratch.stand_in(os.path.join(scratch.scripts_dir, 'bin', 'toshy-fnmode.sh'), status=5)
        assert scratch.run('toshy-fnmode', '-P', '2', typed='y\n').returncode == 5
        assert scratch.log() == ['toshy-fnmode.sh -P 2']
    return True


def test_tweaks_that_need_a_value():
    prefix = 'kglobalaccel-current-app.sh'
    with _Scratch() as scratch:
        assert scratch.run('app-windows', typed='swap\ny\n').returncode == 0
        assert scratch.run('app-windows', 'reset', typed='y\n').returncode == 0
        assert scratch.log() == [f'{prefix} swap', f'{prefix} reset']
        for args, typed in (((), '\ny\n'), ((), 'swop\ny\n'), (('swap', 'reset'), 'y\n')):
            assert scratch.run('app-windows', *args, typed=typed).returncode == 1, (args, typed)
            assert scratch.log() == [], (args, typed)

        assert scratch.run('startup-sound', typed='50%\nn\n').returncode == 1
        assert scratch.log() == []
        assert scratch.run('startup-sound', typed='50%\ny\n').returncode == 0
        logged, = scratch.log()
        assert logged.endswith('set-mac-startup-sound-volume.sh 50%'), logged
        assert logged.startswith('sudo -- /') or os.geteuid() == 0, logged
    return True


def test_plasma_tweaks_are_refused_elsewhere():
    with _Scratch(kde_version='') as scratch:
        assert 'this session is not Plasma' in scratch.run('--list').stdout
        for name in PLASMA_TWEAKS:
            result = scratch.run(name, typed='y\ny\n')
            assert (result.returncode, scratch.log()) == (1, []), (name, result)
            assert 'not Plasma' in result.stderr, (name, result)
        assert scratch.run('touchbar', typed='y\n').returncode == 0
        assert scratch.log() == ['toshy-touchbar.sh']
    return True


def test_the_cutefish_tweak_is_refused_elsewhere():
    for desktop in ('', 'KDE', 'cutefish-like'):
        with _Scratch(desktop=desktop) as scratch:
            assert 'this session is not Cutefish' in scratch.run('--list').stdout, desktop
            result = scratch.run('cutefish-keys', typed='y\n')
            assert (result.returncode, scratch.log()) == (1, []), (desktop, result)
            assert 'not Cutefish' in result.stderr, (desktop, result)
    with _Scratch(kde_version='') as scratch:
        assert 'not Cutefish' not in scratch.run('--list').stdout
        assert scratch.run('cutefish-keys', typed='y\n').returncode == 0
        assert scratch.log() == ['toshy-cutefish-keys.sh']
    return True


def test_menu_asks_before_it_runs():
    with _Scratch() as scratch:
        menu = tools_test._Menu(scratch)
        try:
            menu.expect(tools_test.PROMPT)
            menu.send('krunner\n')
            assert 'krunnerrc' in menu.expect(QUESTION)
            menu.send('\n')
            assert 'Nothing was changed.' in menu.expect(tools_test.RETURN_PROMPT)
            assert scratch.log() == []
            menu.send(' ')
            menu.expect(tools_test.PROMPT)
            menu.send('3\n')
            assert 'konsolerc' in menu.expect(QUESTION)
            menu.send('y\n')
            menu.expect(tools_test.RETURN_PROMPT)
            assert scratch.log() == ['plasma-konsole-fixer.sh']
            menu.send(' ')
            menu.expect(tools_test.PROMPT)
            menu.send('dolphin\n')
            menu.expect(QUESTION)
            menu.send('\x03')                       # Ctrl+C at the question runs nothing
            assert menu.exit_status() == 130
            assert scratch.log() == []
        finally:
            menu.close()
    return True


def test_menus_change_to_each_other():
    with _Scratch() as scratch:
        tools_path = os.path.join(scratch.scripts_dir, 'bin', 'toshy-tools.sh')
        menu = tools_test._Menu(scratch)
        try:
            menu.expect(tools_test.PROMPT)
            menu.send('t\n')                        # missing: named, and asked again
            assert f"missing: '{tools_path}'" in menu.expect(tools_test.PROMPT)
            shutil.copy(tools_test.SCRIPT_PATH, tools_path)
            os.chmod(tools_path, 0o644)
            menu.send('t\n')
            assert f"not executable: '{tools_path}'" in menu.expect(tools_test.PROMPT)
            os.chmod(tools_path, 0o755)
            for typed, title in (('t', 'Toshy checks and reports'), ('T', 'Toshy tweaks'),
                                 ('t', 'Toshy checks and reports')):
                menu.send(f'{typed}\n')
                assert title in menu.expect(tools_test.PROMPT), typed
                # The same process: the menus do not stack up
                with open(f'/proc/{menu.pid}/cmdline', 'r', encoding='utf-8') as cmdline_file:
                    running = 'toshy-tools.sh' if 'checks' in title else 'toshy-tweaks.sh'
                    assert running in cmdline_file.read(), typed
            menu.send('\x03')
            assert menu.exit_status() == 130
        finally:
            menu.close()
    return True


def test_fixer_main_from_any_folder_and_with_failures():
    def run_main() -> 'subprocess.CompletedProcess':
        return subprocess.run([*scratch.env_words, link_path], cwd=scratch.start_dir, timeout=20,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True)

    for kde_version, status, expected in (('5', 0, FIXERS), ('6', 0, FIXERS),
                                          ('7', 1, []), ('', 1, [])):
        with _Scratch(kde_version) as scratch:
            shutil.copy2(os.path.join(SCRIPTS_DIR, FIXER_MAIN), scratch.scripts_dir)
            link_path = os.path.join(scratch.root, 'all-fixers')
            os.symlink(os.path.join(scratch.scripts_dir, FIXER_MAIN), link_path)
            result = run_main()
            assert result.returncode == status, (kde_version, result)
            assert scratch.log() == expected, (kde_version, result)
            if kde_version == '6':
                scratch.stand_in(os.path.join(scratch.scripts_dir, FIXERS[1]), status=4)
                os.remove(os.path.join(scratch.scripts_dir, FIXERS[2]))
                result = run_main()
                assert result.returncode == 1, result
                assert scratch.log() == [FIXERS[0], FIXERS[1], FIXERS[3]], result
                assert f'{FIXERS[1]} {FIXERS[2]}\n' in result.stdout, result
    return True


def test_fixer_reports_a_failed_write():
    """One setting that cannot be written: the others are, and the script ends with 1.
    (The one for Konsole is tested in 'test_plasma_konsole_fixer.py'.)"""
    for name, fails_on in ((FIXERS[0], 'PreviewSize'), (FIXERS[2], 'historyBehavior')):
        for marker, status in ((fails_on, 1), ('no such key', 0)):
            with _Scratch('6') as scratch:
                writes_path = os.path.join(scratch.root, 'writes')
                tool_dir = os.path.join(scratch.root, 'writer')
                os.mkdir(tool_dir)
                tool_path = os.path.join(tool_dir, 'kwriteconfig6')
                with open(tool_path, 'w', encoding='utf-8') as tool_file:
                    tool_file.write(f"#!/bin/sh\necho x >> '{writes_path}'\n"
                                    f"case \"$*\" in *'{marker}'*) exit 1 ;; esac\n")
                os.chmod(tool_path, 0o755)
                scratch.stand_in(os.path.join(tool_dir, 'gdbus'))     # no signal leaves the test
                script_path = os.path.join(SCRIPTS_DIR, name)
                result = subprocess.run(['bash', script_path], cwd=scratch.start_dir, timeout=20,
                                        env={'PATH': f"{tool_dir}{os.pathsep}{os.environ['PATH']}",
                                             'HOME': scratch.root, 'KDE_SESSION_VERSION': '6'},
                                        stdin=subprocess.DEVNULL, capture_output=True, text=True)
                assert result.returncode == status, (name, marker, result)
                with open(script_path, encoding='utf-8') as script_file:
                    expected = script_file.read().count('"$kwriteconfig_cmd" --file')
                with open(writes_path, encoding='utf-8') as writes_file:
                    assert len(writes_file.readlines()) == expected, (name, marker)
    return True


def main() -> int:
    test_fns = [
        test_every_row_has_its_file_and_its_text,
        test_direct_run_only_after_yes,
        test_tweaks_that_need_a_value,
        test_plasma_tweaks_are_refused_elsewhere,
        test_the_cutefish_tweak_is_refused_elsewhere,
        test_menu_asks_before_it_runs,
        test_menus_change_to_each_other,
        test_fixer_main_from_any_folder_and_with_failures,
        test_fixer_reports_a_failed_write,
    ]
    passed_cnt = 0
    for test_fn in test_fns:
        try:
            passed_cnt += bool(test_fn())
        except AssertionError as test_err:
            print(f'FAILED: {test_fn.__name__}: {test_err}')
    print(f'{passed_cnt} of {len(test_fns)} passed')
    return 0 if passed_cnt == len(test_fns) else 1


if __name__ == '__main__':
    sys.exit(main())


# End of file #
