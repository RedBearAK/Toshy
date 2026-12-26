#!/usr/bin/env python3
__version__ = '20261213'
"""
tests/test_polo_provider.py

Unit checks for the Polo provider 'polo-provider/toshy-window-info' that need no compositor and no
pywayland: the conversion of compositor values, the state-file writer (all keys, atomic replace, folder
mode), the choice of protocol module set with fake modules, the string
decoding workaround (NULL strings and invalid UTF-8) with a fake cffi, the rule that pywayland and cffi
load only from the site folder (with fake modules, in a separate isolated interpreter), and the
'--version' and '--check' options. The provider has no '.py' suffix, so it is
loaded with importlib machinery; bytecode writing is turned off so nothing lands in the repo.

Runnable standalone (accumulates a score in main) and collectable by pytest (each test asserts and
returns a bool).
"""

import os
import sys
import json
import types
import tempfile
import subprocess
import importlib.util
import importlib.machinery

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

PROVIDER_PATH = os.path.normpath(os.path.join(SHIPPED_DIR, 'polo-provider', 'toshy-window-info'))


def _load_provider():
    loader = importlib.machinery.SourceFileLoader('toshy_window_info_under_test', PROVIDER_PATH)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


provider = _load_provider()


def _report(label_str: str, ok: bool) -> bool:
    print(f"  [{'ok  ' if ok else 'FAIL'}] {label_str}")
    return ok


def _finish(name_str: str, results_lst: 'list[bool]') -> bool:
    all_ok = all(results_lst)
    assert all_ok, f'{name_str}: {results_lst.count(False)} check(s) failed'
    return all_ok


def test_value_conversion() -> bool:
    long_title = 'Very long title ' * 20000
    results_lst = [
        _report('None becomes an empty string', provider.as_text(None) == ''),
        _report('bytes are decoded as UTF-8', provider.as_text(b'caf\xc3\xa9') == 'café'),
        _report('invalid bytes are replaced, not raised', provider.as_text(b'bad\xffbyte') == 'bad�byte'),
        _report('a number is not a string', provider.as_text(42) == ''),
        _report('a list is not a string', provider.as_text(['title']) == ''),
        _report('a very long string is left intact', provider.as_text(long_title) == long_title),
        _report('result type is always str', all(type(provider.as_text(value)) is str
                                                  for value in (None, b'x', 3, 'y', bytearray(b'z')))),
        _report('pid int kept', provider.as_pid(2345) == 2345),
        _report('pid None becomes 0', provider.as_pid(None) == 0),
        _report('pid text becomes 0', provider.as_pid('123') == 0),
        _report('pid bool becomes 0', provider.as_pid(True) == 0),
        _report('negative pid becomes 0', provider.as_pid(-5) == 0),
        _report('float pid becomes 0', provider.as_pid(12.5) == 0),
    ]
    return _finish('test_value_conversion', results_lst)


def test_state_content() -> bool:
    expected_keys = {'format', 'provider_pid', 'provider_version', 'pywayland_version', 'status', 'reason',
                     'app_id', 'title', 'window_pid', 'updated_unix'}
    active = provider.build_state('active', '', b'org.example.Terminal', None, '77', '0.4.19')
    unavailable = provider.build_state('unavailable', 'global_missing')
    results_lst = [
        _report('all keys present', set(active) == expected_keys and set(unavailable) == expected_keys),
        _report('format is 1', active['format'] == 1),
        _report('provider_pid is this process', active['provider_pid'] == os.getpid()),
        _report('provider_version is the module version', active['provider_version'] == provider.__version__),
        _report('values converted', (active['app_id'], active['title'], active['window_pid'])
                == ('org.example.Terminal', '', 0)),
        _report('unavailable has empty fields', (unavailable['app_id'], unavailable['title'],
                                                 unavailable['window_pid']) == ('', '', 0)),
        _report('updated_unix is a float', isinstance(active['updated_unix'], float)),
    ]
    return _finish('test_state_content', results_lst)


