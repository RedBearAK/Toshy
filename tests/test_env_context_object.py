#!/usr/bin/env python3
"""
tests/test_env_context_object.py

Checks the EnvironmentContext result object and detect_environment(): the object carries the
detector's values (including None), assigning to or deleting a field raises, reading a misspelled
field raises AttributeError, replace() returns a changed copy and leaves the original alone,
from_mapping() takes only the field names from any mapping, two objects with the same field values
compare and hash equal (and never equal a dict or None), and EnvironmentInfo.get_env_info()
still returns the same dict keys as before. The detector's methods are patched, so no real detection runs and the host's release
files are never read. With no desktop detected and with no release file giving an ID, the detector
returns the word 'none_detected' for the desktop (and its version) and for the distro values, and
every one of the ten values is a non-empty, stripped, lower-case string, as it also is when the
release file, session type and desktop name are given with capitals and spaces; those cases patch
os.environ (a copy without
the desktop variables, restored after), the process checks and the release files. The session
type is kept lower-cased when found (even when it is neither 'x11' nor 'wayland', with an error
logged) and is 'none_detected' instead of an exception when nothing is found; those cases also
patch the module's 'subprocess', 'time' and 'error' names, so nothing runs or waits. The
fallback's 'ps ax' listings hold no grep line, as when 'ps' read the process table before grep
started: no display server gives 'none_detected', an Xorg process 'x11', and an Xwayland or
Wayland compositor process 'wayland'. A table of
desktop strings checks that a name key matches a whole name or a part of one between separators,
not a fragment inside a longer word, and that a name matching no key is stored lower-cased. A
window manager found through the desktop's row of the window manager table, through the scan of
the whole table or through the LXQt session file is stored lower-cased, while the process check
still gets the spelling it was given, and nothing found gives 'wm_unidentified_by_logic';
those cases patch the process check and HOME (a temporary folder for the LXQt session file).

Runnable standalone (accumulates a score in main) and collectable by pytest (each test asserts and
returns a bool).
"""
__version__ = '20261212'

import os
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from toshy_common import env_context
from toshy_common.env_context import EnvironmentContext, EnvironmentInfo, detect_environment


EXPECTED_KEYS = (
    'DISTRO_NAME',
    'DISTRO_ID',
    'DISTRO_VER',
    'VARIANT_ID',
    'SESSION_TYPE',
    'DESKTOP_ENV',
    'DE_MAJ_VER',
    'WINDOW_MGR',
    'distro_mjr_ver',
    'distro_mnr_ver',
)

SAMPLE_VALUES = {
    'DISTRO_NAME':      'Example Linux',
    'DISTRO_ID':        'examplelinux',
    'DISTRO_VER':       '42.1',
    'VARIANT_ID':       None,
    'SESSION_TYPE':     'wayland',
    'DESKTOP_ENV':      'mate',
    'DE_MAJ_VER':       '1',
    'WINDOW_MGR':       'polo',
    'distro_mjr_ver':   '42',
    'distro_mnr_ver':   '1',
}


def _report(label_str: str, ok: bool) -> bool:
    print(f"  [{'ok  ' if ok else 'FAIL'}] {label_str}")
    return ok


def _finish(name_str: str, results_lst: 'list[bool]') -> bool:
    all_ok = all(results_lst)
    assert all_ok, f'{name_str}: {results_lst.count(False)} check(s) failed'
    return all_ok


class _PatchedDetector:
    """Replace EnvironmentInfo methods for the duration of a 'with' block."""

    def __init__(self, **replacements):
        self.replacements = replacements
        self.saved = {}

    def __enter__(self):
        for name, replacement in self.replacements.items():
            self.saved[name] = EnvironmentInfo.__dict__[name]
            setattr(EnvironmentInfo, name, replacement)
        return self

    def __exit__(self, *exc_info):
        for name, original in self.saved.items():
            setattr(EnvironmentInfo, name, original)
        return False


def _no_release_files(self):
    return {}


def _fixed_env_info(self):
    return dict(SAMPLE_VALUES)


def _detect_with_sample_values():
    with _PatchedDetector(read_release_files=_no_release_files, get_env_info=_fixed_env_info):
        return detect_environment()


def test_object_carries_detector_values() -> bool:
    print('test_object_carries_detector_values')
    env_ctx = _detect_with_sample_values()
    results_lst = [
        _report('detect_environment() returns an EnvironmentContext',
                isinstance(env_ctx, EnvironmentContext)),
        _report('every field equals the detector value, None included',
                all(getattr(env_ctx, name) == value for name, value in SAMPLE_VALUES.items())),
        _report('VARIANT_ID stays None, no fallback string', env_ctx.VARIANT_ID is None),
        _report('as_dict() gives back the detector dict', env_ctx.as_dict() == SAMPLE_VALUES),
    ]
    return _finish('test_object_carries_detector_values', results_lst)


