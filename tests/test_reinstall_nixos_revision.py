#!/usr/bin/env python3
"""
tests/test_reinstall_nixos_revision.py

Checks the NixOS branch of 'scripts/bin/toshy-reinstall.sh' around the revision check: after
the rebuild, the script compares the Toshy revision the system flake locks with the revision
the runtime records in 'share/toshy/source-revision' (written by 'nix/toshy-runtime.nix'), and
installs the user files when they agree, when the runtime records no usable revision (said in
a short message), or when the runtime has no revision file and the locked revision's
'nix/toshy-runtime.nix' does not write one (said in a short message). It stops before
'install-user-files' when they differ, when the revision file cannot be read, or when the
runtime has none but the locked revision writes it. Also checked: the manual command a stop
prints, run through bash for awkward paths; the spelling of the flake update advice by Nix
version; and that the source folder is left behind only when a message names it.

Each case runs the real script in bash, the way 'tests/test_reinstall_link_parity.py' does:
  - a copy of the script in which '/etc/os-release' names a scratch file saying NixOS and
    '/etc/nixos/flake.nix' a scratch flake that names a 'toshy' input;
  - a scratch home with a runtime link at '~/.local/state/toshy/runtime' to a scratch runtime
    whose 'bin/python' is this Python, and a revision file as the case needs;
  - stand-ins first on PATH: 'sudo' (runs the rest of its command line, after '-n'), 'nix'
    (prints the case's version text for '--version', succeeds for 'flake update', prints the
    case's lock for 'flake metadata'), 'nixos-rebuild' (succeeds), 'hostname', and 'curl'
    (prints a tarball of a stand-in source tree whose 'setup_toshy.py' records that
    'install-user-files' ran, with a 'nix/toshy-runtime.nix' as the case needs, or fails);
  - "y" on stdin for the question.
The copy makes its source folder in a 'tmp' folder of the case's own scratch folder instead of
'/tmp', so a case finds and removes only the folder its own run made, also while another run
of these tests (another worktree's suite) makes and uses its folders at the same time.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261221'

import io
import os
import sys
import json
import shutil
import tarfile
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR     # noqa: E402

REINSTALL_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-reinstall.sh')

LOCKED_REV = '3c9f1e7a52d04b6e8f1a2c3d4e5f60718293a4b5'
OTHER_REV = '8e2d0c41f9b7a6e5d4c3b2a1908f7e6d5c4b3a29'

INSTALL_RAN_TEXT = 'STAND-IN install-user-files ran'
STOP_TEXT = 'The user files were not updated.'
PREDATES_TEXT = 'predates the runtime revision check'
UNREADABLE_TEXT = 'could not\nbe read'
SOURCE_DIR_TEMPLATE = '/tmp/toshy-reinstall-src-XXXXXX'

# 'nix/toshy-runtime.nix' as this tree has it (writes the revision file, with the line the
# script looks for), and the same with that line and its use removed, as a revision from
# before the check.
with open(os.path.join(REPO_DIR, 'nix', 'toshy-runtime.nix')) as _nix_file:
    RUNTIME_NIX_WRITES = _nix_file.read()
RUNTIME_NIX_OLD = '\n'.join(
    nix_line for nix_line in RUNTIME_NIX_WRITES.splitlines()
    if 'sourceRevisionFile' not in nix_line) + '\n'

HM_NEW_SPELLING = 'nix flake update toshy --refresh --flake ~/.config/home-manager'
HM_OLD_SPELLING = 'nix flake lock --update-input toshy --refresh ~/.config/home-manager'


def _write_file(file_path, file_text, mode=0o644):
    os.makedirs(os.path.dirname(file_path), exist_ok=True)
    with open(file_path, 'w') as out_file:
        out_file.write(file_text)
    os.chmod(file_path, mode)


def _source_tarball(tarball_path, runtime_nix_text=None, setup_fails=False):
    """A tarball of one top folder holding a stand-in 'setup_toshy.py' (which exits 1 with
    setup_fails) and, when given, 'nix/toshy-runtime.nix' with runtime_nix_text."""
    setup_text = ('import sys\n'
                    f'print("{INSTALL_RAN_TEXT}: " + " ".join(sys.argv[1:]))\n'
                    + ('sys.exit(1)\n' if setup_fails else ''))
    member_items = [('toshy-0123abc/setup_toshy.py', setup_text.encode())]
    if runtime_nix_text is not None:
        member_items.append(('toshy-0123abc/nix/toshy-runtime.nix', runtime_nix_text.encode()))
    with tarfile.open(tarball_path, 'w:gz') as tar_file:
        for member_name, member_bytes in member_items:
            member = tarfile.TarInfo(member_name)
            member.size = len(member_bytes)
            tar_file.addfile(member, io.BytesIO(member_bytes))


def _stand_ins(stand_in_bin, lock_json_path, tarball_path, call_log, curl_fails=False):
    _write_file(os.path.join(stand_in_bin, 'sudo'),
                f'#!/bin/sh\necho "sudo $*" >> \'{call_log}\'\n'
                '[ "$1" = -n ] && shift\nexec env "$@"\n', 0o755)
    _write_file(os.path.join(stand_in_bin, 'nix'),
                '#!/bin/sh\n'
                f'echo "nix $*" >> \'{call_log}\'\n'
                'case "$*" in\n'
                '    --version)\n'
                '        [ -n "$TEST_KILL_SCRIPT" ] && pkill -TERM -f "$TEST_KILL_SCRIPT"\n'
                '        [ -n "$TEST_NIX_VERSION" ] && printf \'%s\\n\' "$TEST_NIX_VERSION" ;;\n'
                f'    *"flake metadata"*) cat \'{lock_json_path}\' ;;\n'
                'esac\n'
                'exit 0\n', 0o755)
    _write_file(os.path.join(stand_in_bin, 'nixos-rebuild'),
                f'#!/bin/sh\necho "nixos-rebuild $*" >> \'{call_log}\'\nexit 0\n', 0o755)
    _write_file(os.path.join(stand_in_bin, 'hostname'), '#!/bin/sh\necho somehost\n', 0o755)
    curl_body = 'exit 22' if curl_fails else f"cat '{tarball_path}'"
    _write_file(os.path.join(stand_in_bin, 'curl'),
                f'#!/bin/sh\necho "curl $*" >> \'{call_log}\'\n{curl_body}\n', 0o755)


def _run_case(case_name, revision_bytes, locked_rev=LOCKED_REV, locked_node=None,
                runtime_nix_text=None, make_revision=None, nix_version_text='',
                home_name='home', lang_name='C', curl_fails=False, os_id='nixos',
                after_run=None, setup_fails=False, shadow_modules=False,
                kill_on_version=False):
    """Run the NixOS branch with a runtime whose revision file holds revision_bytes (None for
    no file; make_revision(path) instead makes something else there) and a lock whose toshy
    node has locked_rev (None for no 'rev' key), or is locked_node when given. The source
    tarball has 'nix/toshy-runtime.nix' with runtime_nix_text when given. after_run(output,
    new source folders) runs before the scratch files go.
    Returns (exit code, output, runtime target, call log lines)."""
    bash_path = shutil.which('bash')
    assert bash_path, 'no bash on PATH'
    scratch_path = tempfile.mkdtemp(prefix='toshy-nixos-rev-test-')
    source_parent = os.path.join(scratch_path, 'tmp')
    try:
        os.makedirs(source_parent)
        home_path = os.path.join(scratch_path, home_name)
        runtime_target = os.path.join(scratch_path, 'store', 'abc123-toshy-runtime-main-1.30.1')
        os.makedirs(os.path.join(runtime_target, 'bin'))
        os.symlink(sys.executable, os.path.join(runtime_target, 'bin', 'python'))
        rev_dir = os.path.join(runtime_target, 'share', 'toshy')
        if make_revision is not None:
            os.makedirs(rev_dir)
            make_revision(os.path.join(rev_dir, 'source-revision'))
        elif revision_bytes is not None:
            os.makedirs(rev_dir)
            with open(os.path.join(rev_dir, 'source-revision'), 'wb') as rev_file:
                rev_file.write(revision_bytes)
        link_path = os.path.join(home_path, '.local', 'state', 'toshy', 'runtime')
        os.makedirs(os.path.dirname(link_path))
        os.symlink(runtime_target, link_path)

        if locked_node is None:
            locked_node = {'type': 'github', 'owner': 'RedBearAK', 'repo': 'toshy'}
            if locked_rev is not None:
                locked_node['rev'] = locked_rev
        lock_json_path = os.path.join(scratch_path, 'metadata.json')
        _write_file(lock_json_path, json.dumps(
            {'locks': {'nodes': {'toshy': {'locked': locked_node}}}}))
        tarball_path = os.path.join(scratch_path, 'source.tar.gz')
        _source_tarball(tarball_path, runtime_nix_text, setup_fails)
        call_log = os.path.join(scratch_path, 'calls.log')
        stand_in_bin = os.path.join(scratch_path, 'stand-in-bin')
        _stand_ins(stand_in_bin, lock_json_path, tarball_path, call_log, curl_fails)

        with open(REINSTALL_PATH) as script_file:
            script_text = script_file.read()
        os_release_copy = os.path.join(scratch_path, 'etc', 'os-release')
        flake_copy = os.path.join(scratch_path, 'etc', 'nixos', 'flake.nix')
        _write_file(os_release_copy, f'NAME=Something\nID={os_id}\n')
        _write_file(flake_copy, '{ inputs.toshy.url = "github:RedBearAK/toshy/main"; }\n')
        script_text = script_text.replace('/etc/os-release', os_release_copy)
        script_text = script_text.replace('/etc/nixos/flake.nix', flake_copy)
        assert script_text.count(SOURCE_DIR_TEMPLATE) == 1, 'the source folder template moved'
        script_text = script_text.replace(
            SOURCE_DIR_TEMPLATE, os.path.join(source_parent, os.path.basename(SOURCE_DIR_TEMPLATE)))
        if shadow_modules:
            # Modules in the folder the script runs from, named like those the runtime's
            # python imports for its '-c' calls.
            for module_name in ('re', 'json', 'stat'):
                _write_file(os.path.join(scratch_path, f'{module_name}.py'),
                            f'raise SystemExit("shadow {module_name}.py imported")\n')
        script_copy = os.path.join(scratch_path, 'toshy-reinstall-copy.sh')
        _write_file(script_copy, script_text, 0o755)

        script_env = {'HOME': home_path, 'PATH': f'{stand_in_bin}:/usr/bin:/bin',
                      'LANG': lang_name, 'TEST_NIX_VERSION': nix_version_text,
                      'TEST_KILL_SCRIPT': script_copy if kill_on_version else ''}
        proc = subprocess.run([bash_path, script_copy], env=script_env, input='y\n',
                                cwd=scratch_path, capture_output=True, text=True,
                                check=False, timeout=60)
        calls_lst = []
        if os.path.exists(call_log):
            with open(call_log) as log_file:
                calls_lst = log_file.read().splitlines()
        new_source_dirs = sorted(
            os.path.join(source_parent, entry_name) for entry_name in os.listdir(source_parent)
            if entry_name.startswith('toshy-reinstall-src-'))
        if after_run is not None:
            after_run(proc.stdout + proc.stderr, new_source_dirs)
        return proc.returncode, proc.stdout + proc.stderr, runtime_target, calls_lst
    finally:
        # The source folder the script leaves when it stops is inside the scratch folder.
        shutil.rmtree(scratch_path, ignore_errors=True)


def _assert_installed(case_name, exit_code, output):
    assert exit_code == 0, f'{case_name}: exit {exit_code}; out {output!r}'
    assert f'{INSTALL_RAN_TEXT}: install-user-files' in output, (
        f'{case_name}: install-user-files did not run; out {output!r}')
    assert STOP_TEXT not in output, f'{case_name}: stopped; out {output!r}'


def _assert_stopped(case_name, exit_code, output, runtime_target, calls_lst):
    assert exit_code == 1, f'{case_name}: exit {exit_code}; out {output!r}'
    assert INSTALL_RAN_TEXT not in output, f'{case_name}: install-user-files ran: {output!r}'
    assert STOP_TEXT in output, f'{case_name}: no stop message: {output!r}'
    assert f"'{runtime_target}'" in output, f'{case_name}: target not named: {output!r}'
    assert any(call.startswith('nixos-rebuild switch') for call in calls_lst), (
        f'{case_name}: the rebuild did not run before the check: {calls_lst}')
    assert 'install-user-files' in output.split('If you are sure the runtime is current')[-1], (
        f'{case_name}: no manual install-user-files line after the stop: {output!r}')


def test_matching_revision():
    exit_code, output, runtime_target, calls_lst = _run_case(
        'matching revision', LOCKED_REV.encode())
    _assert_installed('matching revision', exit_code, output)
    assert 'source-revision' not in output and 'not compared' not in output, output
    return True


def test_different_revision():
    exit_code, output, runtime_target, calls_lst = _run_case(
        'different revision', OTHER_REV.encode())
    _assert_stopped('different revision', exit_code, output, runtime_target, calls_lst)
    assert LOCKED_REV[:12] in output and OTHER_REV[:12] in output, output
    return True


def test_no_revision_file():
    """No revision file: a stop when the locked revision's 'nix/toshy-runtime.nix' writes it
    (the line the script looks for is in it); a short message and the install when that file does
    not write it or is not there (a revision from before the check)."""
    nix_text = RUNTIME_NIX_WRITES
    assert '  sourceRevisionFile = "share/toshy/source-revision";' in nix_text.splitlines()
    assert '> "$out/${sourceRevisionFile}"' in nix_text, 'the build no longer writes the file'
    exit_code, output, runtime_target, calls_lst = _run_case(
        'no revision file, locked revision writes it', None, runtime_nix_text=nix_text)
    _assert_stopped('no revision file, writes', exit_code, output, runtime_target, calls_lst)
    assert 'records no revision' in output and PREDATES_TEXT not in output, output
    for case_name, old_nix_text in (('locked revision writes none', RUNTIME_NIX_OLD),
                                    ('locked revision has no runtime file', None)):
        exit_code, output, runtime_target, calls_lst = _run_case(
            f'no revision file, {case_name}', None, runtime_nix_text=old_nix_text)
        _assert_installed(case_name, exit_code, output)
        assert PREDATES_TEXT in output and LOCKED_REV[:12] in output, f'{case_name}: {output!r}'
    return True


def test_revision_file_not_readable():
    """A folder, a FIFO (never opened, so no hang), a dangling link and, when not root, a file
    of mode 000 in the revision file's place: a stop that says the file could not be read."""
    def make_folder(rev_path):
        os.makedirs(rev_path)

    def make_fifo(rev_path):
        os.mkfifo(rev_path)

    def make_dangling(rev_path):
        os.symlink(rev_path + '-missing', rev_path)

    def make_no_mode(rev_path):
        with open(rev_path, 'w') as rev_file:
            rev_file.write(LOCKED_REV)
        os.chmod(rev_path, 0)

    shape_items = [('folder', make_folder, 'not a regular file'),
                   ('fifo', make_fifo, 'not a regular file'),
                   ('dangling link', make_dangling, 'No such file')]
    if os.geteuid() != 0:
        shape_items.append(('mode 000', make_no_mode, 'Permission denied'))
    for shape_name, make_revision, reason_text in shape_items:
        exit_code, output, runtime_target, calls_lst = _run_case(
            shape_name, None, make_revision=make_revision, runtime_nix_text=RUNTIME_NIX_WRITES)
        _assert_stopped(shape_name, exit_code, output, runtime_target, calls_lst)
        assert UNREADABLE_TEXT in output and reason_text in output, f'{shape_name}: {output!r}'
    return True


