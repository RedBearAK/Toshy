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
import shutil
import tarfile
import subprocess
import urllib.error
import importlib.util
import email.message

import pytest

sys.dont_write_bytecode = True

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location(
    'check_outside_changes', os.path.join(REPO_DIR, 'dev', 'check_outside_changes.py'))
outside = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(outside)

INSTALLER = '''
pkg_groups_map = {
    'debian-based': ['curl', 'libjpeg-dev', 'zenity'],
    'ubuntu-based': ['curl', 'input-utils', 'zenity'],
    'fedora-based': ['gcc', 'xset', 'zenity'],
    'fedora-immutables': ['gcc', 'xset', 'git'],
    'tumbleweed-based': ['gcc', 'python3-tk', 'dbus-1-daemon'],
    'microos-based': ['gcc', f'python{py_pkg_ver_str}-tk', 'dbus-1-daemon'],
    'arch-based': ['cairo', 'pkg-config', 'tk'],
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
'''
EXTENSIONS = "WINDOW_CONTEXT_EXTENSIONS = (('first@example.org', 'First'), ('second@example.org', 'Second'))\n"


def deb(*packages):
    """'name' or 'name: what it provides' for each."""
    text = ''
    for package in packages:
        name, _colon, provided = package.partition(': ')
        text += f'Package: {name}\nVersion: 1.0\n' + (f'Provides: {provided}\n' if provided else '') + '\n'
    return lzma.compress(text.encode())


def rpm(*packages):
    text = '<?xml version="1.0"?>\n<metadata>\n'
    for package in packages:
        name, _colon, provided = package.partition(': ')
        entries = ''.join(f'      <rpm:entry name="{entry}" flags="EQ"/>\n' for entry in provided.split())
        text += (f'<package type="rpm">\n  <name>{name}</name>\n  <format>\n    <rpm:provides>\n{entries}'
                 '    </rpm:provides>\n    <rpm:requires>\n      <rpm:entry name="only-required"/>\n'
                 '    </rpm:requires>\n  </format>\n</package>\n')
    return gzip.compress((text + '</metadata>\n').encode())


