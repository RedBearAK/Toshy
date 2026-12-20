#!/usr/bin/env python3
"""
tests/test_group_file_route.py

Checks how 'setup_toshy.py' creates a group and adds the user to it: create_group(), the
route that adds a group to '/etc/group' on image-based Fedora, and add_user_to_group()
with its membership check. The line appended is composed by the installer (name, 'x', the
GID, no members); only the source's name and GID field are read, from the host resolver
('getent group') or, when it does not report the group, from '/usr/lib/group'. "Does it
exist" is the shadow tools' view of '/etc/group' (a column-0 name); the outcome after
the append and after 'usermod' is the resolver's ('getent group', 'id -G').

The host tools are stand-in programs in a private folder (the installer's tool folder
list points there), so their real output shapes are exercised: exit 2, other exits,
empty output, extra fields, non-UTF-8 bytes, a tool that hangs, writes without end,
leaves a child behind or exits while a child holds its output. The table rows are the
shapes reviewers ran in containers (Fedora with nss-altfiles, Debian and others).

'setup_toshy.py' is imported as a module, the same way 'test_runtime_link_state.py' does it
(its install sequence runs only under "__main__"); the environment, print(), sys.path and
sys.prefix are put back right after the import.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261220'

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

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-group-route-test-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix
shutil.rmtree(_import_runtime_dir, ignore_errors=True)

import json

ETC_BASE = b'root:x:0:\nwheel:x:10:kestrel\naudio:x:63:wren\n'

FAKE_GETENT = r"""#!{python}
import json, sys
config = json.load(open({config!r}))
mode = config.get('getent_mode', 'normal')
if mode == 'hang':
    import time; time.sleep(30)
if mode == 'exit3':
    sys.exit(3)
if mode == 'empty':
    sys.exit(0)
key = sys.argv[2].encode()
if mode == 'unknown_after_copy' and any(line.startswith(key + b':') for line in
                                        open(config['group_files'][0], 'rb').read().split(b'\n')):
    sys.exit(3)
paths = config['group_files'][1:] if mode == 'blind' else config['group_files']
for path in paths:
    try:
        lines = open(path, 'rb').read().split(b'\n')
    except OSError:
        continue
    for line in lines:
        line = line.lstrip(b' \t')         # as glibc reads group files
        if line.startswith(b'#'):
            continue
        fields = line.split(b':')
        if len(fields) >= 3 and key in (fields[0], fields[2]):
            if mode == 'extra':
                line += b':surplus'
            sys.stdout.buffer.write(line + b'\n')
            sys.exit(0)
sys.exit(2)
"""

FAKE_ID = r"""#!{python}
import json, sys
config = json.load(open({config!r}))
if config.get('id_mode') == 'hang':
    import time; time.sleep(30)
user = sys.argv[-1]
if sys.argv[1:3] != ['-G', '--'] or user not in config['users']:
    sys.stderr.write('id: no such user\n'); sys.exit(1)
gids = [config['users'][user]]
member_of = [line.split()[1] for line in open(config['memberships']).read().splitlines()
             if line.split()[0] == user]
for path in config['group_files']:
    try:
        lines = open(path, 'rb').read().decode('utf-8', 'replace').split('\n')
    except OSError:
        continue
    for line in lines:
        fields = line.split(':')
        if len(fields) >= 3 and fields[2].isdigit():
            members = fields[3].split(',') if len(fields) > 3 else []
            if user in members or fields[0] in member_of:
                gids.append(int(fields[2]))
