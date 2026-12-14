#!/usr/bin/env python3
"""
tests/test_runtime_link_state.py

Checks that runtime_link_state() in 'setup_toshy.py' decides about the Home Manager runtime
link the same way the launcher seam 'scripts/toshy-runtime-env.sh' does. Both look at
'$XDG_STATE_HOME/toshy/runtime' first (when XDG_STATE_HOME is an absolute path other than
'~/.local/state') and at '~/.local/state/toshy/runtime' second, and the first place with
anything there is the link. Each case builds a scratch home folder, asks runtime_link_state()
for its verdict (absent, broken or valid) and the place it took, then sources the seam in
bash with the same home, XDG_STATE_HOME and working folder and compares. Every scratch home also has
a usable venv at '~/.config/toshy/.venv', so the seam's choice can be read back: it exports
the link path when it takes a valid link, the venv path when there is no link, and returns
non-zero when it takes a link without a usable 'bin/python'.

'setup_toshy.py' is a script, but its install sequence runs only under "__main__", so it is
imported here as a module. Importing it still sanitizes PATH, overrides print(), installs
signal handlers and, inside a venv, drops the venv from sys.path and resets sys.prefix; the
test restores the environment, print(), sys.path and sys.prefix right after the import. The
logger is stubbed before the import, the same way the sibling test files do it.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261213'

import os
import sys
import types
import shutil
import builtins
import tempfile
import subprocess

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

# At import the script may drop a marker file into XDG_RUNTIME_DIR; point that at a scratch
# folder, and put the environment and print() back afterwards. Inside a venv the script also
# removes the venv's folders from sys.path and resets sys.prefix; put those back too, or every
# test module imported after this one in the same process loses the venv's packages.
_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-link-test-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix
shutil.rmtree(_import_runtime_dir, ignore_errors=True)

SEAM_PATH = os.path.join(REPO_DIR, 'scripts', 'toshy-runtime-env.sh')


def _make_python(bin_parent, executable=True):
    """Create '<bin_parent>/bin/python' (a stand-in: the seam only tests it with '-x')."""
    bin_dir = os.path.join(bin_parent, 'bin')
    os.makedirs(bin_dir, exist_ok=True)
    python_path = os.path.join(bin_dir, 'python')
    with open(python_path, 'w') as python_file:
        python_file.write('#!/bin/sh\nexit 0\n')
    os.chmod(python_path, 0o755 if executable else 0o644)


def _seam_verdict(home_path, state_home=None, work_dir=None):
    """Source the seam with this home and return 'valid', 'absent' or 'broken' as the seam
    decided, plus the exported runtime folder (None when the seam returned non-zero) and
    the seam's error text."""
    seam_env = {key: value for key, value in os.environ.items()
                if key not in ('TOSHY_RUNTIME_DIR', 'XDG_STATE_HOME', 'TOSHY_PYTHON')}
    seam_env['HOME'] = home_path
    if state_home is not None:
        seam_env['XDG_STATE_HOME'] = state_home
    script = f'source \'{SEAM_PATH}\' || exit 3; printf "%s" "$TOSHY_RUNTIME_DIR"'
    proc = subprocess.run(['bash', '-c', script], env=seam_env, cwd=work_dir,
                            capture_output=True, text=True, check=False)
    _seam_verdict.last_stderr = proc.stderr
    if proc.returncode == 3:
        return 'broken', None
    assert proc.returncode == 0, f'seam exited {proc.returncode}: {proc.stderr!r}'
    venv_path = os.path.join(home_path, '.config', 'toshy', '.venv')
    if proc.stdout == venv_path:
        return 'absent', proc.stdout
    return 'valid', proc.stdout


