#!/usr/bin/env python3
"""
dev/check_outside_changes.py

Warns when something outside the project changes that Toshy depends on. For the maintainer, to be
run by hand about once a month. It only reads public indexes, and takes a few minutes and about
130 MB of downloads:

  - the native package names in the installer's lists, in the package indexes of Debian, Ubuntu,
    Fedora, openSUSE Tumbleweed and Arch: missing, or only another name for a package
  - the installer's pip packages on PyPI: a new major version, a newest release that our version
    limit keeps out, a yanked release, no wheel for the newest Python where there used to be one
  - the newest GNOME Shell, and a beta or release candidate, against the version lists of Toshy's
    own extension and of the outside extensions, and whether their repositories are archived

    dev/check_outside_changes.py
    dev/check_outside_changes.py --state <file>

The names come from the installer's source, which is read and not run. The report starts with what
changed since the last run, then lists what is still open. What the last run found is kept in
'~/.local/state/toshy-dev/outside-changes.json' ($XDG_STATE_HOME is respected).

A source that could not be reached or understood is listed as "not checked" and keeps what was
known about it. Python older than 3.14 needs the 'zstd' command for the Fedora and openSUSE indexes.

Exit status:
    0   everything was checked, and nothing changed since the last run
    1   everything was checked, and something changed (on the first run: something was found)
    2   a source was not checked, or wrong usage, or a file here could not be read or written
"""
__version__ = '20261229'

import io
import os
import re
import ast
import sys
import json
import lzma
import time
import zlib
import gzip
import shutil
import tarfile
import argparse
import datetime
import tempfile
import contextlib
import subprocess
import http.client
import urllib.error
import urllib.parse
import urllib.request

REPO_DIR            = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USER_AGENT          = 'package-name-check/1.0'
MB                  = 1024 * 1024

# Module values, so that the tests can change them
SILENCE_LIMIT_S     = 30            # a server that sends nothing for this long
PAGE_LIMIT_S        = 60            # a whole small request
INDEX_LIMIT_S       = 240           # a whole package index
SAME_HOST_PAUSE_S   = 2
PAGE_LIMIT_BYTES    = 20 * MB
INDEX_LIMIT_BYTES   = 80 * MB
UNPACKED_LIMIT      = 600 * MB
MIN_PACKAGES        = 5000          # an index with fewer names than this is not a whole index
HOST_FAILURES_LIMIT = 2             # after this many, a host is not asked again in this run

DEBIAN_URL          = 'https://deb.debian.org/debian/dists/{}/main/binary-amd64/Packages.xz'
UBUNTU_URL          = 'https://archive.ubuntu.com/ubuntu/dists/{}/{}/binary-amd64/Packages.xz'
UBUNTU_SERIES_URL   = 'https://changelogs.ubuntu.com/meta-release-development'
FEDORA_URL          = 'https://dl.fedoraproject.org/pub/fedora/linux/{}/Everything/x86_64/os/'
FEDORA_SERIES_URL   = 'https://bodhi.fedoraproject.org/releases/?state=current&rows_per_page=100'
TUMBLEWEED_URL      = 'https://download.opensuse.org/tumbleweed/repo/oss/'
ARCH_URL            = 'https://geo.mirror.pkgbuild.com/{0}/os/x86_64/{0}.db'
PYPI_URL            = 'https://pypi.org/pypi/{}/json'
PYTHON_URL          = 'https://www.python.org/ftp/python/'
GNOME_URL           = 'https://download.gnome.org/sources/gnome-shell/cache.json'
EXTENSION_URL       = 'https://extensions.gnome.org/extension-info/?uuid={}'
GITHUB_URL          = 'https://api.github.com/repos/{}'

version_rgx         = re.compile(r'(\d+(?:\.\d+)*)(?:\.post(\d+))?')
limit_rgx           = re.compile(r'(<=|>=|==|!=|~=|<|>)\s*(\d+(?:\.\d+)*)(\.\*)?')
pip_entry_rgx       = re.compile(r'([A-Za-z0-9][A-Za-z0-9._-]*)\s*([<>=!~].*)?')
placeholder_rgx     = re.compile(r'\{[^}]*\}')
rpm_name_rgx        = re.compile(r'<name>([^<]+)</name>')
rpm_entry_rgx       = re.compile(r'<rpm:entry\b[^>]*?\bname="([^"]+)"')
rpm_primary_rgx     = re.compile(r'<data type="primary">.*?<location href="(repodata/[\w.-]+)"', re.S)
github_repo_rgx     = re.compile(r'https?://(?:www\.)?github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?/?')
gnome_early_rgx     = re.compile(r'(\d+)\.(beta|rc)(?:\.?\d+)?')


class NotChecked(Exception):
    """A source gave no usable answer. This never means that something is missing."""


