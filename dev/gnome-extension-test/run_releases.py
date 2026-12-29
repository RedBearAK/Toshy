#!/usr/bin/env python3
"""
dev/gnome-extension-test/run_releases.py

Runs Toshy's GNOME Shell extension ('app/gnome-extension') in the real GNOME Shell of many distro
releases, each in a container without a screen and without a network. Nothing touches the session
of the user who starts it. Needs podman, and disk space in the work folder: 1 to 1.5 GB per release.

    run_releases.py --work ~/.cache/gext-test --list
    run_releases.py --work ~/.cache/gext-test 40 51
    run_releases.py --work ~/.cache/gext-test --parallel 3 all

An image is built when the work folder has none for that release, which takes 2 to 15 minutes; then
come two tests of a few minutes each:

    full_test.py    installs a copy as a user would have it and compares its answers with what the
                    test windows and the shell are doing, over many rounds of off and on
    fault_test.py   what a caller sees when the version list or the code doesn't fit the shell

Results and logs land in '<work>/out/<release>/'. The exit status is 0 when every check passed.
For a GNOME beta run the release 'next' (Fedora Rawhide; see 'check_gnome_source.sh').
To free the disk space again: podman --root <work>/podman rmi --all --force
"""
__version__ = '20261229'

import os
import re
import sys
import time
import hashlib
import argparse
import subprocess
import concurrent.futures

HERE            = os.path.dirname(os.path.abspath(__file__))
REPO_DIR        = os.path.dirname(os.path.dirname(HERE))
COPIES_DIR      = os.path.join(REPO_DIR, 'app', 'gnome-extension')
TESTS           = ('full_test.py', 'fault_test.py')
BUILD_LIMIT_S   = 3600
RUN_LIMIT_S     = 1500

DNF     = ('dnf -y --setopt=install_weak_deps=False install gnome-shell gjs python3 python3-dbus python3-gobject'
           ' dbus-daemon xorg-x11-server-Xwayland mesa-dri-drivers mesa-libEGL dejavu-sans-fonts procps-ng')
APT     = ('export DEBIAN_FRONTEND=noninteractive; apt-get update -q && apt-get install -qy --no-install-recommends'
           ' gnome-shell gjs python3 python3-dbus python3-gi dbus xwayland xvfb libgl1-mesa-dri libegl1'
           ' libegl-mesa0 libgles2 adwaita-icon-theme fonts-dejavu-core gir1.2-gtk-3.0 procps && apt-get clean')
ZYPPER  = ('zypper -n install --no-recommends gnome-shell gjs python3 python3-dbus-python python3-gobject dbus-1'
           ' xwayland Mesa-dri Mesa-libEGL1 dejavu-fonts procps glibc-locale-base && zypper clean -a')
XVFB    = ' xorg-x11-server-Xvfb'       # before GNOME 40 the shell runs nested in an X server

# GNOME release: base image, the command that installs the shell. 47 has no entry: the shell of
# Fedora 41 crashes as it starts in a container, also without the extension.
RELEASES = {
    '3.32': ('docker.io/library/almalinux:8',               DNF + XVFB),
    # That gnome-shell file has a capability that a container without it refuses to start
    '3.34': ('registry.fedoraproject.org/fedora:31',        DNF + XVFB + ' && setcap -r /usr/bin/gnome-shell'),
    '3.36': ('docker.io/library/ubuntu:20.04',              APT),
    '3.38': ('docker.io/library/debian:11-slim',            "sed -i '/security/d' /etc/apt/sources.list; " + APT),
    '40':   ('docker.io/library/almalinux:9',               DNF),
    '41':   ('registry.opensuse.org/opensuse/leap:15.5',    ZYPPER),
    '42':   ('docker.io/library/ubuntu:22.04',              APT),
    '43':   ('docker.io/library/debian:12-slim',            APT),
    '44':   ('registry.fedoraproject.org/fedora:38',        DNF),
    '45':   ('registry.opensuse.org/opensuse/leap:15.6',    ZYPPER),
    '46':   ('docker.io/library/ubuntu:24.04',              APT),
    '48':   ('docker.io/library/debian:13-slim',            APT),
    '49':   ('registry.fedoraproject.org/fedora:43',        DNF),
    '50':   ('registry.fedoraproject.org/fedora:44',        DNF),
    '51':   ('registry.fedoraproject.org/fedora:45',        DNF),
    'next': ('registry.fedoraproject.org/fedora:rawhide',   DNF),
}


