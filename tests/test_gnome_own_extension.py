#!/usr/bin/env python3
"""
tests/test_gnome_own_extension.py

Toshy's own GNOME Shell extension ('toshy_common/gnome_own_extension.py'): which copy is chosen for
a version of GNOME Shell, how its folder is replaced, how GNOME Shell's lists of extensions are
changed, what the install, the uninstall and 'toshy-window-check' say and do in each state.

The copies are small stand-ins in a temporary folder. GNOME Shell is the one of
'tests/test_gnome_ext_install.py', which answers 'gdbus' command lines. 'gsettings' is a stand-in
with its text forms, as the real one prints them ('@as []' for an empty list, double quotes around
a text with an apostrophe).
"""
__version__ = '20261229'

import os
import sys
import json

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)
from tests.test_gnome_ext_install import FakeShell, info_dict

from toshy_common import gnome_own_extension as own
from toshy_common.gnome_ext_install import parse_gvariant_text

UUID = own.OWN_UUID
OLD_VERSIONS = ['3.32', '3.34', '3.36', '3.38', '40', '44']
NEW_VERSIONS = ['45', '46', '49', '51']
OTHERS = ['dash@example.org', "it's@example.org", 'dash@example.org', 'back\\slash@example.org', 'tab\there@example.org']


class FakeGsettings:
    """Runs 'gsettings' command lines on a dict of keys and Python values (or raw text)."""

    def __init__(self, enabled=(), disabled=(), all_off=False, **odd):
        self.values = {'enabled-extensions': list(enabled), 'disable-user-extensions': all_off,
                        'favorite-apps': ['org.gnome.Nautilus.desktop']}
        if disabled is not None:                # None: GNOME 3.32, without that key
            self.values['disabled-extensions'] = list(disabled)
        self.values.update({key.replace('_', '-'): value for key, value in odd.items()})
        self.keeps_writes = True
        self.refuses_writes = False
        self.before_get = None
        self.writes = []

    @staticmethod
    def text(value):
        if isinstance(value, bool):
            return str(value).lower()
        if isinstance(value, str):
            return value                        # raw text
        shown = [('"%s"' if "'" in entry else "'%s'") % entry.replace('\\', '\\\\').replace('\t', '\\t')
                    for entry in value]
        return '[' + ', '.join(shown) + ']' if shown else '@as []'

    def __call__(self, cmd_lst, _deadline_s):
        action, schema, *rest = cmd_lst[1:]
        assert (cmd_lst[0], schema) == ('/usr/bin/gsettings', 'org.gnome.shell'), cmd_lst
        if action == 'list-keys':
            return 0, '\n'.join(self.values).encode(), b''
        key = rest[0]
        if key not in self.values:
            return 1, b'', f'No such key \u201c{key}\u201d\n'.encode()
        if action == 'get':
            if self.before_get:
                self.before_get(key)
            return 0, (self.text(self.values[key]) + '\n').encode(), b''
        assert action == 'set', cmd_lst
        if self.refuses_writes:
            return 1, b'', b'The key is not writable\n'
        self.writes.append(key)
        if self.keeps_writes:
            self.values[key] = parse_gvariant_text(rest[1])
        return 0, b'', b''

    def settings(self):
        return own.ShellSettings('/usr/bin/gsettings', runner=self)


def write_copy(folder, versions, uuid=UUID, text='// stand-in\n'):
    folder.mkdir(parents=True)
    (folder / 'extension.js').write_text(text)
    (folder / 'metadata.json').write_text(json.dumps({'uuid': uuid, 'name': own.OWN_NAME, 'shell-version': versions}))


class Place:
    """Copies, a home and the installed folder in a temporary folder."""

    def __init__(self, root):
        self.home = str(root / 'home')
        self.copies = root / 'gnome-extension'
        write_copy(self.copies / 'from-3.32', OLD_VERSIONS, text='// old copy\n')
        write_copy(self.copies / 'from-45', NEW_VERSIONS, text='// new copy\n')
        self.target = root / 'home' / '.local' / 'share' / 'gnome-shell' / 'extensions' / UUID

    def install(self, shell, gsettings, session_type='wayland'):
        lines = []
        report = own.install_own_extension(str(self.copies), self.home, session_type, 'local_display',
                                            out=lines.append, bus=shell.bus(), settings=gsettings.settings(),
                                            sleep=shell.sleeps.append)
        return report, '\n'.join(lines)

    def files(self):
        """{name: content} of the installed folder, None if there is none"""
        if not self.target.is_dir():
            return None
        return {path.name: path.read_text() for path in self.target.iterdir()}

    def beside(self):
        return sorted(os.listdir(str(self.target.parent)))


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.delenv('XDG_DATA_HOME', raising=False)
    return Place(tmp_path)


