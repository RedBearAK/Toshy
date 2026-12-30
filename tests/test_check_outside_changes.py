#!/usr/bin/env python3
"""
tests/test_check_outside_changes.py

The maintainer script 'dev/check_outside_changes.py' against made-up servers and a made-up
installer: no test here uses the network. A page that a test doesn't serve answers 404.
"""
__version__ = '20261229'

import io
import os
import re
import sys
import gzip
import json
import lzma
import time
import zlib
import shutil
import struct
import tarfile
import threading
import subprocess
import http.server
import urllib.error
import importlib.util
import email.message

import pytest

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR     # noqa: E402

_spec = importlib.util.spec_from_file_location(
    'check_outside_changes', os.path.join(REPO_DIR, 'dev', 'check_outside_changes.py'))
outside = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(outside)
real_open_url = outside.open_url

INSTALLER = '''
pkg_groups_map = {
    'debian-based': ['curl', 'libjpeg-dev', 'zenity'],
    'ubuntu-based': ['curl', 'input-utils', 'zenity'],
    'fedora-based': ['gcc', 'xset', 'zenity'],
    'fedora-immutables': ['gcc', 'xset', 'git'],
    'tumbleweed-based': ['gcc', 'python3-tk', 'dbus-1-daemon'],
    'microos-based': ['gcc', f'python{py_pkg_ver_str}-tk', 'dbus-1-daemon'],
    'arch-based': ['cairo', 'pkg-config', 'tk'],
    'rhel-based': ['gcc', 'python3-devel', 'xset', 'zenity'],
    'leap-based': ['gcc', 'python311', 'python311-tk', 'python311x'],
    'mageia-based': ['cairo-devel', 'evtest', 'tkinter3'],
    'mandriva-based': ['cairo-devel', 'git', 'zenity'],
    'pclinuxos-based': ['gcc', 'git', 'tkinter3'],
    'alt-based': ['gcc', 'python3-dev', 'xset'],
    'alpine-based': ['bash', 'cairo-dev', 'py3-pip'],
    'chimera-based': ['bash', 'clang', 'zenity'],
    'void-based': ['bash', 'pkg-config', 'python3-pip'],
    'solus-based': ['gcc', 'pip', 'zenity'],
    'aerynos-based': ['clang', 'evtest', 'zenity'],
    'gentoo-based': ['app-misc/evtest', 'dev-libs/wayland', 'dev-libs/libinput'],
    'nixos-based': ['none'],
}
extra_pkgs_for_distro_group_map = {('fedora-based', '45'): ['only-on-45']}
remove_pkgs_for_distro_group_map = {('fedora-based', 'rawhide'): ['xset']}
extra_pkgs_for_distro_id_map = {}
remove_pkgs_for_distro_id_map = {('ubuntu', '27'): ['input-utils'], ('deepin', None): ['curl']}
pip_pkgs = ['steady', 'capped<1.1', 'compiled']

class Quirks:
    def handle_quirks_Debian():
        gtk4_packages = ['gir1.2-gtk-4.0', 'libgirepository1.0-dev', 'libgirepository-2.0-dev']
        DistroQuirksHandler.add_available_deb_pkgs(gtk4_packages, 'GTK4')
        cnfg.pkgs_for_distro += ['kwin-addons']

    def handle_quirks_Ubuntu():
        DistroQuirksHandler.add_available_deb_pkgs([f'kpackagetool{env_ctx.DE_MAJ_VER}'], 'KWin')

    def handle_quirks_RHEL_8_and_9():
        pkgs_to_remove = ['python3-devel']
        for pkg in ['gtk4', 'libadwaita']:
            cnfg.pkgs_for_distro.append(pkg)

    def handle_quirks_RHEL_10():
        pkgs_to_remove = ['xset']

    def handle_quirks_Leap():
        leap_15_py_prefix = 'python311'

def install_pip_packages():
    commands = [[pip_cmd, 'install', '--upgrade', 'pip'], [pip_cmd, 'install', '--upgrade', 'pillow'],
                [pip_cmd, 'install', '--upgrade'] + pip_pkgs]
'''
EXTENSIONS = "WINDOW_CONTEXT_EXTENSIONS = (('first@example.org', 'First'), ('second@example.org', 'Second'))\n"


def deb(*packages):
    """'name' or 'name: what it provides' for each."""
    text = ''
    for package in packages:
        name, _colon, provided = package.partition(': ')
        text += f'Package: {name}\nVersion: 1.0\n' + (f'Provides: {provided}\n' if provided else '') + '\n'
    return lzma.compress(text.encode())


def with_version(entry):
    """('name(x)', '4.0') for 'name(x)=4.0'."""
    return entry.partition('=')[::2]


def rpm(*packages):
    text = '<?xml version="1.0"?>\n<metadata>\n'
    for package in packages:
        name, _colon, provided = package.partition(': ')
        entries = ''.join(f'      <rpm:entry name="{entry}"' + (
            f' flags="EQ" epoch="0" ver="{version}" rel="2"/>\n' if version else '/>\n')
            for entry, version in map(with_version, provided.split()))
        text += (f'<package type="rpm">\n  <name>{name}</name>\n  <format>\n    <rpm:provides>\n{entries}'
                 '    </rpm:provides>\n    <rpm:requires>\n      <rpm:entry name="only-required"/>\n'
                 '    </rpm:requires>\n  </format>\n</package>\n')
    return gzip.compress((text + '</metadata>\n').encode())


def tar(files):
    target = io.BytesIO()
    with tarfile.open(fileobj=target, mode='w:gz') as archive:
        for name, text in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(text.encode())
            archive.addfile(member, io.BytesIO(text.encode()))
    return target.getvalue()


def split_up(packages):
    """(name, [what it provides]) for each 'name: provided provided'."""
    return [(package.partition(': ')[0], package.partition(': ')[2].split()) for package in packages]


def arch(*packages):
    return tar({f'{name}-1-1/desc': f'%NAME%\n{name}\n\n%VERSION%\n1-1\n\n' + (
        '%PROVIDES%\n' + '\n'.join(provided) + '\n\n' if provided else '') for name, provided in split_up(packages)})


def apk(*packages):
    return tar({'DESCRIPTION': 'v3.24', 'APKINDEX': '\n'.join(
        f'C:Q1=\nP:{name}\nV:1.2-r0\nD:so:libc.so\n' + (f"p:{' '.join(provided)}\n" if provided else '')
        for name, provided in split_up(packages))})