print(' '.join(str(gid) for gid in gids))
"""


class _Host:
    """A scratch host: '/etc/group', '/usr/lib/group', a file of what the resolver returns
    before the copy (the lines glibc reads, in lookup order), and stand-in 'getent' and
    'id' in a private tool folder."""
    def __init__(self, etc_bytes, lib_bytes, resolved_lines, getent_mode='normal',
                    id_mode='normal', with_getent=True):
        self.scratch = tempfile.mkdtemp(prefix='toshy-group-route-test-')
        self.etc_path = os.path.join(self.scratch, 'group')
        self.lib_path = os.path.join(self.scratch, 'lib-group')
        self.resolved_path = os.path.join(self.scratch, 'resolved')
        self.memberships = os.path.join(self.scratch, 'memberships')
        self.tool_dir = os.path.join(self.scratch, 'bin')
        os.makedirs(self.tool_dir)
        with open(self.etc_path, 'wb') as etc_file:
            etc_file.write(etc_bytes)
        if lib_bytes is not None:
            with open(self.lib_path, 'wb') as lib_file:
                lib_file.write(lib_bytes)
        with open(self.resolved_path, 'wb') as resolved_file:
            resolved_file.write(b''.join(line + b'\n' for line in resolved_lines))
        open(self.memberships, 'w').close()
        config_path = os.path.join(self.scratch, 'config.json')
        with open(config_path, 'w') as config_file:
            # The resolver reads '/etc/group' first (the copy lands there), then the rest.
            json.dump({'group_files': [self.etc_path, self.resolved_path],
                        'users': {'kestrel': 1001}, 'memberships': self.memberships,
                        'getent_mode': getent_mode, 'id_mode': id_mode}, config_file)
        tools = [('id', FAKE_ID)] + ([('getent', FAKE_GETENT)] if with_getent else [])
        for tool_name, text in tools:
            tool_path = os.path.join(self.tool_dir, tool_name)
            with open(tool_path, 'w') as tool_file:
                tool_file.write(text.format(python=sys.executable, config=config_path))
            os.chmod(tool_path, 0o755)

    def close(self):
        shutil.rmtree(self.scratch)


class _Recorder:
    """Stand-in for subprocess.run for the privileged commands only: 'tee -a' appends,
    'usermod -aG' records the membership (unless told it is a no-op), 'groupadd' fails
    when asked to (it does on nss-altfiles: "already exists"). Everything else, the host
    tools included, runs for real."""
    def __init__(self, host, groupadd_fails, usermod_works):
        self.host = host
        self.calls = []
        self.groupadd_fails = groupadd_fails
        self.usermod_works = usermod_works

    def run(self, cmd_lst, **kwargs):
        if cmd_lst[0] != 'sudo':
            return subprocess.run(cmd_lst, **kwargs)
        self.calls.append((list(cmd_lst), kwargs.get('input')))
        if cmd_lst[1] == 'tee':
            with open(cmd_lst[-1], 'ab') as target:
                target.write(kwargs['input'])
        if cmd_lst[1] == 'groupadd' and self.groupadd_fails:
            raise subprocess.CalledProcessError(9, cmd_lst)
        if cmd_lst[1] == 'usermod' and self.usermod_works:
            with open(self.host.memberships, 'a') as memberships:
                memberships.write(f'{cmd_lst[-1]} {cmd_lst[-2]}\n')
        return subprocess.CompletedProcess(cmd_lst, 0)


def _strict_recorder(messages, prefix):
    def record(*args, **kwargs):
        text = ' '.join(str(arg) for arg in args)
        text.encode('utf-8')        # strict, like a terminal
        messages.append(prefix + text)
    return record


class _Patched:
    def __init__(self, host, recorder, messages, distro_id):
        self.values = dict(
            etc_group_path=host.etc_path, lib_group_path=host.lib_path,
            host_tool_dirs=[host.tool_dir],
            subprocess=types.SimpleNamespace(run=recorder.run, Popen=subprocess.Popen,
                            PIPE=subprocess.PIPE,
                            DEVNULL=subprocess.DEVNULL,
                            CalledProcessError=subprocess.CalledProcessError,
                            CompletedProcess=subprocess.CompletedProcess,
                            TimeoutExpired=subprocess.TimeoutExpired),
            error=_strict_recorder(messages, 'ERR: '), warn=_strict_recorder(messages, 'WARN: '),
            debug=_strict_recorder(messages, 'DEBUG: '), print=_strict_recorder(messages, ''),
            cnfg=types.SimpleNamespace(priv_elev_cmd='sudo', override_distro=None),
            env_ctx=types.SimpleNamespace(DISTRO_ID=distro_id, VARIANT_ID='none_detected'),
            # create_group() asks fedora_atomic_check(); no ostree marker on the test host
            ostree_booted_path=os.path.join(host.scratch, 'no-ostree-booted'),
            call_attn_to_pwd_prompt_if_needed=lambda: None,
            nix_install_hint=lambda: messages.append('ERR: (nix-install hint)'),
            safe_shutdown=_raise_exit, enable_prompt_for_reboot=lambda reason_word: None,
            host_tools_timed_out=set())

    def __enter__(self):
        self.saved = {name: getattr(installer, name, None) for name in self.values}
        for name, value in self.values.items():
            setattr(installer, name, value)

    def __exit__(self, *exc_info):
        for name, value in self.saved.items():
            setattr(installer, name, value)
        return False


def _raise_exit(code):
    raise SystemExit(code)


def _run(etc_bytes, lib_bytes, resolved_lines, distro_id='fedora', groupadd_fails=True,
            usermod_works=True, **host_options):
    """create_group('input') then add_user_to_group('input', 'kestrel'), as the installer
    runs them. Returns (outcome, privileged calls, messages, etc_bytes_after, etc_path)."""
    host = _Host(etc_bytes, lib_bytes, resolved_lines, **host_options)
    recorder = _Recorder(host, groupadd_fails, usermod_works)
    messages = []
    try:
        with _Patched(host, recorder, messages, distro_id):
            try:
                installer.create_group('input')
                installer.add_user_to_group('input', 'kestrel')
                outcome = 'continued'
            except SystemExit:
                outcome = 'stopped'
        with open(host.etc_path, 'rb') as etc_file:
            etc_after = etc_file.read()
        return outcome, recorder.calls, messages, etc_after, host.etc_path
    finally:
        host.close()


def _ask(question, key, resolved_lines, **host_options):
    host = _Host(b'', None, resolved_lines, **host_options)
    messages = []
    try:
        with _Patched(host, _Recorder(host, False, True), messages, 'fedora'):
            return installer.ask_host_resolver(question, key), messages
    finally:
        host.close()


INPUT_104 = b'input:x:104:'
USERMOD = (['sudo', 'usermod', '-aG', 'input', 'kestrel'], None)
GROUPADD = (['sudo', 'groupadd', 'input'], None)

# Name, '/etc/group' bytes, '/usr/lib/group' bytes, what the resolver returns there (as
# glibc read it in the container), the bytes expected for 'tee -a' (None: no copy), outcome.
FEDORA_ROWS = [
    ('plain', ETC_BASE, b'root:x:0:\ninput:x:104:\n', [INPUT_104], b'input:x:104:\n', 'continued'),
    ('etc-leading-space', ETC_BASE + b' input:x:104:\n', b'input:x:104:\n', [INPUT_104],
        b'input:x:104:\n', 'continued'),
    ('etc-cr-glue', ETC_BASE + b'pre:x:70:wren\rinput:x:104:\n', b'input:x:104:\n',
        [b'pre:x:70:wren\rinput', INPUT_104], b'input:x:104:\n', 'continued'),
    ('clash', ETC_BASE + b'other:x:104:\n', b'input:x:104:\n', [INPUT_104],
        b'input:x:104:\n', 'continued'),
    ('lib-crlf', ETC_BASE, b'input:x:104:\r\n', [INPUT_104], b'input:x:104:\n', 'continued'),
    ('lib-dup', ETC_BASE, b'input:x:104:\nkvm:x:36:\ninput:x:104:\n', [INPUT_104],
        b'input:x:104:\n', 'continued'),
    ('lib-conflict', ETC_BASE, b'input:x:104:\ninput:x:107:\n', [INPUT_104],
        b'input:x:104:\n', 'continued'),
    ('lib-3field', ETC_BASE, b'input:x:104\n', [INPUT_104], b'input:x:104:\n', 'continued'),
    ('lib-plus-gid', ETC_BASE, b'input:x:+104:\n', [INPUT_104], b'input:x:104:\n', 'continued'),
    ('lib-space-gid', ETC_BASE, b'input:x: 104:\n', [INPUT_104], b'input:x:104:\n', 'continued'),
    ('lib-nonutf8', ETC_BASE, b'input:x:104:caf\xe9\n', [b'input:x:104:caf\xe9'],
        b'input:x:104:\n', 'continued'),
    ('lib-control-members', ETC_BASE, b'input:x:104:wr\x1b[2Jen,\x00\n',
        [b'input:x:104:wr\x1b[2Jen,\x00'], b'input:x:104:\n', 'continued'),
    ('lib-leading-space', ETC_BASE, b' input:x:104:\n', [INPUT_104], b'input:x:104:\n',
        'continued'),
    ('etc-comment-gid', ETC_BASE + b'#old:x:104:\n', b'input:x:104:\n', [INPUT_104],
        b'input:x:104:\n', 'continued'),
    ('lib-extra-field', ETC_BASE, b'input:x:104::extra\n', [b'input:x:104::extra'],
        b'input:x:104:\n', 'continued'),
    ('lib-members', ETC_BASE, b'input:!:0104:wren,kestrel\n', [b'input:!:104:wren,kestrel'],
        b'input:x:104:\n', 'continued'),
]


def test_fedora_shapes():
    for name, etc_bytes, lib_bytes, resolved, expected_tee, expected_outcome in FEDORA_ROWS:
        outcome, calls, messages, etc_after, etc_path = _run(etc_bytes, lib_bytes, resolved)
        assert outcome == expected_outcome, (name, outcome, messages)
        joined = '\n'.join(messages)
        if expected_tee is None:
            assert calls == [] and etc_after == etc_bytes, (name, calls)
        else:
            assert calls == [(['sudo', 'tee', '-a', etc_path], expected_tee), USERMOD], (name, calls)
            assert etc_after == etc_bytes + expected_tee, name
            assert "Added 'input' group to system." in joined, (name, joined)
            assert 'User "kestrel" added to group "input".' in joined, (name, joined)
        assert 'groupmod' not in joined, (name, joined)
        assert ('also held by group' in joined) == (name == 'clash'), (name, joined)
    return True


def test_clash_warning_names_both_groups():
    outcome, calls, messages, etc_after, etc_path = _run(
        ETC_BASE + b'gizm\xe9\x1b[2J:x:104:\n', b'input:x:104:\n', [INPUT_104])
    joined = '\n'.join(messages)
    assert outcome == 'continued', joined
    assert ("WARN: GID 104 of group 'input' is also held by group 'gizm\\udce9\\x1b[2J'"
            in joined), joined
    assert "tools will show the name 'gizm\\udce9\\x1b[2J' for it" in joined, joined
    return True


def test_debian_hidden_line_stops_and_names_it():
    for prefix in (b' ', b'\t'):
        line = prefix + b'input:x:999:'
        outcome, calls, messages, etc_after, etc_path = _run(
            ETC_BASE + line + b'\n', None, [b'input:x:999:'], distro_id='debian')
        assert outcome == 'stopped' and calls == [GROUPADD], (prefix, calls)
        joined = '\n'.join(messages)
        assert f"'/etc/group' line 4 ({line.decode()!a}) has whitespace before the name" in joined, joined
    return True


def test_usermod_success_without_membership_stops():
    outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE, b'input:x:104:\n', [INPUT_104],
                                                            usermod_works=False)
    joined = '\n'.join(messages)
    assert outcome == 'stopped' and calls[-1] == USERMOD, (outcome, calls)
    assert "reported success, but the system does not list user 'kestrel'" in joined, joined
    assert 'added to group' not in joined, joined
    return True


# '/usr/lib/group' bytes when the resolver does not report the group, and the outcome:
# the composed line appended, ('stop', text the message holds) or 'groupadd'.
LIB_ROWS = [
    ('plain', b'root:x:0:\ninput:x:104:\n', b'input:x:104:\n'),
    ('no-final-newline', b'input:x:104:', b'input:x:104:\n'),
    ('leading-zeros', b'input:x:0104:\n', b'input:x:104:\n'),
    ('many-leading-zeros', b'input:x:' + b'0' * 40 + b'104:\n', b'input:x:104:\n'),
    ('highest-gid', b'input:x:4294967294:\n', b'input:x:4294967294:\n'),
    ('ten-digits-lowest', b'input:x:1000000000:\n', b'input:x:1000000000:\n'),
    ('three-fields', b'input:x:104\n', b'input:x:104:\n'),
    ('three-fields-crlf', b'input:x:104\r\n', b'input:x:104:\n'),
    ('crlf', b'input:x:104:\r\n', b'input:x:104:\n'),
    ('extra-fields', b'input:x:104::extra:more\n', b'input:x:104:\n'),
    ('password-field-ignored', b'input:\x1b[2J:104:\n', b'input:x:104:\n'),
    ('utf8-member', b'input:x:104:jos\xc3\xa9\n', b'input:x:104:\n'),
    ('latin1-member', b'input:x:104:caf\xe9\n', b'input:x:104:\n'),
    ('control-members', b'input:x:104:wr\x00en,\x1b[2J,a b,,\n', b'input:x:104:\n'),
    ('megabyte-members', b'input:x:104:' + b'wren,kestrel,heron,' * 55189 + b'sandpiper\n',
        b'input:x:104:\n'),
    ('bad-then-good', b'input:x:abc:\ninput:x:104:\n', b'input:x:104:\n'),
    ('good-then-bad', b'input:x:104:\ninput:x::\n', b'input:x:104:\n'),
    ('two-gids', b'input:x:104:\ninput:x:107:\n', b'input:x:104:\n'),
    ('other-names-first', b'inputs:x:105:\ninpu:x:103:\ninput:x:104:\n', b'input:x:104:\n'),
    ('empty-gid', b'input:x::\n', ('stop', "(lines 1)")),
    ('plus-gid', b'input:x:+104:\n', ('stop', "(lines 1)")),
    ('space-gid', b'input:x: 104:\n', ('stop', "(lines 1)")),
    ('letter-gid', b'input:x:1o4:\n', ('stop', "(lines 1)")),
    ('eleven-digits', b'input:x:10000000000:\n', ('stop', "(lines 1)")),
    ('gid-minus-one', b'input:x:4294967295:\n', ('stop', "(lines 1)")),
    ('unicode-digit', b'input:x:\xc2\xb2:\n', ('stop', "(lines 1)")),
    ('two-fields', b'input:x\n', ('stop', "(lines 1)")),
    ('all-bad', b'kvm:x:36:\ninput:x::\ninput:x:abc:\n', ('stop', "(lines 2, 3)")),
    ('gid-zero', b'input:x:0:\n', ('stop', "GID 0, the GID of the 'root' group")),
    ('gid-zeros', b'input:x:000:\n', ('stop', "GID 0, the GID of the 'root' group")),
    ('bad-then-zero', b'input:x:abc:\ninput:x:0:wren\n', ('stop', "GID 0, the GID of the 'root' group")),
    ('leading-space', b' input:x:104:\n', 'groupadd'),
    ('leading-tab', b'\tinput:x:104:\n', 'groupadd'),
    ('comment', b'#input:x:104:\n', 'groupadd'),
    ('other-name-only', b'inputs:x:105:\n', 'groupadd'),
]


def test_lib_fallback_composes_the_line():
    """When the resolver does not report the group, the GID comes from '/usr/lib/group':
    lines for the name in file order, a line whose GID cannot be read skipped and named.
    The appended line is composed (name, 'x', GID, no members); no text of the file is
    copied, and the member field is never read, so it cannot stop the install or reach
    the terminal."""
    for name, lib_bytes, expected in LIB_ROWS:
        outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE, lib_bytes, [],
                                                                groupadd_fails=False)
        joined = '\n'.join(messages)
        assert all(0x20 <= ord(char) < 0x7f or char == '\n' for char in joined), (name, joined[:300])
        if isinstance(expected, bytes):
            assert outcome == 'continued', (name, joined[:400])
            assert calls[0] == (['sudo', 'tee', '-a', etc_path], expected), (name, calls[0][1][:80])
            assert etc_after == ETC_BASE + expected, name
            assert "Using GID " + expected.split(b':')[2].decode() + " from '/usr/lib/group'." in joined, (name, joined)
            assert ("line 1 for group 'input' has a GID field that cannot be read ('abc')"
                    in joined) == (name == 'bad-then-good'), (name, joined)
        elif expected == 'groupadd':
            assert calls[0] == GROUPADD and outcome == 'continued', (name, calls, joined)
            assert not any(call[0][1] == 'tee' for call in calls), (name, calls)
        else:
            assert outcome == 'stopped' and calls == [] and etc_after == ETC_BASE, (name, calls)
            assert expected[1] in joined, (name, joined)
            assert "Cannot add group 'input' to '/etc/group'" in joined, (name, joined)
            assert "Creating it with 'groupadd'" not in joined, (name, joined)
    outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE, b'input:x:' + b'7' * 50 + b':\n', [])
    joined = '\n'.join(messages)
    assert "line 1 for group 'input' has a GID field that cannot be read ('" + '7' * 40 + "...')" in joined, joined
    return True


def test_gid_zero_is_never_given():
    """A group 'input' with GID 0 would put the user in root's group: refused on the
    composed-line route (from the resolver or the file), and before 'usermod' when the
    group exists, also when the resolver cannot answer and '/etc/group' holds GID 0."""
    outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE, b'input:x:104:\n', [b'input:x:0:'])
    joined = '\n'.join(messages)
    assert outcome == 'stopped' and calls == [] and etc_after == ETC_BASE, (calls, joined)
    assert ("The system reports group 'input' with GID 0. Group 'input' has GID 0, the GID of "
            "the 'root' group. The installer does not add a user to a group with GID 0") in joined, joined
    for getent_mode in ('normal', 'exit3'):
        outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE + b'input:x:0:\n', None,
                                                                [b'input:x:0:'], distro_id='debian',
                                                                getent_mode=getent_mode)
        joined = '\n'.join(messages)
        assert outcome == 'stopped' and calls == [], (getent_mode, calls, joined)
        assert "ERR: ERROR: Group 'input' has GID 0, the GID of the 'root' group." in joined, joined
    outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE + b'input:x:104:\n', None, [],
                                                            distro_id='debian', getent_mode='exit3')
    assert outcome == 'continued' and calls == [USERMOD], (calls, messages)
    return True


def test_resolver_answer_gives_only_the_gid():
    """Of the resolver's answer only the name and the GID are used; a name other than the
    one asked for makes the answer unusable, and the file is read instead."""
    outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE, None, [b'input:x:104:' + b'\x1b[2J,wr\xe9n' * 1000],
                                                            distro_id='silverblue')
    joined = '\n'.join(messages)
    assert outcome == 'continued' and calls[0][1] == b'input:x:104:\n', (calls, joined[:300])
    assert '\x1b' not in joined, joined[:300]
    answer, messages = _ask_with_tool('group', 'input', 'getent', b'echo inputs:x:105:')
    assert (answer.state, answer.name, answer.gid) == ('present', 'inputs', 105), answer
    host = _Host(ETC_BASE, b'input:x:104:\n', [])
    with open(os.path.join(host.tool_dir, 'getent'), 'w') as tool_file:
        tool_file.write('#!/bin/sh\nif [ "$2" = input ]; then echo inputs:x:105:; exit 0; fi\nexit 2\n')
    messages = []
    recorder = _Recorder(host, True, True)
    try:
        with _Patched(host, recorder, messages, 'fedora'):
            try:
                installer.create_group('input')
            except SystemExit:
                pass
    finally:
        host.close()
    joined = '\n'.join(messages)
    assert recorder.calls and recorder.calls[0][1] == b'input:x:104:\n', (recorder.calls, joined)
    assert ("could not be used ('getent group input' answered with group name 'inputs'). "
            "Using GID 104 from '/usr/lib/group'.") in joined, joined
    return True


def test_unknown_answers_warn_and_name_the_hand_check():
    outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE, b'input:x:104:\n', [INPUT_104],
                                                            id_mode='hang')
    joined = '\n'.join(messages)
    assert outcome == 'continued', joined
    assert "WARN: Could not check that user 'kestrel' is now in group 'input'" in joined, joined
    assert "'id kestrel' should list 'input'" in joined and 'None' not in joined, joined
    outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE, b'input:x:104:\n', [INPUT_104],
                                                            getent_mode='unknown_after_copy')
    joined = '\n'.join(messages)
    assert outcome == 'continued', joined
    assert "WARN: Could not check that the system now resolves group 'input'" in joined, joined
    assert "Check with 'getent group input'" in joined and 'None' not in joined, joined
    return True


def test_copy_not_found_afterwards_stops():
    """A resolver that does not see '/etc/group' (as a stale cache would not): the copy is
    written, but the check after it finds nothing and stops before 'usermod'."""
    outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE, b'input:x:104:\n', [],
                                                            getent_mode='blind')
    joined = '\n'.join(messages)
    assert outcome == 'stopped' and USERMOD not in calls, (calls, joined)
    assert ("Appended 'input:x:104:' to '/etc/group', but the system does not report group "
            "'input' with GID 104 (it resolves nothing). The appended line stays in '/etc/group'.") in joined, joined
    assert "Added 'input' group" not in joined and 'None' not in joined, joined
    return True


def test_tool_output_shapes():
    answer, messages = _ask('group', 'input', [b'input:x:104:wren,kestrel'])
    assert (answer.state, answer.name, answer.gid) == ('present', 'input', 104), answer
    answer, messages = _ask('group', '104', [b'input:x:104'])          # musl prints 3 fields
    assert (answer.state, answer.gid) == ('present', 104), answer
    answer, messages = _ask('group', 'input', [b'kvm:x:36:'])
    assert answer.state == 'absent', answer
    for mode in ('exit3', 'empty'):
        answer, messages = _ask('group', 'input', [INPUT_104], getent_mode=mode)
        assert answer.state == 'unknown' and answer.reason, (mode, answer)
    answer, messages = _ask('group', 'input', [b'input:x:1o4:'])
    assert answer.state == 'unknown', answer
    answer, messages = _ask('group', 'input', [b'input:x:104:caf\xe9'])
    assert (answer.state, answer.gid) == ('present', 104), answer
    answer, messages = _ask('group', 'input', [INPUT_104], getent_mode='extra')
    assert (answer.state, answer.gid) == ('present', 104), answer
    answer, messages = _ask('group', 'input', [b'input:x:000104:'])
    assert (answer.state, answer.gid) == ('present', 104), answer
    answer, messages = _ask('group', '-input', [INPUT_104])
    assert answer.state == 'unknown', answer
    saved_timeout = installer.host_tool_timeout_secs
    installer.host_tool_timeout_secs = 1
    try:
        answer, messages = _ask('group', 'input', [INPUT_104], getent_mode='hang')
    finally:
        installer.host_tool_timeout_secs = saved_timeout
    assert answer.state == 'unknown' and 'did not answer within 1 s' in answer.reason, answer
    assert answer.asked is False, answer
    answer, messages = _ask('user_gids', 'kestrel', [b'input:x:104:kestrel', b'video:x:39:'])
    assert (answer.state, answer.gids) == ('present', {1001, 104}), answer
    answer, messages = _ask('user_gids', 'nosuchuser', [INPUT_104])
    assert answer.state == 'unknown', answer
    return True


def test_missing_getent_falls_back_to_this_process():
    answer, messages = _ask('group', 'root', [], with_getent=False)
    assert answer.state == 'present' and answer.gid == 0, answer
    assert any(text.startswith('DEBUG: No \'getent\'') for text in messages), messages
    return True


def test_exists_is_the_shadow_tools_view():
    """Column-0 name on lines split on '\n' only: the same answers as main's text-mode regex
    except where main's read turned a CR into a line break."""
    cases = [
        (b'root:x:0:\ninput:x:104:\n', True),
        (b'root:x:0:\ninput:x:104:wren,kestrel', True),
        (b'root:x:0:\r\ninput:x:104:\r\n', True),
        (b'root:x:0:\ninput:x\n', True),
        (b'root:x:0:\npre:x:70:wren\rinput:x:104:\n', False),      # main: True
        (b'root:x:0:\nlast:x:1:\rinput:x:104:', False),          # main: True
        (b'root:x:0:\n input:x:104:\n', False),
        (b'root:x:0:\n\tinput:x:104:\n', False),
        (b'root:x:0:\n#input:x:104:\n', False),
        (b'root:x:0:\ninputs:x:900:\n', False),
        (b'root:x:0:\ninput\n', False),
        (b'', False),
    ]
    scratch = tempfile.mkdtemp(prefix='toshy-group-route-test-')
    saved_path = installer.etc_group_path
    try:
        installer.etc_group_path = os.path.join(scratch, 'group')
        for etc_bytes, expected in cases:
            with open(installer.etc_group_path, 'wb') as etc_file:
                etc_file.write(etc_bytes)
            assert installer.group_exists_in_etc_group('input') is expected, (etc_bytes, expected)
            with open(installer.etc_group_path, 'wb') as etc_file:
                etc_file.write(etc_bytes.replace(b'input', b'systemd-journal'))
            got = installer.group_exists_in_etc_group('systemd-journal')
            assert got is expected, (etc_bytes, 'systemd-journal')
        return True
    finally:
        installer.etc_group_path = saved_path
        shutil.rmtree(scratch)