# ---- the copies ----

@pytest.mark.parametrize('version, wanted', [
    ('3.30.2', None), ('3.32.2', 'from-3.32'), ('3.36.9', 'from-3.32'), ('3.37.3', None), ('3.38', 'from-3.32'),
    ('40.10', 'from-3.32'), ('40.beta', 'from-3.32'), ('44.0', 'from-3.32'), ('45.3', 'from-45'), ('51.2', 'from-45'),
    ('47.1', None), ('52.alpha', None), ('4', None), ('', None), ('unknown', None)])
def test_copy_by_version(place, version, wanted):
    folder = own.copy_for(own.shipped_copies(str(place.copies)), version)
    assert (folder and os.path.basename(folder)) == wanted


def test_copies_that_cannot_be_used_are_left_out(place):
    write_copy(place.copies / 'other-extension', ['47'], uuid='someone@example.org')
    write_copy(place.copies / 'no-script', ['47'])
    (place.copies / 'no-script' / 'extension.js').unlink()
    for name, text in (('cut-off', '{"uuid": "window-info@toshy.app", "shell'), ('a-list', '["47"]'),
                        ('no-versions', json.dumps({'uuid': UUID})), ('not-text', '\udcff')):
        write_copy(place.copies / name, ['47'])
        (place.copies / name / 'metadata.json').write_bytes(text.encode('utf-8', 'surrogateescape'))
    write_copy(place.copies / 'numbers', [47, '48', None])
    copies = own.shipped_copies(str(place.copies))
    assert [os.path.basename(folder) for folder, _versions in copies] == ['from-3.32', 'from-45', 'numbers']
    assert own.copy_for(copies, '47.1') is None and own.copy_for(copies, '48.7')
    assert own.shipped_copies(str(place.copies / 'nowhere')) == []


def test_version_without_a_copy(place):
    for version, wanted in (('54.1', "doesn't know GNOME 54 yet (it covers up to 51).\n  Update Toshy when"),
                            ('3.28.4', 'is not for GNOME 3.28 (it starts at 3.32).')):
        shell, gsettings = FakeShell(version=version), FakeGsettings(OTHERS)
        report, text = place.install(shell, gsettings)
        assert (report.state, report.covers, report.ready) == (own.NO_COPY, False, False)
        assert wanted in text, text
        assert gsettings.writes == [] and place.files() is None
    report, text = Place(place.copies / 'elsewhere').install(FakeShell(), FakeGsettings())
    assert report.state == own.NEXT_LOGIN, text


# ---- the folder ----

def test_replaced_folder_has_only_the_new_files(place, tmp_path):
    source = str(place.copies / 'from-45')
    own.put_in_place(source, str(place.target))
    assert place.files()['extension.js'] == '// new copy\n'
    (place.target / 'leftover.js').write_text('from an older version')
    (place.target / 'schemas').mkdir()
    os.chmod(source, 0o555)         # as in a Nix store
    try:
        own.put_in_place(source, str(place.target))
        assert os.access(str(place.target), os.W_OK)
    finally:
        os.chmod(source, 0o755)
    assert sorted(place.files()) == ['extension.js', 'metadata.json'] and place.beside() == [UUID]

    # A link to a checkout: the link goes, what it leads to stays
    checkout = tmp_path / 'checkout'
    place.target.rename(checkout)
    (checkout / 'notes.txt').write_text('mine')
    place.target.symlink_to(checkout)
    own.put_in_place(str(place.copies / 'from-3.32'), str(place.target))
    assert not place.target.is_symlink() and place.files()['extension.js'] == '// old copy\n'
    assert sorted(os.listdir(str(checkout))) == ['extension.js', 'metadata.json', 'notes.txt']
    assert place.beside() == [UUID]