class NotThere(NotChecked):
    """The server answered that the address does not exist."""


class NotNow(Exception):
    """There is no such release at present, such as an Ubuntu in development."""


class CannotRun(Exception):
    """A file on this machine is not as expected."""


# What reading a malformed answer or a damaged archive can raise
MALFORMED = (ValueError, LookupError, TypeError, AttributeError, EOFError, OSError, RecursionError,
             lzma.LZMAError, zlib.error, tarfile.TarError)


def clean(value, limit: int = 200) -> str:
    """Text from outside as one printable line."""
    return ''.join(char if char.isprintable() else ' ' for char in str(value))[:limit]


def status(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


#############################################################################
# What the installer asks for, read from its source
#############################################################################

def list_items(node) -> 'list[str]':
    """The strings of a list in the source. A value filled in at run time stays as '{its name}'."""
    if not isinstance(node, (ast.List, ast.Tuple)):
        raise CannotRun(f'line {node.lineno} of the installer: a plain list was expected')
    items = []
    for item in node.elts:
        if isinstance(item, ast.Constant) and isinstance(item.value, str):
            items.append(item.value)
        elif isinstance(item, ast.JoinedStr):
            items.append(''.join(part.value if isinstance(part, ast.Constant)
                                 else '{' + ast.unparse(part.value) + '}' for part in item.values))
        else:
            raise CannotRun(f'line {item.lineno} of the installer: a quoted name was expected')
    return items


def read_source(*path_parts) -> 'tuple[ast.Module, dict]':
    """A Python file of the project as a syntax tree, and what its top level assigns."""
    path = os.path.join(REPO_DIR, *path_parts)
    try:
        with open(path, encoding='utf-8') as handle:
            tree = ast.parse(handle.read())
    except (OSError, ValueError, SyntaxError) as read_err:
        raise CannotRun(f"cannot read '{path}': {read_err}")
    return tree, {node.targets[0].id: node.value for node in tree.body
                  if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)}


class Installer:
    """The package lists in 'setup_toshy.py', and what its handlers add to them."""

    def __init__(self) -> None:
        self.tree, values = read_source('setup_toshy.py')
        try:
            groups = values['pkg_groups_map']
            self.groups = {key.value: list_items(names)
                           for key, names in zip(groups.keys, groups.values)}
            self.pip_entries = list_items(values['pip_pkgs'])
            self.tweaks = [(ast.literal_eval(values[f'{kind}_pkgs_for_distro_{scope}_map']), kind)
                           for scope in ('group', 'id') for kind in ('extra', 'remove')]
            self.handler_names = {'debian-based': self._added_by('handle_quirks_Debian'),
                                  'ubuntu-based': self._added_by('handle_quirks_Ubuntu')}
        except (LookupError, AttributeError, ValueError) as shape_err:
            raise CannotRun(f"'setup_toshy.py' has another shape than this script knows: {shape_err!r}")

    def _added_by(self, handler_name: str) -> 'tuple[list[str], list[str]]':
        """(names always added, names added only where the distro has them) by a quirks handler."""
        handler = next((node for node in ast.walk(self.tree)
                        if isinstance(node, ast.FunctionDef) and node.name == handler_name), None)
        if handler is None:
            raise LookupError(handler_name)
        lists = {node.targets[0].id: node.value for node in ast.walk(handler)
                 if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)}
        always, where_available = [], []
        for node in ast.walk(handler):
            if isinstance(node, ast.AugAssign) and getattr(node.target, 'attr', '') == 'pkgs_for_distro':
                always += list_items(node.value)
            elif isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == 'add_available_deb_pkgs':
                names = node.args[0]
                where_available += list_items(lists[names.id] if isinstance(names, ast.Name) else names)
        return always, where_available

    def names_for(self, group: str, distro_id: str, major: str) -> 'tuple[list[str], list[str]]':
        """(names needed, names used only if there are any) on this release of a distro."""
        always, where_available = self.handler_names.get(group, ([], []))
        needed = self.groups[group] + always
        for tweak_map, kind in self.tweaks:
            for wanted_by in (group, distro_id):
                for wanted_major in (None, major):
                    names = tweak_map.get((wanted_by, wanted_major), [])
                    needed = (needed + names if kind == 'extra'
                              else [name for name in needed if name not in names])
        return needed, where_available


def own_gnome_versions() -> 'set[str]':
    """Every GNOME release in the version lists of Toshy's own extension."""
    copies_dir = os.path.join(REPO_DIR, 'app', 'gnome-extension')
    versions = set()
    try:
        for copy in os.listdir(copies_dir):
            if copy.startswith('from-'):
                with open(os.path.join(copies_dir, copy, 'metadata.json'), encoding='utf-8') as handle:
                    versions.update(json.load(handle)['shell-version'])
    except (OSError, ValueError, LookupError, TypeError) as read_err:
        raise CannotRun(f"cannot read the version lists in '{copies_dir}': {read_err!r}")
    if not versions:
        raise CannotRun(f"no version lists in '{copies_dir}'")
    return versions