def apk_v3(*packages):
    data = bytearray(8)

    def put(kind, raw):
        data.extend(bytes(-len(data) % 4))
        offset = len(data)
        data.extend(raw)
        return kind << 28 | offset

    def blob(text):
        return put(8, bytes([len(text)]) + text.encode())

    def fields(kind, values):
        return put(kind, struct.pack(f'<{len(values) + 1}I', len(values) + 1, *values))
    infos = []
    for name, provided in split_up(packages):
        entries = [fields(14, [blob(entry.split('=')[0]), blob('1.0')]) for entry in provided]
        infos.append(fields(14, [blob(name), blob('1.2-r0')] + ([0] * 13 + [fields(13, entries)] if entries else [])))
    data[4:8] = struct.pack('<I', fields(14, [blob('a repository'), fields(13, infos)]))
    packer = zlib.compressobj(9, zlib.DEFLATED, -15)
    return b'ADBd' + packer.compress(b'ADB.indx' + struct.pack('<I', len(data) + 4) + data) + packer.flush()


def xbps(*packages):
    entries = ''
    for name, provided in split_up(packages):
        array = ''.join(f'\t\t\t<string>{entry}-1.0_1</string>\n' for entry in provided)
        entries += (f'\t<key>{name}</key>\n\t<dict>\n\t\t<key>pkgver</key>\n\t\t<string>{name}-1_1</string>\n'
                    + (f'\t\t<key>provides</key>\n\t\t<array>\n{array}\t\t</array>\n' if provided else '')
                    + '\t\t<key>run_depends</key>\n\t\t<array>\n\t\t\t<string>only-required-1_1</string>\n'
                      '\t\t</array>\n\t</dict>\n')
    return tar({'index.plist': f'<plist version="1.0">\n<dict>\n{entries}</dict>\n</plist>\n', 'stage.plist': ''})


def solus(*packages):
    return lzma.compress(('<PISI>\n<Obsoletes>\n<Package>old-one</Package>\n</Obsoletes>\n' + ''.join(
        f'<Package>\n  <Name>{name}</Name>\n  <Packager>\n    <Name>zenity</Name>\n  </Packager>\n</Package>\n'
        for name in packages) + '</PISI>').encode())


def rpm_headers(*packages):
    data = b''
    for name, provided in split_up(packages):
        names, versions = zip(*map(with_version, provided)) if provided else ((), ())
        texts = [name.encode() + b'\0', b'1.0\0', *(b''.join(entry.encode() + b'\0' for entry in entries)
                                                   for entries in (names, versions))]
        table, offset = b'', 0
        for tag, text, count in zip((1000, 1001, 1047, 1113), texts, (1, 1, len(provided), len(provided))):
            table += struct.pack('>4I', tag, 8, offset, count)
            offset += len(text)
        data += b'\x8e\xad\xe8\x01' + struct.pack('>4x2I', 4, offset) + table + b''.join(texts)
    return lzma.compress(data)


def moss(*packages):
    data = b'\0mos'.ljust(32, b'\0')
    for name, provided in split_up(packages):
        records = [(1, 9, name.encode() + b'\0'), (3, 9, b'1.0\0'), (8, 10, b'\0only-required\0')]
        records += [(9, 11, b'\0' + entry.encode() + b'\0') for entry in provided] + [(9, 11, b'\6evtest\0')]
        plain = b''.join(struct.pack('>IHBx', len(value), tag, kind) + value for tag, kind, value in records)
        stored = zstd(plain)
        data += struct.pack('>2Q8sIH2B', len(stored), len(plain), b'sum', len(records), 1, 1, 2) + stored
    return data


def zstd(data):
    if not shutil.which('zstd'):
        pytest.skip('needs the zstd command')
    return subprocess.run(['zstd', '-qc'], input=data, stdout=subprocess.PIPE, check=True).stdout


def wrong_checksum(gzip_data):
    return gzip_data[:-6] + bytes([gzip_data[-6] ^ 1]) + gzip_data[-5:]


def gentoo(category, *names):
    return json.dumps({'name': category, 'packages': [{'name': name, 'description': 'Any'} for name in names]})


def release(*wheel_tags, yanked=False, python='>=3.7'):
    names = ['x-1.tar.gz'] + [f'x-1-{tag}.whl' for tag in wheel_tags]
    return [{'filename': name, 'yanked': yanked, 'yanked_reason': 'bad\nbuild' if yanked else None,
             'requires_python': python} for name in names]


def pypi(**releases):
    return json.dumps({'releases': {name[1:].replace('_', '.'): files for name, files in releases.items()}})


REPOMD = '<repomd>\n<data type="filelists">\n<location href="repodata/other.gz"/>\n</data>\n' \
         '<data type="primary">\n<location href="repodata/names-primary.xml.gz"/>\n</data>\n</repomd>'
SERIES = '\n\n'.join(f'Dist: {dist}\nName: Any\nVersion: {version}\nSupported: {supported}'
                     for dist, version, supported in (('jammy', '22.04.5 LTS', 1), ('plucky', '25.04', 0),
                                                      ('resolute', '26.04.1 LTS', 1), ('stonking', '26.10', 1),
                                                      ('tenacious', '27.04', 0)))
FEDORA_45, RAWHIDE = (f'{outside.FEDORA}{folder}/Everything/x86_64/os/'
                      for folder in ('releases/45', 'development/rawhide'))
TUMBLEWEED = outside.OPENSUSE + 'tumbleweed/repo/oss/'
ARCH = 'https://geo.mirror.pkgbuild.com/{0}/os/x86_64/{0}.db'
CHIMERA = 'https://repo.chimera-linux.org/current/{}/x86_64/APKINDEX.tar.gz'
AERYNOS = 'https://cdn.aerynos.dev/unstable/x86_64/stone.index'
VOID = 'https://repo-default.voidlinux.org/current/x86_64-repodata'
SOLUS = 'https://cdn.getsol.us/repo/polaris/eopkg-index.xml.xz'
GENTOO = 'https://packages.gentoo.org/categories/{}.json'
ALT = outside.ALT + 'p11/branch/{}/base/pkglist.classic.xz'
UBUNTU = 'https://archive.ubuntu.com/ubuntu/dists/{}/{}/binary-amd64/Packages.xz'
PRIMARY = 'repodata/names-primary.xml.gz'
SID = outside.DEBIAN + 'sid/main/binary-amd64/Packages.xz'
MANYLINUX = 'manylinux_2_28_x86_64'


