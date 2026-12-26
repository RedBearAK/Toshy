#!/usr/bin/env python3
"""
tests/test_setup_polo_removal_interpreter.py

Tests for uninstall's choice of the interpreter that runs the elevated removal step as root in
'toshy_installer/polo_helper.py' (polo_removal_interpreter()): the interpreter the installed
helper names on its first line is used only when only root can have written that line, and when it passes the
install's own check of an interpreter; otherwise the Python running the installer, if it passes
that check; otherwise none, and uninstall leaves the folders with advice for an administrator.
Owners are stood in as root (the tests run as an unprivileged user); modes, types and the
interpreters' own answers are real. The installer is imported through the Polo provider setup
test module.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261213'

import os
import io
import sys
import types
import shutil
import tempfile
import contextlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from tests.test_setup_polo_provider import (installer, _StandIn, _RootOwnedOs,     # noqa: E402
                                            _make_layout, FAKE_INTERP, OTHER_ROOT_INTERP)

# Root-owned programs that are not Python, present on any system these tests run on: what a
# helper's first line could name if someone other than root could write it
NOT_PYTHON = [os.path.realpath(path) for path in ['/bin/sh', '/usr/bin/env']]


def _layout(work_dir, interp):
    """An installed layout whose helper names 'interp' on its first line, closed to group and
    others as the install leaves it."""
    paths = _make_layout(os.path.join(work_dir, 'prefix'), shebang=f'#!{interp} -I')
    for root_dir in (paths['libexec_dir'], paths['lib_dir']):
        for dir_path, _dirs, names in os.walk(root_dir):
            os.chmod(dir_path, 0o755)
            for name in names:
                os.chmod(os.path.join(dir_path, name), 0o644)
    os.chmod(paths['provider_path'], 0o755)
    return paths


def _choice(paths, foreign=None, executable=None):
    """polo_removal_interpreter() with owners stood in as root (but for 'foreign') and, when
    given, 'executable' as the Python running the installer."""
    replacements = {'os': _RootOwnedOs(foreign=foreign)}
    if executable is not None:
        replacements['sys'] = type('StandInSys', (), {'executable': executable})()
    with _StandIn(**replacements):
        return installer.polo_removal_interpreter(paths)


def test_helper_interpreter_used_only_when_root_wrote_it():
    """A helper closed to group and others, in a top folder closed to them, naming a root-owned
    Python: that Python runs the removal. The same helper naming a root-owned program that is
    not a Python ('/bin/sh', 'env'): the installer's own Python runs it instead."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        paths = _layout(os.path.join(work_dir, 'trusted'), OTHER_ROOT_INTERP)
        assert _choice(paths) == (OTHER_ROOT_INTERP, None)
        for number, program in enumerate(NOT_PYTHON):
            paths = _layout(os.path.join(work_dir, f'not-python-{number}'), program)
            assert _choice(paths) == (FAKE_INTERP, None), program
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_helper_interpreter_used_only_when_root_wrote_it')
    return True