@pytest.mark.parametrize('failing_call', [1, 2, 'copy'])
def test_failure_keeps_the_folder_that_was_there(place, monkeypatch, failing_call):
    own.put_in_place(str(place.copies / 'from-3.32'), str(place.target))
    real_rename, calls = os.rename, []

    def rename(source, target):
        calls.append(source)
        if len(calls) == failing_call:
            raise PermissionError(13, 'stand-in')
        real_rename(source, target)

    def copyfileobj(_source, target):
        target.write(b'// half')
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr(own.os, 'rename', rename)
    if failing_call == 'copy':
        monkeypatch.setattr(own.shutil, 'copyfileobj', copyfileobj)
    gsettings = FakeGsettings([UUID])
    report, text = place.install(FakeShell(), gsettings)
    assert report.state == own.FAILED and 'could not be put in place' in text, text
    assert not report.covers, 'the way to the other extensions is open'
    assert place.files()['extension.js'] == '// old copy\n' and '40' in place.files()['metadata.json']


def test_cut_off_between_the_renames(place):
    """The next run has the old folder back before it looks whether the user switched it off."""
    own.put_in_place(str(place.copies / 'from-3.32'), str(place.target))
    place.target.rename(place.target.parent / f'.{UUID}.old')
    (place.target.parent / f'.{UUID}.new').mkdir()
    gsettings = FakeGsettings(OTHERS, [UUID])
    report, _text = place.install(FakeShell(), gsettings)
    assert report.state == own.SWITCHED_OFF and gsettings.writes == []
    assert place.files()['extension.js'] == '// new copy\n' and place.beside() == [UUID]


# ---- GNOME Shell's lists ----

@pytest.mark.parametrize('enabled, disabled, wanted_enabled, wanted_disabled, writes', [
    ([], [], [UUID], [], 1),
    (OTHERS, ['x@example.org'], OTHERS + [UUID], ['x@example.org'], 1),
    (OTHERS, [UUID, 'x@example.org', UUID], OTHERS + [UUID], ['x@example.org'], 2),
    ([UUID, 'a@example.org', UUID], [], ['a@example.org', UUID], [], 1),
    (['a@example.org', UUID, 'b@example.org'], [], ['a@example.org', UUID, 'b@example.org'], [], 0),
    ([], None, [UUID], None, 1),
])
def test_switching_on_keeps_the_other_entries(enabled, disabled, wanted_enabled, wanted_disabled, writes):
    gsettings = FakeGsettings(enabled, disabled)
    settings = gsettings.settings()
    settings.switch_on()
    assert settings.is_on() and len(gsettings.writes) == writes
    assert gsettings.values['enabled-extensions'] == wanted_enabled
    assert gsettings.values.get('disabled-extensions') == wanted_disabled
    settings.forget()
    assert not settings.is_on() and UUID not in str(gsettings.values)
    assert gsettings.values['enabled-extensions'] == [entry for entry in enabled if entry != UUID]


@pytest.mark.parametrize('content', ["['cut", '', 'uint32 7', "[1, 'a']", "'one'", "{'a': 'b'}", '[' * 5000])
def test_list_that_cannot_be_read_is_not_written(place, content):
    gsettings = FakeGsettings(enabled_extensions=content)
    report, text = place.install(FakeShell(), gsettings)
    assert report.state == own.FAILED and "'enabled-extensions'" in text, text
    assert gsettings.writes == [] and place.files() is None


def test_an_entry_added_just_before_the_write_stays():
    gsettings = FakeGsettings(['a@example.org'])
    settings = gsettings.settings()
    assert not settings.is_on()
    gsettings.values['enabled-extensions'].append('new@example.org')       # the user, meanwhile
    settings.switch_on()
    assert gsettings.values['enabled-extensions'] == ['a@example.org', 'new@example.org', UUID]


def test_change_that_is_refused_or_not_kept(place):
    for attribute, value, reason in (('refuses_writes', True, 'The key is not writable'),
                                        ('keeps_writes', False, 'was not kept')):
        gsettings = FakeGsettings(OTHERS)
        setattr(gsettings, attribute, value)
        report, text = place.install(FakeShell(), gsettings)
        assert report.state == own.FAILED and reason in text, text
        assert place.files() is None, 'a folder would count as switched off by the user in the next run'


# ---- install ----