def test_copy_bytes_and_line_start():
    for etc_bytes, expected_input in ((ETC_BASE, b'input:x:104:\n'),
                                      (ETC_BASE[:-1], b'\ninput:x:104:\n'),
                                      (ETC_BASE + b'last:x:2000:\r', b'\ninput:x:104:\n'),
                                      (b'', b'input:x:104:\n')):
        outcome, calls, messages, etc_after, etc_path = _run(etc_bytes, b'input:x:104:\n', [INPUT_104])
        assert calls[0] == (['sudo', 'tee', '-a', etc_path], expected_input), (etc_bytes, calls)
        assert outcome == 'continued', (etc_bytes, messages)
    return True


def test_absent_group_and_present_group():
    outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE, b'kvm:x:36:\ninput-x:x:9:\n', [],
                                                            distro_id='silverblue',
                                                            groupadd_fails=False)
    assert calls[0] == GROUPADD, calls
    assert "Group 'input' is not known to the system. Creating it with 'groupadd'." in messages, messages
    outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE + b'input:x:104:\n', None, [],
                                                            distro_id='debian')
    assert calls == [USERMOD] and 'Group "input" already exists.' in messages, (calls, messages)
    assert outcome == 'continued', messages
    return True


def test_missing_privilege_command_is_named():
    host = _Host(ETC_BASE, b'input:x:104:\n', [INPUT_104])
    messages = []

    def missing(cmd_lst, **kwargs):
        if cmd_lst[0] == 'sudo':
            raise FileNotFoundError(2, 'No such file or directory', cmd_lst[0])
        return subprocess.run(cmd_lst, **kwargs)
    recorder = _Recorder(host, False, True)
    recorder.run = missing
    try:
        with _Patched(host, recorder, messages, 'fedora'):
            try:
                installer.create_group('input')
                outcome = 'continued'
            except SystemExit:
                outcome = 'stopped'
    finally:
        host.close()
    joined = '\n'.join(messages)
    assert outcome == 'stopped' and "Could not run 'sudo' (No such file or directory)" in joined, joined
    return True