def _raises_attribute_error(action) -> bool:
    try:
        action()
    except AttributeError:
        return True
    return False


def test_fields_are_read_only() -> bool:
    print('test_fields_are_read_only')
    env_ctx = _detect_with_sample_values()
    results_lst = [
        _report('assigning to a field raises AttributeError',
                _raises_attribute_error(lambda: setattr(env_ctx, 'DESKTOP_ENV', 'kde'))),
        _report('the field keeps its value after the failed assignment',
                getattr(env_ctx, 'DESKTOP_ENV', None) == 'mate'),
        _report('assigning a new attribute raises AttributeError',
                _raises_attribute_error(lambda: setattr(env_ctx, 'extra_field', 'value'))),
        _report('deleting a field raises AttributeError',
                _raises_attribute_error(lambda: delattr(env_ctx, 'WINDOW_MGR'))),
        _report('the field is still there after the failed delete', getattr(env_ctx, 'WINDOW_MGR', None) == 'polo'),
    ]
    return _finish('test_fields_are_read_only', results_lst)


def test_misspelled_field_raises() -> bool:
    print('test_misspelled_field_raises')
    env_ctx = _detect_with_sample_values()
    results_lst = [
        _report("reading 'DESKTOP_EVN' raises AttributeError",
                _raises_attribute_error(lambda: env_ctx.DESKTOP_EVN)),
        _report("reading lower-case 'desktop_env' raises AttributeError",
                _raises_attribute_error(lambda: env_ctx.desktop_env)),
    ]
    try:
        EnvironmentContext(DESKTOP_EVN='mate')
        unknown_rejected = False
    except TypeError:
        unknown_rejected = True
    results_lst.append(_report('constructing with a misspelled field raises TypeError', unknown_rejected))
    return _finish('test_misspelled_field_raises', results_lst)


def test_replace_returns_changed_copy() -> bool:
    print('test_replace_returns_changed_copy')
    env_ctx = _detect_with_sample_values()
    changed_ctx = env_ctx.replace(DESKTOP_ENV='kde', DE_MAJ_VER='6')
    expected_dct = dict(SAMPLE_VALUES, DESKTOP_ENV='kde', DE_MAJ_VER='6')
    results_lst = [
        _report('replace() returns an EnvironmentContext', isinstance(changed_ctx, EnvironmentContext)),
        _report('replace() returns a new object', changed_ctx is not env_ctx),
        _report('the changed fields carry the new values, the rest are copied',
                changed_ctx.as_dict() == expected_dct),
        _report('the original object is unchanged', env_ctx.as_dict() == SAMPLE_VALUES),
        _report('replace() can set a field to None', env_ctx.replace(WINDOW_MGR=None).WINDOW_MGR is None),
        _report('replace() with no changes gives an equal copy',
                env_ctx.replace().as_dict() == SAMPLE_VALUES),
    ]
    try:
        env_ctx.replace(DESKTOP_EVN='kde')
        unknown_rejected = False
    except TypeError:
        unknown_rejected = True
    results_lst.append(_report('replace() with a misspelled field raises TypeError', unknown_rejected))
    results_lst.append(_report('the original is unchanged after the rejected replace()',
                               env_ctx.as_dict() == SAMPLE_VALUES))
    return _finish('test_replace_returns_changed_copy', results_lst)


def test_from_mapping_takes_field_names() -> bool:
    print('test_from_mapping_takes_field_names')
    config_globals_dct = {
        'DESKTOP_ENV':  'gnome',
        'DE_MAJ_VER':   '48',
        'WINDOW_MGR':   'mutter',
        'keymap':       object(),
        'desktop_env':  'lower-case name that is not a field',
    }
    env_ctx = EnvironmentContext.from_mapping(config_globals_dct)
    missing_names = [name for name in EXPECTED_KEYS if name not in config_globals_dct]
    results_lst = [
        _report('from_mapping() returns an EnvironmentContext', isinstance(env_ctx, EnvironmentContext)),
        _report('the given fields carry their values',
                (env_ctx.DESKTOP_ENV, env_ctx.DE_MAJ_VER, env_ctx.WINDOW_MGR) == ('gnome', '48', 'mutter')),
        _report('every missing field is None',
                all(getattr(env_ctx, name) is None for name in missing_names)),
        _report('keys that are not fields are ignored, not added',
                sorted(env_ctx.as_dict()) == sorted(EXPECTED_KEYS)),
        _report('from_mapping() of the full detector dict gives every value back',
                EnvironmentContext.from_mapping(SAMPLE_VALUES).as_dict() == SAMPLE_VALUES),
        _report('from_mapping() of an empty mapping gives all None',
                all(value is None for value in EnvironmentContext.from_mapping({}).as_dict().values())),
    ]
    return _finish('test_from_mapping_takes_field_names', results_lst)