def outside_extensions() -> 'list[str]':
    _tree, values = read_source('app', 'toshy_common', 'gnome_ext_install.py')
    try:
        return [ast.literal_eval(entry)[0] for entry in values['WINDOW_CONTEXT_EXTENSIONS'].elts]
    except (LookupError, AttributeError, ValueError, TypeError) as shape_err:
        raise CannotRun(f"no 'WINDOW_CONTEXT_EXTENSIONS' as expected in 'gnome_ext_install.py': {shape_err!r}")


#############################################################################
# Downloads
#############################################################################

def open_url(url: str, timeout: float):
    """The only way out to the network; the tests replace it."""
    return urllib.request.urlopen(
        urllib.request.Request(url, headers={'User-Agent': USER_AGENT}), timeout=timeout)


class Downloader:
    """One request at a time, with a pause between two to the same host."""

    def __init__(self, work_dir: str) -> None:
        self.work_dir       = work_dir
        self.last_request   = {}
        self.host_failures  = {}
        self.pages          = {}
        self.file_count     = 0

    def _copy(self, url: str, what: str, target, limit_s: int, limit_bytes: int) -> None:
        host = urllib.parse.urlsplit(url).hostname
        if self.host_failures.get(host, 0) >= HOST_FAILURES_LIMIT:
            raise NotChecked(f'{host} failed {HOST_FAILURES_LIMIT} times before in this run')
        time.sleep(max(0, self.last_request.get(host, -SAME_HOST_PAUSE_S)
                       + SAME_HOST_PAUSE_S - time.monotonic()))
        status(f'Waiting for {host}: {what} (at most {limit_s} s)')
        started = shown = time.monotonic()
        try:
            with open_url(url, SILENCE_LIMIT_S) as answer:
                expected, received = answer.headers.get('Content-Length'), 0
                while chunk := answer.read(256 * 1024):
                    received += len(chunk)
                    now = time.monotonic()
                    if received > limit_bytes:
                        raise NotChecked(f'{what}: larger than the limit of {limit_bytes // MB} MB')
                    if now - started > limit_s:
                        raise TimeoutError(f'not complete after {limit_s} s')
                    if now - shown > 10:
                        shown = now
                        status(f'  still waiting for {host}: {what}, {received // MB} MB so far')
                    target.write(chunk)
                if expected is not None and int(expected) != received:
                    raise OSError(f'{received} of {expected} bytes arrived')
        except urllib.error.HTTPError as http_err:
            answer_type = NotThere if http_err.code in (404, 410) else NotChecked
            raise answer_type(f'{what}: {host} answered {http_err.code}')
        except (OSError, ValueError, http.client.HTTPException) as net_err:
            self.host_failures[host] = self.host_failures.get(host, 0) + 1
            raise NotChecked(f'{what}: {host}: {clean(net_err) or type(net_err).__name__}')
        finally:
            self.last_request[host] = time.monotonic()

    def page(self, url: str, what: str) -> str:
        if url not in self.pages:
            target = io.BytesIO()
            self._copy(url, what, target, PAGE_LIMIT_S, PAGE_LIMIT_BYTES)
            self.pages[url] = target.getvalue().decode('utf-8', 'replace')
        return self.pages[url]

    @contextlib.contextmanager
    def unpacked(self, url: str, what: str):
        """A package index as an unpacked stream. The file is removed after use."""
        self.file_count += 1
        path = os.path.join(self.work_dir, f'index-{self.file_count}')
        try:
            with open(path, 'wb') as target:
                self._copy(url, what, target, INDEX_LIMIT_S, INDEX_LIMIT_BYTES)
            with open_packed(path) as stream:
                yield io.BufferedReader(LimitedStream(stream), MB)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.remove(path)


class LimitedStream(io.RawIOBase):
    """Stops a small file that unpacks to an enormous one."""

    def __init__(self, stream) -> None:
        self.stream, self.left = stream, UNPACKED_LIMIT

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        data = self.stream.read(len(buffer))
        self.left -= len(data)
        if self.left < 0:
            raise ValueError(f'unpacks to more than {UNPACKED_LIMIT // MB} MB')
        buffer[:len(data)] = data
        return len(data)