def test_first_install_then_an_update(place):
    shell, gsettings = FakeShell(version='49.10'), FakeGsettings(OTHERS)
    report, text = place.install(shell, gsettings)
    assert (report.state, report.covers, report.ready, report.others_running) == (own.NEXT_LOGIN, True, True, [])
    assert 'starts it at the next login' in text and 'X11' not in text, text
    assert place.files()['extension.js'] == '// new copy\n'
    assert gsettings.values['enabled-extensions'] == OTHERS + [UUID]
    assert not shell.dialogs and shell.sleeps == []

    # Run again before that login: the same answer, nothing written
    del gsettings.writes[:]
    assert place.install(shell, gsettings)[0].state == own.NEXT_LOGIN and gsettings.writes == []

    # After the login
    shell.installed[UUID] = info_dict(UUID, 1, True)
    (place.copies / 'from-45' / 'extension.js').write_text('// newer copy\n')
    report, text = place.install(shell, gsettings)
    assert report.state == own.RUNNING and 'GNOME Shell runs it' in text and 'login' not in text, text
    assert place.files()['extension.js'] == '// newer copy\n' and gsettings.writes == []

    # After a system upgrade the shell has the wrong copy loaded: a login is due again
    shell.version, shell.installed[UUID] = '3.36.9', info_dict(UUID, 4, True)
    assert place.install(shell, gsettings)[0].state == own.NEXT_LOGIN
    assert place.files()['extension.js'] == '// old copy\n'


@pytest.mark.parametrize('enabled, disabled, version', [
    ([UUID], [UUID, 'x@example.org'], '49.10'), (OTHERS, [UUID], '40.10'), (OTHERS, [], '51.2'), ([], None, '3.32.2')])
def test_switched_off_by_the_user_stays_off(place, enabled, disabled, version):
    own.put_in_place(str(place.copies / 'from-3.32'), str(place.target))
    gsettings = FakeGsettings(enabled, disabled)
    report, text = place.install(FakeShell({UUID: info_dict(UUID, 2, False)}, version=version), gsettings)
    assert (report.state, report.covers, report.ready) == (own.SWITCHED_OFF, True, False)
    assert gsettings.writes == [], gsettings.writes
    assert 'stays that way' in text and ('Tweaks' if version == '3.32.2' else f'enable {UUID}') in text, text
    if version == '51.2':
        assert place.files()['extension.js'] == '// new copy\n', 'its files are updated all the same'


def test_error_in_the_running_shell_is_told(place):
    own.put_in_place(str(place.copies / 'from-45'), str(place.target))
    gsettings = FakeGsettings([UUID])
    for info, wanted in ((info_dict(UUID, 3, True, error='TypeError: x is null\n  at enable\n'),
                            '  GNOME Shell could not run it so far (error: TypeError: x is null at enable).\n'),
                            (info_dict(UUID, 3, True), '  GNOME Shell could not run it so far (error).\n')):
        for _run in range(2):           # on every run, as long as the shell reports it
            report, text = place.install(FakeShell({UUID: info}), gsettings)
            assert report.state == own.NEXT_LOGIN and wanted + '  GNOME Shell starts it at the next login.' in text, text
    for info in ({}, info_dict(UUID, 1, True), info_dict(UUID, 4, True)):
        assert 'could not run it' not in place.install(FakeShell({UUID: info} if info else {}), gsettings)[1], info


def test_removed_folder_is_a_new_start(place):
    gsettings = FakeGsettings(OTHERS, [UUID])
    # The running shell still knows it, and starts it when the setting changes
    shell = FakeShell({UUID: info_dict(UUID, 2, False)})
    shell.settle_after[UUID] = 2
    report, _text = place.install(shell, gsettings)
    assert report.state == own.RUNNING and len(shell.sleeps) == 2
    assert gsettings.values['disabled-extensions'] == [] and place.files()


def test_other_extensions_and_the_main_switch(place):
    running = {uuid: info_dict(uuid, state, state == 1, name) for uuid, state, name in (
        ('xremap@k0kubun.com', 1, 'Xremap'), ('window-calls-extended@hseliger.eu', 2, 'Window Calls Extended'))}
    shell, gsettings = FakeShell(running), FakeGsettings(list(running))
    report, text = place.install(shell, gsettings)
    assert report.state == own.NEXT_LOGIN and report.others_running == ['Xremap']
    assert "Leaving 'Xremap' as it is" in text, text
    assert gsettings.values['enabled-extensions'] == list(running) + [UUID]
    assert not [call for call in shell.calls if 'Enable' in call[0] or 'Install' in call[0]]

    gsettings.values['disable-user-extensions'] = True
    report, text = place.install(shell, gsettings)
    assert (report.state, report.covers, report.ready) == (own.ALL_OFF, True, False)
    assert 'extensions are switched off in GNOME' in text and 'disable-user-extensions false' in text, text
    assert gsettings.values['disable-user-extensions'] is True


def test_x11_session(place):
    report, text = place.install(FakeShell(), FakeGsettings(), session_type='x11')
    assert report.state == own.NEXT_LOGIN and 'only in a Wayland session' in text and place.files(), text


