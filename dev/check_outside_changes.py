#!/usr/bin/env python3
"""
dev/check_outside_changes.py

Warns when something outside the project changes that Toshy depends on. For the maintainer, to be
run by hand about once a month. It only reads public indexes, and takes a few minutes and about
300 MB of downloads:

  - the native package names in the installer's lists, in the package indexes of the distros in
    RELEASES below: missing, or only another name for a package. A name such as 'typelib(Gtk) = 4.0'
    is not a package but something that one provides: missing, provided by several packages, or by
    another one than in the last run
  - the installer's pip packages on PyPI: a new major version, a newest release that our version
    limit keeps out, a yanked release, no wheel for the newest Python where there used to be one
  - the newest GNOME Shell, and a beta or release candidate, against the version lists of Toshy's
    own extension and of the outside extensions, and whether their repositories are archived

    dev/check_outside_changes.py
    dev/check_outside_changes.py --state <file>
    dev/check_outside_changes.py --only <group of the installer, such as 'void-based'>

The names come from the installer's source, which is read and not run. The report starts with what
changed since the last run, then lists what is still open. What the last run found is kept in
'~/.local/state/toshy-dev/outside-changes.json' ($XDG_STATE_HOME is respected). With '--only' the
package names of one group are checked, and the state file is neither read nor written.

A source that could not be reached or understood is listed as "not checked" and keeps what was
known about it. Needs the 'zstd' command, for about half of the package indexes.

Exit status:
    0   everything was checked, and nothing changed since the last run
    1   everything was checked, and something changed (on a first run, and with '--only':
        something was found)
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
import struct
import tarfile
import argparse
import datetime
import tempfile
import itertools
import threading
import contextlib
import collections
import subprocess
import http.client
import urllib.error
import urllib.parse
import urllib.request
import concurrent.futures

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
MIN_PACKAGES        = 3000          # a distro release with fewer names was not read whole
LANES_AT_ONCE       = 4
HOST_FAILURES_LIMIT = 2             # after this many, a host is not asked again in this run

UBUNTU_SERIES_URL   = 'https://changelogs.ubuntu.com/meta-release-development'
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
rpm_entry_rgx       = re.compile(r'<rpm:entry\b[^>]*?\bname="([^"]+)"(?:[^>]*?\bver="([^"]+)")?')
capability_rgx      = re.compile(r'([^\s()<>=~]+\(\S*\))(?:\s*=\s*(\d[^\s-]*)(?:-\S+)?)?')    # 'name(x) = 1.0-2'
xbps_package_rgx    = re.compile(r'\t<key>([^<]+)</key>')
solus_name_rgx      = re.compile(r'<Name>([^<]+)</Name>')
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
             struct.error, lzma.LZMAError, zlib.error, tarfile.TarError)


def clean(value, limit: int = 200) -> str:
    """Text from outside as one printable line."""
    return ''.join(char if char.isprintable() else ' ' for char in str(value))[:limit]


def quoted(names) -> str:
    """The first three, each in quotes."""
    return ', '.join(f"'{clean(name)}'" for name in sorted(names)[:3])


def status(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


#############################################################################
# What the installer asks for, read from its source
#############################################################################

def list_items(node) -> 'list[str]':
    """The strings of a list in the source. A value filled in at run time stays as '{its name}'."""
    if not isinstance(node, (ast.List, ast.Tuple)):
        raise CannotRun(f"line {getattr(node, 'lineno', '?')} of the installer: a plain list was expected")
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
            self.pip_entries += self._other_pip_packages()
        except (LookupError, AttributeError, ValueError) as shape_err:
            raise CannotRun(f"'setup_toshy.py' has another shape than this script knows: {shape_err!r}")

    def _other_pip_packages(self) -> 'list[str]':
        """Packages in a pip command of their own ('pillow'), but not pip's own tools."""
        found = []
        for node in ast.walk(self.tree):
            words = [getattr(item, 'value', None) for item in node.elts] if isinstance(node, ast.List) else []
            if words[-3:-1] == ['install', '--upgrade'] and isinstance(words[-1], str):
                found.append(words[-1])
        return sorted(set(found) - {'pip', 'wheel', 'setuptools'} - set(self.pip_entries))

    def _changes_by(self, handler_name: str) -> 'tuple[list[str], list[str], list[str], str]':
        """What a quirks handler does to the list: (names added, names added only where the distro
        has them, names removed, the start of names that becomes 'python3')."""
        handler = next((node for node in ast.walk(self.tree)
                        if isinstance(node, ast.FunctionDef) and node.name == handler_name), None)
        if handler is None:
            raise CannotRun(f"no '{handler_name}' in 'setup_toshy.py'")
        values = {node.targets[0].id: node.value for node in ast.walk(handler)
                  if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)}
        always, where_available = [], []
        for node in ast.walk(handler):
            if isinstance(node, ast.AugAssign) and getattr(node.target, 'attr', '') == 'pkgs_for_distro':
                always += list_items(node.value)
            elif isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == 'add_available_deb_pkgs':
                names = node.args[0]
                where_available += list_items(values.get(names.id) if isinstance(names, ast.Name) else names)
            elif isinstance(node, ast.For) and isinstance(node.iter, ast.List):
                where_available += list_items(node.iter)        # RHEL 9 asks 'dnf' about each one
        removed = list_items(values['pkgs_to_remove']) if 'pkgs_to_remove' in values else []
        return always, where_available, removed, getattr(values.get('leap_15_py_prefix'), 'value', '')

    def names_for(self, group: str, distro_id: str, major: str, handler: str) -> 'tuple[list[str], list[str]]':
        """(names needed, names used only where there are any) on this release of a distro."""
        always, where_available, removed, prefix = (self._changes_by(handler) if handler else ([], [], [], ''))
        needed = self.groups[group] + always
        for tweak_map, kind in self.tweaks:
            for wanted_by in (group, distro_id):
                for wanted_major in (None, major):
                    names = tweak_map.get((wanted_by, wanted_major), [])
                    needed = (needed + names if kind == 'extra'
                              else [name for name in needed if name not in names])
        if prefix:
            needed = [re.sub(rf'^{re.escape(prefix)}(?=-|$)', 'python3', name) for name in needed]
        return [name for name in needed if name not in removed], where_available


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
    """One request at a time to each host, with a pause between two."""

    def __init__(self, work_dir: str) -> None:
        self.work_dir       = work_dir
        self.last_request   = {}
        self.host_failures  = {}
        self.pages          = {}
        self.host_locks     = {}
        self.stopping       = False
        self.sizes          = []

    def _copy(self, url: str, what: str, target, limit_s: int, limit_bytes: int) -> None:
        host = urllib.parse.urlsplit(url).hostname
        with self.host_locks.setdefault(host, threading.Lock()):
            self._copy_from(host, url, what, target, limit_s, limit_bytes)

    def _copy_from(self, host: str, url: str, what: str, target, limit_s: int, limit_bytes: int) -> None:
        if self.stopping:
            raise NotChecked('the run was stopped')
        if self.host_failures.get(host, 0) >= HOST_FAILURES_LIMIT:
            raise NotChecked(f'{host} failed {HOST_FAILURES_LIMIT} times before in this run')
        time.sleep(max(0, self.last_request.get(host, -SAME_HOST_PAUSE_S)
                       + SAME_HOST_PAUSE_S - time.monotonic()))
        status(f'Waiting for {host}: {what} (at most {limit_s} s)')
        started = shown = time.monotonic()
        try:
            with open_url(url, SILENCE_LIMIT_S) as answer:
                expected, received = answer.headers.get('Content-Length'), 0
                while chunk := answer.read1(256 * 1024):    # read() could wait past the limits
                    received += len(chunk)
                    now = time.monotonic()
                    if self.stopping:
                        raise NotChecked('the run was stopped')
                    if received > limit_bytes:
                        raise NotChecked(f'{what}: larger than the limit of {limit_bytes // MB} MB')
                    if now - started > limit_s:
                        raise TimeoutError(f'not complete after {limit_s} s')
                    if now - shown > 10:
                        shown = now
                        status(f'  still waiting for {host}: {what}, {received // MB} MB so far')
                    target.write(chunk)
                self.sizes.append(received)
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
        handle, path = tempfile.mkstemp(prefix='index-', dir=self.work_dir)
        os.close(handle)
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
        with open(path, 'rb') as handle, unpacked_zstd(handle) as stream:
            yield stream
    else:
        with open(path, 'rb') as stream:    # not packed, or a kind of its own; its reader finds out
            yield stream


