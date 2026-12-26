#!/usr/bin/env python3
"""
tests/test_steamos_scaffold.py

Checks 'nix/steamos-scaffold.sh', which writes a standalone Home Manager configuration for the
Toshy Nix runtime on SteamOS and prints the remaining install steps. It writes
'~/.config/home-manager/flake.nix' and 'home.nix' only when neither exists, never overwrites
or edits a file, and refuses on any distro but SteamOS.

Each case runs the script with bash in a scratch folder of its own: HOME is a stand-in home
there, USER a plain name, XDG_CONFIG_HOME unset (or set, in one case), and
TOSHY_SCAFFOLD_OS_RELEASE names an os-release file in the scratch folder (or a missing one),
so the host's '/etc/os-release' and the real home are never read or written. PATH holds only
the system folders. The script runs no sudo, Nix or Home Manager command, so no stand-ins
are needed.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261222'

import os
import sys
import stat
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR     # noqa: E402

SCAFFOLD_PATH = os.path.join(REPO_DIR, 'nix', 'steamos-scaffold.sh')
TIME_LIMIT_SECONDS = 30

STEAMOS_OS_RELEASE = (
    'NAME="SteamOS"\n'
    'PRETTY_NAME="SteamOS"\n'
    'VERSION_CODENAME=holo\n'
    'ID=steamos\n'
    'ID_LIKE=arch\n'
    'VARIANT_ID=steamdeck\n'
    'VERSION_ID=3.9.10\n'
    'BUILD_ID=20261217.1\n'
)

USER_NAME = 'deckhand'


class _Scratch:
    """A scratch folder with a stand-in home; removed afterwards (folders a case made
    unwritable are opened first)."""

    def __enter__(self):
        self.root = tempfile.mkdtemp(prefix='toshy-steamos-scaffold-')
        self.home = os.path.join(self.root, 'home')
        os.makedirs(self.home)
        self.os_release = os.path.join(self.root, 'os-release')
        self.write_os_release(STEAMOS_OS_RELEASE)
        self.hm_dir = os.path.join(self.home, '.config', 'home-manager')
        self.flake = os.path.join(self.hm_dir, 'flake.nix')
        self.home_nix = os.path.join(self.hm_dir, 'home.nix')
        return self

    def __exit__(self, *exc_info):
        for folder, dirs, _files in os.walk(self.root):
            for dir_name in dirs:
                os.chmod(os.path.join(folder, dir_name), 0o700)
        shutil.rmtree(self.root, ignore_errors=True)
        return False

    def write_os_release(self, text, mode='w'):
        with open(self.os_release, mode) as release_file:
            release_file.write(text)

    def run(self, *args, extra_env=None, os_release=None, script=SCAFFOLD_PATH):
        run_env = {
            'PATH': '/usr/bin:/bin',
            'HOME': self.home,
            'USER': USER_NAME,
            'LANG': 'C.UTF-8',
            'TOSHY_SCAFFOLD_OS_RELEASE': os_release or self.os_release,
        }
        run_env.update(extra_env or {})
        proc = subprocess.run(['bash', script, *args], env=run_env, cwd=self.root,
                                capture_output=True, text=True, timeout=TIME_LIMIT_SECONDS,
                                check=False)
        return proc.returncode, proc.stdout + proc.stderr

    def written_files(self):
        found = []
        for folder, _dirs, files in os.walk(self.home):
            found += [os.path.relpath(os.path.join(folder, name), self.home) for name in files]
        return sorted(found)


def _read(path):
    with open(path) as text_file:
        return text_file.read()


def _assert_steps_printed(output):
    """The remaining steps, in order, with the commands in full."""
    expected_in_order = [
        'passwd',
        f'sudo chown -R {USER_NAME} /nix',
        'https://nixos.org/nix/install) --no-daemon',
        '. ~/.nix-profile/etc/profile.d/nix.sh',
        "echo 'experimental-features = nix-command flakes' >> ~/.config/nix/nix.conf",
        'nix run github:nix-community/home-manager -- switch',
        f"cd '{REPO_DIR}'",
        './setup_toshy.py nix-install',
    ]
    position = 0
    for expected in expected_in_order:
        found_at = output.find(expected, position)
        assert found_at >= 0, (expected, output)
        position = found_at + len(expected)
    assert "steamos-readonly disable" in output     # named only to say it is not run
    assert 'read-only system stays as it is' in output, output
    assert "also writes a few files in '/etc'" in output, output


def test_fresh_home_gets_both_files():
    with _Scratch() as scratch:
        status, output = scratch.run()
        assert status == 0, output
        assert scratch.written_files() == [os.path.join('.config', 'home-manager', 'flake.nix'),
                                            os.path.join('.config', 'home-manager', 'home.nix')]
        flake_text = _read(scratch.flake)
        for expected in ('nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";',
                            'url = "github:nix-community/home-manager";',
                            'inputs.nixpkgs.follows = "nixpkgs";',
                            'toshy.url = "github:RedBearAK/toshy/main";',
                            'outputs = { nixpkgs, home-manager, toshy, ... }:',
                            f'homeConfigurations."{USER_NAME}"',
                            'toshy.homeModules.toshy',
                            '{ services.toshy.enable = true; }',
                            './home.nix'):
            assert expected in flake_text, (expected, flake_text)
        assert flake_text.count('{') == flake_text.count('}'), flake_text
        home_text = _read(scratch.home_nix)
        for expected in (f'home.username = "{USER_NAME}";',
                            f'home.homeDirectory = "{scratch.home}";',
                            'home.stateVersion = "25.11";',
                            'programs.home-manager.enable = true;'):
            assert expected in home_text, (expected, home_text)
        assert home_text.count('{') == home_text.count('}'), home_text
        assert f"Wrote '{scratch.flake}'." in output, output
        assert f"Wrote '{scratch.home_nix}'." in output, output
        _assert_steps_printed(output)
    return True


def test_dev_beta_and_url_options():
    with _Scratch() as scratch:
        status, output = scratch.run('--dev-beta')
        assert status == 0, output
        assert 'toshy.url = "github:RedBearAK/toshy/dev_beta";' in _read(scratch.flake)
    with _Scratch() as scratch:
        status, output = scratch.run('--toshy-url', 'path:/home/deck/toshy-branch')
        assert status == 0, output
        assert 'toshy.url = "path:/home/deck/toshy-branch";' in _read(scratch.flake)
    for bad_args in (['--toshy-url', 'github:a/b"; evil = "x'], ['--toshy-url', '$HOME'],
                        ['--toshy-url'], ['--dev-beta', 'extra'], ['--what']):
        with _Scratch() as scratch:
            status, output = scratch.run(*bad_args)
            assert status == 2, (bad_args, status, output)
            assert scratch.written_files() == [], (bad_args, scratch.written_files())
    return True


def test_xdg_config_home_is_followed():
    with _Scratch() as scratch:
        config_home = os.path.join(scratch.root, 'elsewhere config')
        os.makedirs(config_home)
        status, output = scratch.run(extra_env={'XDG_CONFIG_HOME': config_home + '/'})
        assert status == 0, output
        assert os.path.isfile(os.path.join(config_home, 'home-manager', 'flake.nix')), output
        assert os.path.isfile(os.path.join(config_home, 'home-manager', 'home.nix')), output
        assert scratch.written_files() == [], scratch.written_files()
    return True


def _assert_nothing_written_with(existing_names):
    with _Scratch() as scratch:
        os.makedirs(scratch.hm_dir)
        before = {}
        for name in existing_names:
            path = os.path.join(scratch.hm_dir, name)
            with open(path, 'w') as existing_file:
                existing_file.write(f'# my own {name}, irregular content {len(name) * 7}\n')
            before[path] = _read(path)
        status, output = scratch.run()
        assert status == 0, output
        assert 'Nothing was written.' in output, output
        for path, text in before.items():
            assert _read(path) == text, path
            assert f"Found '{path}'" in output, output
        for name in ('flake.nix', 'home.nix'):
            if name not in existing_names:
                assert not os.path.exists(os.path.join(scratch.hm_dir, name)), (name, output)
        # The lines to add by hand, then the steps
        assert 'toshy.url = "github:RedBearAK/toshy/main";' in output, output
        assert 'toshy.homeModules.toshy' in output, output
        assert '{ services.toshy.enable = true; }' in output, output
        _assert_steps_printed(output)
    return True


def test_existing_flake_alone_writes_nothing():
    return _assert_nothing_written_with(['flake.nix'])


def test_existing_home_nix_alone_writes_nothing():
    return _assert_nothing_written_with(['home.nix'])


def test_both_existing_write_nothing():
    return _assert_nothing_written_with(['home.nix', 'flake.nix'])


def test_dangling_link_counts_as_existing():
    with _Scratch() as scratch:
        os.makedirs(scratch.hm_dir)
        os.symlink(os.path.join(scratch.root, 'nowhere.nix'), scratch.flake)
        status, output = scratch.run()
        assert status == 0, output
        assert 'Nothing was written.' in output, output
        assert os.path.islink(scratch.flake) and not os.path.exists(scratch.home_nix)
        assert not os.path.exists(os.path.join(scratch.root, 'nowhere.nix'))
    return True


def test_home_manager_path_that_is_a_file():
    with _Scratch() as scratch:
        os.makedirs(os.path.dirname(scratch.hm_dir))
        with open(scratch.hm_dir, 'w') as odd_file:
            odd_file.write('not a folder\n')
        status, output = scratch.run()
        assert status == 1, output
        assert f"'{scratch.hm_dir}' exists and is not a folder" in output, output
        assert _read(scratch.hm_dir) == 'not a folder\n'
    return True


def test_unwritable_config_folder():
    with _Scratch() as scratch:
        config_dir = os.path.dirname(scratch.hm_dir)
        os.makedirs(config_dir)
        os.chmod(config_dir, stat.S_IRUSR | stat.S_IXUSR)
        status, output = scratch.run()
        assert status == 1, output
        assert f"Could not create the folder '{scratch.hm_dir}'" in output, output
        assert not os.path.exists(scratch.hm_dir)
    return True


def test_unwritable_home_manager_folder():
    with _Scratch() as scratch:
        os.makedirs(scratch.hm_dir)
        os.chmod(scratch.hm_dir, stat.S_IRUSR | stat.S_IXUSR)
        status, output = scratch.run()
        assert status == 1, output
        assert f"Could not write '{scratch.flake}'" in output, output
        assert not os.path.exists(scratch.flake) and not os.path.exists(scratch.home_nix)
    return True


def test_other_distros_refused():
    other_releases = [
        'NAME="Arch Linux"\nID=arch\nBUILD_ID=rolling\n',
        'NAME="NixOS"\nID=nixos\nVERSION_ID="25.11"\n',
        'NAME="Bazzite"\nID=bazzite\nID_LIKE="fedora"\n',
        # SteamOS only in ID_LIKE or the name: not SteamOS
        'NAME="SteamOS"\nID=holoiso\nID_LIKE="steamos arch"\n',
    ]
    for release_text in other_releases:
        with _Scratch() as scratch:
            scratch.write_os_release(release_text)
            status, output = scratch.run()
            assert status == 1, (release_text, output)
            assert 'This script is for SteamOS only.' in output, output
            assert 'Nothing was written.' in output, output
            assert scratch.written_files() == [], release_text
    return True


def test_missing_or_malformed_os_release_refused():
    malformed = [
        '',                                             # empty
        'NAME="SteamOS"\nID_LIKE=arch\n',              # no ID line
        'ID=steamos\nID=arch\n',                        # two ID lines
        'ID= steamos\n',                                # space after '='
        'ID="steamos\n',                                # unbalanced quote
        'ID=SteamOS\n',                                 # capitals are not an os-release ID
        'ID=$(echo steamos)\n',                         # never run
        'ID="steamos"x\n',                              # text after the quote
    ]
    for release_text in malformed:
        with _Scratch() as scratch:
            scratch.write_os_release(release_text)
            status, output = scratch.run()
            assert status == 1, (release_text, output)
            assert 'Nothing was written.' in output, (release_text, output)
            assert scratch.written_files() == [], release_text
    # Bytes that are not text
    with _Scratch() as scratch:
        scratch.write_os_release(b'\xff\xfeID=\x00steamos\n', mode='wb')
        status, output = scratch.run()
        assert status == 1, output
        assert scratch.written_files() == []
    # Missing file, and a folder in its place
    with _Scratch() as scratch:
        status, output = scratch.run(os_release=os.path.join(scratch.root, 'no-such-file'))
        assert status == 1, output
        assert "Cannot read the os-release file" in output, output
        assert scratch.written_files() == []
        folder_path = os.path.join(scratch.root, 'a-folder')
        os.makedirs(folder_path)
        status, output = scratch.run(os_release=folder_path)
        assert status == 1, output
        assert scratch.written_files() == []
    # Quoted forms that are fine
    for release_text in ('ID="steamos"\n', "ID='steamos'\n", 'NAME=x\nID=steamos\nID_LIKE=arch\n'):
        with _Scratch() as scratch:
            scratch.write_os_release(release_text)
            status, output = scratch.run()
            assert status == 0, (release_text, output)
    return True


def _git(folder, *args):
    git_env = {'PATH': '/usr/bin:/bin', 'HOME': folder, 'GIT_CONFIG_NOSYSTEM': '1',
                'LANG': 'C.UTF-8'}
    return subprocess.run(['git', '-C', folder, *args], env=git_env, capture_output=True,
                            text=True, timeout=TIME_LIMIT_SECONDS, check=True).stdout.strip()


def _copy_of_the_scaffold(scratch, as_checkout_on=None):
    """A Toshy folder in the scratch folder with the scaffold in 'nix/'; a git checkout on
    branch 'as_checkout_on' with one commit when given. Returns (script path, short rev)."""
    toshy_dir = os.path.join(scratch.root, 'toshy copy')
    os.makedirs(os.path.join(toshy_dir, 'nix'))
    script_path = os.path.join(toshy_dir, 'nix', 'steamos-scaffold.sh')
    shutil.copy(SCAFFOLD_PATH, script_path)
    short_rev = None
    if as_checkout_on is not None:
        _git(toshy_dir, 'init', '-q', '-b', as_checkout_on)
        _git(toshy_dir, 'add', '-A')
        _git(toshy_dir, '-c', 'user.name=Scaffold Test', '-c', 'user.email=test@example.invalid',
                'commit', '-q', '-m', 'one commit')
        short_rev = _git(toshy_dir, 'rev-parse', '--short', 'HEAD')
    return script_path, toshy_dir, short_rev


SAME_REVISION_LINE = 'must come from the same Toshy revision.'


def test_revision_note_for_each_checkout():
    if shutil.which('git') is None:
        return True
    cases = [
        # (branch or None, options, expected text, unexpected text)
        (None, (), 'is not a git checkout', 'WARNING'),
        ('main', (), "The Toshy input follows main as well", 'WARNING'),
        ('dev_beta', (), "Use the\n'--dev-beta' option", 'follows dev_beta as well'),
        ('dev_beta', ('--dev-beta',), 'The Toshy input follows dev_beta as well', 'WARNING'),
        ('feature-thing', (), "or '--toshy-url path:", 'follows main as well'),
        ('feature-thing', ('--toshy-url', 'path:/somewhere/else'), 'is a checkout of branch',
            'WARNING'),
        # An input given with '--toshy-url' gets no warning on any branch
        ('dev_beta', ('--toshy-url', 'path:/somewhere/else'), 'is a checkout of branch',
            'WARNING'),
        ('feature-thing', ('--toshy-url', 'github:someone/toshy/feature-thing'),
            'is a checkout of branch', 'WARNING'),
        ('main', ('--toshy-url', 'path:/somewhere/else'), 'is a checkout of branch', 'WARNING'),
    ]
    for branch, options, expected, unexpected in cases:
        with _Scratch() as scratch:
            script_path, toshy_dir, short_rev = _copy_of_the_scaffold(scratch, branch)
            status, output = scratch.run(*options, script=script_path)
            label = (branch, options, output)
            assert status == 0, label
            assert SAME_REVISION_LINE in output, label
            assert expected in output, label
            assert unexpected not in output, label
            assert f"Toshy folder:      '{toshy_dir}'" in output, label
            if branch is not None:
                assert (f"checkout of branch '{branch}' at revision '{short_rev}'."
                        in output), label
            # The note comes before the files are written
            assert output.index(SAME_REVISION_LINE) < output.index('Wrote '), label
    # A folder inside some other checkout is not taken for a Toshy checkout
    with _Scratch() as scratch:
        _git(scratch.root, 'init', '-q', '-b', 'main')
        script_path, _toshy_dir, _short_rev = _copy_of_the_scaffold(scratch)
        status, output = scratch.run(script=script_path)
        assert status == 0 and 'is not a git checkout' in output, output
    return True


def test_odd_user_or_home_refused():
    with _Scratch() as scratch:
        status, output = scratch.run(extra_env={'USER': 'deck"; x'})
        assert status == 1, output
        assert scratch.written_files() == []
        status, output = scratch.run(extra_env={'USER': ''})
        assert status == 1, output
        status, output = scratch.run(extra_env={'HOME': 'relative/home'})
        assert status == 1, output
        assert scratch.written_files() == []
    return True


def main():
    tests = [
        test_fresh_home_gets_both_files,
        test_dev_beta_and_url_options,
        test_xdg_config_home_is_followed,
        test_existing_flake_alone_writes_nothing,
        test_existing_home_nix_alone_writes_nothing,
        test_both_existing_write_nothing,
        test_dangling_link_counts_as_existing,
        test_home_manager_path_that_is_a_file,
        test_unwritable_config_folder,
        test_unwritable_home_manager_folder,
        test_other_distros_refused,
        test_missing_or_malformed_os_release_refused,
        test_revision_note_for_each_checkout,
        test_odd_user_or_home_refused,
    ]
    passed = 0
    for test in tests:
        try:
            result = test()
        except AssertionError as assert_err:
            print(f'  {assert_err!a}')
            result = False
        print(f"{'PASS' if result else 'FAIL'}: {test.__name__}")
        passed += bool(result)
    print(f'\n{passed}/{len(tests)} passed')
    return 0 if passed == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
