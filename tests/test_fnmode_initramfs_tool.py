#!/usr/bin/env python3
"""
tests/test_fnmode_initramfs_tool.py

Checks how 'scripts/bin/toshy-fnmode.sh' picks the initramfs tool when it makes the
function keys mode persistent: by what the system has ('/run/ostree-booted' with
'rpm-ostree', then 'update-initramfs', 'mkinitcpio', 'dracut'), not by distro ID.

The script is sourced in bash (it stops after its function definitions when sourced), its
path variables for os-release and the ostree marker are pointed at files in a temporary
folder, and fn_update_initramfs() is called with a PATH that holds only stand-in programs.
The stand-in 'sudo' records its arguments and runs nothing, so no real command is run and
nothing is written outside the temporary folder. With FAIL_TOOL set, the stand-in 'sudo'
fails (exit status 1) when it is asked to run that tool, as a failed initramfs tool would.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261221'

import os
import sys
import shutil
import tempfile
import subprocess

REPO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
SCRIPT_PATH = os.path.join(REPO_DIR, 'scripts', 'bin', 'toshy-fnmode.sh')
BASH_PATH = shutil.which('bash') or '/bin/bash'

# Records each call as one line. The 'sudo' stand-in also records what is piped to 'tee'.
_STANDIN_TEXT = '''#!{bash}
printf '%s\\n' "$(basename "$0") $*" >> "$STANDIN_LOG"
if [[ "$(basename "$0")" == sudo && "$1" == tee ]]; then
    while IFS= read -r line; do printf 'stdin: %s\\n' "$line" >> "$STANDIN_LOG"; done
fi
if [[ "$(basename "$0")" == sudo && -n "$FAIL_TOOL" && "$1" == "$FAIL_TOOL" ]]; then
    exit 1
fi
exit 0
'''

_CALL_TEXT = '''
source "$1"
trap - EXIT INT TERM
sudo_cmd="sudo"
os_release_file="$2"
ostree_booted_file="$3"
fn_update_initramfs
echo "rc=$?"
'''

RPM_OSTREE_LINE = 'sudo rpm-ostree initramfs-etc --force-sync --track=/etc/modprobe.d/hid_apple.conf'
REBOOT_TEXT = 'The setting is in the initramfs of a new deployment, which starts at the next reboot.'
DRACUT_CONF_LINE = 'sudo tee /etc/dracut.conf.d/hid_apple.conf'
DRACUT_CONF_TEXT = 'stdin: install_items+=" /etc/modprobe.d/hid_apple.conf "'


def _make_bin(work_dir, tools):
    bin_dir = os.path.join(work_dir, 'bin')
    os.makedirs(bin_dir)
    for name in ['sudo'] + list(tools):
        path = os.path.join(bin_dir, name)
        with open(path, 'w', encoding='utf-8') as standin_file:
            standin_file.write(_STANDIN_TEXT.format(bash=BASH_PATH))
        os.chmod(path, 0o755)
    for name in ('awk', 'basename'):
        os.symlink(shutil.which(name), os.path.join(bin_dir, name))
    return bin_dir


def _run(tools, os_release_text, ostree_booted=False, fail_tool=''):
    """Call fn_update_initramfs() with only the given stand-in tools on PATH.
    Returns (output, recorded calls without the 'mkdir' line, which depends on the host)."""
    work_dir = tempfile.mkdtemp(prefix='toshy-fnmode-test-')
    try:
        bin_dir = _make_bin(work_dir, tools)
        os_release_path = os.path.join(work_dir, 'os-release')
        if os_release_text is not None:
            with open(os_release_path, 'w', encoding='utf-8') as os_release_file:
                os_release_file.write(os_release_text)
        marker_path = os.path.join(work_dir, 'ostree-booted')
        if ostree_booted:
            open(marker_path, 'w', encoding='utf-8').close()
        log_path = os.path.join(work_dir, 'calls.log')
        env = {'PATH': bin_dir, 'HOME': work_dir, 'LC_ALL': 'C', 'STANDIN_LOG': log_path,
                'FAIL_TOOL': fail_tool}
        proc = subprocess.run(
            [BASH_PATH, '-c', _CALL_TEXT, 'fnmode-test', SCRIPT_PATH, os_release_path, marker_path],
            env=env, cwd=work_dir, capture_output=True, text=True, timeout=60)
        calls = []
        if os.path.exists(log_path):
            with open(log_path, encoding='utf-8') as log_file:
                calls = [line.rstrip('\n') for line in log_file
                            if not line.startswith('sudo mkdir ')]
        return proc.stdout + proc.stderr, calls
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def test_mkinitcpio_only_on_cachyos():
    out, calls = _run(['mkinitcpio'], 'NAME="CachyOS Linux"\nID=cachyos\nID_LIKE=arch\n')
    assert calls == ['sudo mkinitcpio -P'], calls
    assert "Trying initramfs update with 'mkinitcpio' (distro ID: 'cachyos')." in out, out
    assert 'rc=0' in out, out
    return True


def test_dracut_only_on_garuda():
    out, calls = _run(['dracut'], 'ID="garuda"\nID_LIKE=arch\nPRETTY_NAME="Garuda Linux"\n')
    assert calls == [DRACUT_CONF_LINE, DRACUT_CONF_TEXT, 'sudo dracut -L3 --force'], calls
    assert "'dracut' (distro ID: 'garuda')" in out, out
    assert 'rc=0' in out, out
    return True


def test_mkinitcpio_wins_over_dracut():
    out, calls = _run(['dracut', 'mkinitcpio'], 'ID=arch\nBUILD_ID=rolling\n')
    assert calls == ['sudo mkinitcpio -P'], calls
    assert 'rc=0' in out, out
    return True


def test_update_initramfs_with_dracut_behind_it():
    out, calls = _run(['dracut', 'update-initramfs', 'mkinitcpio'],
                        'ID=ubuntu\nID_LIKE=debian\nVERSION_ID="25.10"\n')
    assert calls == [DRACUT_CONF_LINE, DRACUT_CONF_TEXT, 'sudo update-initramfs -u'], calls
    assert 'rc=0' in out, out
    return True


def test_update_initramfs_only_on_debian():
    out, calls = _run(['update-initramfs'], 'PRETTY_NAME="Debian GNU/Linux 13"\nID=debian\n')
    assert calls == ['sudo update-initramfs -u'], calls
    assert "'update-initramfs' (distro ID: 'debian')" in out, out
    return True


def test_stock_silverblue_uses_rpm_ostree():
    out, calls = _run(['rpm-ostree', 'dracut'],
                        'NAME="Fedora Linux"\nID=fedora\nVARIANT_ID=silverblue\n',
                        ostree_booted=True)
    assert calls == [RPM_OSTREE_LINE], calls
    assert "'rpm-ostree' (distro ID: 'fedora')" in out, out
    assert REBOOT_TEXT in out, out
    assert 'rc=0' in out, out
    return True


def test_failed_rpm_ostree_returns_nonzero():
    """A failed 'rpm-ostree' (another transaction in progress, for example) must not be
    reported as done: no reboot line, and a non-zero status for the caller."""
    out, calls = _run(['rpm-ostree', 'dracut'], 'ID=fedora\nVARIANT_ID=kinoite\n',
                        ostree_booted=True, fail_tool='rpm-ostree')
    assert calls == [RPM_OSTREE_LINE], calls
    assert REBOOT_TEXT not in out, out
    assert 'rc=1' in out, out
    return True


def test_failed_tool_returns_nonzero_on_each_branch():
    """Each of the other tools' failures also reaches the caller as a non-zero status."""
    cases = [
        (['update-initramfs'], 'ID=linuxmint\nID_LIKE="ubuntu debian"\n', 'update-initramfs',
            ['sudo update-initramfs -u']),
        (['mkinitcpio', 'dracut'], 'ID=artix\nID_LIKE=arch\n', 'mkinitcpio', ['sudo mkinitcpio -P']),
        (['dracut'], 'ID="opensuse-leap"\nVERSION_ID="16.1"\n', 'dracut',
            [DRACUT_CONF_LINE, DRACUT_CONF_TEXT, 'sudo dracut -L3 --force']),
    ]
    for tools, os_release_text, fail_tool, expected_calls in cases:
        out, calls = _run(tools, os_release_text, fail_tool=fail_tool)
        assert calls == expected_calls, (fail_tool, calls)
        assert 'rc=1' in out, (fail_tool, out)
    return True