def test_equality_by_field_values() -> bool:
    print('test_equality_by_field_values')
    first_ctx = EnvironmentContext(**SAMPLE_VALUES)
    second_ctx = EnvironmentContext.from_mapping(dict(SAMPLE_VALUES))
    differing_ctx = first_ctx.replace(WINDOW_MGR='kwin_wayland')
    unchanged_copy = first_ctx.replace()
    try:
        equals_dict = first_ctx == SAMPLE_VALUES
        equals_none = first_ctx == None     # noqa: E711, the comparison itself is under test
        foreign_compare_raised = False
    except Exception:
        equals_dict = equals_none = None
        foreign_compare_raised = True
    results_lst = [
        _report('two objects with the same field values compare equal', first_ctx == second_ctx),
        _report('they are not reported unequal', not (first_ctx != second_ctx)),
        _report('they hash the same', hash(first_ctx) == hash(second_ctx)),
        _report('a set of the two holds one object', len({first_ctx, second_ctx}) == 1),
        _report('one differing field compares unequal',
                differing_ctx != first_ctx and not (differing_ctx == first_ctx)),
        _report('replace() with no changes equals the original', unchanged_copy == first_ctx),
        _report('and is a different object', unchanged_copy is not first_ctx),
        _report('comparing with a dict or None does not raise', not foreign_compare_raised),
        _report('a dict of the same values is not equal', equals_dict is False),
        _report('None is not equal', equals_none is False),
    ]
    return _finish('test_equality_by_field_values', results_lst)


def _no_detection(self):
    return None


def test_get_env_info_keys_unchanged() -> bool:
    print('test_get_env_info_keys_unchanged')
    getter_names = [name for name in EnvironmentInfo.__dict__ if name.startswith('_get_')]
    replacements = {name: _no_detection for name in getter_names}
    replacements['read_release_files'] = _no_release_files
    with _PatchedDetector(**replacements):
        env_info_dct = EnvironmentInfo().get_env_info()
    results_lst = [
        _report('the detector methods were found and patched', len(getter_names) >= 8),
        _report('get_env_info() still returns a dict', type(env_info_dct) is dict),
        _report('the dict keys are the same ten keys as before',
                sorted(env_info_dct) == sorted(EXPECTED_KEYS)),
        _report('the object fields match the dict keys',
                sorted(EnvironmentContext.__slots__) == sorted(EXPECTED_KEYS)),
        _report('the module exports detect_environment', callable(env_context.detect_environment)),
    ]
    return _finish('test_get_env_info_keys_unchanged', results_lst)


# Environment variables the desktop detection reads. The test environment drops all of
# them and sets only what a case names, so the host's own desktop is never seen.
DESKTOP_ENV_VARS = (
    'XDG_CURRENT_DESKTOP',
    'XDG_SESSION_DESKTOP',
    'DESKTOP_SESSION',
    'WAYFIRE_SOCKET',
    'WAYFIRE_CONFIG_FILE',
    'KDE_SESSION_VERSION',
    'SWAYSOCK',
    'HYPRLAND_INSTANCE_SIGNATURE',
)

# Environment variables the session type detection reads, dropped in the same way.
SESSION_ENV_VARS = (
    'XDG_SESSION_TYPE',
    'WAYLAND_DISPLAY',
    'DISPLAY',
)


class _PatchedEnviron:
    """Swap os.environ contents for a copy without the desktop and session variables,
    plus the given values, for the duration of a 'with' block; restore the original after."""

    def __init__(self, **extra_vars):
        self.extra_vars = extra_vars
        self.saved_environ = None

    def __enter__(self):
        self.saved_environ = dict(os.environ)
        test_environ = {name: value for name, value in self.saved_environ.items()
                        if name not in DESKTOP_ENV_VARS + SESSION_ENV_VARS}
        test_environ.update(self.extra_vars)
        os.environ.clear()
        os.environ.update(test_environ)
        return self

    def __exit__(self, *exc_info):
        os.environ.clear()
        os.environ.update(self.saved_environ)
        return False


# 'ps ax' listings for the session type fallback. None of them holds a grep line, as when
# 'ps' read the process table before a 'grep' in the same pipeline had started.
_PS_HEADER = '    PID TTY      STAT   TIME COMMAND'

QUIET_LISTING = '\n'.join((
    _PS_HEADER,
    '      1 ?        Ss     0:01 /sbin/init',
    '    212 ?        Ss     0:00 /usr/sbin/sshd -D',
    '    305 pts/0    Ss     0:00 -bash',
    '    498 pts/0    S+     0:02 python3 /opt/example/toshy_config.py',
    '    305 pts/0    Ss     0:00 -bash',
)) + '\n'

XORG_LISTING = '\n'.join((
    _PS_HEADER,
    '      1 ?        Ss     0:01 /sbin/init',
    '    840 tty7     Ssl+   0:09 /usr/lib/xorg/Xorg :0 -seat seat0 vt7 -nolisten tcp',
    '    902 ?        S      0:00 icewm-session',
)) + '\n'