def _passive_check(resolved_lines, memberships='', etc_extra=b'', **host_options):
    host = _Host(ETC_BASE + etc_extra, None, resolved_lines, **host_options)
    with open(host.memberships, 'w') as membership_file:
        membership_file.write(memberships)
    messages = []
    try:
        with _Patched(host, _Recorder(host, False, True), messages, 'fedora'):
            installer.cnfg.input_group = 'input'
            installer.cnfg.user_name = 'kestrel'
            return installer.warn_if_missing_input_group(), '\n'.join(messages)
    finally:
        host.close()


def test_passive_input_group_check_asks_the_host():
    warned, joined = _passive_check([INPUT_104], 'kestrel input\n')
    assert warned is False and joined == '', joined
    warned, joined = _passive_check([b'input:x:104:kestrel'])
    assert warned is False and joined == '', joined
    warned, joined = _passive_check([INPUT_104])
    assert warned is True and "User 'kestrel' does not appear to be in the 'input' group" in joined, joined
    warned, joined = _passive_check([b'video:x:39:'])
    assert warned is True and "Group 'input' does not exist on this system." in joined, joined
    warned, joined = _passive_check([INPUT_104], getent_mode='exit3')
    assert warned is False and "WARN: Could not check that user 'kestrel' is in the 'input' group" in joined, joined
    assert 'does not exist' not in joined and 'None' not in joined, joined
    warned, joined = _passive_check([INPUT_104], with_getent=False)
    assert "DEBUG: No 'getent'" in joined, joined
    warned, joined = _passive_check([b'input:x:0:kestrel'])
    assert warned is True and "Group 'input' has GID 0, the GID of the 'root' group" in joined, joined
    warned, joined = _passive_check([INPUT_104], etc_extra=b'input:x:0:kestrel\n', getent_mode='exit3')
    assert warned is True and "Group 'input' has GID 0" in joined, joined
    return True