def healthy_pages():
    """Answers in which nothing is wrong."""
    pages = {
        outside.PYTHON_URL: 'href="3.9.2/" href="3.16.0/" href="3.15.3/" href="3.14.11/"',
        outside.PYTHON_URL + '3.16.0/': '"Python-3.16.0a3.tgz" "Python-3.16.0a10.tgz" "Python-3.16.0a2.tgz"',
        outside.PYTHON_URL + '3.15.3/': '"Python-3.15.3.tgz" "Python-3.15.3rc1.tgz"',
        outside.GNOME_URL: json.dumps([4, {}, {'gnome-shell': ['3.38.4', '51.2', '51.10', '51.rc', '50.7']}, []]),
        outside.PYPI_URL.format('steady'): pypi(_6_0_0=release('py3-none-any'), _5_9=release(),
                                                _7_0b1=release()),
        outside.PYPI_URL.format('pillow'): pypi(_12_1=release('cp315-cp315-manylinux_2_28_x86_64')),
        outside.PYPI_URL.format('capped'): pypi(_1_0_1=release(), _1_0=release(), _0_8=release()),
        outside.PYPI_URL.format('compiled'): pypi(_2_0=release(f'cp36-abi3-{MANYLINUX}'), _1_0=release()),
        outside.UBUNTU_SERIES_URL: SERIES,
        outside.BODHI: '{"name": "F9"} {"name": "EPEL-10"} {"name": "F45"} {"name": "F45F"} {"name": "F44"}',
        ARCH.format('core'): arch('pkg-config', 'base'),
        ARCH.format('extra'): arch('cairo', 'tk: libtk.so=8', 'zlib'),
        outside.OPENSUSE + 'distribution/leap/': 'href="./15.6/" href="./16.1/" href="./42.3/" href="./16.0/"',
        outside.MAGEIA: 'href="../" href="9/" href="cauldron/" href="10/"',
        outside.ALT: 'href="p11/" href="p9/" href="p10/" href="c10f1/"',
        ALT.format('x86_64'): rpm_headers('gcc', 'python3-dev: python3-devel', 'libone: libone.so'),
        ALT.format('noarch'): rpm_headers('fonts', 'xset'),
        CHIMERA.format('main'): apk_v3('bash: cmd:bash=5', 'clang', 'zenity: cmd:zenity so:x=1'),
        CHIMERA.format('user'): apk_v3('games'),
        VOID: xbps('bash: cmd:bash', 'pkg-config', 'python3-pip', 'void-one'),
        SOLUS: solus('gcc', 'zenity', 'pip', 'solus-one'),
        AERYNOS: moss('clang: llvm-clang', 'evtest', 'aeryn-one', 'zenity'),
        GENTOO.format('app-misc'): gentoo('app-misc', 'evtest', 'screen', 'tmux'),
        GENTOO.format('dev-libs'): gentoo('dev-libs', 'libinput', 'nss', 'wayland'),
    }
    for branch in ('latest-stable', 'edge'):
        pages[f'{outside.ALPINE}{branch}/main/x86_64/APKINDEX.tar.gz'] = apk('bash: cmd:bash=5', 'cairo-dev')
        pages[f'{outside.ALPINE}{branch}/community/x86_64/APKINDEX.tar.gz'] = apk('py3-pip', 'alpine-one')
    lib64 = ('lib64cairo-devel: cairo-devel cairo-devel(x86-64)', 'evtest', 'git', 'gcc', 'tkinter3', 'zenity')
    for repository, packages in {
            TUMBLEWEED: ('gcc', 'python313: python3', 'python313-tk: python3-tk', 'python311-tk', 'dbus-1-daemon'),
            outside.OPENSUSE + 'distribution/leap/16.1/repo/oss/':
                ('gcc', 'python313: python3', 'python313-tk: python3-tk', 'python311x'),
            outside.MAGEIA + '10/x86_64/media/core/release/': lib64,
            outside.MAGEIA + 'cauldron/x86_64/media/core/release/': lib64,
            'https://mirror.openmandriva.org/rolling/repository/x86_64/main/release/': lib64,
            'https://ftp.fau.de/pclinuxos/apt/pclinuxos/64bit/RPMS.x86_64/': lib64,
            outside.ALMA.format(version=9) + 'BaseOS/x86_64/os/': ('gcc', 'xset', 'gtk4'),
            outside.ALMA.format(version=10) + 'BaseOS/x86_64/os/': ('gcc', 'python3-devel')}.items():
        pages[repository + 'repodata/repomd.xml'] = REPOMD
        pages[repository + PRIMARY] = rpm(*packages)
    for major, name in ((9, 'nine'), (10, 'ten')):
        for repository, package in ((outside.ALMA.format(version=major) + 'AppStream/x86_64/os/', 'zenity'),
                                    (outside.ALMA.format(version=major) + 'CRB/x86_64/os/', f'crb-{name}'),
                                    (outside.EPEL.format(version=major), f'epel-{name}')):
            pages[repository + 'repodata/repomd.xml'] = REPOMD
            pages[repository + PRIMARY] = rpm(package)
    for suite in ('stable', 'testing', 'sid'):
        pages[f'{outside.DEBIAN}{suite}/main/binary-amd64/Packages.xz'] = deb('curl', 'zenity', 'libjpeg-dev', 'kwin-addons',
                                                      'gir1.2-gtk-4.0', 'libgirepository-2.0-dev')
    for dist in ('resolute', 'stonking', 'tenacious'):
        pages[UBUNTU.format(dist, 'main')] = deb('curl', 'zenity', 'base-files')
        pages[UBUNTU.format(dist, 'universe')] = deb(
            'kpackagetool6', 'hello', *([] if dist == 'tenacious' else ['input-utils']))
    for base in (FEDORA_45, RAWHIDE):
        pages[base + 'repodata/repomd.xml'] = REPOMD
        pages[base + PRIMARY] = rpm('gcc', 'xset', 'zenity', 'git', 'only-on-45')
    for number, name in enumerate(('first', 'second')):
        pages[outside.EXTENSION_URL.format(f'{name}%40example.org')] = json.dumps(
            {'shell_version_map': {'45': {}, '51': {}, '3.38': {}}, 'url': f'https://github.com/someone/{name}'})
        pages[outside.GITHUB_URL.format(f'someone/{name}')] = json.dumps({'archived': False, 'size': number})
    return pages