def test_without_a_shell_nothing_is_said_or_done(place, monkeypatch, capsys):
    def install(own_session, which, **kwargs):
        return own.install_own_extension(str(place.copies), place.home, 'wayland', own_session, which=which, **kwargs)

    def never(*_args):
        raise AssertionError('no bus is known, so none may be asked')

    monkeypatch.delenv('DBUS_SESSION_BUS_ADDRESS')
    monkeypatch.setattr(own, 'run_quick', never)
    monkeypatch.setattr(own, 'ShellExtensionsBus', never)
    assert install('over_ssh', lambda name: f'/usr/bin/{name}').state == own.NO_SHELL
    assert install('local_display', lambda _name: None).state == own.NO_SHELL
    for error in ('Error: GDBus.Error:org.freedesktop.DBus.Error.ServiceUnknown: The name\n', 'Error: Timeout was reached\n'):
        shell = FakeShell(version_error=(1, b'', error.encode()))
        report = install('over_ssh', None, bus=shell.bus())
        assert report.state == own.NO_SHELL and not report.covers
    assert place.files() is None and capsys.readouterr() == ('', '')


def test_no_gsettings(place):
    lines = []
    report = own.install_own_extension(str(place.copies), place.home, 'wayland', 'local_display', out=lines.append,
                                        bus=FakeShell().bus(), which=lambda _name: None)
    assert report.state == own.FAILED and "'gsettings' was not found" in lines[-1] and place.files() is None


def test_data_folder_of_the_user(monkeypatch):
    for usable in ('/data/share', '/data/snapshots/share', '/home/someone/snap-data'):
        monkeypatch.setenv('XDG_DATA_HOME', usable)
        assert own.extension_folder('/home/someone') == f'{usable}/gnome-shell/extensions/{UUID}'
    # In the terminal of an editor's snap, the variable names the snap's own folder
    for unusable in ('', 'relative/share', '/home/someone/snap/code/207/.local/share'):
        monkeypatch.setenv('XDG_DATA_HOME', unusable)
        assert own.extension_folder('/home/someone') == f'/home/someone/.local/share/gnome-shell/extensions/{UUID}'


# ---- uninstall ----

def test_uninstall_takes_only_our_own(place):
    own.put_in_place(str(place.copies / 'from-45'), str(place.target))
    neighbour = place.target.parent / 'xremap@k0kubun.com'
    neighbour.mkdir()
    (place.target.parent / f'.{UUID}.new').mkdir()
    gsettings, lines = FakeGsettings(['xremap@k0kubun.com', UUID, 'xremap@k0kubun.com'], [UUID, 'x@example.org']), []
    # Also from another desktop, where an earlier GNOME left it
    assert own.remove_own_extension(place.home, False, out=lines.append, settings=gsettings.settings()) == []
    assert gsettings.values['enabled-extensions'] == ['xremap@k0kubun.com'] * 2
    assert gsettings.values['disabled-extensions'] == ['x@example.org']
    assert place.beside() == ['xremap@k0kubun.com'] and len(lines) == 1

    # Again: nothing to do, nothing to say
    del gsettings.writes[:]
    assert own.remove_own_extension(place.home, True, out=lines.append, settings=gsettings.settings()) == []
    assert gsettings.writes == [] and len(lines) == 1


def test_uninstall_without_the_settings(place):
    def never(_name):
        raise AssertionError('nothing to look for outside GNOME when there is no folder')

    assert own.remove_own_extension(place.home, False, which=never) == []
    assert own.remove_own_extension(place.home, True, which=lambda _name: None) == [], 'no word when nothing is there'
    own.put_in_place(str(place.copies / 'from-45'), str(place.target))
    problems = own.remove_own_extension(place.home, True, out=lambda _line: None, which=lambda _name: None)
    assert len(problems) == 1 and "'gsettings' was not found" in problems[0] and place.beside() == []


# ---- toshy-window-check ----