XWAYLAND_LISTING = '\n'.join((
    _PS_HEADER,
    '      1 ?        Ss     0:01 /sbin/init',
    '   1377 ?        Sl     0:03 /usr/bin/Xwayland :1 -rootless -terminate',
)) + '\n'

COMPOSITOR_AND_GREETER_LISTING = '\n'.join((
    _PS_HEADER,
    '   2211 tty2     Ssl+   0:02 /usr/bin/XORG.bin -nolisten tcp -seat seat0 vt2',
    '   3020 ?        Ssl    1:14 /usr/bin/kwin_wayland_wrapper --xwayland',
    '      1 ?        Ss     0:01 /sbin/init',
)) + '\n'


class _ListingGrepPopen:
    """Stand-in for subprocess.Popen in a 'ps ax | grep -i -c <word>' pipeline: the 'ps'
    side gives the listing, the 'grep' side counts the listing's lines holding the word."""

    listing = QUIET_LISTING

    def __init__(self, cmd_lst, *args, stdin=None, **kwargs):
        self.cmd_lst = cmd_lst
        self.stdout = self

    def close(self):
        pass

    def communicate(self):
        word = self.cmd_lst[-1].casefold()
        count = sum(1 for line in self.listing.splitlines() if word in line.casefold())
        return (f'{count}\n'.encode(), None)


class _NothingRunningSubprocess:
    """Stand-in for the env_context module's 'subprocess' name: 'ps ax' gives a listing
    (no display server unless a test sets another one) and every other command fails as
    'pgrep' does when it finds no process, so the desktop process check finds nothing."""

    CalledProcessError = env_context.subprocess.CalledProcessError
    PIPE = env_context.subprocess.PIPE
    Popen = _ListingGrepPopen

    @staticmethod
    def check_output(*args, **kwargs):
        if args and args[0] == ['ps', 'ax']:
            return _ListingGrepPopen.listing.encode()
        raise env_context.subprocess.CalledProcessError(1, args[0] if args else 'command')


class _RecordingTime:
    """Stand-in for the env_context module's 'time' name: sleep() only records."""

    def __init__(self):
        self.sleep_calls = []

    def sleep(self, seconds):
        self.sleep_calls.append(seconds)


class _PatchedModuleSubprocess:
    """Replace the env_context module's 'subprocess', 'time' and 'error' names for a
    'with' block, so nothing runs, nothing waits, and error log lines are recorded."""

    def __enter__(self):
        self.saved_subprocess = env_context.subprocess
        self.saved_time = env_context.time
        self.saved_error = env_context.error
        self.recording_time = _RecordingTime()
        self.error_lines = []
        env_context.subprocess = _NothingRunningSubprocess
        env_context.time = self.recording_time
        env_context.error = lambda message, *args, **kwargs: self.error_lines.append(message)
        return self

    def __exit__(self, *exc_info):
        env_context.subprocess = self.saved_subprocess
        env_context.time = self.saved_time
        env_context.error = self.saved_error
        return False


def _not_running(self, *args):
    return False


def _example_release_files(self):
    return {'/etc/os-release': [
        'NAME="Example Linux"',
        'ID=examplelinux',
        'VERSION_ID="42.1"',
        'VARIANT_ID=workstation',
    ]}


def _release_files_without_id(self):
    return {'/etc/os-release': [
        'HOME_URL="https://example.invalid/"',
        'ANSI_COLOR="0;32"',
    ]}


def _detect_patched(release_files_fn, **extra_vars):
    """Run get_env_info() and detect_environment() with the given release files and
    environment variables, no running processes and no Qtile socket."""
    with _PatchedEnviron(**extra_vars), _PatchedModuleSubprocess(), _PatchedDetector(
            read_release_files=release_files_fn,
            is_process_running=_not_running,
            is_qtile_running=_not_running):
        env_info_dct = EnvironmentInfo().get_env_info()
        env_ctx = detect_environment()
    return env_info_dct, env_ctx


def _release_files_with_capitals(self):
    return {'/etc/os-release': [
        'NAME="Example Linux"',
        'ID=ExampleLinux',
        'VERSION_ID=" 42.1RC "',
        'VARIANT_ID="Workstation Edition"',
    ]}


def _all_non_empty_strings(env_info_dct) -> bool:
    """The ten keys, each value a non-empty str that is already stripped and lower-case."""
    return (sorted(env_info_dct) == sorted(EXPECTED_KEYS)
            and all(isinstance(value, str) and value != ''
                    and value == value.strip().casefold() for value in env_info_dct.values()))