@contextlib.contextmanager
def open_packed(path: str):
    with open(path, 'rb') as handle:
        start = handle.read(6)
    if start.startswith(b'\xfd7zXZ'):
        with lzma.open(path) as stream:
            yield stream
    elif start.startswith(b'\x1f\x8b'):
        with gzip.open(path) as stream:
            yield stream
    elif start.startswith(b'\x28\xb5\x2f\xfd'):
        try:
            from compression import zstd
        except ImportError:
            zstd = None
        if zstd:
            with zstd.open(path) as stream:
                yield stream
            return
        if not shutil.which('zstd'):
            raise NotChecked("the index needs the 'zstd' command, or Python 3.14 or later")
        with subprocess.Popen(['zstd', '-dcq', path], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as unpacker:
            try:
                yield unpacker.stdout
                if unpacker.stdout.read(1) == b'' and unpacker.wait() != 0:
                    raise ValueError('the index is damaged')
            finally:
                unpacker.kill()
    else:
        raise ValueError('the index is packed in an unknown way')


#############################################################################
# Package indexes
#############################################################################

class PackageIndex:
    """The package names of a distro release, and the other names that packages answer to."""

    def __init__(self) -> None:
        self.names      = set()
        self.providers  = {}

    def add(self, package: str, provided=()) -> None:
        self.names.add(package)
        for name in provided:
            if name != package:
                self.providers.setdefault(name, set()).add(package)

    def has(self, name: str) -> bool:
        """Whether there is such a package. A part filled in at run time stands for any number."""
        if not placeholder_rgx.search(name):
            return name in self.names
        pattern = re.compile(r'\d+'.join(re.escape(part) for part in placeholder_rgx.split(name)))
        return any(pattern.fullmatch(package) for package in self.names)

    def read_deb(self, stream) -> None:
        package = ''
        for raw_line in stream:
            if raw_line.startswith(b'Package:'):
                package = raw_line[8:].decode('utf-8', 'replace').strip()
                self.add(package)
            elif raw_line.startswith(b'Provides:') and package:
                entries = raw_line[9:].decode('utf-8', 'replace').split(',')
                self.add(package, [entry.split()[0].split(':')[0] for entry in entries if entry.strip()])

    def read_rpm(self, stream) -> None:
        package, in_provides = '', False
        for raw_line in stream:
            line = raw_line.decode('utf-8', 'replace')
            if '<package ' in line:
                package = ''
            if not package and (found := rpm_name_rgx.search(line)):
                package = found[1]
                self.add(package)
            if '<rpm:provides>' in line:
                in_provides = True
            if in_provides and package:
                self.add(package, rpm_entry_rgx.findall(line))
            if '</rpm:provides>' in line:
                in_provides = False

    def read_arch(self, stream) -> None:
        with tarfile.open(fileobj=stream, mode='r|') as archive:
            for member in archive:
                if member.isfile() and member.name.endswith('/desc'):
                    text = archive.extractfile(member).read(MB).decode('utf-8', 'replace')
                    blocks = [block.split('\n') for block in text.split('\n\n')]
                    fields = {block[0]: block[1:] for block in blocks}
                    self.add(fields['%NAME%'][0], [re.split('[<>=]', name)[0]
                                                   for name in fields.get('%PROVIDES%', []) if name])


def compare_names(label: str, index: PackageIndex, wanted: 'dict[str, list[str]]',
                  optional: 'list[str]') -> 'dict[str, str]':
    """The findings for one release. 'wanted' has the lists each name is in."""
    if len(index.names) < MIN_PACKAGES:
        raise NotChecked(f'only {len(index.names)} packages in the index, so it is not the whole one')
    findings = {}
    # openSUSE: the package that is 'python3' at present is called 'python313' or the like
    pythons = [name[6:] for name in index.providers.get('python3', ()) if re.fullmatch(r'python\d+', name)]
    for list_name, groups in wanted.items():
        in_lists = 'in ' + ' and '.join(f"'{group}'" for group in groups)
        name = list_name.replace('{py_pkg_ver_str}', pythons[0]) if len(pythons) == 1 else list_name
        if index.has(name):
            continue
        others = sorted(index.providers.get(name, ()))
        if not others:
            findings[f'missing {list_name}'] = f"{label}: '{name}' is missing ({in_lists})"
        elif not (name.startswith('python3-') and any(re.fullmatch(r'python\d+' + re.escape(name[7:]), other)
                                                      for other in others)):
            shown = ', '.join(f"'{clean(other)}'" for other in others[:3])
            findings[f'alias {list_name}'] = (f"{label}: '{name}' is not a package, only another name "
                                              f'for {shown} ({in_lists})')

    # The installer adds these where it finds them. Of names that differ only in their version,
    # one is enough.
    families = {}
    for name in optional:
        families.setdefault(re.sub(r'[\d.-]+', '', placeholder_rgx.sub('', name)), []).append(name)
    for family, names in families.items():
        if not any(index.has(name) for name in names):
            shown = ' or '.join(f"'{name}'" for name in names)
            findings[f'optional {family}'] = f'{label}: no {shown} (added by the quirks handler where found)'
    return findings


class DistroChecks:
    """One check for each distro release."""

    def __init__(self, installer: Installer, downloader: Downloader) -> None:
        self.installer  = installer
        self.downloader = downloader

    def _compare(self, label, index, groups, distro_id, major=''):
        wanted, optional = {}, []
        for group in groups:
            needed, where_available = self.installer.names_for(group, distro_id, major)
            optional += where_available
            for name in needed:
                if group not in wanted.setdefault(name, []):
                    wanted[name].append(group)
        return compare_names(label, index, wanted, optional), {}, []

    def debian(self, suite: str):
        index = PackageIndex()
        with self.downloader.unpacked(DEBIAN_URL.format(suite), f'package index of Debian {suite}') as stream:
            index.read_deb(stream)
        return self._compare(f'Debian {suite}', index, ['debian-based'], 'debian')

    def ubuntu(self, role: str):
        series = []
        for block in self.downloader.page(UBUNTU_SERIES_URL, 'list of Ubuntu releases').split('\n\n'):
            fields = dict(line.split(': ', 1) for line in block.splitlines() if ': ' in line)
            if {'Dist', 'Version', 'Supported'} <= set(fields) and re.fullmatch('[a-z]+', fields['Dist']):
                series.append((fields['Dist'], fields['Version'], fields['Supported'].strip() == '1'))
        supported = [entry for entry in series if entry[2]]
        long_term = [entry for entry in supported if 'LTS' in entry[1]]
        if not long_term:
            raise NotChecked('no supported LTS in the list of Ubuntu releases')
        if role == 'LTS':
            chosen = long_term[-1]
        elif role == 'current':
            chosen = supported[-1]
            if chosen == long_term[-1]:
                raise NotNow('the LTS is the current release')
        else:
            chosen = series[-1]
            if chosen[2]:
                raise NotNow('there is none at present')
        name = f'Ubuntu {clean(chosen[1], 20)}' + (' (development)' if role == 'development' else '')
        index = PackageIndex()
        for part in ('main', 'universe'):
            with self.downloader.unpacked(UBUNTU_URL.format(chosen[0], part),
                                          f"package index '{part}' of {name}") as stream:
                index.read_deb(stream)
        return self._compare(name, index, ['ubuntu-based'], 'ubuntu', chosen[1].split('.')[0])

    def _rpm_index(self, base_url: str, name: str) -> PackageIndex:
        found = rpm_primary_rgx.search(
            self.downloader.page(base_url + 'repodata/repomd.xml', f'where the index of {name} is'))
        if not found:
            raise NotChecked(f'no package index named by the repository of {name}')
        index = PackageIndex()
        with self.downloader.unpacked(base_url + found[1], f'package index of {name}') as stream:
            index.read_rpm(stream)
        return index

    def fedora(self, role: str):
        name, folder, major = 'Fedora rawhide', 'development/rawhide', 'rawhide'
        if role == 'current':
            releases = json.loads(self.downloader.page(FEDORA_SERIES_URL, 'list of Fedora releases'))['releases']
            major = max((entry['version'] for entry in releases
                         if re.fullmatch(r'F\d+', entry['name']) and entry['version'].isdigit()), key=int)
            name, folder = f'Fedora {major}', f'releases/{major}'
        return self._compare(name, self._rpm_index(FEDORA_URL.format(folder), name),
                             ['fedora-based', 'fedora-immutables'], 'fedora', major)

    def tumbleweed(self):
        return self._compare('Tumbleweed', self._rpm_index(TUMBLEWEED_URL, 'openSUSE Tumbleweed'),
                             ['tumbleweed-based', 'microos-based'], 'opensuse-tumbleweed')

    def arch(self):
        index = PackageIndex()
        for part in ('core', 'extra'):
            with self.downloader.unpacked(ARCH_URL.format(part), f"package index '{part}' of Arch") as stream:
                index.read_arch(stream)
        return self._compare('Arch', index, ['arch-based'], 'arch')


#############################################################################
# PyPI, Python and GNOME
#############################################################################

def version_key(text: str) -> 'tuple | None':
    """For comparing final releases. None for a pre-release and anything unusual."""
    found = version_rgx.fullmatch(text)
    if not found:
        return None
    numbers = [int(part) for part in found[1].split('.')]
    while len(numbers) > 1 and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers), int(found[2] or -1)