class Answer(io.BytesIO):
    def __init__(self, data, length=None):
        super().__init__(data)
        self.headers = email.message.Message()
        self.headers['Content-Length'] = str(len(data) if length is None else length)


class World:
    """The pages of the made-up servers, and the runs of the script against them."""

    def __init__(self, tmp_path, capsys):
        self.pages, self.requests, self.capsys = healthy_pages(), [], capsys
        self.state = tmp_path / 'state' / 'outside.json'

    def open_url(self, url, timeout):
        self.requests.append(url)
        page = self.pages.get(url)
        if page is None:
            raise urllib.error.HTTPError(url, 404, 'Not Found', None, None)
        if isinstance(page, Exception):
            raise page
        return page if isinstance(page, Answer) else Answer(page.encode() if isinstance(page, str) else page)

    def run(self, *arguments):
        """(exit status, {section: its lines}) of one run."""
        exit_status = outside.main([*(arguments or ('--state', str(self.state)))])
        output = self.capsys.readouterr()
        sections, title = {'errors': output.err}, ''
        for line in output.out.splitlines():
            if line.startswith('  - '):
                sections[title].append(line[4:])
            elif line:
                title = line.split(' ')[0]
                sections[title] = [line]
        return exit_status, {name: lines[1:] if name in ('Changed', 'First', 'Still', 'NOT', 'Package') else lines
                             for name, lines in sections.items()}


@pytest.fixture
def world(tmp_path, monkeypatch, capsys):
    project, temp_dir = tmp_path / 'project', tmp_path / 'temp'
    for copy, versions in (('from-45', ['45', '50', '51']), ('from-3.38', ['3.38', '40', '44'])):
        (project / 'app' / 'gnome-extension' / copy).mkdir(parents=True)
        (project / 'app' / 'gnome-extension' / copy / 'metadata.json').write_text(
            json.dumps({'shell-version': versions}))
    (project / 'app' / 'toshy_common').mkdir()
    (project / 'app' / 'toshy_common' / 'gnome_ext_install.py').write_text(EXTENSIONS)
    (project / 'setup_toshy.py').write_text(INSTALLER)
    temp_dir.mkdir()
    made_world = World(tmp_path, capsys)
    monkeypatch.setattr(outside, 'REPO_DIR', str(project))
    monkeypatch.setattr(outside, 'open_url', made_world.open_url)
    monkeypatch.setattr(outside, 'SAME_HOST_PAUSE_S', 0)
    monkeypatch.setattr(outside, 'MIN_PACKAGES', 4)
    monkeypatch.setattr(outside.tempfile, 'tempdir', str(temp_dir))
    yield made_world
    assert os.listdir(temp_dir) == [], 'the script left files in the temporary folder'


def test_nothing_wrong_is_silent(world):
    exit_status, report = world.run()
    assert (exit_status, report['First'], report['Still']) == (0, ['nothing'], ['nothing'])
    assert 'NOT' not in report
    assert report['Newest'] == ['Newest Python: 3.15.3, newest pre-release: 3.16.0a10']


def test_missing_and_renamed_packages_are_named_with_distro_and_list(world):
    world.pages[SID] = deb('curl', 'libjpeg62-dev: libjpeg-dev (= 1:3.1), libjpeg-any [amd64]', 'gir1.2-gtk-3.0',
                           'kwin-addons', 'libgirepository1.0-dev')
    world.pages[RAWHIDE + PRIMARY] = rpm('clang: gcc', 'zenity', 'xset', 'hello')
    world.pages[TUMBLEWEED + PRIMARY] = rpm(
        'gcc', 'python313: python3', 'python311-tk: python3-tk', 'dbus-1-daemon')
    world.pages[ARCH.format('core')] = arch('pkgconf: pkg-config libpkgconf.so=8-64', 'base')
    exit_status, report = world.run()
    assert exit_status == 1
    assert report['First'] == [
        "Debian sid: 'libjpeg-dev' is not a package, only another name for 'libjpeg62-dev' (in 'debian-based')",
        "Debian sid: 'zenity' is missing (in 'debian-based')",
        "Fedora rawhide: 'gcc' is not a package, only another name for 'clang' "
        "(in 'fedora-based' and 'fedora-immutables')",
        "Fedora rawhide: 'git' is missing (in 'fedora-immutables')",
        "Tumbleweed: 'python313-tk' is missing (in 'microos-based')",
        "Arch: 'pkg-config' is not a package, only another name for 'pkgconf' (in 'arch-based')",
    ]


def test_only_changes_are_shown_as_new(world):
    world.pages[SID] = deb('curl', 'libjpeg-dev', 'hello', 'kwin-addons', 'gir1.2-gtk-4.0', 'libgirepository-2.0-dev')
    first_status, first = world.run()
    zenity = "Debian sid: 'zenity' is missing (in 'debian-based')"
    assert (first_status, first['First']) == (1, [zenity])

    state = json.loads(world.state.read_text())
    state['sources']['Debian sid']['findings']["missing zenity"]['since'] = '2026-02-03'
    world.state.write_text(json.dumps(state))
    for _again in range(2):
        second_status, second = world.run()
    assert (second_status, second['Changed']) == (0, ['nothing'])
    assert second['Still'] == [f'{zenity} [since 2026-02-03]']

    world.pages[SID] = deb('zenity', 'libjpeg-dev', 'hello', 'kwin-addons', 'gir1.2-gtk-4.0', 'libgirepository-2.0-dev')
    third_status, third = world.run()
    assert third_status == 1
    assert third['Changed'] == ["Debian sid: 'curl' is missing (in 'debian-based')", f'Replaced or no longer open: {zenity}']
    assert third['Still'] == ['nothing']