def test_revision_line_ends():
    """The hash may end with LF, CRLF or CR; nothing may follow, and a hash on a later line
    is not taken."""
    for line_end in (b'\n', b'\r\n', b'\r'):
        case_name = f'hash with {line_end!r}'
        exit_code, output, runtime_target, calls_lst = _run_case(
            case_name, LOCKED_REV.encode() + line_end)
        _assert_installed(case_name, exit_code, output)
        assert 'not compared' not in output, f'{case_name}: {output!r}'
    exit_code, output, runtime_target, calls_lst = _run_case(
        'other hash with CRLF', OTHER_REV.encode() + b'\r\n')
    _assert_stopped('other hash with CRLF', exit_code, output, runtime_target, calls_lst)
    for case_name, revision_bytes in (('hash on line 2', b'\n' + LOCKED_REV.encode()),
                                      ('junk then hash', b'junk\n' + OTHER_REV.encode()),
                                      ('hash then more', LOCKED_REV.encode() + b'\nmore'),
                                      ('hash then blank line', LOCKED_REV.encode() + b'\n\n')):
        exit_code, output, runtime_target, calls_lst = _run_case(case_name, revision_bytes)
        _assert_installed(case_name, exit_code, output)
        assert 'holds no revision' in output, f'{case_name}: {output!r}'
    return True