def within(version: str, limits: str) -> bool:
    """Whether a final release fits limits such as '>=3.8,<4'."""
    numbers = [int(part) for part in version_rgx.fullmatch(version)[1].split('.')]
    for limit in filter(None, (part.strip() for part in (limits or '').split(','))):
        found = limit_rgx.fullmatch(limit)
        if not found:
            raise ValueError(f"version limit '{clean(limit)}' not understood")
        sign, asked = found[1], [int(part) for part in found[2].split('.')]
        same_start = (numbers + [0] * len(asked))[:len(asked)] == asked
        key, asked_key = version_key(version), version_key(found[2])
        same = same_start if found[3] else key == asked_key
        fits = {'==': same, '!=': not same, '<=': key <= asked_key, '>=': key >= asked_key,
                '<': key < asked_key, '>': key > asked_key,
                '~=': key >= asked_key and numbers[:len(asked) - 1] == asked[:-1]}[sign]
        if not fits:
            return False
    return True


def wheel_fits(file_name: str, minor: 'int | None') -> bool:
    """Whether a file is a wheel for Linux on x86_64 and Python 3.<minor> (None: any version)."""
    if not file_name.endswith('.whl') or file_name.count('-') < 4:
        return False
    pythons, abis, platforms = (tag.split('.') for tag in file_name[:-4].split('-')[-3:])
    if not any(name == 'any' or ('linux' in name and name.endswith('x86_64')) for name in platforms):
        return False
    if minor is None or 'py3' in pythons:
        return True
    if 'abi3' in abis:
        return any(re.fullmatch(r'cp3\d+', name) and int(name[3:]) <= minor for name in pythons)
    return f'cp3{minor}' in pythons and (f'cp3{minor}' in abis or 'none' in abis)