def test_undetected_desktop_gets_word() -> bool:
    print('test_undetected_desktop_gets_word')
    env_info_dct, env_ctx = _detect_patched(_example_release_files, XDG_SESSION_TYPE='wayland')
    results_lst = [
        _report("DESKTOP_ENV is 'none_detected'",
                env_info_dct['DESKTOP_ENV'] == 'none_detected'),
        _report("DE_MAJ_VER is 'none_detected', as there is no desktop to version",
                env_info_dct['DE_MAJ_VER'] == 'none_detected'),
        _report("WINDOW_MGR is 'wm_unidentified_by_logic'",
                env_info_dct['WINDOW_MGR'] == 'wm_unidentified_by_logic'),
        _report('the distro values come from the patched release file',
                (env_info_dct['DISTRO_ID'], env_info_dct['DISTRO_VER'], env_info_dct['VARIANT_ID'])
                == ('examplelinux', '42.1', 'workstation')),
        _report('detect_environment() carries the same values', env_ctx.as_dict() == env_info_dct),
        _report('every one of the ten values is a non-empty, stripped, lower-case str',
                _all_non_empty_strings(env_info_dct)),
    ]
    return _finish('test_undetected_desktop_gets_word', results_lst)


def test_detected_values_lower_case() -> bool:
    print('test_detected_values_lower_case')
    env_info_dct, env_ctx = _detect_patched(
        _release_files_with_capitals, XDG_SESSION_TYPE='Wayland', XDG_CURRENT_DESKTOP='Regolith')
    results_lst = [
        _report(f"VERSION_ID ' 42.1RC ' gives DISTRO_VER '42.1rc' (got {env_info_dct['DISTRO_VER']!r})",
                env_info_dct['DISTRO_VER'] == '42.1rc'),
        _report(f"the version splits to '42' and '1rc' "
                f"(got {(env_info_dct['distro_mjr_ver'], env_info_dct['distro_mnr_ver'])!r})",
                (env_info_dct['distro_mjr_ver'], env_info_dct['distro_mnr_ver']) == ('42', '1rc')),
        _report(f"VARIANT_ID 'Workstation Edition' gives 'workstation edition' "
                f"(got {env_info_dct['VARIANT_ID']!r})",
                env_info_dct['VARIANT_ID'] == 'workstation edition'),
        _report(f"DISTRO_NAME and DISTRO_ID are lower-case "
                f"(got {(env_info_dct['DISTRO_NAME'], env_info_dct['DISTRO_ID'])!r})",
                (env_info_dct['DISTRO_NAME'], env_info_dct['DISTRO_ID'])
                == ('example linux', 'examplelinux')),
        _report(f"session 'Wayland' and desktop 'Regolith' are stored lower-case "
                f"(got {(env_info_dct['SESSION_TYPE'], env_info_dct['DESKTOP_ENV'])!r})",
                (env_info_dct['SESSION_TYPE'], env_info_dct['DESKTOP_ENV']) == ('wayland', 'regolith')),
        _report(f"a found desktop with no version logic gives 'no_logic_for_de' "
                f"(got {env_info_dct['DE_MAJ_VER']!r})",
                env_info_dct['DE_MAJ_VER'] == 'no_logic_for_de'),
        _report('detect_environment() carries the same values', env_ctx.as_dict() == env_info_dct),
        _report('every one of the ten values is a non-empty, stripped, lower-case str',
                _all_non_empty_strings(env_info_dct)),
    ]
    return _finish('test_detected_values_lower_case', results_lst)


def test_no_distro_id_gets_word() -> bool:
    print('test_no_distro_id_gets_word')
    results_lst = []
    for label_str, release_files_fn in (('no release files', _no_release_files),
                                        ('an os-release without ID, NAME or PRETTY_NAME',
                                         _release_files_without_id)):
        env_info_dct, env_ctx = _detect_patched(
            release_files_fn, XDG_SESSION_TYPE='x11', XDG_CURRENT_DESKTOP='MATE')
        results_lst += [
            _report(f"{label_str}: DISTRO_ID is 'none_detected'",
                    env_info_dct['DISTRO_ID'] == 'none_detected'),
            _report(f"{label_str}: DISTRO_NAME, DISTRO_VER and VARIANT_ID are 'none_detected'",
                    (env_info_dct['DISTRO_NAME'], env_info_dct['DISTRO_VER'], env_info_dct['VARIANT_ID'])
                    == ('none_detected', 'none_detected', 'none_detected')),
            _report(f"{label_str}: the version splits to 'none_detected' and 'no_mnr_ver'",
                    (env_info_dct['distro_mjr_ver'], env_info_dct['distro_mnr_ver'])
                    == ('none_detected', 'no_mnr_ver')),
            _report(f"{label_str}: the desktop still comes from the environment",
                    env_info_dct['DESKTOP_ENV'] == 'mate'),
            _report(f"{label_str}: a found desktop with no version logic gives 'no_logic_for_de'",
                    env_info_dct['DE_MAJ_VER'] == 'no_logic_for_de'),
            _report(f'{label_str}: detect_environment() carries the same values',
                    env_ctx.as_dict() == env_info_dct),
            _report(f'{label_str}: every one of the ten values is a non-empty, stripped, '
                    f'lower-case str',
                    _all_non_empty_strings(env_info_dct)),
        ]
    return _finish('test_no_distro_id_gets_word', results_lst)