def test_revision_read_limit():
    """Hex text of 99, 100, 101 and 70000 characters (no hash length), and a file whose first
    line is the locked hash with a long second line: a short message each, nothing of it
    echoed. (The script reads at most 101 bytes, which bounds memory and time only: every
    file this long is malformed whether read in full or not, so no content tells the two
    apart.)"""
    hex_text = ('0f1e2d3c4b5a6978' * 5000)
    for char_cnt in (99, 100, 101, 70000):
        case_name = f'{char_cnt} hex characters'
        exit_code, output, runtime_target, calls_lst = _run_case(
            case_name, hex_text[:char_cnt].encode())
        _assert_installed(case_name, exit_code, output)
        assert 'holds no revision' in output, f'{case_name}: {output!r}'
        assert hex_text[:24] not in output, f'{case_name}: raw content echoed'
    exit_code, output, runtime_target, calls_lst = _run_case(
        'hash then a long line', LOCKED_REV.encode() + b'\n' + b'z' * 70000)
    _assert_installed('hash then a long line', exit_code, output)
    assert 'holds no revision' in output and 'zzzz' not in output, output
    return True


def test_manual_command_runs_through_bash():
    """The manual command a stop prints is one line that bash runs as it reads, for a home
    folder holding a space, quotes, a dollar sign, a backslash and a non-ASCII letter, in
    the C and a UTF-8 locale."""
    bash_path = shutil.which('bash')
    home_name = 'home dir \'single\' "double" $HOME \\back zo\u00eb'

    def run_manual_line(output, source_dirs):
        assert len(source_dirs) == 1, f'source folders: {source_dirs}'
        manual_line = output.split('If you are sure the runtime is current')[-1].splitlines()[-1]
        proc = subprocess.run([bash_path, '-c', manual_line.strip()],
                                env={'PATH': '/usr/bin:/bin'}, capture_output=True,
                                text=True, check=False, timeout=60)
        assert proc.returncode == 0, f'{manual_line!r}: {proc.stdout + proc.stderr!r}'
        assert f'{INSTALL_RAN_TEXT}: install-user-files' in proc.stdout, proc.stdout

    for lang_name in ('C', 'C.UTF-8'):
        case_name = f'awkward home folder, LANG={lang_name}'
        exit_code, output, runtime_target, calls_lst = _run_case(
            case_name, OTHER_REV.encode(), home_name=home_name, lang_name=lang_name,
            after_run=run_manual_line)
        _assert_stopped(case_name, exit_code, output, runtime_target, calls_lst)
    return True