def _installer_verdict(home_path, state_home=None, work_dir=None):
    """Call runtime_link_state() with this home, XDG_STATE_HOME and working folder; put all
    three back after."""
    saved_home_dir = installer.home_dir
    saved_state_home = os.environ.pop('XDG_STATE_HOME', None)
    saved_work_dir = os.getcwd()
    try:
        installer.home_dir = home_path
        if state_home is not None:
            os.environ['XDG_STATE_HOME'] = state_home
        if work_dir is not None:
            os.chdir(work_dir)
        return installer.runtime_link_state()
    finally:
        os.chdir(saved_work_dir)
        installer.home_dir = saved_home_dir
        os.environ.pop('XDG_STATE_HOME', None)
        if saved_state_home is not None:
            os.environ['XDG_STATE_HOME'] = saved_state_home


def _check_case(case_name, build_fn, expected_state, use_state_home=False, empty_state_home=False):
    """Build a scratch home with build_fn(home, link_path, scratch) and compare verdicts.
    With empty_state_home, XDG_STATE_HOME is set to the empty string, which both sides treat
    as unset."""
    scratch_path = tempfile.mkdtemp(prefix='toshy-link-test-')
    try:
        home_path = os.path.join(scratch_path, 'home')
        _make_python(os.path.join(home_path, '.config', 'toshy', '.venv'))
        state_home = os.path.join(scratch_path, 'state-elsewhere') if use_state_home else None
        if empty_state_home:
            state_home = ''
        state_dir = state_home or os.path.join(home_path, '.local', 'state')
        link_path = os.path.join(state_dir, 'toshy', 'runtime')
        os.makedirs(os.path.dirname(link_path), exist_ok=True)
        build_fn(home_path, link_path, scratch_path)

        installer_link, installer_state = _installer_verdict(home_path, state_home)
        seam_state, seam_dir = _seam_verdict(home_path, state_home)

        assert installer_link == link_path, (
            f'{case_name}: installer link {installer_link!r}, expected {link_path!r}')
        assert installer_state == expected_state, (
            f'{case_name}: installer says {installer_state!r}, expected {expected_state!r}')
        assert seam_state == installer_state, (
            f'{case_name}: seam says {seam_state!r}, installer says {installer_state!r}')
        if seam_state == 'valid':
            assert seam_dir == link_path, f'{case_name}: seam took {seam_dir!r}'
        return True
    finally:
        shutil.rmtree(scratch_path, ignore_errors=True)


# XDG_STATE_HOME values for the two-place cases. 'moved' is a folder outside the home,
# 'default' and 'default-slashes' name '~/.local/state' itself, 'relative' is a relative
# path that exists under the working folder, 'empty' is the empty string.
STATE_HOME_KINDS = ('unset', 'moved', 'default', 'default-slashes', 'relative', 'empty')


def state_home_for(state_home_kind, home_path, scratch_path):
    """The XDG_STATE_HOME value for a kind of STATE_HOME_KINDS (None for 'unset'), and the
    folder its link would be under when the readers took it (None when they must not)."""
    if state_home_kind == 'unset':
        return None, None
    if state_home_kind == 'moved':
        state_home = os.path.join(scratch_path, 'state-elsewhere')
        return state_home, state_home
    if state_home_kind == 'default':
        return os.path.join(home_path, '.local', 'state'), None
    if state_home_kind == 'default-slashes':
        return os.path.join(home_path, '.local', 'state') + '//', None
    if state_home_kind == 'relative':
        # Under the working folder (the scratch folder), so a reader that wrongly took the
        # relative path would find the link put there.
        return 'state-relative', None
    if state_home_kind == 'empty':
        return '', None
    raise ValueError(f'unknown state home kind {state_home_kind!r}')