def test_bazzite_uses_rpm_ostree():
    out, calls = _run(['rpm-ostree', 'dracut', 'mkinitcpio'],
                        'ID=bazzite\nID_LIKE="fedora"\nVARIANT_ID=bazzite-deck\n',
                        ostree_booted=True)
    assert calls == [RPM_OSTREE_LINE], calls
    return True


def test_ostree_without_rpm_ostree_runs_nothing():
    out, calls = _run(['dracut', 'update-initramfs'], 'ID=fedora\nVARIANT_ID=iot\n',
                        ostree_booted=True)
    assert calls == [], calls
    assert 'rc=1' in out, out
    assert "no 'rpm-ostree' command was found" in out, out
    assert "ostree-booted' exists" in out, out
    assert "The setting was written to '/etc/modprobe.d/hid_apple.conf'" in out, out
    return True


def test_known_id_with_no_tool():
    out, calls = _run([], 'ID=debian\nVERSION_ID="12"\n')
    assert calls == [], calls
    assert 'rc=1' in out, out
    assert "looked for 'update-initramfs', 'mkinitcpio'" in out, out
    assert "and 'dracut'; distro ID: 'debian'" in out, out
    assert 'initramfs image was not' in out, out
    assert 'Please manually update your initramfs image.' in out, out
    return True