def _ask_with_tool(question, key, tool_name, script_body):
    """ask_host_resolver() with 'tool_name' replaced by a shell script."""
    host = _Host(b'', None, [INPUT_104])
    tool_path = os.path.join(host.tool_dir, tool_name)
    with open(tool_path, 'wb') as tool_file:
        tool_file.write(b'#!/bin/sh\n' + script_body + b'\n')
    os.chmod(tool_path, 0o755)
    messages = []
    try:
        with _Patched(host, _Recorder(host, False, True), messages, 'fedora'):
            return installer.ask_host_resolver(question, key), messages
    finally:
        host.close()


def test_tool_answers_in_odd_forms():
    """Digits are ASCII digits of bounded length; anything else is 'unknown' with the
    answer shown through ascii(), never a crash."""
    long_number = b'9' * 5000
    for tool_name, question, body, shown in (
            ('id', 'user_gids', b'printf "1001 104 \\302\\262\\n"', "'1001 104 \\xb2'"),
            ('id', 'user_gids', b'echo ' + long_number, "'" + '9' * 200 + "...'"),
            ('id', 'user_gids', b'echo 1001 4294967295', "'1001 4294967295'"),
            ('id', 'user_gids', b'echo', "''"),
            ('getent', 'group', b'echo ":::"', "':::'"),
            ('getent', 'group', b'echo "::::::"', "'::::::'"),
            ('getent', 'group', b'printf "input:x:\\302\\262:\\n"', "'input:x:\\xb2:'"),
            ('getent', 'group', b'echo input:x:10000000000:', "'input:x:10000000000:'"),
            ('getent', 'group', b'echo input:x:' + long_number + b':', "'input:x:" + '9' * 192 + "...'"),
            ('getent', 'group', b'echo', "''")):
        answer, messages = _ask_with_tool(question, 'input' if question == 'group' else 'kestrel',
                                            tool_name, body)
        assert answer.state == 'unknown' and answer.asked is True, (body[:40], answer)
        assert 'answered with exit code 0 and output ' + shown in answer.reason, (body[:40], answer.reason[:300])
    answer, messages = _ask_with_tool('user_gids', 'kestrel', 'id', b'echo 1001 104')
    assert answer.gids == {1001, 104}, answer
    return True