def _check_places_case(case_name, state_home_kind, build_fn, expected_state, expected_place):
    """Build a scratch home with build_fn(home, xdg_link, default_link, scratch), where
    xdg_link is the '$XDG_STATE_HOME/toshy/runtime' path as XDG_STATE_HOME spells it (also
    for kinds the readers must ignore; None when unset), and compare the verdicts and places
    of runtime_link_state() and the seam. expected_place is 'xdg' or 'default': the place
    the link must be taken from, or for 'absent' the place runtime_link_state() names."""
    scratch_path = tempfile.mkdtemp(prefix='toshy-link-test-')
    try:
        home_path = os.path.join(scratch_path, 'home')
        _make_python(os.path.join(home_path, '.config', 'toshy', '.venv'))
        state_home, taken_state_dir = state_home_for(state_home_kind, home_path, scratch_path)
        default_link = os.path.join(home_path, '.local', 'state', 'toshy', 'runtime')
        xdg_link = None
        if state_home:
            xdg_link = os.path.join(scratch_path, state_home, 'toshy', 'runtime')
            os.makedirs(os.path.dirname(xdg_link), exist_ok=True)
        os.makedirs(os.path.dirname(default_link), exist_ok=True)
        build_fn(home_path, xdg_link, default_link, scratch_path)

        if expected_place == 'xdg':
            assert taken_state_dir is not None, f'{case_name}: case expects an ignored place'
            expected_link = os.path.join(taken_state_dir, 'toshy', 'runtime')
        else:
            expected_link = default_link

        installer_link, installer_state = _installer_verdict(home_path, state_home, scratch_path)
        seam_state, seam_dir = _seam_verdict(home_path, state_home, scratch_path)

        assert installer_state == expected_state, (
            f'{case_name}: installer says {installer_state!r}, expected {expected_state!r}')
        assert installer_link == expected_link, (
            f'{case_name}: installer link {installer_link!r}, expected {expected_link!r}')
        assert seam_state == installer_state, (
            f'{case_name}: seam says {seam_state!r}, installer says {installer_state!r}')
        if seam_state == 'valid':
            assert seam_dir == expected_link, f'{case_name}: seam took {seam_dir!r}'
        if seam_state == 'broken':
            assert f'runtime link: {expected_link}\n' in _seam_verdict.last_stderr, (
                f'{case_name}: seam error does not name {expected_link!r}: '
                f'{_seam_verdict.last_stderr!r}')
        return True
    finally:
        shutil.rmtree(scratch_path, ignore_errors=True)


def _build_no_link(home_path, link_path, scratch_path):
    pass


def _build_dangling_link(home_path, link_path, scratch_path):
    os.symlink(os.path.join(scratch_path, 'store', 'gone-runtime'), link_path)


def _build_link_without_python(home_path, link_path, scratch_path):
    target_path = os.path.join(scratch_path, 'store', 'runtime-without-python')
    os.makedirs(os.path.join(target_path, 'lib'))
    os.symlink(target_path, link_path)


def _build_link_with_python(home_path, link_path, scratch_path):
    target_path = os.path.join(scratch_path, 'store', 'runtime-with-python')
    _make_python(target_path)
    os.symlink(target_path, link_path)


def _build_real_folder_with_python(home_path, link_path, scratch_path):
    _make_python(link_path)


def _build_link_with_python_not_executable(home_path, link_path, scratch_path):
    target_path = os.path.join(scratch_path, 'store', 'runtime-python-not-executable')
    _make_python(target_path, executable=False)
    os.symlink(target_path, link_path)


def test_no_link():
    return _check_case('no link', _build_no_link, 'absent')


def test_dangling_link():
    return _check_case('dangling link', _build_dangling_link, 'broken')


def test_link_without_python():
    return _check_case('link to a folder without bin/python',
                        _build_link_without_python, 'broken')


def test_link_with_python():
    return _check_case('link to a folder with executable bin/python',
                        _build_link_with_python, 'valid')


def test_real_folder_with_python():
    return _check_case('real folder in place of the link, with executable bin/python',
                        _build_real_folder_with_python, 'valid')


def test_python_not_executable():
    return _check_case('link with a bin/python that is not executable',
                        _build_link_with_python_not_executable, 'broken')


def test_link_under_xdg_state_home():
    return _check_case('valid link under a non-default XDG_STATE_HOME',
                        _build_link_with_python, 'valid', use_state_home=True)