def test_update_advice_spelling():
    """The Home Manager update line of a stop, and step 2 of the refusal on another distro,
    follow the user's Nix version: the new spelling from 2.19, the old one below, both when
    the version is unknown."""
    version_items = (('nix (Nix) 2.36.0', True, False), ('nix (Nix) 2.18.1', False, True),
                     ('', True, True), ('nix (Lix, like Nix) 2.93.0', True, True))
    for version_text, new_shown, old_shown in version_items:
        for os_id in ('nixos', 'fedora'):
            case_name = f'version {version_text!r} on {os_id}'
            exit_code, output, runtime_target, calls_lst = _run_case(
                case_name, OTHER_REV.encode(), nix_version_text=version_text, os_id=os_id)
            if os_id == 'nixos':
                _assert_stopped(case_name, exit_code, output, runtime_target, calls_lst)
            else:
                assert 'Nothing was changed.' in output and INSTALL_RAN_TEXT not in output, output
            assert (HM_NEW_SPELLING in output) == new_shown, f'{case_name}: {output!r}'
            assert (HM_OLD_SPELLING in output) == old_shown, f'{case_name}: {output!r}'
    return True


def test_source_folder_kept_only_when_named():
    """The source folder is gone after an install, after a download failure and after
    'unknown'; after a stop and after a failed install it is there and the output names it,
    and after a SIGTERM during the stop advice it is there."""
    def expect_none(output, source_dirs):
        assert source_dirs == [], f'left behind: {source_dirs}; out {output!r}'

    def expect_named(output, source_dirs):
        assert len(source_dirs) == 1 and os.path.isdir(source_dirs[0]), source_dirs
        assert f"'{source_dirs[0]}'" in output and 'stays until you remove it' in output, output

    _run_case('kept: match', LOCKED_REV.encode(), after_run=expect_none)
    _run_case('kept: unknown', b'unknown', after_run=expect_none)
    exit_code, output, runtime_target, calls_lst = _run_case(
        'kept: download fails', LOCKED_REV.encode(), curl_fails=True, after_run=expect_none)
    assert exit_code == 1 and 'Could not download' in output, output
    _run_case('kept: stop', OTHER_REV.encode(), after_run=expect_named)

    def expect_kept_after_failure(output, source_dirs):
        assert len(source_dirs) == 1 and os.path.isdir(source_dirs[0]), source_dirs
        assert f'    {source_dirs[0]}' in output.split("'install-user-files' failed")[-1], output

    exit_code, output, runtime_target, calls_lst = _run_case(
        'kept: install fails', LOCKED_REV.encode(), setup_fails=True,
        after_run=expect_kept_after_failure)
    assert exit_code == 1 and "ERROR: 'install-user-files' failed" in output, output

    def expect_kept_after_term(output, source_dirs):
        assert len(source_dirs) == 1 and os.path.isdir(source_dirs[0]), (source_dirs, output)

    # SIGTERM while the stop advice is printed (from the 'nix --version' it runs): the folder
    # the message is about to name stays.
    exit_code, output, runtime_target, calls_lst = _run_case(
        'kept: terminated during the advice', OTHER_REV.encode(), kill_on_version=True,
        after_run=expect_kept_after_term)
    assert exit_code != 0 and 'The system rebuild ran.' in output, (exit_code, output)
    return True