def arch(*packages):
    target = io.BytesIO()
    with tarfile.open(fileobj=target, mode='w:gz') as archive:
        for package in packages:
            name, _colon, provided = package.partition(': ')
            text = f'%NAME%\n{name}\n\n%VERSION%\n1-1\n\n'
            if provided:
                text += '%PROVIDES%\n' + '\n'.join(provided.split()) + '\n\n'
            member = tarfile.TarInfo(f'{name}-1-1/desc')
            member.size = len(text)
            archive.addfile(member, io.BytesIO(text.encode()))
    return target.getvalue()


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
FEDORA_45, RAWHIDE = (outside.FEDORA_URL.format(folder) for folder in ('releases/45', 'development/rawhide'))
SID = outside.DEBIAN_URL.format('sid')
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
        outside.PYPI_URL.format('capped'): pypi(_1_0_1=release(), _1_0=release(), _0_8=release()),
        outside.PYPI_URL.format('compiled'): pypi(_2_0=release(f'cp36-abi3-{MANYLINUX}'), _1_0=release()),
        outside.UBUNTU_SERIES_URL: SERIES,
        outside.FEDORA_SERIES_URL: json.dumps({'releases': [
            {'name': name, 'version': name.strip('EPFL-')} for name in ('EPEL-10', 'F44', 'F45', 'F9')]}),
        outside.ARCH_URL.format('core'): arch('pkg-config', 'base'),
        outside.ARCH_URL.format('extra'): arch('cairo', 'tk: libtk.so=8', 'zlib'),
        outside.TUMBLEWEED_URL + 'repodata/repomd.xml': REPOMD,
        outside.TUMBLEWEED_URL + 'repodata/names-primary.xml.gz': rpm(
            'gcc', 'python313: python3', 'python313-tk: python3-tk', 'python311-tk', 'dbus-1-daemon'),
    }
    for suite in ('stable', 'testing', 'sid'):
        pages[outside.DEBIAN_URL.format(suite)] = deb('curl', 'zenity', 'libjpeg-dev', 'kwin-addons',
                                                      'gir1.2-gtk-4.0', 'libgirepository-2.0-dev')
    for dist in ('resolute', 'stonking', 'tenacious'):
        pages[outside.UBUNTU_URL.format(dist, 'main')] = deb('curl', 'zenity', 'base-files')
        pages[outside.UBUNTU_URL.format(dist, 'universe')] = deb(
            'kpackagetool6', 'hello', *([] if dist == 'tenacious' else ['input-utils']))
    for base in (FEDORA_45, RAWHIDE):
        pages[base + 'repodata/repomd.xml'] = REPOMD
        pages[base + 'repodata/names-primary.xml.gz'] = rpm('gcc', 'xset', 'zenity', 'git', 'only-on-45')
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

    def run(self):
        """(exit status, {section: its lines}) of one run."""
        exit_status = outside.main(['--state', str(self.state)])
        output = self.capsys.readouterr()
        sections, title = {'errors': output.err}, ''
        for line in output.out.splitlines():
            if line.startswith('  - '):
                sections[title].append(line[4:])
            elif line:
                title = line.split(' ')[0]
                sections[title] = [line]
        return exit_status, {name: lines[1:] if name in ('Changed', 'First', 'Still', 'NOT') else lines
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
    world.pages[RAWHIDE + 'repodata/names-primary.xml.gz'] = rpm('clang: gcc', 'zenity', 'xset', 'hello')
    world.pages[outside.TUMBLEWEED_URL + 'repodata/names-primary.xml.gz'] = rpm(
        'gcc', 'python313: python3', 'python311-tk: python3-tk', 'dbus-1-daemon')
    world.pages[outside.ARCH_URL.format('core')] = arch('pkgconf: pkg-config libpkgconf.so=8-64', 'base')
    exit_status, report = world.run()
    assert exit_status == 1
    assert report['First'] == [
        "Debian sid: 'libjpeg-dev' is not a package, only another name for 'libjpeg62-dev' (in 'debian-based')",
        "Debian sid: 'zenity' is missing (in 'debian-based')",
        "Debian sid: no 'gir1.2-gtk-4.0' (added by the quirks handler where found)",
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
    assert third['Changed'] == ["Debian sid: 'curl' is missing (in 'debian-based')", f'No longer open: {zenity}']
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
    assert report['Changed'][0].startswith('No longer open: ')


def test_a_first_run_without_a_network_finds_nothing_missing(world):
    world.pages = {url: urllib.error.URLError('no network') for url in world.pages}
    exit_status, report = world.run()
    assert (exit_status, report['First'], report['Still']) == (2, ['nothing'], ['nothing'])
    assert len(report['NOT']) == 19 and all('never checked so far' in line for line in report['NOT'])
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
    (outside.FEDORA_SERIES_URL, '{"releases": [{"name": "F45"}]}'),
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
        "PyPI: 'steady' has a new major version, 7.0.0 (before: 6.0.0); entry in 'pip_pkgs': 'steady'",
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
    assert "PyPI: 'steady' is no longer there (in 'pip_pkgs')" in report['Changed']
    assert "PyPI: 'compiled': no release can be installed on Python 3.15.3" in report['Changed']


def test_gnome_findings_come_with_the_beta_and_again_with_the_release(world):
    versions = ['51.2', '52.alpha', '50.7', '51.10']
    first_url = outside.EXTENSION_URL.format('first%40example.org')
    world.pages[first_url] = world.pages[first_url].replace('"3.38"', '"52"')
    world.pages[outside.GITHUB_URL.format('someone/second')] = '{"archived": true}'
    for added, full in ((None, None), ('52.beta', '52.beta'), ('52.rc', None), ('52.0', '52.0')):
        versions.append(added or '49.1')
        world.pages[outside.GNOME_URL] = json.dumps([4, {}, {'gnome-shell': versions}, []])
        _exit_status, report = world.run()
        if added is None:
            assert report['First'] == [
                "GNOME: the repository of 'second@example.org' is archived: 'https://github.com/someone/second'"]
            continue
        news = [line for line in report['Changed'] if line.startswith('GNOME')]
        assert news == ([] if full is None else [
            f"GNOME: Toshy's own extension does not support GNOME 52 ({full} is out)",
            f"GNOME: extension 'second@example.org' does not support GNOME 52 ({full} is out)"])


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


@pytest.mark.skipif(not shutil.which('zstd'), reason='needs the zstd command to pack the index')
def test_index_packed_with_zstd(world):
    def pack(data):
        return subprocess.run(['zstd', '-qc'], input=data, stdout=subprocess.PIPE, check=True).stdout
    url = RAWHIDE + 'repodata/names-primary.xml.gz'
    # Many names after the ones looked for, so that only the damage tells that some are lost
    many = [f'package-{os.urandom(8).hex()}' for _number in range(9000)]
    whole = pack(gzip.decompress(rpm('gcc', 'xset', 'zenity', 'git', *many)))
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


def test_the_real_installer_is_understood():
    installer = outside.Installer()
    needed, where_available = installer.names_for('debian-based', 'debian', '')
    assert {'zenity', 'python3-venv', 'kwin-addons'} <= set(needed)
    assert {'gir1.2-adw-1', 'libgirepository-2.0-dev'} <= set(where_available)
    assert installer.names_for('ubuntu-based', 'ubuntu', '26')[1]
    assert any(re.fullmatch(r'python\{\w+\}-devel', name)
               for name in installer.names_for('microos-based', 'opensuse-tumbleweed', '')[0])
    assert all(outside.pip_entry_rgx.fullmatch(entry) for entry in installer.pip_entries)
    assert len(outside.outside_extensions()) >= 1 and '51' in outside.own_gnome_versions()

# End of file #