def check_pypi(entry: str, downloader: Downloader, old_facts: dict, python: 'str | None'):
    found = pip_entry_rgx.fullmatch(entry)
    if not found:
        raise NotChecked(f"the installer's entry '{entry}' is not understood")
    if not python:
        raise NotChecked('the newest Python version is not known')
    name, limits, minor = found[1], found[2] or '', int(python.split('.')[1])
    try:
        releases = json.loads(downloader.page(PYPI_URL.format(name), f"releases of '{name}'"))['releases']
    except NotThere:
        return {'gone': f"PyPI: '{name}' is no longer there (in 'pip_pkgs')"}, dict(old_facts), []
    finals = sorted(((version_key(version), version, files) for version, files in releases.items()
                     if files and version_key(version)), key=lambda release: release[0])
    usable = [(version, files) for _key, version, files in finals
              if not all(item['yanked'] for item in files)]
    if not usable:
        return {'none': f"PyPI: '{name}' has no usable release (in 'pip_pkgs')"}, dict(old_facts), []

    newest = usable[-1][0]
    findings, events, facts = {}, [], {'newest': newest}
    before = old_facts.get('newest')
    if before and version_key(newest)[0][0] > version_key(before)[0][0]:
        events.append(f"PyPI: '{name}' has a new major version, {newest} (before: {before}); "
                      f"entry in 'pip_pkgs': '{entry}'")
    if not within(newest, limits):
        findings['limit'] = f"PyPI: '{name}': our limit '{limits}' keeps out the newest release, {newest}"
    last_allowed = [release for release in finals if within(release[1], limits)][-1:]
    for _key, version, files in last_allowed:
        if all(item['yanked'] for item in files):
            reason = next((item['yanked_reason'] for item in files if item.get('yanked_reason')), 'none given')
            findings[f'yanked {version}'] = f"PyPI: '{name}' {version} was yanked, reason: {clean(reason)}"

    # What pip would take on the newest Python
    choices = [(version, files) for version, files in usable if within(version, limits)
               and any(not item['yanked'] and within(python, item.get('requires_python')) for item in files)]
    if not choices:
        findings['none'] = f"PyPI: '{entry}': no release can be installed on Python {python}"
    else:
        version, files = choices[-1]
        older_files = [item for older, items in choices for item in items]
        if (not any(wheel_fits(item['filename'], minor) for item in files)
                and any(wheel_fits(item['filename'], None) for item in older_files)):
            findings[f'wheel 3.{minor}'] = (f"PyPI: '{name}' {version} has no wheel for Python 3.{minor} and is "
                                            'compiled there; wheels exist for older Pythons or releases')
    return findings, facts, events


def check_python(downloader: Downloader):
    """No findings, only the newest versions."""
    listing = downloader.page(PYTHON_URL, 'list of Python versions')
    facts = {}
    for folder in sorted(set(re.findall(r'href="(3\.\d+\.\d+)/"', listing)), key=version_key, reverse=True)[:5]:
        files = downloader.page(f'{PYTHON_URL}{folder}/', f'files of Python {folder}')
        if f'"Python-{folder}.tgz"' in files:
            facts['release'] = folder
            return {}, facts, []
        early = re.findall(rf'"Python-{re.escape(folder)}(a|b|rc)(\d+)\.tgz"', files)
        if early and 'early' not in facts:
            kind, number = max(early, key=lambda found: (found[0], int(found[1])))
            facts['early'] = f'{folder}{kind}{number}'
    raise NotChecked('no released version among the newest five folders at python.org')