def test_state_writer() -> bool:
    results_lst = []
    old_umask = os.umask(0)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            folder, path = provider.state_paths(tmp)
            results_lst.append(_report('path layout', path == os.path.join(tmp, 'toshy-window-info', 'state.json')))
            provider.write_state(folder, path, provider.build_state('no_window'))
            results_lst.append(_report('folder created 0700 even with umask 0',
                                       os.stat(folder).st_mode & 0o777 == 0o700))
            results_lst.append(_report('file mode 0600', os.stat(path).st_mode & 0o777 == 0o600))
            first_inode = os.stat(path).st_ino
            provider.write_state(folder, path, provider.build_state('active', '', 'app', 'Title', 9))
            with open(path) as state_file:
                content = json.load(state_file)
            results_lst.append(_report('content replaced', content['status'] == 'active'
                                       and content['title'] == 'Title'))
            results_lst.append(_report('replaced by rename (new inode)', os.stat(path).st_ino != first_inode))
            results_lst.append(_report('only the state file remains', os.listdir(folder) == ['state.json']))
            os.chmod(folder, 0o755)
            provider.write_state(folder, path, provider.build_state('no_window'))
            results_lst.append(_report('loose folder mode tightened to 0700',
                                       os.stat(folder).st_mode & 0o777 == 0o700))
            other = os.path.join(tmp, 'elsewhere')
            os.mkdir(other)
            link_folder = os.path.join(tmp, 'linked')
            os.symlink(other, link_folder)
            try:
                provider.write_state(link_folder, os.path.join(link_folder, 'state.json'),
                                     provider.build_state('no_window'))
                refused = False
            except PermissionError:
                refused = True
            results_lst.append(_report('symlinked state folder refused', refused and os.listdir(other) == []))
    finally:
        os.umask(old_umask)
    return _finish('test_state_writer', results_lst)


def test_publisher() -> bool:
    results_lst = []
    with tempfile.TemporaryDirectory() as tmp:
        problems = provider.Problems()
        folder, path = provider.state_paths(tmp)
        publisher = provider.Publisher(folder, path, problems)
        publisher.publish('active', '', 'app', 'Title', 5)
        publisher.publish('active', '', 'app', 'Title', 5)
        results_lst.append(_report('unchanged state written once', publisher.published == 1))
        publisher.publish('active', '', 'app', 'Other', 5)
        results_lst.append(_report('changed state written', publisher.published == 2))
        broken = provider.Publisher(os.path.join(tmp, 'missing', 'toshy-window-info'),
                                    os.path.join(tmp, 'missing', 'toshy-window-info', 'state.json'), problems)
        broken.publish('no_window')
        broken.publish('active', '', 'app', 'x', 1)
        results_lst.append(_report('write failures counted, not raised', problems.counts.get('state_file') == 2))
    return _finish('test_publisher', results_lst)