@pytest.mark.parametrize('info, folder, version, main_switch, wanted', [
    (info_dict(UUID, 1, True), True, '49.1', True, ['runs. Toshy asks it first']),
    (info_dict(UUID, 2, False), True, '49.1', True, ['is switched off', f'gnome-extensions enable {UUID}']),
    (info_dict(UUID, 6), True, '3.32.2', 'no-property', ['is switched off', 'GNOME Tweaks']),
    (info_dict(UUID, 3, True, error='TypeError: x is null'), True, '49.1', True,
        ['error: TypeError: x is null', 'toshy-reinstall', 'open an issue']),
    (info_dict(UUID, 4, True), True, '46.0', True, ['is out of date', 'not for GNOME 46.0', 'toshy-reinstall']),
    (info_dict(UUID, 4, True), True, '54.1', True, ["doesn't know GNOME 54 yet", 'One of the other extensions']),
    ({}, True, '49.1', True, ['has not loaded it yet', 'Log out']),
    ({}, False, '49.1', True, ['is not installed', 'toshy-reinstall']),
    ({}, False, '54.1', True, ["doesn't know GNOME 54 yet", 'One of the other extensions']),
    (info_dict(UUID, 6, True), True, '49.1', False, ['extensions are switched off in GNOME', 'disable-user-extensions false']),
    (info_dict(UUID, 7, True), True, '49.1', True, ['state: disabling', 'Log out']),
])
def test_state_text(place, info, folder, version, main_switch, wanted):
    if folder:
        own.put_in_place(str(place.copies / 'from-45'), str(place.target))
    shell = FakeShell({UUID: info} if info else {}, version=version, user_extensions=main_switch)
    text = own.own_extension_state_text(str(place.copies), place.home, bus=shell.bus(),
                                        settings=FakeGsettings([UUID]).settings())
    assert own.OWN_NAME in text and all(part in text for part in wanted), text
    assert max(len(line) for line in text.splitlines()) <= 100, text


def test_state_text_while_another_one_runs(place):
    """Before the login that starts Toshy's own, Toshy works if one of the others runs."""
    own.put_in_place(str(place.copies / 'from-45'), str(place.target))
    xremap, calls = 'xremap@k0kubun.com', 'window-calls-extended@hseliger.eu'
    runs, off = 1, 2
    cases = [
        ({xremap: runs}, "Until then Toshy works with 'Xremap'."),
        ({xremap: off, calls: runs}, "Until then Toshy works with 'Window Calls Extended'."),
        ({calls: runs, 'dash@example.org': runs, xremap: runs}, 'Until then Toshy works with one of the others that run now.'),
        ({xremap: off, 'dash@example.org': runs}, None),
    ]
    for states, wanted in cases:
        shell = FakeShell({uuid: info_dict(uuid, state) for uuid, state in states.items()})
        text = own.own_extension_state_text(str(place.copies), place.home, bus=shell.bus())
        if wanted:
            assert wanted in text and 'is installed\nand takes over at the next login' in text, text
            assert 'Log out' not in text and 'not loaded' not in text, text
        else:
            assert 'has not loaded it yet' in text and 'Until then' not in text, text
        assert max(len(line) for line in text.splitlines()) <= 100, text
    # The list cannot be read: the plain advice
    shell = FakeShell({xremap: info_dict(xremap, 1)}, list_error=(1, b'', b'Error: no list\n'))
    assert 'has not loaded it yet' in own.own_extension_state_text(str(place.copies), place.home, bus=shell.bus())


def test_state_text_by_the_setting_alone(place):
    """GNOME 3.32 has no property for the main switch, and lists every extension as off then."""
    def text(**settings):
        shell = FakeShell({UUID: info_dict(UUID, 2)}, version='3.32.2', user_extensions='no-property')
        return own.own_extension_state_text(str(place.copies), place.home, bus=shell.bus(), **settings)

    gsettings = FakeGsettings([UUID], disabled=None, all_off=True)
    assert 'extensions are switched off in GNOME' in text(settings=gsettings.settings())
    gsettings.values['disable-user-extensions'] = False
    assert 'GNOME Tweaks' in text(settings=gsettings.settings())
    del gsettings.values['disable-user-extensions']
    assert 'GNOME Tweaks' in text(settings=gsettings.settings())
    broken = own.ShellSettings('/usr/bin/gsettings', runner=lambda _cmd_lst, _deadline_s: (1, b'', b'No such schema'))
    assert 'GNOME Tweaks' in text(settings=broken)
    assert 'GNOME Tweaks' in text(which=lambda _name: None)


def test_state_text_without_a_shell(place):
    shell = FakeShell(version_error=(1, b'', b'Error: Timeout was reached\n'))
    assert 'does not answer' in own.own_extension_state_text(str(place.copies), place.home, bus=shell.bus())
    assert "'gdbus' was not found" in own.own_extension_state_text(str(place.copies), place.home, which=lambda _name: None)


# End of file #