@pytest.mark.parametrize('answer', [
    urllib.error.URLError('no route'),
    urllib.error.HTTPError(SID, 503, 'Busy', None, None),
    None,
    b'<html>Please log in</html>',
    deb('curl', 'hello'),
    deb('curl', 'hello', 'zenity', 'other', 'another')[:-30],
    lzma.compress(b'\x00\xff\n:::\nPackage:\nProvides: ,,\n'),
    Answer(deb('curl', 'hello', 'zenity', 'other'), length=99999),
], ids=['unreachable', 'busy', 'not-found', 'login-page', 'too-few-names', 'cut-off', 'garbage', 'incomplete'])
def test_a_source_not_checked_is_never_missing_and_keeps_its_state(world, answer):
    good_page = world.pages[SID]
    world.pages[SID] = deb('curl', 'libjpeg-dev', 'hello', 'kwin-addons', 'gir1.2-gtk-4.0', 'libgirepository-2.0-dev')
    world.run()
    known = json.loads(world.state.read_text())['sources']['Debian sid']

    world.pages[SID] = answer
    exit_status, report = world.run()
    assert (exit_status, report['Changed']) == (2, ['nothing'])
    assert len(report['NOT']) == 1 and report['NOT'][0].startswith('Debian sid: ')
    assert len(report['Still']) == 1 and "'zenity' is missing" in report['Still'][0]
    assert '[not checked now' in report['Still'][0]
    assert json.loads(world.state.read_text())['sources']['Debian sid'] == known

    world.pages[SID] = good_page
    exit_status, report = world.run()
    assert (exit_status, len(report['Changed'])) == (1, 1)
    assert report['Changed'][0].startswith('Replaced or no longer open: ')


def test_a_first_run_without_a_network_finds_nothing_missing(world):
    world.pages = {url: urllib.error.URLError('no network') for url in world.pages}
    exit_status, report = world.run()
    assert (exit_status, report['First'], report['Still']) == (2, ['nothing'], ['nothing'])
    assert len(report['NOT']) == 10 + len(outside.RELEASES) and all('never checked so far' in line for line in report['NOT'])
    hosts = [url.split('/')[2] for url in world.requests]
    assert max(hosts.count(host) for host in hosts) == outside.HOST_FAILURES_LIMIT


@pytest.mark.parametrize('url, malformed', [
    (outside.GNOME_URL, '[4, {}]'),
    (outside.GNOME_URL, '[' * 100000),
    (outside.PYTHON_URL, 'href="3.x/"'),
    (outside.PYPI_URL.format('steady'), '{"releases": {"1.0": [{"filename": 5}], "2.0": 7}}'),
    (outside.PYPI_URL.format('capped'), '{"releases": null}'),
    (outside.EXTENSION_URL.format('second%40example.org'), '{"shell_version_map": []}'),
    (outside.GITHUB_URL.format('someone/first'), '{"archived": "no"}'),
    (outside.UBUNTU_SERIES_URL, 'Dist: ../../x\nVersion: 30.04 LTS\nSupported: 1'),
    (outside.BODHI, '{"releases": [{"name": "EPEL-10"}]}'),
    (AERYNOS, b'<html>'), (AERYNOS, moss('clang', 'evtest', 'other', 'zenity')[:-20]),
    (SOLUS, lzma.compress(b'<Package>\n<Package>\n<Name></Name>')),
    (VOID, xbps('bash', 'pkg-config', 'python3-pip', 'void-one')[:-6]),
    # The padding is longer than what is read ahead, so only reading to the end finds it
    (VOID, wrong_checksum(gzip.compress(gzip.decompress(
        xbps('bash', 'pkg-config', 'python3-pip', 'void-one')) + bytes(3 * outside.MB)))),
    (CHIMERA.format('main'), apk_v3('bash', 'clang', 'zenity')[:-1]),
    (VOID, tar({'other.plist': '\t<key>bash</key>'})),
    (CHIMERA.format('main'), b'ADBd' + b'\x07' * 40), (CHIMERA.format('main'), apk_v3('bash', 'clang', 'zenity')[:-9]),
    (ALT.format('noarch'), lzma.compress(lzma.decompress(rpm_headers('fonts', 'xset'))[:-3])),
    (ALT.format('x86_64'), lzma.compress(b'\x8e\xad\xe8\x02' + bytes(40))),
    (ARCH.format('extra'), arch('cairo', 'tk', 'zlib')[:-6]),
    (GENTOO.format('dev-libs'), '{"name": "", "packages": null}'), (GENTOO.format('dev-libs'), gentoo('dev-libs')),
    (FEDORA_45 + 'repodata/repomd.xml', REPOMD.replace('repodata/names', 'https://elsewhere.example/names')),
])
def test_a_malformed_page_is_not_checked(world, url, malformed):
    world.pages[url] = malformed
    exit_status, report = world.run()
    assert exit_status == 2 and report['First'] == ['nothing'] and report['NOT']


def test_pypi_findings(world):
    world.run()
    world.pages[outside.PYPI_URL.format('steady')] = pypi(
        _7_0_0=release('py3-none-any'), _6_0_0=release('py3-none-any'), _8_0rc1=release())
    world.pages[outside.PYPI_URL.format('capped')] = pypi(
        _1_10=release(), _1_0_2=release(yanked=True), _1_0_1=release())
    world.pages[outside.PYPI_URL.format('compiled')] = pypi(
        _2_1=release(f'cp314-cp314-{MANYLINUX}', f'cp315-cp315t-{MANYLINUX}', 'cp315-cp315-win_amd64'),
        _2_0=release(f'cp36-abi3-{MANYLINUX}'))
    exit_status, report = world.run()
    assert exit_status == 1
    assert report['Changed'] == [
        "PyPI: 'steady' has a new major version, 7.0.0 (before: 6.0.0); the installer's entry: 'steady'",
        "PyPI: 'capped': our limit '<1.1' keeps out the newest release, 1.10",
        "PyPI: 'capped' 1.0.2 was yanked, reason: bad build",
        "PyPI: 'compiled' 2.1 has no wheel for Python 3.15 and is compiled there; "
        'wheels exist for older Pythons or releases',
    ]
    exit_status, report = world.run()
    assert (exit_status, report['Changed'], len(report['Still'])) == (0, ['nothing'], 3)

    del world.pages[outside.PYPI_URL.format('steady')]
    world.pages[outside.PYPI_URL.format('compiled')] = pypi(_3_0=release(python='>=3.7,<3.15'), _2_0=[])
    _exit_status, report = world.run()
    assert "PyPI: 'steady' is no longer there" in report['Changed']
    assert "PyPI: 'compiled': no release can be installed on Python 3.15.3" in report['Changed']