HANGING_GETENT = r"""#!{python}
import subprocess, sys, time
child = subprocess.Popen(['sleep', '20'])          # holds the stdout pipe after the kill
open({pid_path!r}, 'w').write(str(child.pid))
time.sleep(20)
"""


def test_hung_tool_is_cut_off_and_not_asked_again():
    """A 'getent' that hangs, with a child that keeps its stdout open: the wait is cut off
    at the limit, announced after the notice time, and later questions to the same tool
    get 'unknown' at once."""
    import time
    host = _Host(ETC_BASE, b'input:x:104:\n', [INPUT_104])
    pid_path = os.path.join(host.scratch, 'child.pid')
    with open(os.path.join(host.tool_dir, 'getent'), 'w') as tool_file:
        tool_file.write(HANGING_GETENT.format(python=sys.executable, pid_path=pid_path))
    recorder = _Recorder(host, True, True)
    messages = []
    saved = (installer.host_tool_timeout_secs, installer.host_tool_notice_secs)
    installer.host_tool_timeout_secs, installer.host_tool_notice_secs = 3, 1
    try:
        with _Patched(host, recorder, messages, 'fedora'):
            started = time.monotonic()
            try:
                installer.create_group('input')
                installer.add_user_to_group('input', 'kestrel')
                outcome = 'continued'
            except SystemExit:
                outcome = 'stopped'
            elapsed = time.monotonic() - started
    finally:
        installer.host_tool_timeout_secs, installer.host_tool_notice_secs = saved
        try:
            os.kill(int(open(pid_path).read()), 9)
        except (OSError, ValueError):
            pass
        host.close()
    joined = '\n'.join(messages)
    assert outcome == 'continued', joined
    assert elapsed < 3 + 2.5, (elapsed, joined)
    assert messages.count("Waiting for 'getent group input' to answer (up to 3 s)...") == 1, joined
    assert joined.count("Further checks with 'getent' are skipped in this run.") == 1, joined
    assert ("The system resolver could not be asked about group 'input' ('getent group input' "
            "did not answer within 3 s). Using GID 104 from '/usr/lib/group'.") in joined, joined
    assert "'getent' did not answer earlier in this run" in joined, joined
    return True