def test_modules_in_working_folder_ignored():
    """'re.py', 'json.py' and 'stat.py' in the folder toshy-reinstall runs from do not reach
    the runtime python's '-c' calls (run with '-I'): a matching runtime installs, a different
    one stops."""
    exit_code, output, runtime_target, calls_lst = _run_case(
        'shadowed, matching', LOCKED_REV.encode(), shadow_modules=True)
    _assert_installed('shadowed, matching', exit_code, output)
    assert 'shadow' not in output, output
    exit_code, output, runtime_target, calls_lst = _run_case(
        'shadowed, different', OTHER_REV.encode(), shadow_modules=True)
    _assert_stopped('shadowed, different', exit_code, output, runtime_target, calls_lst)
    return True


def test_unknown_revision():
    exit_code, output, runtime_target, calls_lst = _run_case('unknown', b'unknown')
    _assert_installed('runtime says unknown', exit_code, output)
    assert 'does not record' in output, output
    return True


def test_malformed_revisions():
    """Empty, trailing whitespace, a short hash, junk with control bytes and a very long
    line: each is said in a short message and not compared; the install goes on."""
    malformed_values = [
        b'',
        LOCKED_REV.encode() + b'  \n',
        LOCKED_REV[:12].encode(),
        b'\x1b[31mzz\x00junk',
        b'f' * 5000,
        OTHER_REV.upper().encode(),
    ]
    for malformed_bytes in malformed_values:
        case_name = f'malformed {malformed_bytes[:20]!r}'
        exit_code, output, runtime_target, calls_lst = _run_case(case_name, malformed_bytes)
        _assert_installed(case_name, exit_code, output)
        assert 'holds no revision' in output, f'{case_name}: {output!r}'
        assert '\x1b' not in output and 'f' * 200 not in output, f'{case_name}: raw content echoed'
    return True