def gnome_gaps(versions, facts: dict, subject: str) -> 'dict[str, str]':
    """What a version list lacks: the newest GNOME, and the next one from its beta on."""
    if not facts.get('release'):
        raise NotChecked('the newest GNOME version is not known')
    majors = {str(version).split('.')[0] for version in versions}
    gaps = {}
    for stage in ('release', 'early'):      # a gap that was there in the beta is news again at the release
        full = facts.get(stage, '')
        major = full.split('.')[0]
        if full and major not in majors:
            gaps[f'{stage} {major}'] = f'{subject} does not support GNOME {major} ({full} is out)'
    return gaps


def check_gnome(downloader: Downloader, own_versions: 'set[str]'):
    versions = json.loads(downloader.page(GNOME_URL, 'list of GNOME Shell versions'))[2]['gnome-shell']
    finals = [version for version in versions if re.fullmatch(r'\d+\.\d+', version)]
    facts = {'release': max(finals, key=version_key)}
    early = [(int(found[1]), version) for version in versions if (found := gnome_early_rgx.fullmatch(version))]
    if early and max(early)[0] > int(facts['release'].split('.')[0]):
        facts['early'] = max(early)[1]
    return gnome_gaps(own_versions, facts, "GNOME: Toshy's own extension"), facts, []


def check_extension(uuid: str, downloader: Downloader, old_facts: dict, gnome_facts: dict):
    try:
        info = json.loads(downloader.page(EXTENSION_URL.format(urllib.parse.quote(uuid)), f"extension '{uuid}'"))
    except NotThere:
        return ({'gone': f"GNOME: extension '{uuid}' is no longer on extensions.gnome.org"},
                dict(old_facts), [])
    return (gnome_gaps(info['shell_version_map'].keys(), gnome_facts, f"GNOME: extension '{uuid}'"),
            {'url': clean(info['url'])}, [])


def check_repository(uuid: str, downloader: Downloader, extension_facts: dict):
    if 'url' not in extension_facts:
        raise NotChecked('its address is not known')
    url = extension_facts['url']
    found = github_repo_rgx.fullmatch(url)
    if not found:
        return {'moved': f"GNOME: the repository of '{uuid}' is not on GitHub, look by hand: '{url}'"}, {}, []
    try:
        info = json.loads(downloader.page(GITHUB_URL.format(found[1]), f"repository '{found[1]}'"))
    except NotThere:
        return {'gone': f"GNOME: the repository of '{uuid}' is gone: '{url}'"}, {}, []
    if not isinstance(info['archived'], bool):
        raise ValueError("no yes or no for 'archived'")
    return ({'archived': f"GNOME: the repository of '{uuid}' is archived: '{url}'"} if info['archived'] else {},
            {}, [])


#############################################################################
# The run
#############################################################################

def make_checks(downloader: Downloader, facts: dict) -> 'list[tuple]':
    """(name of the source, function) for everything to look at. 'facts' holds what is known about
    each source, from this run or an earlier one, and grows during the run."""
    installer = Installer()
    distros = DistroChecks(installer, downloader)
    own_versions = own_gnome_versions()

    def known(source: str) -> dict:
        return facts.get(source, {})

    checks = [('Python', lambda: check_python(downloader)),
              ('GNOME Shell', lambda: check_gnome(downloader, own_versions))]
    for uuid in outside_extensions():
        ext_source = f"extension '{uuid}'"
        checks += [(ext_source, lambda uuid=uuid, source=ext_source: check_extension(
                        uuid, downloader, known(source), known('GNOME Shell'))),
                   (f"repository of '{uuid}'", lambda uuid=uuid, source=ext_source: check_repository(
                        uuid, downloader, known(source)))]
    for entry in installer.pip_entries:
        pip_source = 'PyPI ' + re.split('[^A-Za-z0-9._-]', entry)[0]
        checks.append((pip_source, lambda entry=entry, source=pip_source: check_pypi(
                        entry, downloader, known(source), known('Python').get('release'))))
    checks += [(f'Debian {suite}', lambda suite=suite: distros.debian(suite))
               for suite in ('stable', 'testing', 'sid')]
    checks += [(f'Ubuntu {role}', lambda role=role: distros.ubuntu(role))
               for role in ('LTS', 'current', 'development')]
    checks += [(f'Fedora {role}', lambda role=role: distros.fedora(role)) for role in ('current', 'rawhide')]
    return checks + [('Tumbleweed', distros.tumbleweed), ('Arch', distros.arch)]