def test_link_with_empty_xdg_state_home():
    return _check_case('valid link at the default place, XDG_STATE_HOME set to the empty string',
                        _build_link_with_python, 'valid', empty_state_home=True)


# Two-place builders: build_fn(home, xdg_link, default_link, scratch).

def _build_valid_at_default_only(home_path, xdg_link, default_link, scratch_path):
    _build_link_with_python(home_path, default_link, scratch_path)


def _build_valid_at_both_places(home_path, xdg_link, default_link, scratch_path):
    """Two valid links with different targets; the one at the default place has a target
    name of a different shape, so a mix-up of the two shows in the path."""
    xdg_target = os.path.join(scratch_path, 'store', 'runtime-at-xdg-place')
    default_target = os.path.join(scratch_path, 'store', 'hm-gen-3', 'runtime')
    _make_python(xdg_target)
    _make_python(default_target)
    os.symlink(xdg_target, xdg_link)
    os.symlink(default_target, default_link)


def _build_dangling_at_xdg_valid_at_default(home_path, xdg_link, default_link, scratch_path):
    _build_dangling_link(home_path, xdg_link, scratch_path)
    _build_link_with_python(home_path, default_link, scratch_path)


def _build_valid_at_xdg_broken_at_default(home_path, xdg_link, default_link, scratch_path):
    _build_real_folder_with_python(home_path, xdg_link, scratch_path)
    _build_link_without_python(home_path, default_link, scratch_path)


def _build_hand_made_link_to_default(home_path, xdg_link, default_link, scratch_path):
    """The recipe the Nix README gave before the readers looked at both places: a link at
    the XDG place pointing at the module's link at the default place."""
    _build_link_with_python(home_path, default_link, scratch_path)
    os.symlink(default_link, xdg_link)


def _build_valid_at_ignored_place_only(home_path, xdg_link, default_link, scratch_path):
    """A valid link only under a relative XDG_STATE_HOME (resolved from the working folder),
    which the readers must ignore."""
    _build_link_with_python(home_path, xdg_link, scratch_path)


def _build_valid_at_ignored_place_dangling_at_default(home_path, xdg_link, default_link,
                                                        scratch_path):
    _build_link_with_python(home_path, xdg_link, scratch_path)
    _build_dangling_link(home_path, default_link, scratch_path)


def _build_nothing(home_path, xdg_link, default_link, scratch_path):
    pass


def test_moved_xdg_link_only_at_default():
    return _check_places_case('XDG_STATE_HOME elsewhere, valid link only at the default place',
                                'moved', _build_valid_at_default_only, 'valid', 'default')


def test_moved_xdg_links_at_both_places():
    return _check_places_case('XDG_STATE_HOME elsewhere, valid links with different targets '
                                'at both places', 'moved', _build_valid_at_both_places,
                                'valid', 'xdg')


def test_moved_xdg_dangling_at_xdg_valid_at_default():
    return _check_places_case('XDG_STATE_HOME elsewhere, dangling link there and a valid one '
                                'at the default place', 'moved',
                                _build_dangling_at_xdg_valid_at_default, 'broken', 'xdg')


def test_moved_xdg_valid_at_xdg_broken_at_default():
    return _check_places_case('XDG_STATE_HOME elsewhere, real folder there and a link without '
                                'python at the default place', 'moved',
                                _build_valid_at_xdg_broken_at_default, 'valid', 'xdg')


def test_moved_xdg_hand_made_link():
    return _check_places_case('XDG_STATE_HOME elsewhere, hand-made link there to the default '
                                'place', 'moved', _build_hand_made_link_to_default,
                                'valid', 'xdg')


def test_moved_xdg_no_link_anywhere():
    return _check_places_case('XDG_STATE_HOME elsewhere, no link at either place', 'moved',
                                _build_nothing, 'absent', 'xdg')