def _session_type_patched(listing=QUIET_LISTING, **extra_vars):
    """Run only _get_session_type() with the given environment variables and 'ps ax'
    listing (by default no display server). Returns the session type (or the exception
    it raised), the error log lines and the recorded sleep calls."""
    with _PatchedEnviron(**extra_vars), _PatchedModuleSubprocess() as module_patch, \
            _PatchedDetector(read_release_files=_no_release_files):
        _ListingGrepPopen.listing = listing
        env_getter = EnvironmentInfo()
        try:
            env_getter._get_session_type()
            session_type = env_getter.SESSION_TYPE
        except Exception as session_err:
            session_type = session_err
        finally:
            _ListingGrepPopen.listing = QUIET_LISTING
    return session_type, module_patch.error_lines, module_patch.recording_time.sleep_calls


def _needs_x11_or_wayland_logged(error_lines, quoted_value=None) -> bool:
    for line in error_lines:
        if 'Toshy needs an X11 or Wayland session' in line:
            if quoted_value is None or f"'{quoted_value}'" in line:
                return True
    return False


def test_session_type_found_and_valid() -> bool:
    print('test_session_type_found_and_valid')
    results_lst = []
    for env_value, expected in (('x11', 'x11'), ('wayland', 'wayland')):
        session_type, error_lines, sleep_calls = _session_type_patched(XDG_SESSION_TYPE=env_value)
        results_lst += [
            _report(f"XDG_SESSION_TYPE '{env_value}' gives '{expected}'", session_type == expected),
            _report(f"'{env_value}': no error logged and no fallback wait",
                    error_lines == [] and sleep_calls == []),
        ]
    for label_str, extra_vars, expected in (
            ("'tty' with WAYLAND_DISPLAY 'wayland-0'",
             {'XDG_SESSION_TYPE': 'tty', 'WAYLAND_DISPLAY': 'wayland-0'}, 'wayland'),
            ("'tty' with DISPLAY ':0'", {'XDG_SESSION_TYPE': 'tty', 'DISPLAY': ':0'}, 'x11'),
            ("upper-case 'Wayland'", {'XDG_SESSION_TYPE': 'Wayland'}, 'wayland')):
        session_type, error_lines, sleep_calls = _session_type_patched(**extra_vars)
        results_lst.append(_report(f'{label_str} gives {expected!r}', session_type == expected))
    # A valid value in another case is taken as it is: not overruled by DISPLAY, no error, no wait
    for label_str, extra_vars, expected in (
            ("upper-case 'Wayland' with DISPLAY ':0'",
             {'XDG_SESSION_TYPE': 'Wayland', 'DISPLAY': ':0'}, 'wayland'),
            ("padded ' X11 ' with WAYLAND_DISPLAY 'wayland-0'",
             {'XDG_SESSION_TYPE': ' X11 ', 'WAYLAND_DISPLAY': 'wayland-0'}, 'x11')):
        session_type, error_lines, sleep_calls = _session_type_patched(**extra_vars)
        results_lst += [
            _report(f'{label_str} gives {expected!r} (got {session_type!r})', session_type == expected),
            _report(f'{label_str}: no error logged and no fallback wait',
                    error_lines == [] and sleep_calls == []),
        ]
    return _finish('test_session_type_found_and_valid', results_lst)


def test_session_type_found_but_not_x11_or_wayland() -> bool:
    print('test_session_type_found_but_not_x11_or_wayland')
    results_lst = []
    for env_value, expected in (('tty', 'tty'), ('TTY', 'tty'), (' Mir ', 'mir')):
        session_type, error_lines, sleep_calls = _session_type_patched(XDG_SESSION_TYPE=env_value)
        results_lst += [
            _report(f"XDG_SESSION_TYPE {env_value!r} is kept as {expected!r}, no exception",
                    session_type == expected),
            _report(f"{env_value!r}: an error line names {expected!r} and says Toshy needs X11 or Wayland",
                    _needs_x11_or_wayland_logged(error_lines, expected)),
            _report(f'{env_value!r}: the fallback wait was patched, not slept', sleep_calls == [3]),
        ]
    return _finish('test_session_type_found_but_not_x11_or_wayland', results_lst)