def test_a_gap_in_gnome_versions_is_one_finding_from_the_beta_to_the_release(world):
    versions = ['51.2', '52.alpha', '50.7', '51.10']
    first_url = outside.EXTENSION_URL.format('first%40example.org')
    world.pages[first_url] = world.pages[first_url].replace('"3.38"', '"52"')
    world.pages[outside.GITHUB_URL.format('someone/second')] = '{"archived": true}'
    for added, news, still in ((None, 1, 0), ('52.beta', 2, 1), ('52.rc', 0, 3), ('52.0', 0, 3)):
        versions.append(added or '49.1')
        world.pages[outside.GNOME_URL] = json.dumps([4, {}, {'gnome-shell': versions}, []])
        _exit_status, report = world.run()
        changed = report.get('Changed') or report['First']
        assert (len([line for line in changed if line != 'nothing']), report['Still'].count('nothing')) == (
            news, 0 if still else 1), added
        assert len(report['Still']) == max(still, 1)
        for subject in ("Toshy's own extension", "extension 'second@example.org'"):
            text = f'GNOME: {subject} does not support GNOME 52 ({added} is out)'
            assert (added is None) != any(line.startswith(text) for line in changed + report['Still'])


def test_ubuntu_without_a_release_in_development(world):
    world.pages[outside.UBUNTU_SERIES_URL] = SERIES.split('\n\nDist: stonking')[0]
    exit_status, report = world.run()
    assert exit_status == 0 and 'NOT' not in report
    assert not [url for url in world.requests if 'stonking' in url or 'tenacious' in url]


def test_a_damaged_or_changed_state_file_is_left_alone(world, monkeypatch):
    world.state.parent.mkdir()
    for damaged in ('', '[]', '{"format": 2, "sources": {}}',
                    '{"format": 1, "sources": {"Arch": {"checked": "soon", "facts": {}, "findings": {}}}}'):
        world.state.write_text(damaged)
        exit_status, report = world.run()
        assert exit_status == 2 and 'is damaged' in report['errors']
        assert world.state.read_text() == damaged and not world.requests
    world.state.unlink()
    real_run_checks = outside.run_checks

    def run_checks_beside_another_run(*arguments):
        world.state.write_text('{"format": 1, "sources": {}}')
        return real_run_checks(*arguments)
    monkeypatch.setattr(outside, 'run_checks', run_checks_beside_another_run)
    exit_status, report = world.run()
    assert exit_status == 2 and 'another run changed' in report['errors']
    assert os.listdir(world.state.parent) == [world.state.name]


def test_size_limits(world, monkeypatch):
    world.pages[SID] += lzma.compress(os.urandom(5000))     # larger than any other index here
    size = len(world.pages[SID])
    for limit_name, limit, finds in (('INDEX_LIMIT_BYTES', size, 0), ('INDEX_LIMIT_BYTES', size - 1, 1),
                                     ('UNPACKED_LIMIT', 40, 1)):
        with monkeypatch.context() as patch:
            patch.setattr(outside, limit_name, limit)
            _exit_status, report = world.run()
            assert len([line for line in report.get('NOT', []) if line.startswith('Debian sid')]) == finds


def test_index_packed_with_zstd(world):
    url = RAWHIDE + PRIMARY
    # Many names after the ones looked for, so that only the damage tells that some are lost
    many = [f'package-{os.urandom(8).hex()}' for _number in range(9000)]
    whole = zstd(gzip.decompress(rpm('gcc', 'xset', 'zenity', 'git', *many)))
    world.pages[url] = whole
    assert world.run()[0] == 0
    world.pages[url] = whole[:-12]
    exit_status, report = world.run()
    assert exit_status == 2 and report['NOT'][0].startswith('Fedora rawhide')


def test_version_limits():
    for version, limits, expected in (('1.10', '<1.1', False), ('1.0.1', '<1.1', True), ('0.31.0', '==0.31', True),
                                      ('3.15.3', '>=3.8, <4', True), ('3.15.3', '!=3.0.*,!=3.15.*', False),
                                      ('3.15.3', '~=3.7', True), ('4.0', '~=3.7', False), ('2', None, True),
                                      ('0.4.19.post1', '<=0.4.19', False), ('3.1', '==3.10.*', False)):
        assert outside.within(version, limits) is expected, (version, limits)
    with pytest.raises(ValueError):
        outside.within('1.0', '===1.0')


def test_an_optional_package_that_disappears_stays_open_until_it_is_back(world):
    both = ('curl', 'zenity', 'libjpeg-dev', 'kwin-addons', 'gir1.2-gtk-4.0', 'libgirepository1.0-dev')
    tenacious = UBUNTU.format('tenacious', 'universe')
    world.pages[SID] = deb(*both, 'libgirepository-2.0-dev')
    world.pages[tenacious] = deb('kpackagetool5', 'kpackagetool6', 'hello')
    assert world.run()[0] == 0          # Debian stable never had the 1.0 one, and that is no news
    world.pages[SID] = deb(*both)
    world.pages[tenacious] = deb('kpackagetool5', 'hello')
    exit_status, report = world.run()
    gone = ' was there in an earlier run and is gone (added by a quirks handler where found)'
    lines = [f"Debian sid: 'libgirepository-2.0-dev'{gone}", f"Ubuntu 27.04: 'kpackagetool6'{gone}"]
    assert (exit_status, report['Changed']) == (1, lines)
    for _again in range(2):
        exit_status, report = world.run()
        assert (exit_status, [line.split(' [')[0] for line in report['Still']]) == (0, lines)
    world.pages[SID] = deb(*both, 'libgirepository-2.0-dev')
    assert world.run()[1]['Changed'] == [f'Replaced or no longer open: {lines[0]}']