@contextlib.contextmanager
def unpacked_zstd(handle):
    if not shutil.which('zstd'):
        raise NotChecked("the index is packed with zstd: install the 'zstd' command")
    with subprocess.Popen(['zstd', '-dcq'], stdin=handle, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as unpacker:
        try:
            yield unpacker.stdout
            if unpacker.stdout.read(1) == b'' and unpacker.wait() != 0:
                raise ValueError('the index is damaged')
        finally:
            unpacker.kill()


#############################################################################
# Package indexes
#############################################################################

def capability(entry: str) -> 'tuple[str, str] | None':
    """('name(x)', 'name(x) = version') for such an entry, with or without a version. None for others."""
    found = capability_rgx.fullmatch(entry.strip())
    return found and (found[1], f'{found[1]} = {found[2]}' if found[2] else found[1])


class PackageIndex:
    """The package names of a distro release, and the other names that packages answer to. One like
    'name(x)' is kept with its version, too."""

    def __init__(self) -> None:
        self.names      = set()
        self.providers  = {}

    def add(self, package: str, provided=()) -> None:
        self.names.add(package)
        for entry in provided:
            for name in capability(entry) or re.split('[<>=~ ]', entry.strip(), maxsplit=1)[:1]:
                if name and name != package:
                    self.providers.setdefault(name, set()).add(package)


def read_deb(index: PackageIndex, stream) -> None:
    package = ''
    for raw_line in stream:
        if raw_line.startswith(b'Package:'):
            package = raw_line[8:].decode('utf-8', 'replace').strip()
            index.add(package)
        elif raw_line.startswith(b'Provides:') and package:
            entries = raw_line[9:].decode('utf-8', 'replace').split(',')
            index.add(package, [entry.replace(':', ' ') for entry in entries])


def read_rpm(index: PackageIndex, stream) -> None:
    """The 'primary' list of an rpm-md repository."""
    package, in_provides = '', False
    for raw_line in stream:
        line = raw_line.decode('utf-8', 'replace')
        if '<package ' in line:
            package = ''
        if not package and (found := rpm_name_rgx.search(line)):
            package = found[1]
            index.add(package)
        if '<rpm:provides>' in line:
            in_provides = True
        if in_provides and package:
            index.add(package, [' = '.join(filter(None, entry)) for entry in rpm_entry_rgx.findall(line)])
        if '</rpm:provides>' in line:
            in_provides = False


def read_rpm_headers(index: PackageIndex, stream) -> None:
    """ALT's 'pkglist': one RPM header after the other."""
    while start := stream.read(16):
        magic, entries, size = struct.unpack('>4s4x2I', start)
        if magic != b'\x8e\xad\xe8\x01':
            raise ValueError('no RPM header where one should start')
        table, texts = stream.read(16 * entries), stream.read(size)
        if len(texts) != size:
            raise ValueError('the last RPM header is cut off')
        fields = {}
        for tag, _kind, offset, count in struct.iter_unpack('>4I', table):
            if tag in (1000, 1047, 1113):       # name, provides, the versions of those
                fields[tag] = texts[offset:].split(b'\0', count)[:count]
        name, *_rest = fields[1000]
        index.add(name.decode(), [b' = '.join(filter(None, entry)).decode('utf-8', 'replace') for entry
                                  in itertools.zip_longest(fields.get(1047, []), fields.get(1113, []))])


def tar_members(stream, wanted):
    """The text files in a tar archive whose name 'wanted' accepts, each as a stream."""
    with tarfile.open(fileobj=stream, mode='r|') as archive:
        for member in archive:
            if member.isfile() and wanted(member.name):
                yield archive.extractfile(member)
    while stream.read(MB):      # to the end, where the checksum is
        pass


def read_arch(index: PackageIndex, stream) -> None:
    for member in tar_members(stream, lambda name: name.endswith('/desc')):
        blocks = [block.split('\n') for block in member.read(MB).decode('utf-8', 'replace').split('\n\n')]
        fields = {block[0]: block[1:] for block in blocks}
        index.add(fields['%NAME%'][0], fields.get('%PROVIDES%', []))


def read_xbps(index: PackageIndex, stream) -> None:
    for member in tar_members(stream, lambda name: name == 'index.plist'):
        package, in_provides = '', False
        for raw_line in member:
            line = raw_line.decode('utf-8', 'replace').rstrip()
            if found := xbps_package_rgx.fullmatch(line):
                package = found[1]
                index.add(package)
            elif '<key>' in line:
                in_provides = '<key>provides</key>' in line
            elif in_provides and package and '<string>' in line:    # '<name>-<version>'
                index.add(package, [re.sub('<[^>]*>', '', line).strip().rpartition('-')[0]])


def read_apk(index: PackageIndex, stream) -> None:
    """Alpine's format, or the newer one of apk version 3, which Chimera uses."""
    if stream.peek(4)[:4] == b'ADBd':
        read_apk_v3(index, stream)
        return
    for member in tar_members(stream, lambda name: name == 'APKINDEX'):
        package = ''
        for raw_line in member:
            kind, _colon, text = raw_line.decode('utf-8', 'replace').rstrip('\n').partition(':')
            if kind == 'P':
                package = text
                index.add(package)
            elif kind == 'p' and package:
                index.add(package, text.split())


def read_apk_v3(index: PackageIndex, stream) -> None:
    """See 'adb.h' and 'apk_adb.h' in the source of apk-tools."""
    unpacker = zlib.decompressobj(-15)
    plain = unpacker.decompress(stream.read()[4:], UNPACKED_LIMIT)
    if not unpacker.eof or plain[:8] != b'ADB.indx':
        raise ValueError('no whole package index')
    data = plain[12:]       # the first block, without its header

    def number(offset: int) -> int:
        return struct.unpack_from('<I', data, offset)[0]

    def fields(value: int) -> 'list[int]':      # the top 4 bits are the kind, the others the place
        offset = value & 0x0fffffff
        return [number(offset + 4 * place) for place in range(1, number(offset))] if value else []

    def text(value: int) -> str:
        offset, width = value & 0x0fffffff, {8: 1, 9: 2, 10: 4}[value >> 28]
        start = offset + width
        return data[start:start + int.from_bytes(data[offset:start], 'little')].decode()

    for package in fields(fields(number(4))[1]):
        info = fields(package)
        index.add(text(info[0]), [text(fields(entry)[0]) for entry in fields((info + [0] * 16)[15])])


def read_solus(index: PackageIndex, stream) -> None:
    """Solus packages provide no other package names."""
    in_package = False
    for raw_line in stream:
        line = raw_line.decode('utf-8', 'replace').strip()
        if line == '<Package>':
            in_package = True
        elif in_package and (found := solus_name_rgx.fullmatch(line)):
            index.add(found[1])
            in_package = False


def read_moss(index: PackageIndex, stream) -> None:
    """AerynOS, see 'crates/stone' in the source of its os-tools: a header, then for each package
    a header and its packed records."""
    if stream.read(32)[:4] != b'\0mos':
        raise ValueError('no moss index')
    counts = []
    with tempfile.TemporaryFile() as packed:
        while header := stream.read(32):
            stored, _plain, _sum, count, _version, kind, packing = struct.unpack('>2Q8sIH2B', header)
            if (kind, packing) != (1, 2):       # package data, zstd
                raise ValueError('an unknown kind of entry')
            packed.write(stream.read(stored))      # 'zstd' notices one that is cut off
            counts.append(count)
        packed.seek(0)
        with unpacked_zstd(packed) as unpacker, io.BufferedReader(LimitedStream(unpacker)) as records:
            for count in counts:
                name, provided = '', []
                for _record in range(count):
                    size, tag, _kind = struct.unpack('>IHBx', records.read(8))
                    value = records.read(size)
                    if tag == 1:
                        name = value.rstrip(b'\0').decode()
                    elif tag == 9 and value[:1] == b'\0':       # provides, and that a package name
                        provided.append(value[1:].rstrip(b'\0').decode())
                index.add(name, provided)


def read_gentoo(index: PackageIndex, stream) -> None:
    """One category."""
    category = json.loads(stream.read())
    for package in category['packages']:
        index.add(f"{category['name']}/{package['name']}")


#############################################################################
# Which distro releases are checked, and how
#############################################################################

def newest(url: str, pattern: str):
    """The highest version in a page, as something for 'find' below."""
    def find(downloader) -> 'dict[str, str]':
        versions = re.findall(pattern, downloader.page(url, 'list of releases'))
        if not versions:
            raise NotChecked(f"no release in '{url}'")
        return {'version': max(versions, key=version_key)}
    return find


def ubuntu(role: str):
    def find(downloader) -> 'dict[str, str]':
        series = []
        for block in downloader.page(UBUNTU_SERIES_URL, 'list of Ubuntu releases').split('\n\n'):
            fields = dict(line.split(': ', 1) for line in block.splitlines() if ': ' in line)
            if {'Dist', 'Version', 'Supported'} <= set(fields) and re.fullmatch('[a-z]+', fields['Dist']):
                series.append((fields['Dist'], fields['Version'], fields['Supported'].strip() == '1'))
        supported = [entry for entry in series if entry[2]]
        long_term = [entry for entry in supported if 'LTS' in entry[1]]
        if not long_term:
            raise NotChecked('no supported LTS in the list of Ubuntu releases')
        chosen = {'LTS': long_term[-1], 'current': supported[-1], 'development': series[-1]}[role]
        if role == 'current' and chosen == long_term[-1]:
            raise NotNow('the LTS is the current release')
        if role == 'development' and chosen[2]:
            raise NotNow('there is none at present')
        return {'series': chosen[0], 'version': clean(chosen[1], 20)}
    return find


DEBIAN      = 'https://deb.debian.org/debian/dists/'
UBUNTU      = 'https://archive.ubuntu.com/ubuntu/dists/{series}/'
FEDORA      = 'https://dl.fedoraproject.org/pub/fedora/linux/'
EPEL        = 'https://dl.fedoraproject.org/pub/epel/{version}/Everything/x86_64/'
BODHI       = 'https://bodhi.fedoraproject.org/releases/?state=current&rows_per_page=100'
ALMA        = 'https://repo.almalinux.org/almalinux/{version}/'
OPENSUSE    = 'https://download.opensuse.org/'
MAGEIA      = 'https://mirrors.kernel.org/mageia/distrib/'
ALPINE      = 'https://dl-cdn.alpinelinux.org/alpine/'
# A mirror: ALT's own server answers a script with a page that checks for a browser
ALT         = 'https://distrib-coffee.ipsl.jussieu.fr/pub/linux/altlinux/'
FEDORAS     = ['fedora-based', 'fedora-immutables']

# A line for each distro release. A new group of the installer needs one here, or a reason below.
#   source      what the report and the state file call it
#   groups      the installer's lists that its packages are for
#   distro_id   the ID in the installer's per-distro tweaks
#   reader      for the format of its index
#   urls        its indexes; one that ends with '/' is an rpm-md repository
#   find        its version, or a function that gives the parts to fill in ('{version}')
#   handler     the quirks handler in the installer that changes the list
Release = collections.namedtuple('Release', 'source groups distro_id reader urls find handler',
                                 defaults=('', ''))
RELEASES = [
    *(Release(f'Debian {suite}', ['debian-based'], 'debian', read_deb,
              [f'{DEBIAN}{suite}/main/binary-amd64/Packages.xz'], handler='handle_quirks_Debian')
      for suite in ('stable', 'testing', 'sid')),
    *(Release(f'Ubuntu {role}', ['ubuntu-based'], 'ubuntu', read_deb,
              [f'{UBUNTU}{part}/binary-amd64/Packages.xz' for part in ('main', 'universe')],
              ubuntu(role), 'handle_quirks_Ubuntu') for role in ('LTS', 'current', 'development')),
    Release('Fedora current', FEDORAS, 'fedora', read_rpm,
            [FEDORA + 'releases/{version}/Everything/x86_64/os/'], newest(BODHI, r'"name": ?"F(\d+)"')),
    Release('Fedora rawhide', FEDORAS, 'fedora', read_rpm,
            [FEDORA + 'development/rawhide/Everything/x86_64/os/'], 'rawhide'),
    # A new major version of RHEL comes with a handler of its own, and then a line here
    *(Release(f'AlmaLinux {major}', ['rhel-based'], 'almalinux', read_rpm,
              [f'{ALMA}{part}/x86_64/os/' for part in ('BaseOS', 'AppStream', 'CRB')] + [EPEL], major, handler)
      for major, handler in (('9', 'handle_quirks_RHEL_8_and_9'), ('10', 'handle_quirks_RHEL_10'))),
    Release('Tumbleweed', ['tumbleweed-based', 'microos-based'], 'opensuse-tumbleweed', read_rpm,
            [OPENSUSE + 'tumbleweed/repo/oss/']),
    Release('Leap', ['leap-based'], 'opensuse-leap', read_rpm,      # there is an old 42.3
            [OPENSUSE + 'distribution/leap/{version}/repo/oss/'],
            newest(OPENSUSE + 'distribution/leap/', r'href="(?:\./)?((?:1[6-9]|2\d)\.\d+)/"'), 'handle_quirks_Leap'),
    Release('Mageia current', ['mageia-based'], 'mageia', read_rpm,
            [MAGEIA + '{version}/x86_64/media/core/release/'], newest(MAGEIA, r'href="(\d+)/"')),
    Release('Mageia cauldron', ['mageia-based'], 'mageia', read_rpm,
            [MAGEIA + 'cauldron/x86_64/media/core/release/']),
    Release('OpenMandriva rolling', ['mandriva-based'], 'openmandriva', read_rpm,
            ['https://mirror.openmandriva.org/rolling/repository/x86_64/main/release/']),
    Release('PCLinuxOS', ['pclinuxos-based'], 'pclinuxos', read_rpm,
            ['https://ftp.fau.de/pclinuxos/apt/pclinuxos/64bit/RPMS.x86_64/']),
    Release('ALT', ['alt-based'], 'altlinux', read_rpm_headers,
            [ALT + 'p{version}/branch/%s/base/pkglist.classic.xz' % arch for arch in ('x86_64', 'noarch')],
            newest(ALT, r'href="p(\d+)/"')),
    Release('Arch', ['arch-based'], 'arch', read_arch,
            [f'https://geo.mirror.pkgbuild.com/{part}/os/x86_64/{part}.db' for part in ('core', 'extra')]),
    *(Release(f'Alpine {branch}', ['alpine-based'], 'alpine', read_apk,
              [f'{ALPINE}{branch}/{part}/x86_64/APKINDEX.tar.gz' for part in ('main', 'community')])
      for branch in ('latest-stable', 'edge')),
    Release('Chimera', ['chimera-based'], 'chimera', read_apk,
            [f'https://repo.chimera-linux.org/current/{part}/x86_64/APKINDEX.tar.gz' for part in ('main', 'user')]),
    Release('Void', ['void-based'], 'void', read_xbps,
            ['https://repo-default.voidlinux.org/current/x86_64-repodata']),
    Release('Solus', ['solus-based'], 'solus', read_solus,
            ['https://cdn.getsol.us/repo/polaris/eopkg-index.xml.xz']),
    Release('AerynOS', ['aerynos-based'], 'aerynos', read_moss,
            ['https://cdn.aerynos.dev/unstable/x86_64/stone.index']),
    Release('Gentoo', ['gentoo-based'], 'gentoo', read_gentoo,      # only the categories in the list
            ['https://packages.gentoo.org/categories/{category}.json']),
]
GROUPS_NOT_CHECKED = {
    'nixos-based':      'its packages come from the Nix flake',
    'steamos-based':    'its packages come from the Nix flake',
}


def check_release(release: Release, installer: Installer, downloader: Downloader, old_facts: dict, only: str = ''):
    """'only' leaves out the other groups that the same packages are for."""
    parts = {'version': release.find} if isinstance(release.find, str) else release.find(downloader)
    label = ' '.join(release.source.split()[:1] if parts['version'] else [release.source])
    label = f"{label} {parts['version']}".strip()
    wanted, optional = {}, []
    for group in [only] if only else release.groups:
        needed, where_available = installer.names_for(group, release.distro_id, parts['version'].split('.')[0],
                                                      release.handler)
        optional += where_available
        for name in needed:
            if group not in wanted.setdefault(name, []):
                wanted[name].append(group)

    index, urls = PackageIndex(), []
    for url in release.urls:
        categories = sorted({name.split('/')[0] for name in wanted}) if '{category}' in url else ['']
        urls += [url.format(category=category, **parts) for category in categories]
    for number, url in enumerate(urls, 1):
        count, what = len(index.names), f'{label}, package index {number} of {len(urls)}'
        if url.endswith('/'):
            found = rpm_primary_rgx.search(downloader.page(url + 'repodata/repomd.xml', f'{what}, its address'))
            if not found:
                raise NotChecked(f'{what}: the repository names none')
            url += found[1]
        with downloader.unpacked(url, what) as stream:
            release.reader(index, stream)
        if len(index.names) == count:
            raise NotChecked(f'{what}: no package in it')
    if len(index.names) < MIN_PACKAGES and release.reader is not read_gentoo:
        raise NotChecked(f'only {len(index.names)} packages in the index, so it is not the whole one')
    return compare_names(label, index, wanted, optional, old_facts)


def compare_names(label: str, index: PackageIndex, wanted: 'dict[str, list[str]]', optional: 'list[str]',
                  old_facts: 'dict[str, str]') -> 'tuple[dict, dict, list]':
    """The findings for one release, what to remember, and what is news once. 'wanted' has the lists
    each name is in."""
    findings, facts, events = {}, {}, []
    for list_name, groups in wanted.items():
        name = list_name
        if '{py_pkg_ver_str}' in name:
            # openSUSE: the package that is 'python3' at present is called 'python313' or the like
            pythons = [other[6:] for other in index.providers.get('python3', ())
                       if re.fullmatch(r'python\d+', other)]
            if len(pythons) != 1:
                raise NotChecked(f"{len(pythons)} packages provide 'python3', so '{name}' could be any version")
            name = name.replace('{py_pkg_ver_str}', pythons[0])
        if placeholder_rgx.search(name):
            raise NotChecked(f"'{name}' in the installer: unknown part")
        if name in index.names:
            continue
        in_lists = 'in ' + ' and '.join(f"'{group}'" for group in groups)
        wanted_capability = capability(name)
        others = sorted(index.providers.get(wanted_capability[1] if wanted_capability else name, ()))
        shown, note = quoted(others), ''
        if wanted_capability:
            if other_versions := index.providers.get(wanted_capability[0]):
                note = f', but there with another version or none, from {quoted(other_versions)}'
            # What is remembered stays while nobody provides it, for a comparison with the next provider
            before, now = old_facts.get(f'provider {list_name}', ''), ' '.join(others)
            facts[f'provider {list_name}'] = now or before
            if len(others) > 1:
                findings[f'several {list_name}'] = f"{label}: '{name}' has several providers: {shown} ({in_lists})"
            if now and before and now != before:
                events.append(f"{label}: '{name}' is now provided by {shown}, before by '{clean(before)}' "
                              f'({in_lists})')
        # Two ways of naming that are meant to be used by the other name: 'python313-tk' on openSUSE,
        # 'lib64cairo-devel' on Mageia and OpenMandriva
        usual = re.compile((r'python\d+' + re.escape(name[7:]) if re.match('python3(-|$)', name) else '$')
                           + '|lib64.*')
        if not others:
            findings[f'missing {list_name}'] = f"{label}: '{name}' is missing{note} ({in_lists})"
        elif not wanted_capability and not any(usual.fullmatch(other) for other in others):
            findings[f'alias {list_name}'] = (f"{label}: '{name}' is not a package, only another name "
                                              f'for {shown} ({in_lists})')

    # Names that a handler adds only where it finds them: news when one was there and is gone. The
    # part filled in at run time, as in 'kpackagetool{...}', stands for any number.
    patterns = [re.compile(r'\d+'.join(re.escape(part) for part in placeholder_rgx.split(name)))
                for name in optional]

    def is_optional(name: str) -> bool:
        return any(pattern.fullmatch(name) for pattern in patterns)
    seen = {name for name in index.names if is_optional(name)}
    seen.update(name for name in old_facts.get('optional', '').split() if is_optional(name))
    for name in sorted(seen - index.names):
        findings[f'optional {name}'] = (f"{label}: '{name}' was there in an earlier run and is gone "
                                        f'(added by a quirks handler where found)')
    return findings, {**facts, 'optional': ' '.join(sorted(seen))}, events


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
        return {'gone': f"PyPI: '{name}' is no longer there"}, dict(old_facts), []
    finals = sorted(((version_key(version), version, files) for version, files in releases.items()
                     if files and version_key(version)), key=lambda release: release[0])
    usable = [(version, files) for _key, version, files in finals
              if not all(item['yanked'] for item in files)]
    if not usable:
        return {'none': f"PyPI: '{name}' has no usable release"}, dict(old_facts), []

    newest = usable[-1][0]
    findings, events, facts = {}, [], {'newest': newest}
    before = old_facts.get('newest')
    if before and version_key(newest)[0][0] > version_key(before)[0][0]:
        events.append(f"PyPI: '{name}' has a new major version, {newest} (before: {before}); "
                      f"the installer's entry: '{entry}'")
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
    for full in (facts['release'], facts.get('early')):
        major = (full or '').split('.')[0]
        if major and major not in majors:
            gaps[f'GNOME {major}'] = f'{subject} does not support GNOME {major} ({full} is out)'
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

def make_checks(downloader: Downloader, facts: dict, only: str) -> 'list[list[tuple]]':
    """Lanes that can run beside each other, each a list of (name of the source, function). 'facts'
    holds what is known about each source, from this run or an earlier one, and grows during the
    run. 'only' leaves just the package names of one group."""
    installer = Installer()

    def known(source: str) -> dict:
        return facts.get(source, {})

    lanes = {}
    for release in RELEASES:
        if not only or only in release.groups:
            lanes.setdefault(release.groups[0], []).append((release.source, lambda release=release: check_release(
                release, installer, downloader, known(release.source), only)))
    if only:
        return list(lanes.values())

    own_versions = own_gnome_versions()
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
    return [checks] + list(lanes.values())


def run_lane(lane: 'list[tuple]', facts: dict) -> 'list[tuple]':
    """(source, its findings, its events or the reason why there are none) for each check."""
    results = []
    for source, check in lane:
        try:
            findings, facts[source], events = check()
            results.append((source, findings, events))
        except (NotNow, NotChecked) as reason:
            results.append((source, None, reason))
        except MALFORMED as problem:
            results.append((source, None, NotChecked(f'the answer is not as expected: {clean(repr(problem))}')))
    return results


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


def run_checks(old: 'dict[str, dict]', today: str, only: str = '') -> 'tuple[dict, list, list, dict, dict]':
    """(new state, changes, open findings, sources not checked, sources without a release now)"""
    new, changes, still_open, not_checked, not_now = {}, [], [], {}, {}
    facts = {source: entry['facts'] for source, entry in old.items()}
    with tempfile.TemporaryDirectory(prefix='toshy-outside-changes-') as work_dir:
        downloader = Downloader(work_dir)
        lanes = make_checks(downloader, facts, only)
        with concurrent.futures.ThreadPoolExecutor(LANES_AT_ONCE) as pool:
            try:
                results = [result for lane in pool.map(run_lane, lanes, [facts] * len(lanes)) for result in lane]
            except BaseException:
                downloader.stopping = True      # so that the pool ends soon
                raise
        status(f'Downloaded {sum(downloader.sizes) // MB} MB')
    for source, findings, events in results:
        before = old.get(source, {'findings': {}})
        if isinstance(events, NotNow):
            not_now[source] = str(events)
            continue
        if isinstance(events, NotChecked):
            not_checked[source] = str(events)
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
        changes += [f"Replaced or no longer open: {finding['text']}"
                    for key, finding in before['findings'].items() if key not in findings]
        new[source] = entry
    for source, entry in old.items():
        if source not in new:
            changes += [f"No longer looked at: {finding['text']}" for finding in entry['findings'].values()]
    return new, changes, still_open, not_checked, not_now


def print_section(title: str, lines: 'list[str]') -> None:
    print(f'\n{title}')
    for line in lines or ['nothing']:
        print(f'  - {line}')


def print_left_out(not_checked: 'dict[str, str]', not_now: 'dict[str, str]', old: dict) -> None:
    if not_checked:
        print_section('NOT CHECKED (neither fine nor missing):', [
            f'{source}: {reason} [' + (f"last checked {old[source]['checked']}" if source in old
                                        else 'never checked so far') + ']'
            for source, reason in not_checked.items()])
    for source, reason in not_now.items():
        print(f'\nLeft out: {source}, {reason}')


def check_one_group(group: str) -> int:
    try:
        if group in GROUPS_NOT_CHECKED:
            raise CannotRun(f"'{group}' is not checked: {GROUPS_NOT_CHECKED[group]}")
        groups = Installer().groups
        if group not in groups:
            raise CannotRun(f"no list '{group}' in the installer; there are: {', '.join(groups)}")
        if not any(group in release.groups for release in RELEASES):
            raise CannotRun(f"'{group}' has no line in RELEASES in '{os.path.abspath(__file__)}' yet")
        _new, found, _open, not_checked, not_now = run_checks({}, datetime.date.today().isoformat(), group)
    except CannotRun as problem:
        print(f'ERROR: {problem}', file=sys.stderr)
        return 2
    print_section(f"Package names in '{group}' that need a look:", found)
    print_left_out(not_checked, not_now, {})
    return 2 if not_checked else 1 if found else 0


def default_state_path() -> str:
    state_home = os.environ.get('XDG_STATE_HOME', '')
    if not os.path.isabs(state_home):
        state_home = os.path.expanduser('~/.local/state')
    return os.path.join(state_home, 'toshy-dev', 'outside-changes.json')


def main(arguments: 'list[str] | None' = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--state', metavar='FILE', default=default_state_path(),
                        help='keep what was found in this file (default: %(default)s)')
    parser.add_argument('--only', metavar='GROUP', default='',
                        help="check only the package names of this group in the installer's lists")
    options = parser.parse_args(arguments)
    if options.only:
        return check_one_group(options.only)
    state_path = os.path.abspath(options.state)
    try:
        data_before, old = read_state(state_path)
        new, changes, still_open, not_checked, not_now = run_checks(old, datetime.date.today().isoformat())

        last_run = max((entry['checked'] for entry in old.values()), default=None)
        print_section(f'Changed since the last run ({last_run}):' if last_run
                      else 'First run, so everything found is new:', changes)
        print_section('Still open:', still_open)
        print_left_out(not_checked, not_now, old)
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