class Podman:
    """Podman with a store of its own inside the work folder."""

    def __init__(self, work: str):
        self.work = work
        # Two work folders must not share the runtime folder
        suffix = hashlib.sha256(work.encode()).hexdigest()[:8]
        runtime = os.environ.get('XDG_RUNTIME_DIR') or '/run/user/%d' % os.getuid()
        self.base = ['podman', '--root', os.path.join(work, 'podman'),
                     '--runroot', os.path.join(runtime, 'toshy-gext-' + suffix)]
        os.makedirs(os.path.join(work, 'tmp'), exist_ok=True)
        self.env = dict(os.environ, TMPDIR=os.path.join(work, 'tmp'))

    def run(self, args: 'list[str]', log_path: str, limit_s: int, stdin: str = '') -> 'int | None':
        """The exit status, or None when the time was up."""
        with open(log_path, 'w') as log:
            try:
                return subprocess.run(self.base + args, input=stdin.encode(), stdout=log,
                                      stderr=subprocess.STDOUT, env=self.env, timeout=limit_s).returncode
            except subprocess.TimeoutExpired:
                return None

    def has_image(self, tag: str) -> bool:
        return subprocess.run(self.base + ['image', 'exists', tag], env=self.env).returncode == 0


def say(release: str, text: str):
    print('%s  %-5s %s' % (time.strftime('%H:%M:%S'), release, text), flush=True)


def build(podman: Podman, release: str, out: str) -> bool:
    tag = 'localhost/gext:' + release
    if podman.has_image(tag):
        return True
    base, command = RELEASES[release]
    log_path = os.path.join(out, 'build.log')
    say(release, "building the image from '%s', at most %d minutes, log: '%s'" % (base, BUILD_LIMIT_S // 60, log_path))
    status = podman.run(['build', '--layers=false', '-t', tag, '-'], log_path, BUILD_LIMIT_S,
                        stdin='FROM %s\nRUN %s\n' % (base, command))
    if status != 0:
        say(release, "FAILED: no image (exit status %s), see '%s'" % (status, log_path))
    return status == 0


def run_test(podman: Podman, release: str, out: str, copies: str, test: str) -> bool:
    log_path = os.path.join(out, 'console-%s.txt' % test[:-3])
    say(release, "running '%s', at most %d minutes, log: '%s'" % (test, RUN_LIMIT_S // 60, log_path))
    name = 'gext-%s-%s-%d' % (release, test[:-3], os.getpid())
    # The core limit of 1 keeps this machine from starting its core dump handler, and its notice on the desktop
    status = podman.run(['run', '--rm', '--name', name, '--network', 'none', '--security-opt', 'label=disable',
                         '--userns', 'keep-id:uid=1000,gid=1000', '--user', '1000:1000', '--shm-size', '256m',
                         '--ulimit', 'core=1:1', '-v', HERE + ':/tests:ro', '-v', copies + ':/copies:ro',
                         '-v', out + ':/out', 'localhost/gext:' + release, 'bash', '/tests/inside.sh', test],
                        log_path, RUN_LIMIT_S)
    if status is None:
        subprocess.run(podman.base + ['rm', '--force', '--time', '5', name], env=podman.env,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with open(log_path, errors='replace') as log:
        found = re.findall(r'^\S+: \d+ checks passed, \d+ failed.*|^gnome-shell did not start.*', log.read(), re.M)
    summary = found[-1] if found else 'no summary line'
    passed = status == 0 and ' 0 failed' in summary
    say(release, '%s %s: %s%s' % ('ok    ' if passed else 'FAILED', test, summary,
                                  '' if status == 0 else ' (exit status %s)' % status))
    return passed


def one_release(podman: Podman, release: str, options: argparse.Namespace) -> bool:
    out = os.path.join(podman.work, 'out', release)
    os.makedirs(out, exist_ok=True)
    if not build(podman, release, out):
        return False
    if options.build_only:
        return True
    # A list, not a generator: the second test runs also after a failure in the first
    return all([run_test(podman, release, out, options.copies, test) for test in options.test or TESTS])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--work', required=True, help='folder for the images, logs and results')
    parser.add_argument('--copies', default=COPIES_DIR, help='test other copies than those of this checkout')
    parser.add_argument('--parallel', type=int, default=1, metavar='N', help='releases at a time (default 1)')
    parser.add_argument('--test', action='append', choices=TESTS, help='only this test')
    parser.add_argument('--build-only', action='store_true', help='make the images and stop')
    parser.add_argument('--list', action='store_true', help='show the releases and stop')
    parser.add_argument('release', nargs='*', help="names from --list, or 'all' (without 'next')")
    options = parser.parse_args()
    if options.list:
        for release, (base, _command) in RELEASES.items():
            print('%-5s %s' % (release, base))
        return 0
    wanted = [name for name in RELEASES if name != 'next'] if options.release == ['all'] else options.release
    unknown = [name for name in wanted if name not in RELEASES]
    if unknown or not wanted:
        parser.error('unknown release: %s' % ', '.join(unknown) if unknown else 'name a release, or all')
    options.copies = os.path.abspath(options.copies)
    work = os.path.abspath(os.path.expanduser(options.work))
    podman = Podman(work)
    with concurrent.futures.ThreadPoolExecutor(max(1, options.parallel)) as pool:
        passed = list(pool.map(lambda release: one_release(podman, release, options), wanted))
    failed = [release for release, good in zip(wanted, passed) if not good]
    print('%d of %d releases without a failure%s' % (
        len(wanted) - len(failed), len(wanted), '; failed: ' + ', '.join(failed) if failed else ''))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())

# End of file #