def test_unlisted_id_with_a_known_tool():
    out, calls = _run(['dracut'], 'ID=solarflare\nID_LIKE="rhel centos"\n')
    assert calls[-1] == 'sudo dracut -L3 --force', calls
    assert 'rc=0' in out, out
    return True


def test_known_id_with_another_tool():
    out, calls = _run(['mkinitcpio'], 'ID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\n')
    assert calls == ['sudo mkinitcpio -P'], calls
    return True


def test_missing_os_release():
    out, calls = _run(['update-initramfs'], None)
    assert calls == ['sudo update-initramfs -u'], calls
    assert "(distro ID: '')" in out, out
    return True


def test_script_still_runs_when_executed():
    """The source guard must not stop a normal run."""
    work_dir = tempfile.mkdtemp(prefix='toshy-fnmode-test-')
    try:
        bin_dir = _make_bin(work_dir, [])
        env = {'PATH': bin_dir, 'HOME': work_dir, 'LC_ALL': 'C',
                'STANDIN_LOG': os.path.join(work_dir, 'calls.log')}
        proc = subprocess.run([BASH_PATH, SCRIPT_PATH, '--version'], env=env, cwd=work_dir,
                                capture_output=True, text=True, timeout=60)
        assert 'toshy-fnmode version ' in proc.stdout, proc.stdout + proc.stderr
        assert proc.returncode == 0, proc.returncode
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    return True


def main() -> int:
    test_fns = [
        test_mkinitcpio_only_on_cachyos,
        test_dracut_only_on_garuda,
        test_mkinitcpio_wins_over_dracut,
        test_update_initramfs_with_dracut_behind_it,
        test_update_initramfs_only_on_debian,
        test_stock_silverblue_uses_rpm_ostree,
        test_bazzite_uses_rpm_ostree,
        test_failed_rpm_ostree_returns_nonzero,
        test_failed_tool_returns_nonzero_on_each_branch,
        test_ostree_without_rpm_ostree_runs_nothing,
        test_known_id_with_no_tool,
        test_unlisted_id_with_a_known_tool,
        test_known_id_with_another_tool,
        test_missing_os_release,
        test_script_still_runs_when_executed,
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