def test_each_format_names_what_is_missing_and_what_is_another_name(world):
    world.pages.update({
        ALT.format('x86_64'): rpm_headers('gcc13: gcc gcc-c++', 'python3-dev', 'other'),
        ALT.format('noarch'): rpm_headers('fonts'),
        f'{outside.ALPINE}edge/community/x86_64/APKINDEX.tar.gz': apk('py3-pip-any: py3-pip=26', 'one', 'two'),
        f'{outside.ALPINE}edge/main/x86_64/APKINDEX.tar.gz': apk('bash'),
        CHIMERA.format('main'): apk_v3('bash', 'llvm-clang: cmd:clang clang=23', 'other', 'more'),
        VOID: xbps('bash', 'pkgconf: pkg-config', 'python3', 'other'),
        SOLUS: solus('gcc', 'pip', 'one', 'two'),
        AERYNOS: moss('llvm: clang', 'zenity', 'one', 'two'),
        GENTOO.format('dev-libs'): gentoo('dev-libs', 'libinput', 'nss'),
        outside.ALMA.format(version=9) + 'BaseOS/x86_64/os/' + PRIMARY: rpm('gcc', 'server-utils: xset', 'gtk4'),
        outside.ALMA.format(version=10) + 'BaseOS/x86_64/os/' + PRIMARY: rpm('gcc', 'other'),
        outside.OPENSUSE + 'distribution/leap/16.1/repo/oss/' + PRIMARY: rpm(
            'gcc', 'python313: python3', 'python311-tk', 'python311x'),
        outside.MAGEIA + 'cauldron/x86_64/media/core/release/' + PRIMARY: rpm(
            'lib64cairo-devel: cairo-devel', 'evtest', 'tkinter4: tkinter3', 'one'),
    })
    report = world.run()[1]
    assert 'NOT' not in report
    assert report['First'] == [line + (f" (in '{group}-based')") for group, line in (
        ('rhel', "AlmaLinux 9: 'xset' is not a package, only another name for 'server-utils'"),
        ('rhel', "AlmaLinux 10: 'python3-devel' is missing"),
        ('leap', "Leap 16.1: 'python3-tk' is missing"),
        ('mageia', "Mageia cauldron: 'tkinter3' is not a package, only another name for 'tkinter4'"),
        ('alt', "ALT 11: 'gcc' is not a package, only another name for 'gcc13'"),
        ('alt', "ALT 11: 'xset' is missing"),
        ('alpine', "Alpine edge: 'cairo-dev' is missing"),
        ('alpine', "Alpine edge: 'py3-pip' is not a package, only another name for 'py3-pip-any'"),
        ('chimera', "Chimera: 'clang' is not a package, only another name for 'llvm-clang'"),
        ('chimera', "Chimera: 'zenity' is missing"),
        ('void', "Void: 'pkg-config' is not a package, only another name for 'pkgconf'"),
        ('void', "Void: 'python3-pip' is missing"),
        ('solus', "Solus: 'zenity' is missing"),
        ('aerynos', "AerynOS: 'clang' is not a package, only another name for 'llvm'"),
        ('aerynos', "AerynOS: 'evtest' is missing"),
        ('gentoo', "Gentoo: 'dev-libs/wayland' is missing"))]


MAGEIA_CAULDRON = outside.MAGEIA + 'cauldron/x86_64/media/core/release/' + PRIMARY
MAGEIA_REST = ('lib64cairo-devel: cairo-devel', 'evtest', 'tkinter3', 'glibc: libc.so.6(GLIBC_2.4)(64bit)')


@pytest.fixture
def typelib_world(world, tmp_path):
    """The Mageia list asks for three typelibs, and the ALT list for one without spaces."""
    text = INSTALLER.replace("'mageia-based': [", "'mageia-based': ['typelib(Gtk) = 4.0', 'typelib(Adw) = 1', "
                             "'typelib(Tray)', ")
    text = text.replace("'alt-based': [", "'alt-based': ['typelib(Gtk)=4.0', ")
    (tmp_path / 'project' / 'setup_toshy.py').write_text(text)
    world.pages[ALT.format('noarch')] = rpm_headers(
        'fonts', 'xset', 'gtk3-gir: typelib(Gtk)=3.0', 'gtk4-gir: typelib(Gtk)=4.0-alt1 libgtk.so=set:kB4')

    def serve(*packages):
        for release_url in (outside.MAGEIA + '10/x86_64/media/core/release/' + PRIMARY, MAGEIA_CAULDRON):
            world.pages[release_url] = rpm(*MAGEIA_REST, *packages)
    world.serve_mageia = serve
    serve('gir4: typelib(Gtk)=4.0 gir4=4.22', 'gir3: typelib(Gtk)=3.0', 'adw: typelib(Adw)=1', 'tray: typelib(Tray)=0.1')
    return world


def test_a_provided_name_with_its_version_is_no_finding(typelib_world):
    exit_status, report = typelib_world.run()
    assert (exit_status, report['First']) == (0, ['nothing']) and 'NOT' not in report


@pytest.mark.parametrize('packages, finding', [
    (('gir3: typelib(Gtk)=3.0', 'gir5: typelib(Gtk)=4.0.1', 'gir2: typelib(Gtk)=2.0'),
     "is missing, but there with another version or none, from 'gir2', 'gir3', 'gir5'"),
    # 'dnf' takes this one for any version, so also for a wrong one
    (('gir4: typelib(Gtk)', 'gtk-docs'), "is missing, but there with another version or none, from 'gir4'"),
    (('gtk-docs', 'typelibs: typelib(Gdk)=4.0'), 'is missing'),
    (('gir4: typelib(Gtk)=4.0', 'gir3: typelib(Gtk)=3.0', 'gir4-next: typelib(Gtk)=4.0'),
     "has several providers: 'gir4', 'gir4-next'"),
], ids=['other-versions', 'no-version', 'nobody', 'two-providers'])
def test_a_provided_name_is_missing_or_has_several_providers(typelib_world, packages, finding):
    typelib_world.serve_mageia('adw: typelib(Adw)=1', 'tray: typelib(Tray)=0.1', *packages)
    exit_status, report = typelib_world.run()
    lines = [f"Mageia {release}: 'typelib(Gtk) = 4.0' {finding} (in 'mageia-based')" for release in ('10', 'cauldron')]
    assert (exit_status, report['First']) == (1, lines)
    exit_status, report = typelib_world.run()
    assert (exit_status, [line.split(' [')[0] for line in report['Still']]) == (0, lines)