def test_unusable_answer_and_unasked_messages():
    """'could not be asked' only when the tool did not answer; an answer that cannot be
    used is shown. With neither the resolver nor '/usr/lib/group' naming the group,
    'groupadd' runs, and the message says why."""
    outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE, b'input:x:104:\n', [INPUT_104],
                                                            getent_mode='exit3')
    joined = '\n'.join(messages)
    assert ("The system resolver's answer about group 'input' could not be used ('getent group "
            "input' answered with exit code 3 and output ''). Using GID 104 from "
            "'/usr/lib/group'.") in joined, joined
    outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE, None, [INPUT_104],
                                                            distro_id='silverblue',
                                                            getent_mode='exit3',
                                                            groupadd_fails=False)
    joined = '\n'.join(messages)
    assert calls[0] == GROUPADD, calls
    assert ("The system resolver's answer about group 'input' could not be used ('getent group "
            "input' answered with exit code 3 and output ''), and '/usr/lib/group' does not "
            "list it. Creating it with 'groupadd'.") in joined, joined
    assert 'not known to the system' not in joined, joined
    return True

def _long_member_line(total_with_newline):
    """'input:x:104:' and a member list, exactly 'total_with_newline' bytes with the LF:
    'wren' and 'kestrel' with one longer name out of order, all valid names."""
    head = b'input:x:104:'
    names = [b'wren', b'kestrel', b'wren', b'heron', b'kestrel', b'wren', b'kestrel']
    members = []
    length = len(head) + 1
    index = 0
    while True:
        name = names[index % len(names)]
        added = len(name) + (1 if members else 0)
        if length + added + 12 > total_with_newline:
            break
        members.append(name)
        length += added
        index += 1
    filler = b'x' * (total_with_newline - length - 1)
    members.insert(len(members) // 3, b'sandpiper' + filler[9:] if len(filler) > 9 else filler)
    line = head + b','.join(members)
    assert len(line) + 1 == total_with_newline, (len(line), total_with_newline)
    return line


def test_tool_output_is_bounded_by_size():
    """At most host_tool_output_max bytes of a tool's answer are read: an answer of
    exactly that size (a long but valid member list) is used and written whole, one byte
    more is 'unknown' naming the command and the limit, and an endless writer is stopped."""
    limit = installer.host_tool_output_max
    at_limit = _long_member_line(limit)
    answer, messages = _ask('group', 'input', [at_limit])
    assert answer.state == 'present' and answer.gid == 104, repr(answer)[:200]
    outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE, b'input:x:104:\n', [at_limit])
    assert outcome == 'continued', messages[:4]
    assert calls[0] == (['sudo', 'tee', '-a', etc_path], b'input:x:104:\n'), len(calls[0][1] or b'')
    past_limit = _long_member_line(limit + 1)
    answer, messages = _ask('group', 'input', [past_limit])
    assert answer.state == 'unknown' and answer.asked is True, repr(answer)[:200]
    assert answer.reason == (f"'getent group input' wrote more than {limit} bytes of output "
                             "and was stopped"), answer.reason
    import time
    started = time.monotonic()
    answer, messages = _ask_with_tool('group', 'input', 'getent', b'exec yes input:x:104:')
    assert time.monotonic() - started < 5, time.monotonic() - started
    assert answer.state == 'unknown' and 'wrote more than' in answer.reason, answer
    answer, messages = _ask_with_tool('user_gids', 'kestrel', 'id', b'exec yes 104')
    assert answer.state == 'unknown' and "'id -G -- kestrel' wrote more than" in answer.reason, answer
    outcome, calls, messages, etc_after, etc_path = _run(ETC_BASE, b'input:x:104:\n', [past_limit])
    joined = '\n'.join(messages)
    assert outcome == 'continued' and calls[0][1] == b'input:x:104:\n', (outcome, joined[:400])
    assert ("The system resolver's answer about group 'input' could not be used "
            f"('getent group input' wrote more than {limit} bytes of output and was stopped). "
            "Using GID 104 from '/usr/lib/group'.") in joined, joined[:600]
    return True