def read_state(path: str) -> 'tuple[bytes | None, dict]':
    """(the file as it is, what it says about each source)."""
    try:
        with open(path, 'rb') as handle:
            data = handle.read(PAGE_LIMIT_BYTES)
    except FileNotFoundError:
        return None, {}
    except OSError as read_err:
        raise CannotRun(f"cannot read the state file '{path}': {read_err}")
    try:
        state = json.loads(data)
        if state['format'] != 1:
            raise ValueError('unknown format')
        for source in state['sources'].values():
            datetime.date.fromisoformat(source['checked'])
            if not all(isinstance(value, str) for value in source['facts'].values()):
                raise ValueError('a fact is no text')
            for finding in source['findings'].values():
                finding['text'] + finding['since']      # both are text
        return data, state['sources']
    except (ValueError, LookupError, TypeError, AttributeError, RecursionError) as shape_err:
        raise CannotRun(f"the state file '{path}' is damaged ({shape_err!r}); "
                        'move it away to start again, everything open is then shown as new')


def write_state(path: str, data_before: 'bytes | None', sources: dict) -> None:
    if read_state(path)[0] != data_before:
        raise CannotRun(f"another run changed the state file '{path}' meanwhile; this run was not saved")
    new_path = f'{path}.{os.getpid()}.new'
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            with open(new_path, 'x', encoding='utf-8') as handle:
                json.dump({'format': 1, 'sources': sources}, handle, indent=1)
                handle.write('\n')
            os.replace(new_path, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.remove(new_path)
            raise
    except OSError as write_err:
        raise CannotRun(f"cannot write the state file '{path}': {write_err}")


def run_checks(old: 'dict[str, dict]', today: str) -> 'tuple[dict, list, list, dict, dict]':
    """(new state, changes, open findings, sources not checked, sources without a release now)"""
    new, changes, still_open, not_checked, not_now = {}, [], [], {}, {}
    facts = {source: entry['facts'] for source, entry in old.items()}
    with tempfile.TemporaryDirectory(prefix='toshy-outside-changes-') as work_dir:
        checks = make_checks(Downloader(work_dir), facts)
        for source, check in checks:
            before = old.get(source, {'findings': {}})
            try:
                findings, facts[source], events = check()
            except NotNow as reason:
                not_now[source] = str(reason)
                continue
            except (NotChecked,) + MALFORMED as problem:
                not_checked[source] = (str(problem) if isinstance(problem, NotChecked)
                                       else f'the answer is not as expected: {clean(repr(problem))}')
                if source in old:
                    new[source] = before
                    still_open += [f"{finding['text']} [not checked now, as of {before['checked']}]"
                                   for finding in before['findings'].values()]
                continue
            changes += events
            entry = {'checked': today, 'facts': facts[source], 'findings': {}}
            for key, text in findings.items():
                known = before['findings'].get(key)
                entry['findings'][key] = {'text': text, 'since': known['since'] if known else today}
                if known:
                    still_open.append(f"{text} [since {known['since']}]")
                else:
                    changes.append(text)
            changes += [f"No longer open: {finding['text']}" for key, finding in before['findings'].items()
                        if key not in findings]
            new[source] = entry
    for source, entry in old.items():
        if source not in new:
            changes += [f"No longer looked at: {finding['text']}" for finding in entry['findings'].values()]
    return new, changes, still_open, not_checked, not_now


def print_section(title: str, lines: 'list[str]') -> None:
    print(f'\n{title}')
    for line in lines or ['nothing']:
        print(f'  - {line}')


def default_state_path() -> str:
    state_home = os.environ.get('XDG_STATE_HOME', '')
    if not os.path.isabs(state_home):
        state_home = os.path.expanduser('~/.local/state')
    return os.path.join(state_home, 'toshy-dev', 'outside-changes.json')


def main(arguments: 'list[str] | None' = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--state', metavar='FILE', default=default_state_path(),
                        help='keep what was found in this file (default: %(default)s)')
    state_path = os.path.abspath(parser.parse_args(arguments).state)
    try:
        data_before, old = read_state(state_path)
        new, changes, still_open, not_checked, not_now = run_checks(old, datetime.date.today().isoformat())

        last_run = max((entry['checked'] for entry in old.values()), default=None)
        print_section(f'Changed since the last run ({last_run}):' if last_run
                      else 'First run, so everything found is new:', changes)
        print_section('Still open:', still_open)
        if not_checked:
            print_section('NOT CHECKED (neither fine nor missing):', [
                f'{source}: {reason} [' + (f"last checked {old[source]['checked']}" if source in old
                                            else 'never checked so far') + ']'
                for source, reason in not_checked.items()])
        for source, reason in not_now.items():
            print(f'\nLeft out: {source}, {reason}')
        python = new.get('Python', {}).get('facts', {})
        print(f"\nNewest Python: {python.get('release', 'not known')}, "
              f"newest pre-release: {python.get('early', 'none')}", flush=True)
        write_state(state_path, data_before, new)
        print(f"State file: '{state_path}'")
    except CannotRun as problem:
        print(f'ERROR: {problem}', file=sys.stderr)
        return 2
    return 2 if not_checked else 1 if changes else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        status('\nStopped; nothing was saved.')
        sys.exit(130)

# End of file #