def test_session_type_nothing_found() -> bool:
    print('test_session_type_nothing_found')
    session_type, error_lines, sleep_calls = _session_type_patched()
    results_lst = [
        _report("no session variables and no Xorg or Wayland process gives 'none_detected'",
                session_type == 'none_detected'),
        _report('an error line says Toshy needs an X11 or Wayland session',
                _needs_x11_or_wayland_logged(error_lines)),
        _report('the fallback wait was patched, not slept', sleep_calls == [3]),
    ]
    env_info_dct, env_ctx = _detect_patched(_no_release_files)
    results_lst += [
        _report("whole detection with nothing found: SESSION_TYPE, DESKTOP_ENV and DISTRO_ID "
                "are 'none_detected'",
                (env_info_dct['SESSION_TYPE'], env_info_dct['DESKTOP_ENV'], env_info_dct['DISTRO_ID'])
                == ('none_detected', 'none_detected', 'none_detected')),
        _report('whole detection with nothing found: detect_environment() carries the same values',
                env_ctx.as_dict() == env_info_dct),
        _report('whole detection with nothing found: every one of the ten values is a non-empty str',
                _all_non_empty_strings(env_info_dct)),
    ]
    return _finish('test_session_type_nothing_found', results_lst)


def test_session_type_from_process_list() -> bool:
    print('test_session_type_from_process_list')
    results_lst = []
    for label_str, listing, expected in (
            ('no display server', QUIET_LISTING, 'none_detected'),
            ('an Xorg process', XORG_LISTING, 'x11'),
            ('an Xwayland process alone', XWAYLAND_LISTING, 'wayland'),
            ('a Wayland compositor next to a greeter Xorg', COMPOSITOR_AND_GREETER_LISTING, 'wayland'),
            ('no display server, again after the others', QUIET_LISTING, 'none_detected')):
        session_type, error_lines, sleep_calls = _session_type_patched(listing=listing)
        results_lst.append(
            _report(f'{label_str} in the listing, with no grep line in it, gives {expected!r} '
                    f'(got {session_type!r})', session_type == expected))
    return _finish('test_session_type_from_process_list', results_lst)


# Desktop strings as the environment gives them, and the name the detector should store.
# The real-world values first, then made-up names that hold a short key as a fragment of a
# longer word, which must not match that key and are stored as found, lower-cased.
DESKTOP_NAME_CASES = (
    ('ubuntu:GNOME',                    'gnome'),
    ('Budgie:GNOME',                    'budgie'),
    ('pop:GNOME',                       'pop'),
    ('X-Cinnamon',                      'cinnamon'),
    ('cinnamon2d',                      'cinnamon'),
    ('KDE',                             'kde'),
    ('plasmawayland',                   'kde'),
    ('plasmax11',                       'kde'),
    ('/usr/share/xsessions/plasma',     'kde'),
    ('GNOME-Classic:GNOME',             'gnome'),
    ('gnome-xorg',                      'gnome'),
    ('LXQt',                            'lxqt'),
    ('i3',                              'i3'),
    ('i3wm',                            'i3'),
    ('default',                         'trinity'),
    ('Unity:Unity7:ubuntu',             'unity'),
    ('Unity7',                          'unity'),
    ('unity-2d',                        'unity'),
    ('gnome-unity',                     'unity'),
    ('COSMIC',                          'cosmic'),
    ('niri',                            'niri'),
    ('Hyprland',                        'hyprland'),
    ('sway',                            'sway'),
    ('MATE',                            'mate'),
    ('XFCE',                            'xfce'),
    ('miracle-wm:mir',                  'miracle-wm'),
    ('qtilewaylan',                     'qtile'),
    ('popular-desk',                    'popular-desk'),
    ('automate',                        'automate'),
    ('xi3',                             'xi3'),
    ('NoDefaults',                      'nodefaults'),
    ('Akdeniz',                         'akdeniz'),
    ('hiddendesk',                      'hiddendesk'),
    ('Community',                       'community'),
    ('opportunity-desk',                'opportunity-desk'),
)


def _desktop_from(xdg_current_desktop):
    """Run only _get_desktop_environment() with XDG_CURRENT_DESKTOP set and nothing running."""
    with _PatchedEnviron(XDG_CURRENT_DESKTOP=xdg_current_desktop), _PatchedModuleSubprocess(), \
            _PatchedDetector(read_release_files=_no_release_files, is_qtile_running=_not_running):
        env_getter = EnvironmentInfo()
        env_getter._get_desktop_environment()
    return env_getter.DESKTOP_ENV


def test_desktop_names_match_whole_names() -> bool:
    print('test_desktop_names_match_whole_names')
    results_lst = []
    for desktop_str, expected in DESKTOP_NAME_CASES:
        desktop_env = _desktop_from(desktop_str)
        results_lst.append(_report(f'{desktop_str!r} gives {expected!r} (got {desktop_env!r})',
                                   desktop_env == expected))
    return _finish('test_desktop_names_match_whole_names', results_lst)


def test_unmatched_desktop_kept_lower_case() -> bool:
    print('test_unmatched_desktop_kept_lower_case')
    results_lst = []
    for desktop_str, expected in (('Openbox', 'openbox'), ('FLUXBOX', 'fluxbox'),
                                  (' Regolith ', 'regolith')):
        desktop_env = _desktop_from(desktop_str)
        results_lst.append(_report(f'{desktop_str!r} matches no row and is stored as {expected!r} '
                                   f'(got {desktop_env!r})', desktop_env == expected))
    return _finish('test_unmatched_desktop_kept_lower_case', results_lst)


