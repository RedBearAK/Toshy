__version__ = '20261227'

# remotekeys/portal_files.py
#
# The files that lead the desktop portal ('xdg-desktop-portal') to this program, and the desktop's
# own settings they are made from.
#
# The portal reads which back end serves which interface from '<desktop>-portals.conf' or
# 'portals.conf' in a list of folders, and a back end's bus name from '<name>.portal' (see
# portals.conf(5)). This program puts itself in front of the back end that these files name for
# remote control. Both files of its own are made in the user's runtime folder once it is ready:
#
#   $XDG_RUNTIME_DIR/remotekeys/portals.conf        the desktop's file with our line in it
#   $XDG_RUNTIME_DIR/remotekeys/remotekeys.portal   our bus name
#
# In the user's own configuration there are only links to them. While this program does not run
# the links lead nowhere, and the portal goes by the desktop's files as if we were not there.
# A file of the user's own in the place of a link is never touched.
#
# Two more files in that folder are for whoever starts this program, to see to when it has ended:
#   portal-attached     there while the running portal uses this program. That portal then has to be
#                       started again, as it reads its files only at its start.
#   sessions            the sessions that are open at the desktop's back end, a line for each with
#                       its bus name and the path. After a crash they have to be closed there:
#                       GNOME's back end keeps them, and the "remote control" sign with them.

import os
import re
import shutil

from collections import namedtuple
from gi.repository import Gio, GLib


REMOTE_INTERFACE    = 'org.freedesktop.impl.portal.RemoteDesktop'
OWN_NAME            = 'remotekeys'
OWN_LINE            = f'{REMOTE_INTERFACE}={OWN_NAME}'
OWN_PORTAL_FILE     = os.path.join(os.path.dirname(os.path.abspath(__file__)), f'{OWN_NAME}.portal')

_GROUP              = 'preferred'
_SUBFOLDER          = 'xdg-desktop-portal'
_desktop_name_rgx   = re.compile(r'[A-Za-z0-9_-]+')

SYSTEM_DATA_DIR     = '/usr/share'  # looked at whatever XDG_DATA_DIRS says

BackEnd = namedtuple('BackEnd', 'name bus_name')


class NotPossible(Exception):
    """There is no remote control here that this program could stand in front of."""


class PortalSettings:
    """The portal's settings files as the portal itself looks for them, without our own."""

    def __init__(self, environ, own_folder: 'str'):
        home = environ.get('HOME') or os.path.expanduser('~')
        self._own_folder = own_folder
        self.desktops = [name.lower() for name in environ.get('XDG_CURRENT_DESKTOP', '').split(':')
                         if _desktop_name_rgx.fullmatch(name)]
        self.config_home = _absolute(environ.get('XDG_CONFIG_HOME')) or os.path.join(home, '.config')
        self.data_home = _absolute(environ.get('XDG_DATA_HOME')) or os.path.join(home, '.local', 'share')
        config_dirs = _absolute_list(environ.get('XDG_CONFIG_DIRS')) or ['/etc/xdg']
        self._data_dirs = [self.data_home,
                           *(_absolute_list(environ.get('XDG_DATA_DIRS')) or ['/usr/local/share']),
                           SYSTEM_DATA_DIR]
        self._folders = [self.config_home, *config_dirs, '/etc', *self._data_dirs]
        self._files = self._read_files()

    @property
    def link_path(self) -> 'str':
        """The first file that the portal looks for."""
        prefix = f'{self.desktops[0]}-' if self.desktops else ''
        return os.path.join(self.config_home, _SUBFOLDER, f'{prefix}portals.conf')

    @property
    def portal_link_path(self) -> 'str':
        return os.path.join(self.data_home, _SUBFOLDER, 'portals', f'{OWN_NAME}.portal')

    def _read_files(self) -> 'list[tuple[str, GLib.KeyFile]]':
        """The settings files that count: in each folder the first that has settings."""
        found = []
        for folder in self._folders:
            for name in [f'{desktop}-portals.conf' for desktop in self.desktops] + ['portals.conf']:
                path = os.path.join(folder, _SUBFOLDER, name)
                if os.path.dirname(os.path.realpath(path)) == os.path.realpath(self._own_folder):
                    continue
                key_file = _load(path)
                if key_file is not None and key_file.has_group(_GROUP):
                    found.append((path, key_file))
                    break
        return found

    def back_end(self) -> 'BackEnd':
        """The back end that serves remote control on this desktop. Raises NotPossible."""
        implementations = self._implementations()
        for path, key_file in self._files:
            for key in (REMOTE_INTERFACE, 'default'):
                names = [name for name in _strings(key_file, _GROUP, key) if name != OWN_NAME]
                if 'none' in names:
                    raise NotPossible(f"remote control is switched off in '{path}'")
                for name in names:
                    if name == '*' and implementations:
                        return next(iter(implementations.values()))[0]
                    if name in implementations:
                        return implementations[name][0]
        for desktop in self.desktops:
            for back_end, use_in in implementations.values():
                if desktop in use_in:
                    return back_end
        raise NotPossible('this desktop has no remote control through the desktop portal')

    def _implementations(self) -> 'dict[str, tuple[BackEnd, list[str]]]':
        """The installed back ends with remote control by name, those for this desktop first, each
        with the desktops it names as its own."""
        found = {}
        for folder in self._data_dirs:
            folder = os.path.join(folder, _SUBFOLDER, 'portals')
            try:
                file_names = sorted(os.listdir(folder))
            except OSError:
                continue
            for file_name in file_names:
                name, extension = os.path.splitext(file_name)
                if extension != '.portal' or name == OWN_NAME or name in found:
                    continue
                key_file = _load(os.path.join(folder, file_name))
                bus_names = _strings(key_file, 'portal', 'DBusName') if key_file else []
                if (len(bus_names) == 1 and Gio.dbus_is_name(bus_names[0])
                        and REMOTE_INTERFACE in _strings(key_file, 'portal', 'Interfaces')):
                    use_in = [desktop.lower() for desktop in _strings(key_file, 'portal', 'UseIn')]
                    found[name] = (BackEnd(name, bus_names[0]), use_in)

        def order(item):
            name, (_back_end, use_in) = item
            return [desktop not in use_in for desktop in self.desktops], name
        return dict(sorted(found.items(), key=order))

    def own_settings(self) -> 'str':
        """The desktop's file with our line in it. The older portals read only the first file they
        find, so what else is in it has to be in ours as well."""
        merged = GLib.KeyFile()
        if self._files:
            path, first = self._files[0]
            text = first.to_data()[0]
            merged.load_from_data(text, len(text.encode()), GLib.KeyFileFlags.NONE)
            origin = f"from '{path}' "
        else:
            origin = ''
        merged.set_string(_GROUP, REMOTE_INTERFACE, OWN_NAME)
        return f'# Made {origin}by remotekeys at its start\n{merged.to_data()[0]}'

    def user_file_problem(self) -> 'str':
        """What the user has to do because a file of their own is where our link belongs; '' when
        nothing: our link is there, or their file names us."""
        path = self.link_path
        if not os.path.lexists(path) or self._is_own_link(path):
            return ''
        key_file = _load(path)
        if key_file is not None and OWN_NAME in _strings(key_file, _GROUP, REMOTE_INTERFACE):
            return ''
        return f"add this line to '{path}', below [{_GROUP}]: {OWN_LINE}"

    def _is_own_link(self, path: 'str') -> 'bool':
        return os.path.islink(path) and os.path.dirname(os.readlink(path)) == self._own_folder

    def make_links(self) -> 'None':
        """Link the places the portal looks at to our files, where nothing is there yet."""
        for path, target_name in ((self.link_path, 'portals.conf'),
                                  (self.portal_link_path, f'{OWN_NAME}.portal')):
            if not os.path.lexists(path):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                os.symlink(os.path.join(self._own_folder, target_name), path)