def test_relative_xdg_ignored():
    return _check_places_case('relative XDG_STATE_HOME with a valid link under it, nothing at '
                                'the default place', 'relative',
                                _build_valid_at_ignored_place_only, 'absent', 'default')


def test_relative_xdg_ignored_dangling_default():
    return _check_places_case('relative XDG_STATE_HOME with a valid link under it, dangling '
                                'link at the default place', 'relative',
                                _build_valid_at_ignored_place_dangling_at_default,
                                'broken', 'default')


def test_empty_xdg_link_only_at_default():
    return _check_places_case('empty XDG_STATE_HOME, valid link at the default place', 'empty',
                                _build_valid_at_default_only, 'valid', 'default')


def test_xdg_equal_to_default():
    return _check_places_case('XDG_STATE_HOME set to the default folder, valid link there',
                                'default', _build_valid_at_default_only, 'valid', 'default')


def test_xdg_equal_to_default_with_slashes():
    return _check_places_case('XDG_STATE_HOME set to the default folder with trailing '
                                'slashes, no link', 'default-slashes', _build_nothing,
                                'absent', 'default')


def test_unset_xdg_dangling_at_default():
    return _check_places_case('XDG_STATE_HOME unset, dangling link at the default place',
                                'unset', _build_dangling_at_default_only, 'broken', 'default')


def _build_dangling_at_default_only(home_path, xdg_link, default_link, scratch_path):
    _build_dangling_link(home_path, default_link, scratch_path)


def test_link_places_order():
    """runtime_link_places() lists the XDG place first only for an absolute XDG_STATE_HOME
    other than the default folder."""
    home_path = '/home/someone-else'
    default_link = '/home/someone-else/.local/state/toshy/runtime'
    expected_by_state_home = [
        (None,                                      [default_link]),
        ('',                                        [default_link]),
        ('state-relative',                          [default_link]),
        ('./also/relative',                         [default_link]),
        ('/home/someone-else/.local/state',         [default_link]),
        ('/home/someone-else/.local/state///',      [default_link]),
        ('/var/state/someone-else/',                ['/var/state/someone-else/toshy/runtime',
                                                        default_link]),
        ('/',                                       ['/toshy/runtime', default_link]),
        ('/home/someone-else/.xdg/state',           ['/home/someone-else/.xdg/state/toshy/runtime',
                                                        default_link]),
    ]
    saved_home_dir = installer.home_dir
    saved_state_home = os.environ.pop('XDG_STATE_HOME', None)
    try:
        installer.home_dir = home_path
        for state_home, expected_places in expected_by_state_home:
            os.environ.pop('XDG_STATE_HOME', None)
            if state_home is not None:
                os.environ['XDG_STATE_HOME'] = state_home
            places = installer.runtime_link_places()
            assert places == expected_places, (
                f'XDG_STATE_HOME {state_home!r}: places {places!r}, expected {expected_places!r}')
    finally:
        installer.home_dir = saved_home_dir
        os.environ.pop('XDG_STATE_HOME', None)
        if saved_state_home is not None:
            os.environ['XDG_STATE_HOME'] = saved_state_home
    return True


def main() -> int:
    test_fns = [
        test_no_link,
        test_dangling_link,
        test_link_without_python,
        test_link_with_python,
        test_real_folder_with_python,
        test_python_not_executable,
        test_link_under_xdg_state_home,
        test_link_with_empty_xdg_state_home,
        test_moved_xdg_link_only_at_default,
        test_moved_xdg_links_at_both_places,
        test_moved_xdg_dangling_at_xdg_valid_at_default,
        test_moved_xdg_valid_at_xdg_broken_at_default,
        test_moved_xdg_hand_made_link,
        test_moved_xdg_no_link_anywhere,
        test_relative_xdg_ignored,
        test_relative_xdg_ignored_dangling_default,
        test_empty_xdg_link_only_at_default,
        test_xdg_equal_to_default,
        test_xdg_equal_to_default_with_slashes,
        test_unset_xdg_dangling_at_default,
        test_link_places_order,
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