BUSY_CHILD_GETENT = r"""#!{python}
import os, sys, time
child = os.fork()
if child == 0:
    os.close(1)                                     # the busy child does not hold the pipe
    while True:
        pass
open({pid_path!r}, 'w').write(str(child))
{tail}
"""


def _process_gone(pid, limit_secs=2.0):
    """True when 'pid' has exited (gone, or a zombie waiting for init) within limit_secs."""
    import time
    deadline = time.monotonic() + limit_secs
    while time.monotonic() < deadline:
        try:
            with open(f'/proc/{pid}/stat') as stat_file:
                if stat_file.read().rsplit(')', 1)[1].split()[0] == 'Z':
                    return True
        except OSError:
            return True
        time.sleep(0.05)
    return False


def _ask_with_python_tool(script_text, timeout_secs=2):
    import time
    host = _Host(b'', None, [INPUT_104])
    pid_path = os.path.join(host.scratch, 'child.pid')
    with open(os.path.join(host.tool_dir, 'getent'), 'w') as tool_file:
        tool_file.write(script_text.replace('{pid_path!r}', repr(pid_path)).replace('{python}', sys.executable))
    os.chmod(os.path.join(host.tool_dir, 'getent'), 0o755)
    messages = []
    saved = (installer.host_tool_timeout_secs, installer.host_tool_notice_secs)
    installer.host_tool_timeout_secs, installer.host_tool_notice_secs = timeout_secs, 1
    try:
        with _Patched(host, _Recorder(host, False, True), messages, 'fedora'):
            started = time.monotonic()
            answer = installer.ask_host_resolver('group', 'input')
            elapsed = time.monotonic() - started
        child_pid = int(open(pid_path).read())
        gone = _process_gone(child_pid)
        if not gone:
            os.kill(child_pid, 9)
        return answer, messages, elapsed, gone
    finally:
        installer.host_tool_timeout_secs, installer.host_tool_notice_secs = saved
        host.close()


def test_tool_process_group_is_killed():
    """A tool that hangs with a busy child: at the limit the whole process group is
    killed, so the child does not outlive the question; the same when the answer is too
    long, and when the tool exits leaving the child behind."""
    hanging = BUSY_CHILD_GETENT.replace('{tail}', 'time.sleep(30)')
    answer, messages, elapsed, gone = _ask_with_python_tool(hanging)
    assert answer.state == 'unknown' and answer.asked is False, answer
    assert gone and elapsed < 2 + 1, (gone, elapsed)
    endless = BUSY_CHILD_GETENT.replace('{tail}', "while True:\n    sys.stdout.write('input:x:104:' * 1000)")
    answer, messages, elapsed, gone = _ask_with_python_tool(endless)
    assert answer.state == 'unknown' and 'wrote more than' in answer.reason and gone, (answer, gone)
    exiting = BUSY_CHILD_GETENT.replace('{tail}', "print('input:x:104:')")
    answer, messages, elapsed, gone = _ask_with_python_tool(exiting)
    assert (answer.state, answer.gid) == ('present', 104) and gone, (answer, gone)
    return True


PIPE_HOLDING_GETENT = r"""#!/bin/sh
sleep 30 &
echo input:x:104:
{tail}
"""


def test_exited_tool_answer_is_used():
    """A tool that printed its answer and exited, while a child still holds the pipe: the
    answer is used after the grace read (host_tool_exit_grace_secs), not after the limit.
    A tool that printed an answer but is still running is cut off at the limit, and only
    then is it said not to have answered."""
    import time
    for tail, expected in (('exit 0', 'present'), ('sleep 30', 'unknown')):
        host = _Host(b'', None, [INPUT_104])
        with open(os.path.join(host.tool_dir, 'getent'), 'w') as tool_file:
            tool_file.write(PIPE_HOLDING_GETENT.replace('{tail}', tail))
        messages = []
        saved = installer.host_tool_timeout_secs
        installer.host_tool_timeout_secs = 3
        try:
            with _Patched(host, _Recorder(host, False, True), messages, 'fedora'):
                started = time.monotonic()
                answer = installer.ask_host_resolver('group', 'input')
                elapsed = time.monotonic() - started
        finally:
            installer.host_tool_timeout_secs = saved
            host.close()
        joined = '\n'.join(messages)
        assert answer.state == expected, (tail, answer)
        if expected == 'present':
            assert answer.gid == 104 and elapsed < 1.5, (elapsed, answer)
            assert 'did not answer' not in joined and 'Waiting' not in joined, joined
        else:
            assert 3 <= elapsed < 3 + 2.5 and 'did not answer within 3 s' in answer.reason, (elapsed, answer)
    return True


def main() -> int:
    test_fns = [
        test_fedora_shapes,
        test_clash_warning_names_both_groups,
        test_debian_hidden_line_stops_and_names_it,
        test_usermod_success_without_membership_stops,
        test_lib_fallback_composes_the_line,
        test_gid_zero_is_never_given,
        test_resolver_answer_gives_only_the_gid,
        test_tool_process_group_is_killed,
        test_exited_tool_answer_is_used,
        test_tool_answers_in_odd_forms,
        test_hung_tool_is_cut_off_and_not_asked_again,
        test_unusable_answer_and_unasked_messages,
        test_tool_output_is_bounded_by_size,
        test_unknown_answers_warn_and_name_the_hand_check,
        test_copy_not_found_afterwards_stops,
        test_tool_output_shapes,
        test_missing_getent_falls_back_to_this_process,
        test_exists_is_the_shadow_tools_view,
        test_copy_bytes_and_line_start,
        test_absent_group_and_present_group,
        test_missing_privilege_command_is_named,
        test_passive_input_group_check_asks_the_host,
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