def test_writable_or_linked_helper_falls_back():
    """The installer's own Python runs the removal, never the program the helper names, when:
    the helper is writable by group or others; the libexec top folder is writable by them or
    owned by another account; the helper is a symbolic link to a file naming that program; or
    the helper is swapped after it was opened (the owner and modes checked are the open file's,
    and the line read is that file's)."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        for number, program in enumerate(NOT_PYTHON + [OTHER_ROOT_INTERP]):
            case_dir = os.path.join(work_dir, f'case-{number}')
            paths = _layout(os.path.join(case_dir, 'writable-helper'), program)
            os.chmod(paths['provider_path'], 0o777)
            assert _choice(paths) == (FAKE_INTERP, None), (program, 'writable helper')

            paths = _layout(os.path.join(case_dir, 'writable-top'), program)
            os.chmod(paths['libexec_dir'], 0o777)
            assert _choice(paths) == (FAKE_INTERP, None), (program, 'writable top folder')
            os.chmod(paths['libexec_dir'], 0o755)
            foreign = {paths['libexec_dir']: (1000, 1000)}
            assert _choice(paths, foreign=foreign) == (FAKE_INTERP, None), (program, 'top owned by another')

            paths = _layout(os.path.join(case_dir, 'linked-helper'), OTHER_ROOT_INTERP)
            target = os.path.join(case_dir, 'elsewhere')
            with open(target, 'w') as file:
                file.write(f'#!{program} -I\n')
            os.chmod(target, 0o755)
            os.remove(paths['provider_path'])
            os.symlink(target, paths['provider_path'])
            assert _choice(paths) == (FAKE_INTERP, None), (program, 'linked helper')

        # Swapped after the open: the writable file opened first is what is checked and read,
        # so a closed file put in its place afterwards does not make it trusted
        paths = _layout(os.path.join(work_dir, 'swapped'), OTHER_ROOT_INTERP)
        writable = paths['provider_path'] + '.writable'
        with open(writable, 'w') as file:
            file.write(f'#!{OTHER_ROOT_INTERP} -I\n')
        os.chmod(writable, 0o666)
        closed = paths['provider_path'] + '.closed'
        os.rename(paths['provider_path'], closed)
        os.rename(writable, paths['provider_path'])
        real_open = installer.polo_open_regular_file
        swaps = []

        def open_then_swap(file_path, dir_fd=None):
            file = real_open(file_path, dir_fd=dir_fd)
            os.rename(closed, paths['provider_path'])
            swaps.append(file_path)
            return file
        with _StandIn(polo_open_regular_file=open_then_swap):
            assert _choice(paths) == (FAKE_INTERP, None)
        assert swaps == [paths['provider_path']], swaps
        assert os.stat(paths['provider_path']).st_mode & 0o777 == 0o755
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_writable_or_linked_helper_falls_back')
    return True


def test_no_interpreter_refuses_with_advice():
    """When neither the helper's interpreter nor the installer's own passes, there is none, with
    both reasons; uninstall then removes nothing and says an administrator can remove the
    folders by hand."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        paths = _layout(work_dir, NOT_PYTHON[0])
        interp_path, problem = _choice(paths, executable=NOT_PYTHON[1])
        assert interp_path is None, interp_path
        assert problem.count('does not report a Python version of 3.6 or newer') == 2, problem
        printed = io.StringIO()
        errors = []
        with _StandIn(cnfg=types.SimpleNamespace(separator='-' * 20),
                      polo_install_paths=lambda prefix=None: paths,
                      polo_existing_paths_problem=lambda paths: None,
                      polo_top_identities=lambda paths: {},
                      polo_removal_interpreter=lambda paths: (None, problem),
                      error=lambda message, *args, **kwargs: errors.append(str(message)),
                      input=lambda prompt='': 'y'), contextlib.redirect_stdout(printed):
            assert installer.polo_ask_remove_helper_folders() == {}
        assert 'no root-owned Python to run the removal step' in errors[-1], errors
        assert (f"An administrator can remove '{paths['libexec_dir']}' and '{paths['lib_dir']}' by "
                "hand.") in printed.getvalue(), printed.getvalue()
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_no_interpreter_refuses_with_advice')
    return True


def test_folders_above_the_helper():
    """The folders above the top folder: owned by root and not writable by others unless sticky;
    writable by their group is accepted (accounts that can write them count as root for trust,
    as Debian's staff group does); another owner or an others-writable folder is not, and the
    helper's interpreter is then not used."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        paths = _layout(work_dir, OTHER_ROOT_INTERP)
        prefix_dir = os.path.dirname(os.path.dirname(paths['libexec_dir']))
        os.chmod(prefix_dir, 0o2775)
        assert _choice(paths) == (OTHER_ROOT_INTERP, None)
        os.chmod(prefix_dir, 0o777)
        with _StandIn(os=_RootOwnedOs()):
            assert 'is writable by others' in installer.polo_folders_above_problem(paths['libexec_dir'])
        assert _choice(paths) == (FAKE_INTERP, None)
        os.chmod(prefix_dir, 0o1777)
        assert _choice(paths) == (OTHER_ROOT_INTERP, None)
        os.chmod(prefix_dir, 0o755)
        foreign = {prefix_dir: (1000, 1000)}
        with _StandIn(os=_RootOwnedOs(foreign=foreign)):
            assert 'is owned by uid 1000' in installer.polo_folders_above_problem(paths['libexec_dir'])
        assert _choice(paths, foreign=foreign) == (FAKE_INTERP, None)
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_folders_above_the_helper')
    return True


def main():
    test_fns = [
        test_helper_interpreter_used_only_when_root_wrote_it,
        test_writable_or_linked_helper_falls_back,
        test_no_interpreter_refuses_with_advice,
        test_folders_above_the_helper,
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