def test_lock_without_revision():
    exit_code, output, runtime_target, calls_lst = _run_case(
        'lock without a revision', LOCKED_REV.encode(), locked_rev=None)
    assert exit_code == 1 and 'Could not determine the locked Toshy revision' in output, output
    assert INSTALL_RAN_TEXT not in output
    return True


# Lock nodes as Nix writes them for a local checkout used as the 'toshy' input (seen with
# Nix 2.36 and 2.18): a clean git+file checkout locks its commit; a path: input and, on 2.18,
# a dirty git+file checkout lock no 'rev' (2.36 writes no lock for the dirty checkout at all).
CLEAN_CHECKOUT_NODE = {'type': 'git', 'url': 'file:///home/someone/toshy',
                       'ref': 'refs/heads/main', 'rev': LOCKED_REV, 'revCount': 7}
PATH_INPUT_NODE = {'type': 'path', 'path': '/home/someone/toshy', 'lastModified': 1797174596}
DIRTY_CHECKOUT_NODE = {'type': 'git', 'url': 'file:///home/someone/toshy',
                       'dirtyRev': OTHER_REV + '-dirty', 'dirtyShortRev': OTHER_REV[:7] + '-dirty'}


def test_local_clean_checkout_input():
    """A clean local checkout locks its commit: the runtime's revision is compared with it."""
    exit_code, output, runtime_target, calls_lst = _run_case(
        'clean checkout, matching', LOCKED_REV.encode(), locked_node=dict(CLEAN_CHECKOUT_NODE))
    _assert_installed('clean checkout, matching', exit_code, output)
    exit_code, output, runtime_target, calls_lst = _run_case(
        'clean checkout, different', OTHER_REV.encode(), locked_node=dict(CLEAN_CHECKOUT_NODE))
    _assert_stopped('clean checkout, different', exit_code, output, runtime_target, calls_lst)
    exit_code, output, runtime_target, calls_lst = _run_case(
        'clean checkout, runtime unknown', b'unknown', locked_node=dict(CLEAN_CHECKOUT_NODE))
    _assert_installed('clean checkout, runtime unknown', exit_code, output)
    assert 'does not record' in output, output
    return True


