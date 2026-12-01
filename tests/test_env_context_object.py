#!/usr/bin/env python3
"""
tests/test_env_context_object.py

Checks the EnvironmentContext result object and detect_environment(): the object carries the
detector's values (including None), assigning to or deleting a field raises, reading a misspelled
field raises AttributeError, replace() returns a changed copy and leaves the original alone,
from_mapping() takes only the field names from any mapping, and EnvironmentInfo.get_env_info()
still returns the same dict keys as before. The detector's methods are patched, so no real detection runs and the host's release
files are never read. With no desktop detected and with no release file giving an ID, the detector
returns the word 'none_detected' for the desktop (and its version) and for the distro values, and
every one of the ten values is a non-empty string; those cases patch os.environ (a copy without
the desktop variables, restored after), the process checks and the release files.

Runnable standalone (accumulates a score in main) and collectable by pytest (each test asserts and
returns a bool).
"""
__version__ = '20261130'

import os
import sys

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


class _PatchedEnviron:
    """Swap os.environ contents for a copy without the desktop variables, plus the
    given values, for the duration of a 'with' block; restore the original after."""

    def __init__(self, **extra_vars):
        self.extra_vars = extra_vars
        self.saved_environ = None

    def __enter__(self):
        self.saved_environ = dict(os.environ)
        test_environ = {name: value for name, value in self.saved_environ.items()
                        if name not in DESKTOP_ENV_VARS}
        test_environ.update(self.extra_vars)
        os.environ.clear()
        os.environ.update(test_environ)
        return self

    def __exit__(self, *exc_info):
        os.environ.clear()
        os.environ.update(self.saved_environ)
        return False


class _NothingRunningSubprocess:
    """Stand-in for the env_context module's 'subprocess' name: every command fails as
    'pgrep' does when it finds no process, so the desktop process check finds nothing."""

    CalledProcessError = env_context.subprocess.CalledProcessError

    @staticmethod
    def check_output(*args, **kwargs):
        raise env_context.subprocess.CalledProcessError(1, args[0] if args else 'command')


class _PatchedModuleSubprocess:
    """Replace the env_context module's 'subprocess' name for a 'with' block."""

    def __enter__(self):
        self.saved_subprocess = env_context.subprocess
        env_context.subprocess = _NothingRunningSubprocess
        return self

    def __exit__(self, *exc_info):
        env_context.subprocess = self.saved_subprocess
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


def _all_non_empty_strings(env_info_dct) -> bool:
    return (sorted(env_info_dct) == sorted(EXPECTED_KEYS)
            and all(isinstance(value, str) and value != '' for value in env_info_dct.values()))


def test_undetected_desktop_gets_word() -> bool:
    print('test_undetected_desktop_gets_word')
    env_info_dct, env_ctx = _detect_patched(_example_release_files, XDG_SESSION_TYPE='wayland')
    results_lst = [
        _report("DESKTOP_ENV is 'none_detected'",
                env_info_dct['DESKTOP_ENV'] == 'none_detected'),
        _report("DE_MAJ_VER is 'none_detected', as there is no desktop to version",
                env_info_dct['DE_MAJ_VER'] == 'none_detected'),
        _report("WINDOW_MGR is still 'WM_unidentified_by_logic'",
                env_info_dct['WINDOW_MGR'] == 'WM_unidentified_by_logic'),
        _report('the distro values come from the patched release file',
                (env_info_dct['DISTRO_ID'], env_info_dct['DISTRO_VER'], env_info_dct['VARIANT_ID'])
                == ('examplelinux', '42.1', 'workstation')),
        _report('detect_environment() carries the same values', env_ctx.as_dict() == env_info_dct),
        _report('every one of the ten values is a non-empty str', _all_non_empty_strings(env_info_dct)),
    ]
    return _finish('test_undetected_desktop_gets_word', results_lst)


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
            _report(f"{label_str}: a found desktop with no version logic keeps 'no_logic_for_DE'",
                    env_info_dct['DE_MAJ_VER'] == 'no_logic_for_DE'),
            _report(f'{label_str}: detect_environment() carries the same values',
                    env_ctx.as_dict() == env_info_dct),
            _report(f'{label_str}: every one of the ten values is a non-empty str',
                    _all_non_empty_strings(env_info_dct)),
        ]
    return _finish('test_no_distro_id_gets_word', results_lst)


def main():
    results_lst = []
    for test_func in (test_object_carries_detector_values, test_fields_are_read_only,
                      test_misspelled_field_raises, test_replace_returns_changed_copy,
                      test_from_mapping_takes_field_names, test_get_env_info_keys_unchanged,
                      test_undetected_desktop_gets_word, test_no_distro_id_gets_word):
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