def test_window_manager_version_reserve() -> bool:
    print('test_window_manager_version_reserve')
    with _PatchedDetector(read_release_files=_no_release_files):
        env_getter = EnvironmentInfo()
        try:
            env_getter.get_window_manager_version()
            wm_version = env_getter.WDW_MGR_VER
        except AttributeError as attr_err:
            wm_version = attr_err
    results_lst = [
        _report("get_window_manager_version() on a fresh detector gives 'no_logic_for_wdw_mgr', "
                "no AttributeError", wm_version == 'no_logic_for_wdw_mgr'),
    ]
    return _finish('test_window_manager_version_reserve', results_lst)


def _window_manager_from(desktop_env, running_names, home_dir=None):
    """Run only _get_window_manager() with DESKTOP_ENV set and only the given process names
    running (matched with the exact spelling asked for). Returns the stored WINDOW_MGR and the
    names the process check was asked about, in order."""
    asked_names = []

    def _running_from_list(self, process_name):
        asked_names.append(process_name)
        return process_name in running_names

    extra_vars = {'HOME': home_dir} if home_dir else {}
    with _PatchedEnviron(**extra_vars), _PatchedModuleSubprocess(), _PatchedDetector(
            read_release_files=_no_release_files, is_process_running=_running_from_list):
        env_getter = EnvironmentInfo()
        env_getter.DESKTOP_ENV = desktop_env
        env_getter._get_window_manager()
    return env_getter.WINDOW_MGR, asked_names


def test_window_manager_stored_lower_case() -> bool:
    print('test_window_manager_stored_lower_case')
    window_mgr, asked_names = _window_manager_from('hyprland', ['Hyprland'])
    results_lst = [
        _report(f"desktop 'hyprland', process 'Hyprland' from the desktop's table row is stored "
                f"as 'hyprland' (got {window_mgr!r})", window_mgr == 'hyprland'),
        _report("the process check was asked for 'Hyprland', the table's spelling",
                asked_names == ['Hyprland']),
    ]
    window_mgr, asked_names = _window_manager_from('none_detected', ['Hyprland'])
    results_lst += [
        _report(f"no desktop row, process 'Hyprland' found by the whole-table scan is stored "
                f"as 'hyprland' (got {window_mgr!r})", window_mgr == 'hyprland'),
        _report("the whole-table scan found it by asking for 'Hyprland', the table's spelling",
                asked_names[-1:] == ['Hyprland']),
    ]
    home_dir = tempfile.mkdtemp(prefix='toshy_test_env_context_')
    try:
        os.makedirs(os.path.join(home_dir, '.config', 'lxqt'))
        with open(os.path.join(home_dir, '.config', 'lxqt', 'session.conf'), 'w') as conf_file:
            conf_file.write('[General]\nwindow_manager=/usr/local/bin/CustomCompositor\n')
        window_mgr, asked_names = _window_manager_from('lxqt', ['CustomCompositor'], home_dir)
    finally:
        shutil.rmtree(home_dir)
    results_lst += [
        _report(f"desktop 'lxqt', 'CustomCompositor' named in the LXQt session file is stored "
                f"as 'customcompositor' (got {window_mgr!r})", window_mgr == 'customcompositor'),
        _report("the process check was asked for 'CustomCompositor', the file's spelling",
                asked_names[-1:] == ['CustomCompositor']),
    ]
    window_mgr, asked_names = _window_manager_from('hyprland', [])
    results_lst.append(
        _report(f"nothing running gives exactly 'wm_unidentified_by_logic' (got {window_mgr!r})",
                window_mgr == 'wm_unidentified_by_logic'))
    return _finish('test_window_manager_stored_lower_case', results_lst)


def main():
    results_lst = []
    for test_func in (test_object_carries_detector_values, test_fields_are_read_only,
                      test_misspelled_field_raises, test_replace_returns_changed_copy,
                      test_from_mapping_takes_field_names, test_equality_by_field_values,
                      test_get_env_info_keys_unchanged,
                      test_undetected_desktop_gets_word, test_detected_values_lower_case,
                      test_no_distro_id_gets_word,
                      test_session_type_found_and_valid,
                      test_session_type_found_but_not_x11_or_wayland,
                      test_session_type_nothing_found,
                      test_session_type_from_process_list,
                      test_desktop_names_match_whole_names,
                      test_unmatched_desktop_kept_lower_case,
                      test_window_manager_stored_lower_case,
                      test_window_manager_version_reserve):
        try:
            results_lst.append(test_func())
        except AssertionError as assert_err:
            print(f'  {assert_err}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of File #