def test_local_inputs_without_locked_revision():
    """A path: input or a dirty checkout locks no revision: the script stops where it always
    did, before the download (the source is fetched by that revision), and the runtime check
    is not reached, whatever the runtime records."""
    for node_name, locked_node in (('path input', PATH_INPUT_NODE),
                                   ('dirty checkout', DIRTY_CHECKOUT_NODE)):
        for revision_bytes in (b'unknown', LOCKED_REV.encode()):
            case_name = f'{node_name}, runtime {revision_bytes[:12]!r}'
            exit_code, output, runtime_target, calls_lst = _run_case(
                case_name, revision_bytes, locked_node=dict(locked_node))
            assert exit_code == 1, f'{case_name}: exit {exit_code}'
            assert 'Could not determine the locked Toshy revision' in output, f'{case_name}: {output!r}'
            assert STOP_TEXT not in output and INSTALL_RAN_TEXT not in output, f'{case_name}: {output!r}'
    return True


def main() -> int:
    test_fns = [
        test_matching_revision,
        test_different_revision,
        test_no_revision_file,
        test_revision_file_not_readable,
        test_revision_line_ends,
        test_revision_read_limit,
        test_manual_command_runs_through_bash,
        test_update_advice_spelling,
        test_source_folder_kept_only_when_named,
        test_modules_in_working_folder_ignored,
        test_unknown_revision,
        test_malformed_revisions,
        test_lock_without_revision,
        test_local_clean_checkout_input,
        test_local_inputs_without_locked_revision,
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