def test_paths() -> bool:
    results_lst = [
        _report('site folder relative to the script', provider.site_folder_for(
            '/opt/prefix/libexec/toshy-provider/toshy-window-info') == '/opt/prefix/lib/toshy-provider/site'),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        real_dir = os.path.join(tmp, 'prefix', 'libexec', 'toshy-provider')
        os.makedirs(real_dir)
        real_file = os.path.join(real_dir, 'toshy-window-info')
        open(real_file, 'w').close()
        link = os.path.join(tmp, 'link-to-provider')
        os.symlink(real_file, link)
        results_lst.append(_report('site folder follows the real path, not a symlink',
                                   provider.site_folder_for(link) == os.path.join(
                                       os.path.realpath(tmp), 'prefix', 'lib', 'toshy-provider', 'site')))
    saved = os.environ.get('XDG_RUNTIME_DIR')
    try:
        os.environ['XDG_RUNTIME_DIR'] = '/run/example-runtime'
        results_lst.append(_report('XDG_RUNTIME_DIR used', provider.runtime_dir() == '/run/example-runtime'))
        fallback = f'/run/user/{os.getuid()}'
        os.environ['XDG_RUNTIME_DIR'] = ''
        results_lst.append(_report('empty XDG_RUNTIME_DIR falls back', provider.runtime_dir() == fallback))
        os.environ['XDG_RUNTIME_DIR'] = 'relative/runtime'
        results_lst.append(_report('relative XDG_RUNTIME_DIR falls back', provider.runtime_dir() == fallback))
        del os.environ['XDG_RUNTIME_DIR']
        results_lst.append(_report('unset XDG_RUNTIME_DIR falls back', provider.runtime_dir() == fallback))
    finally:
        if saved is None:
            os.environ.pop('XDG_RUNTIME_DIR', None)
        else:
            os.environ['XDG_RUNTIME_DIR'] = saved
    return _finish('test_paths', results_lst)


class _Subscriptable:
    def __class_getitem__(cls, item):
        return cls


def _write_file(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as handle:
        handle.write(text)


def test_protocol_set_choice() -> bool:
    generic_core = types.SimpleNamespace(Global=_Subscriptable, Resource=_Subscriptable)
    plain_core = types.SimpleNamespace(Global=type('Global', (), {}), Resource=type('Resource', (), {}))
    half_core = types.SimpleNamespace(Global=_Subscriptable, Resource=type('Resource', (), {}))
    results_lst = [
        _report('generic classes detected', provider.generics_supported(generic_core) is True),
        _report('plain classes detected', provider.generics_supported(plain_core) is False),
        _report('Resource must be generic too', provider.generics_supported(half_core) is False),
        _report('order with generics', provider.protocol_set_order(True)
                == ['protocols_scanner_0419', 'protocols_scanner_0418']),
        _report('order without generics', provider.protocol_set_order(False)
                == ['protocols_scanner_0418', 'protocols_scanner_0419']),
    ]
    saved_path = list(sys.path)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            _write_file(os.path.join(tmp, 'protocols_scanner_0419', 'mate_appmenu_v1.py'),
                        "raise TypeError(\"'type' object is not subscriptable\")\n")
            _write_file(os.path.join(tmp, 'protocols_scanner_0418', 'mate_appmenu_v1', '__init__.py'),
                        "class MateAppmenuManagerV1:\n    marker = 'folder set'\n")
            set_name, interface, failures = provider.load_protocol_set(tmp, provider.protocol_set_order(True))
            results_lst.append(_report('falls back to the folder set', set_name == 'protocols_scanner_0418'
                                       and interface.marker == 'folder set'))
            results_lst.append(_report('failure of the preferred set reported', len(failures) == 1
                                       and failures[0][0] == 'protocols_scanner_0419'
                                       and 'not subscriptable' in failures[0][1]))
            results_lst.append(_report('failed set folder removed from sys.path',
                                       os.path.join(tmp, 'protocols_scanner_0419') not in sys.path))
            provider.forget_protocol_modules()
            sys.path[:] = saved_path
            set_name, interface, failures = provider.load_protocol_set(tmp, provider.protocol_set_order(False))
            results_lst.append(_report('folder set first when preferred', set_name == 'protocols_scanner_0418'
                                       and failures == []))
            provider.forget_protocol_modules()
            sys.path[:] = saved_path
        with tempfile.TemporaryDirectory() as tmp:
            _write_file(os.path.join(tmp, 'protocols_scanner_0418', 'mate_appmenu_v1', '__init__.py'),
                        "raise ImportError('broken on purpose')\n")
            set_name, interface, failures = provider.load_protocol_set(tmp, provider.protocol_set_order(False))
            results_lst.append(_report('none loads: no set, both failures listed', set_name is None
                                       and interface is None and [name for name, _ in failures]
                                       == ['protocols_scanner_0418', 'protocols_scanner_0419']))
            results_lst.append(_report('missing set reported as missing', 'is missing' in failures[1][1]))
            results_lst.append(_report('no stale module left behind', 'mate_appmenu_v1' not in sys.modules))
    finally:
        provider.forget_protocol_modules()
        sys.path[:] = saved_path
    return _finish('test_protocol_set_choice', results_lst)


class _FakeArgumentType:
    String = 'string'
    Uint = 'uint'


class _FakeArgument:
    def __init__(self, argument_type, nullable=False):
        self.argument_type, self.nullable = argument_type, nullable


class _Slot:
    def __init__(self):
        self.s = None
        self.u = 0


class _FakeFFI:
    """Just enough of cffi for the workaround: NULL, char[] and union wl_argument[] arrays, memmove."""
    NULL = object()

    def new(self, ctype, init=None):
        if ctype == 'char[]':
            return ('char[]', init)
        slots = [_Slot() for _ in range(init)]
        for slot in slots:
            slot.s = self.NULL
        return slots

    def sizeof(self, ctype):
        return 1

    def string(self, pointer):
        return pointer[1] if isinstance(pointer, tuple) else pointer.encode()

    def memmove(self, destination, source, size):
        for index in range(size):
            destination[index].s, destination[index].u = source[index].s, source[index].u


def _fake_message_class(ffi):
    class FakeMessage:
        """Decodes like pywayland 0.4.17 to 0.4.19: a NULL string pointer raises, and so does invalid
        UTF-8 (the decoding is strict)."""

        def __init__(self, func, arguments, version):
            self.name, self.arguments, self.version = func.__name__, arguments, version
            self.seen_pointers = []

        def c_to_arguments(self, args_ptr):
            self.seen_pointers.append(args_ptr)
            values = []
            for index, argument in enumerate(self.arguments):
                slot = args_ptr[index]
                if argument.argument_type == _FakeArgumentType.String:
                    if slot.s is ffi.NULL:
                        raise RuntimeError("cannot use string() on <cdata 'char *' NULL>")
                    values.append(slot.s[1].decode() if isinstance(slot.s, tuple) else slot.s)
                else:
                    values.append(slot.u)
            return values
    return FakeMessage


def _event():
    pass


def test_null_string_workaround() -> bool:
    ffi = _FakeFFI()
    message_class = _fake_message_class(ffi)
    broken_before = provider.null_string_decoding_broken(message_class, _FakeArgument, _FakeArgumentType, ffi)
    original = message_class.c_to_arguments
    provider.install_string_decoding_workaround(message_class, _FakeArgumentType.String, ffi)
    broken_after = provider.null_string_decoding_broken(message_class, _FakeArgument, _FakeArgumentType, ffi)
    arguments = [_FakeArgument('string'), _FakeArgument('string'), _FakeArgument('uint'),
                 _FakeArgument('string', nullable=True), _FakeArgument('string', nullable=True)]
    message = message_class(_event, arguments, None)
    slots = ffi.new('union wl_argument[]', 5)
    slots[0].s, slots[1].s, slots[2].u, slots[4].s = 'org.example.App', 'Title', 42, '/menu'
    decoded = message.c_to_arguments(slots)
    plain = message_class(_event, [_FakeArgument('string'), _FakeArgument('uint')], None)
    plain_slots = ffi.new('union wl_argument[]', 2)
    plain_slots[0].s, plain_slots[1].u = 'text', 7
    plain_decoded = plain.c_to_arguments(plain_slots)
    filled = message_class(_event, arguments, None)
    filled_slots = ffi.new('union wl_argument[]', 5)
    for index, value in enumerate(['app', 'Title', None, 'org.example.Menu', '/menu']):
        if value is not None:
            filled_slots[index].s = value
    filled_decoded = filled.c_to_arguments(filled_slots)
    strict = message_class(_event, [_FakeArgument('string')], None)
    try:
        strict.c_to_arguments(ffi.new('union wl_argument[]', 1))
        strict_raises = False
    except RuntimeError:
        strict_raises = True
    results_lst = [
        _report('defect detected on the fake decoder', broken_before is True),
        _report('patched decoder passes the probe', broken_after is False),
        _report('NULL nullable strings become None, other values kept',
                decoded == ['org.example.App', 'Title', 42, None, '/menu']),
        _report('message without nullable strings uses the original with the same pointer',
                plain_decoded == ['text', 7] and plain.seen_pointers == [plain_slots]),
        _report('non-null nullable strings use the original with the same pointer',
                filled_decoded == ['app', 'Title', 0, 'org.example.Menu', '/menu']
                and filled.seen_pointers == [filled_slots]),
        _report('a NULL in a non-nullable string still raises as before', strict_raises),
        _report('the original method is wrapped, not lost', message_class.c_to_arguments is not original),
    ]
    return _finish('test_null_string_workaround', results_lst)


def test_invalid_utf8_workaround() -> bool:
    ffi = _FakeFFI()
    message_class = _fake_message_class(ffi)
    broken_before = provider.invalid_utf8_decoding_broken(message_class, _FakeArgument, _FakeArgumentType, ffi)
    provider.install_string_decoding_workaround(message_class, _FakeArgumentType.String, ffi)
    broken_after = provider.invalid_utf8_decoding_broken(message_class, _FakeArgument, _FakeArgumentType, ffi)
    arguments = [_FakeArgument('string'), _FakeArgument('string'), _FakeArgument('uint'),
                 _FakeArgument('string', nullable=True), _FakeArgument('string', nullable=True)]
    message = message_class(_event, arguments, None)
    slots = ffi.new('union wl_argument[]', 5)
    slots[0].s = ffi.new('char[]', b'org.example.App')
    slots[1].s = ffi.new('char[]', b'Caf\xe9 \xff\xfe title')
    slots[2].u = 42
    decoded = message.c_to_arguments(slots)
    valid = message_class(_event, [_FakeArgument('string'), _FakeArgument('uint')], None)
    valid_slots = ffi.new('union wl_argument[]', 2)
    valid_slots[0].s, valid_slots[1].u = ffi.new('char[]', 'café'.encode()), 7
    valid_decoded = valid.c_to_arguments(valid_slots)
    null_only = message_class(_event, [_FakeArgument('string')], None)
    null_only_ffi = _FakeFFI()
    null_only_class = _fake_message_class(null_only_ffi)
    provider.install_string_decoding_workaround(null_only_class, _FakeArgumentType.String, null_only_ffi,
                                                fix_null=True, fix_invalid=False)
    null_only = null_only_class(_event, [_FakeArgument('string')], None)
    null_only_slots = null_only_ffi.new('union wl_argument[]', 1)
    null_only_slots[0].s = null_only_ffi.new('char[]', b'bad\xff')
    try:
        null_only.c_to_arguments(null_only_slots)
        null_only_raises = False
    except UnicodeDecodeError:
        null_only_raises = True
    results_lst = [
        _report('lenient text: valid UTF-8 is left to pywayland', provider.lenient_text_or_none('café'.encode()) is None),
        _report('lenient text: invalid bytes are replaced',
                provider.lenient_text_or_none(b'bad\xffbyte') == 'bad\ufffdbyte'),
        _report('lenient text: an empty string is valid', provider.lenient_text_or_none(b'') is None),
        _report('defect detected on the fake decoder', broken_before is True),
        _report('patched decoder passes the probe', broken_after is False),
        _report('invalid bytes are replaced; app id, pid and NULL strings kept',
                decoded == ['org.example.App', 'Caf\ufffd \ufffd\ufffd title', 42, None, None]),
        _report('the invalid string reached the original as an empty string, others as received',
                message.seen_pointers[0] is not slots and message.seen_pointers[0][1].s == ('char[]', b'')
                and message.seen_pointers[0][0].s is slots[0].s),
        _report('valid strings use the original with the same pointer',
                valid_decoded == ['café', 7] and valid.seen_pointers == [valid_slots]),
        _report('with only the NULL fix switched on, invalid UTF-8 still raises', null_only_raises),
    ]
    return _finish('test_invalid_utf8_workaround', results_lst)


_SITE_CHECK_CODE = '''
import sys, importlib.machinery, importlib.util
provider_path, site, *extra_dirs = sys.argv[1:]
sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader("provider_under_test", provider_path)
module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(module)
sys.path[:0] = [site] + extra_dirs
print(module.site_module_problem(site))
'''


_LOAD_CHECK_CODE = '''
import sys, importlib.machinery, importlib.util
provider_path, here, site, *extra_dirs = sys.argv[1:]
sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader("provider_under_test", provider_path)
module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(module)
sys.path[:0] = extra_dirs
runtime = module.Runtime(here, site)
runtime.load()
print(repr(runtime.pywayland_error))
print('pywayland imported' if 'pywayland' in sys.modules else 'pywayland not imported')
'''


def _write(path, text=''):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as file:
        file.write(text)


def _site_problem(site, *extra_dirs):
    """site_module_problem() in a fresh isolated interpreter, so modules this test process already
    imported cannot answer instead of the folders."""
    run = subprocess.run([sys.executable, '-I', '-c', _SITE_CHECK_CODE, PROVIDER_PATH, site] + list(extra_dirs),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
    assert run.returncode == 0, run.stderr
    return run.stdout.strip()


def test_site_folder_only() -> bool:
    """pywayland, cffi and _cffi_backend load only from the site folder: a missing site folder, a module the
    site folder lacks (even when another folder on the path has it), and a module that resolves outside
    the folder through a symbolic link are refused before anything is imported."""
    with tempfile.TemporaryDirectory() as tmp:
        complete = os.path.join(tmp, 'complete', 'site')
        for rel_path in ['pywayland/__init__.py', 'cffi/__init__.py', '_cffi_backend.py']:
            _write(os.path.join(complete, rel_path), '# fake\n')
        other_dir = os.path.join(tmp, 'elsewhere')
        _write(os.path.join(other_dir, 'cffi', '__init__.py'), '# outside\n')
        _write(os.path.join(other_dir, 'pywayland', '__init__.py'), '# outside\n')
        no_cffi = os.path.join(tmp, 'no-cffi', 'site')
        _write(os.path.join(no_cffi, 'pywayland', '__init__.py'), '# fake\n')
        _write(os.path.join(no_cffi, '_cffi_backend.py'), '# fake\n')
        no_backend = os.path.join(tmp, 'no-backend', 'site')
        _write(os.path.join(no_backend, 'pywayland', '__init__.py'), '# fake\n')
        _write(os.path.join(no_backend, 'cffi', '__init__.py'), '# fake\n')
        linked = os.path.join(tmp, 'linked', 'site')
        _write(os.path.join(linked, 'cffi', '__init__.py'), '# fake\n')
        _write(os.path.join(linked, '_cffi_backend.py'), '# fake\n')
        os.symlink(os.path.join(other_dir, 'pywayland'), os.path.join(linked, 'pywayland'))
        missing = os.path.join(tmp, 'missing', 'site')

        missing_problem = _site_problem(missing, other_dir)
        no_cffi_problem = _site_problem(no_cffi, other_dir)
        no_backend_problem = _site_problem(no_backend)
        linked_problem = _site_problem(linked)
        results_lst = [
            _report('a complete site folder passes', _site_problem(complete, other_dir) == ''),
            _report('a missing site folder is named, even with the modules elsewhere on the path',
                    missing_problem == f"the site folder '{missing}' is missing"),
            _report('cffi found only outside the site folder is refused, with both paths',
                    f"module 'cffi' would load from '{os.path.join(other_dir, 'cffi', '__init__.py')}'"
                    in no_cffi_problem and f"outside the site folder '{no_cffi}'" in no_cffi_problem),
            # The test interpreter may have its own cffi: then the message names that path instead
            _report('a module the site folder lacks is named',
                    no_backend_problem.startswith("module '_cffi_backend' ")
                    and f"the site folder '{no_backend}'" in no_backend_problem),
            _report('a module linked in from outside the site folder is refused',
                    linked_problem.startswith("module 'pywayland' would load from")),
        ]
    return _finish('test_site_folder_only', results_lst)


def test_load_applies_site_rule() -> bool:
    """Runtime.load() refuses a pywayland that is not in the site folder before importing it, even
    when another folder on the path has one, and says why."""
    with tempfile.TemporaryDirectory() as tmp:
        other_dir = os.path.join(tmp, 'elsewhere')
        for rel_path in ['pywayland/__init__.py', 'pywayland/protocol_core/__init__.py',
                         'cffi/__init__.py', '_cffi_backend.py']:
            _write(os.path.join(other_dir, rel_path), '# outside the site folder\n')
        site = os.path.join(tmp, 'install', 'site')
        _write(os.path.join(site, 'cffi', '__init__.py'), '# fake\n')
        _write(os.path.join(site, '_cffi_backend.py'), '# fake\n')
        run = subprocess.run([sys.executable, '-I', '-c', _LOAD_CHECK_CODE, PROVIDER_PATH,
                              os.path.dirname(PROVIDER_PATH), site, other_dir],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                             timeout=60)
        error_text, imported = (run.stdout.strip().splitlines() + ['', ''])[:2]
        results_lst = [
            _report('the check run finished', run.returncode == 0),
            _report(f"the error names the module and the site folder (got {error_text})",
                    error_text.startswith("\"module 'pywayland' ") and site in error_text),
            _report('pywayland from outside the site folder was not imported',
                    imported == 'pywayland not imported'),
        ]
    return _finish('test_load_applies_site_rule', results_lst)


def test_command_line() -> bool:
    version_run = subprocess.run([sys.executable, '-I', PROVIDER_PATH, '--version'],
                                 capture_output=True, text=True, timeout=30)
    usage_run = subprocess.run([sys.executable, '-I', PROVIDER_PATH, '--bogus'],
                               capture_output=True, text=True, timeout=30)
    check_run = subprocess.run([sys.executable, '-I', PROVIDER_PATH, '--check'],
                               capture_output=True, text=True, timeout=60)
    results_lst = [
        _report('--version prints the version and exits 0',
                version_run.returncode == 0 and version_run.stdout.strip() == provider.__version__),
        _report('--version writes nothing to stderr', version_run.stderr == ''),
        _report('unknown option exits 2 with usage', usage_run.returncode == 2 and 'usage:' in usage_run.stderr),
        _report('--check reports the site folder and a verdict (exit 0 or 1)',
                check_run.returncode in (0, 1) and 'site folder:' in check_run.stdout
                and 'verdict:' in check_run.stdout),
    ]
    return _finish('test_command_line', results_lst)


def main() -> int:
    tests_lst = [
        test_value_conversion,
        test_state_content,
        test_state_writer,
        test_publisher,
        test_paths,
        test_protocol_set_choice,
        test_null_string_workaround,
        test_invalid_utf8_workaround,
        test_site_folder_only,
        test_load_applies_site_rule,
        test_command_line,
    ]
    results_lst = []
    for test in tests_lst:
        print(f'{test.__name__}:')
        try:
            results_lst.append(test())
        except AssertionError as error:
            print(f'  {error}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