class RuntimeFolder:
    """Our folder in the user's runtime folder, which the system empties at the last logout."""

    def __init__(self, environ):
        base = environ.get('XDG_RUNTIME_DIR', '')
        if not os.path.isabs(base) or not os.path.isdir(base):
            raise OSError(f"no runtime folder (XDG_RUNTIME_DIR is '{base}')")
        self.path = os.path.join(base, OWN_NAME)
        os.makedirs(self.path, mode=0o700, exist_ok=True)

    def _file(self, name: 'str') -> 'str':
        return os.path.join(self.path, name)

    def write_portal_files(self, settings: 'str') -> 'None':
        shutil.copyfile(OWN_PORTAL_FILE, self._file(f'{OWN_NAME}.portal'))
        self._write('portals.conf', settings)

    def remove_portal_files(self) -> 'None':
        for name in ('portals.conf', f'{OWN_NAME}.portal'):
            self._remove(name)

    def save_sessions(self, back_end_name: 'str', paths) -> 'None':
        self._write('sessions', ''.join(f'{back_end_name} {path}\n' for path in paths))

    def mark_attached(self, attached: 'bool') -> 'None':
        if attached:
            self._write('portal-attached', '')
        else:
            self._remove('portal-attached')

    def _write(self, name: 'str', text: 'str') -> 'None':
        """All of it or nothing: the portal may read at any moment."""
        with open(self._file(f'{name}.new'), 'w', encoding='utf-8') as new_file:
            new_file.write(text)
        os.replace(self._file(f'{name}.new'), self._file(name))

    def _remove(self, name: 'str') -> 'None':
        try:
            os.unlink(self._file(name))
        except FileNotFoundError:
            pass


def _absolute(path: 'str | None') -> 'str':
    return path if path and os.path.isabs(path) else ''


def _absolute_list(paths: 'str | None') -> 'list[str]':
    return [path for path in (paths or '').split(':') if os.path.isabs(path)]


def _load(path: 'str') -> 'GLib.KeyFile | None':
    key_file = GLib.KeyFile()
    try:
        key_file.load_from_file(path, GLib.KeyFileFlags.NONE)
    except GLib.Error:
        return None
    return key_file


def _strings(key_file: 'GLib.KeyFile', group: 'str', key: 'str') -> 'list[str]':
    try:
        return list(key_file.get_string_list(group, key))
    except GLib.Error:
        return []

# End of file #