def test_another_provider_is_news_once(typelib_world):
    others = ('adw: typelib(Adw)=1', 'tray: typelib(Tray)=0.1')
    assert typelib_world.run()[0] == 0
    state = json.loads(typelib_world.state.read_text())
    typelib_world.serve_mageia('gir4-new: typelib(Gtk)=4.0', 'gir3: typelib(Gtk)=3.0', *others)
    exit_status, report = typelib_world.run()
    assert (exit_status, report['Still']) == (1, ['nothing'])
    assert report['Changed'] == [f"Mageia {release}: 'typelib(Gtk) = 4.0' is now provided by 'gir4-new', before by "
                                 "'gir4' (in 'mageia-based')" for release in ('10', 'cauldron')]
    exit_status, report = typelib_world.run()
    assert (exit_status, report['Changed'], report['Still']) == (0, ['nothing'], ['nothing'])

    # Nobody provides it for a while, and then a third one
    typelib_world.serve_mageia(*others)
    assert all("' is missing" in line for line in typelib_world.run()[1]['Changed'])
    typelib_world.serve_mageia('gir4-third: typelib(Gtk)=4.0', *others)
    news = typelib_world.run()[1]['Changed']
    assert len([line for line in news if "by 'gir4-third', before by 'gir4-new'" in line]) == 2 and len(news) == 4

    # The state file of an earlier version of the script knows no providers
    for source in state['sources'].values():
        source['facts'] = {key: value for key, value in source['facts'].items() if not key.startswith('provider ')}
    typelib_world.state.write_text(json.dumps(state))
    exit_status, report = typelib_world.run()
    assert (exit_status, report['Changed'], report['Still']) == (0, ['nothing'], ['nothing'])
    assert json.loads(typelib_world.state.read_text())['sources']['Mageia current']['facts'][
        'provider typelib(Gtk) = 4.0'] == 'gir4-third'


@pytest.mark.parametrize('providers', [(), ('python313: python3', 'python314: python3')])
def test_an_unclear_python_version_is_not_checked(world, providers):
    world.pages[TUMBLEWEED + PRIMARY] = rpm('gcc', 'python313-tk: python3-tk', 'dbus-1-daemon', 'one', *providers)
    exit_status, report = world.run()
    assert exit_status == 2 and report['NOT'][0].startswith(f"Tumbleweed: {len(providers)} packages provide 'python3'")


def test_one_group_alone_leaves_the_state_file_alone(world):
    world.pages[TUMBLEWEED + PRIMARY] = rpm('gcc', 'python313: python3', 'python313-tk', 'one')
    exit_status, report = world.run('--only', 'microos-based')
    assert (exit_status, report['Package']) == (1, ["Tumbleweed: 'dbus-1-daemon' is missing (in 'microos-based')"])
    assert not world.state.parent.exists()
    assert {url.split('/')[2] for url in world.requests} == {'download.opensuse.org'}
    assert world.run('--only', 'void-based')[0] == 0
    del world.pages[VOID]
    assert world.run('--only', 'void-based')[0] == 2
    requests = len(world.requests)
    for group, reason in (('nixos-based', 'is not checked'), ('nosuch', 'there are: debian-based')):
        exit_status, report = world.run('--only', group)
        assert exit_status == 2 and reason in report['errors']
    assert len(world.requests) == requests


def test_what_is_no_longer_looked_at_is_said(world):
    world.pages[UBUNTU.format('tenacious', 'main')] = deb('curl', 'base-files')
    assert world.run()[0] == 1
    world.pages[outside.UBUNTU_SERIES_URL] = SERIES.split('\n\nDist: tenacious')[0]
    exit_status, report = world.run()
    assert (exit_status, report['Changed']) == (
        1, ["No longer looked at: Ubuntu 27.04: 'zenity' is missing (in 'ubuntu-based')"])


def test_a_stopped_run_asks_no_server_any_more(tmp_path, monkeypatch):
    def refuse(url, _timeout):
        raise AssertionError(f'asked for {url!r}')
    monkeypatch.setattr(outside, 'open_url', refuse)
    downloader = outside.Downloader(str(tmp_path))
    downloader.stopping = True
    with pytest.raises(outside.NotChecked, match='the run was stopped'):
        downloader.page('https://server.invalid/page', 'a page')
    with pytest.raises(outside.NotChecked, match='the run was stopped'):
        with downloader.unpacked('https://server.invalid/index', 'an index'):
            pass
    assert os.listdir(str(tmp_path)) == [] and not downloader.host_failures


def test_the_total_time_limit_holds_against_a_trickling_server(tmp_path, monkeypatch):
    class Trickle(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Length', '100')
            self.end_headers()
            try:
                for _byte in range(100):
                    self.wfile.write(b'x')
                    time.sleep(0.05)
            except OSError:
                pass

        def log_message(self, *_arguments):
            pass
    monkeypatch.setattr(outside, 'PAGE_LIMIT_S', 0.4)
    with http.server.ThreadingHTTPServer(('127.0.0.1', 0), Trickle) as server:
        monkeypatch.setattr(outside, 'open_url', real_open_url)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        started = time.monotonic()
        with pytest.raises(outside.NotChecked, match='not complete after 0.4 s'):
            outside.Downloader(str(tmp_path)).page(f'http://127.0.0.1:{server.server_port}/', 'a page')
        assert time.monotonic() - started < 3
        server.shutdown()


def test_every_group_of_the_installer_is_checked_or_has_a_reason():
    checked = {group for release in outside.RELEASES for group in release.groups}
    assert not checked & set(outside.GROUPS_NOT_CHECKED)
    assert checked | set(outside.GROUPS_NOT_CHECKED) == set(outside.Installer().groups), \
        "add a line for the new group to RELEASES in 'dev/check_outside_changes.py'"


def test_the_real_installer_is_understood():
    installer = outside.Installer()
    lists = {release.source: installer.names_for(release.groups[-1], release.distro_id,
                                                 release.find if isinstance(release.find, str) else '', release.handler)
             for release in outside.RELEASES}
    assert {'zenity', 'python3-venv', 'kwin-addons'} <= set(lists['Debian sid'][0])
    assert {'gir1.2-adw-1', 'libgirepository-2.0-dev'} <= set(lists['Debian sid'][1])
    assert len(lists['Ubuntu LTS'][1]) > 1
    assert 'python{py_pkg_ver_str}-devel' in lists['Tumbleweed'][0]
    assert 'xset' in lists['AlmaLinux 9'][0] and 'python3-devel' not in lists['AlmaLinux 9'][0]
    assert 'libadwaita' in lists['AlmaLinux 9'][1]
    assert 'xset' not in lists['AlmaLinux 10'][0] and 'python3-devel' in lists['AlmaLinux 10'][0]
    assert {'python3', 'python3-tk'} <= set(lists['Leap'][0])
    assert 'pillow' in installer.pip_entries and 'pip' not in installer.pip_entries
    assert all(outside.pip_entry_rgx.fullmatch(entry) for entry in installer.pip_entries)
    assert len(outside.outside_extensions()) >= 1 and '51' in outside.own_gnome_versions()

# End of file #
