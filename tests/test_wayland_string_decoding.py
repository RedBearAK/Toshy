#!/usr/bin/env python3
"""
tests/test_wayland_string_decoding.py

Unit checks for toshy_common.wayland_string_decoding, the pywayland string decoding workaround
used by the COSMIC and wlroots D-Bus services, with a fake cffi and a fake decoder that behaves
like pywayland 0.4.17 to 0.4.19 (a NULL string pointer raises, invalid UTF-8 raises): the two
probes, the wrapper for NULL nullable strings and for invalid UTF-8 and its check on the length of
the original decoder's result, the start-up check and its log line, and text_or_placeholder,
which turns any value into a str for D-Bus. No pywayland and no compositor needed.

Runnable standalone (accumulates a score in main) and collectable by pytest (each test asserts and
returns a bool).
"""
__version__ = '20261129'

import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from toshy_common import wayland_string_decoding as decoding


def _report(label_str: str, ok: bool) -> bool:
    print(f"  [{'ok  ' if ok else 'FAIL'}] {label_str}")
    return ok


def _finish(name_str: str, results_lst: 'list[bool]') -> bool:
    all_ok = all(results_lst)
    assert all_ok, f'{name_str}: {results_lst.count(False)} check(s) failed'
    return all_ok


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
        return pointer[1]

    def memmove(self, destination, source, size):
        for index in range(size):
            destination[index].s, destination[index].u = source[index].s, source[index].u


def _fake_message_class(ffi, null_ok=False, invalid_ok=False, empty_raises=False):
    class FakeMessage:
        """Decodes like pywayland 0.4.17 to 0.4.19: a NULL string pointer raises, and so does invalid
        UTF-8 (the decoding is strict). 'null_ok' gives None for a NULL nullable string and
        'invalid_ok' gives U+FFFD for invalid bytes, as a pywayland without that defect would;
        'empty_raises' makes an empty string raise, a decoder the workaround cannot help."""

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
                        if null_ok and argument.nullable:
                            values.append(None)
                            continue
                        raise RuntimeError("cannot use string() on <cdata 'char *' NULL>")
                    if empty_raises and slot.s[1] == b'':
                        raise RuntimeError('empty string')
                    values.append(slot.s[1].decode('utf-8', errors='replace' if invalid_ok else 'strict'))
                else:
                    values.append(slot.u)
            return values
    return FakeMessage


def _event():
    pass


def _text(ffi, raw):
    return ffi.new('char[]', raw)


def test_null_string_workaround() -> bool:
    ffi = _FakeFFI()
    message_class = _fake_message_class(ffi)
    args = (message_class, _FakeArgument, _FakeArgumentType, ffi)
    broken_before = decoding.null_string_decoding_broken(*args)
    original = message_class.c_to_arguments
    decoding.install_string_decoding_workaround(message_class, _FakeArgumentType.String, ffi)
    broken_after = decoding.null_string_decoding_broken(*args)
    arguments = [_FakeArgument('string'), _FakeArgument('uint'), _FakeArgument('string', nullable=True)]
    message = message_class(_event, arguments, None)
    slots = ffi.new('union wl_argument[]', 3)
    slots[0].s, slots[1].u = _text(ffi, b'org.example.App'), 42
    decoded = message.c_to_arguments(slots)
    plain = message_class(_event, [_FakeArgument('string'), _FakeArgument('uint')], None)
    plain_slots = ffi.new('union wl_argument[]', 2)
    plain_slots[0].s, plain_slots[1].u = _text(ffi, b'text'), 7
    plain_decoded = plain.c_to_arguments(plain_slots)
    strict = message_class(_event, [_FakeArgument('string')], None)
    try:
        strict.c_to_arguments(ffi.new('union wl_argument[]', 1))
        strict_raises = False
    except RuntimeError:
        strict_raises = True
    results_lst = [
        _report('defect detected on the fake decoder', broken_before is True),
        _report('patched decoder passes the probe', broken_after is False),
        _report('a NULL nullable string becomes None, other values kept',
                decoded == ['org.example.App', 42, None]),
        _report('a message without affected strings uses the original with the same pointer',
                plain_decoded == ['text', 7] and plain.seen_pointers == [plain_slots]),
        _report('a NULL in a non-nullable string still raises as before', strict_raises),
        _report('the original method is wrapped, not lost', message_class.c_to_arguments is not original),
    ]
    return _finish('test_null_string_workaround', results_lst)


def test_invalid_utf8_workaround() -> bool:
    ffi = _FakeFFI()
    message_class = _fake_message_class(ffi)
    args = (message_class, _FakeArgument, _FakeArgumentType, ffi)
    broken_before = decoding.invalid_utf8_decoding_broken(*args)
    decoding.install_string_decoding_workaround(message_class, _FakeArgumentType.String, ffi)
    broken_after = decoding.invalid_utf8_decoding_broken(*args)
    arguments = [_FakeArgument('string'), _FakeArgument('string'), _FakeArgument('uint')]
    message = message_class(_event, arguments, None)
    slots = ffi.new('union wl_argument[]', 3)
    slots[0].s = _text(ffi, b'org.example.App')
    slots[1].s = _text(ffi, b'Caf\xe9 \xff\xfe title')
    slots[2].u = 42
    decoded = message.c_to_arguments(slots)
    valid = message_class(_event, [_FakeArgument('string')], None)
    valid_slots = ffi.new('union wl_argument[]', 1)
    valid_slots[0].s = _text(ffi, 'café'.encode())
    valid_decoded = valid.c_to_arguments(valid_slots)
    null_only_ffi = _FakeFFI()
    null_only_class = _fake_message_class(null_only_ffi)
    decoding.install_string_decoding_workaround(null_only_class, _FakeArgumentType.String, null_only_ffi,
                                                fix_null=True, fix_invalid=False)
    null_only = null_only_class(_event, [_FakeArgument('string')], None)
    null_only_slots = null_only_ffi.new('union wl_argument[]', 1)
    null_only_slots[0].s = _text(null_only_ffi, b'bad\xff')
    try:
        null_only.c_to_arguments(null_only_slots)
        null_only_raises = False
    except UnicodeDecodeError:
        null_only_raises = True
    results_lst = [
        _report('lenient text: valid UTF-8 is left to pywayland', decoding.lenient_text_or_none('café'.encode()) is None),
        _report('lenient text: invalid bytes are replaced',
                decoding.lenient_text_or_none(b'bad\xffbyte') == 'bad\ufffdbyte'),
        _report('lenient text: an empty string is valid', decoding.lenient_text_or_none(b'') is None),
        _report('defect detected on the fake decoder', broken_before is True),
        _report('patched decoder passes the probe', broken_after is False),
        _report('invalid bytes are replaced; the app ID and the number in the same event are kept',
                decoded == ['org.example.App', 'Caf\ufffd \ufffd\ufffd title', 42]),
        _report('the invalid string reached the original as an empty string, the other as received',
                message.seen_pointers[0] is not slots and message.seen_pointers[0][1].s == ('char[]', b'')
                and message.seen_pointers[0][0].s is slots[0].s),
        _report('valid strings use the original with the same pointer',
                valid_decoded == ['café'] and valid.seen_pointers == [valid_slots]),
        _report('with only the NULL fix switched on, invalid UTF-8 still raises', null_only_raises),
    ]
    return _finish('test_invalid_utf8_workaround', results_lst)


def test_short_decoder_result_raises() -> bool:
    ffi = _FakeFFI()

    class ShortMessage:
        """An original decoder that returns one value fewer than the message has arguments."""

        def __init__(self, func, arguments, version):
            self.name, self.arguments, self.version = func.__name__, arguments, version

        def c_to_arguments(self, args_ptr):
            values = []
            for index, argument in enumerate(self.arguments[:-1]):
                slot = args_ptr[index]
                if argument.argument_type == _FakeArgumentType.String:
                    values.append(ffi.string(slot.s).decode('utf-8'))
                else:
                    values.append(slot.u)
            return values

    decoding.install_string_decoding_workaround(ShortMessage, _FakeArgumentType.String, ffi)
    # The invalid string sits where the short result still has a place, so without the length
    # check the text would be put back silently into a list that has lost a value.
    message = ShortMessage(_event, [_FakeArgument('string'), _FakeArgument('string'), _FakeArgument('uint')], None)
    slots = ffi.new('union wl_argument[]', 3)
    slots[0].s = _text(ffi, b'org.example.App')
    slots[1].s = _text(ffi, b'bad\xff title')
    slots[2].u = 42
    try:
        decoded = message.c_to_arguments(slots)
        raised = False
    except Exception as error:
        decoded = None
        raised = type(error) is RuntimeError and "cannot place decoded strings back into message '_event'" in str(error)
    results_lst = [
        _report('a decoder result shorter than the arguments raises instead of placing text at a wrong index',
                raised and decoded is None),
    ]
    return _finish('test_short_decoder_result_raises', results_lst)


def test_start_up_check() -> bool:
    broken_ffi = _FakeFFI()
    broken_class = _fake_message_class(broken_ffi)
    broken_original = broken_class.c_to_arguments
    broken = decoding.StringDecodingCheck()
    broken.pywayland_version = '0.4.19'
    broken.run(broken_class, _FakeArgument, _FakeArgumentType, broken_ffi)
    fixed_ffi = _FakeFFI()
    fixed_class = _fake_message_class(fixed_ffi, null_ok=True, invalid_ok=True)
    fixed_original = fixed_class.c_to_arguments
    fixed = decoding.StringDecodingCheck()
    fixed.pywayland_version = '0.5.0'
    fixed.run(fixed_class, _FakeArgument, _FakeArgumentType, fixed_ffi)
    off_ffi = _FakeFFI()
    off_class = _fake_message_class(off_ffi)
    off_original = off_class.c_to_arguments
    off = decoding.StringDecodingCheck().run(off_class, _FakeArgument, _FakeArgumentType, off_ffi,
                                             apply_workaround=False)
    one_ffi = _FakeFFI()
    one_class = _fake_message_class(one_ffi, null_ok=True)
    one = decoding.StringDecodingCheck().run(one_class, _FakeArgument, _FakeArgumentType, one_ffi)
    one_message = one_class(_event, [_FakeArgument('string', nullable=True), _FakeArgument('string')], None)
    one_slots = one_ffi.new('union wl_argument[]', 2)
    one_slots[1].s = _text(one_ffi, b'ok')
    one_null_decoded = one_message.c_to_arguments(one_slots)
    one_null_pointers = list(one_message.seen_pointers)
    one_slots[1].s = _text(one_ffi, b'bad\xff')
    one_invalid_decoded = one_message.c_to_arguments(one_slots)
    hostile_ffi = _FakeFFI()
    hostile_class = _fake_message_class(hostile_ffi, empty_raises=True)
    hostile = decoding.StringDecodingCheck().run(hostile_class, _FakeArgument, _FakeArgumentType, hostile_ffi)
    saved_pywayland = sys.modules.get('pywayland', 'absent')
    sys.modules['pywayland'] = None     # makes 'import pywayland' raise ImportError
    try:
        missing = decoding.check_and_fix_string_decoding()
    finally:
        if saved_pywayland == 'absent':
            del sys.modules['pywayland']
        else:
            sys.modules['pywayland'] = saved_pywayland
    print(f"    log line (defective): {broken.summary()}")
    print(f"    log line (fixed):     {fixed.summary()}")
    print(f"    log line (missing):   {missing.summary()}")
    results_lst = [
        _report('a defective decoder: both defects found, workaround installed and working',
                broken.null_broken and broken.invalid_broken and broken.installed and broken.works
                and broken_class.c_to_arguments is not broken_original),
        _report("its log line names both defects and says 'workaround active'",
                broken.summary() == "pywayland '0.4.19' string decoding: defects found: "
                "'a NULL nullable string raises', 'a string with invalid UTF-8 raises'; workaround active"),
        _report('a decoder without the defects is left alone',
                fixed.null_broken is False and fixed.invalid_broken is False and not fixed.installed
                and fixed_class.c_to_arguments is fixed_original),
        _report("its log line says 'no defects found'",
                fixed.summary() == "pywayland '0.5.0' string decoding: no defects found, workaround not needed"),
        _report('with the workaround switched off, defects found but nothing installed',
                off.null_broken and off.invalid_broken and not off.installed
                and off_class.c_to_arguments is off_original and off.summary().endswith('workaround not active')),
        _report('only the invalid UTF-8 defect: only that fix is switched on',
                one.null_broken is False and one.invalid_broken is True and one.works is True),
        _report('  so a NULL nullable string goes to the original decoder with the same pointer',
                one_null_decoded == [None, 'ok'] and one_null_pointers == [one_slots]),
        _report('  and invalid bytes are still replaced',
                one_invalid_decoded == [None, 'bad\ufffd'] and one_message.seen_pointers[-1] is not one_slots),
        _report('a decoder the workaround cannot help: installed, the re-probe says it does not work',
                hostile.installed and hostile.works is False and 'probe still fails' in hostile.summary()),
        _report('a missing pywayland does not raise and is reported',
                'pywayland' in missing.probe_error and 'could not be probed' in missing.summary()),
    ]
    return _finish('test_start_up_check', results_lst)


class _Unprintable:
    def __str__(self):
        raise ValueError('no text')


def test_text_or_placeholder() -> bool:
    text = decoding.text_or_placeholder
    cases_lst = [
        ('None gives the placeholder',          None,                   'ERR_placeholder'),
        ('a str is kept',                       'Alpha window',         'Alpha window'),
        ('an empty str is kept',                '',                     ''),
        ('valid UTF-8 bytes are decoded',       'café'.encode(),        'café'),
        ('invalid bytes get U+FFFD',            b'Caf\xe9 title',       'Caf\ufffd title'),
        ('a bytearray is decoded',              bytearray(b'abc\xff'),  'abc\ufffd'),
        ('an int goes through str()',           42,                     '42'),
        ('an escaped byte becomes U+FFFD',      'bad\udcffbyte',        'bad\ufffdbyte'),
        ('a lone surrogate becomes "?"',        'bad\ud800byte',        'bad?byte'),
        ('a value that cannot be printed gives the placeholder', _Unprintable(), 'ERR_placeholder'),
    ]
    results_lst = []
    for label_str, value, expected in cases_lst:
        result = text(value, 'ERR_placeholder')
        results_lst.append(_report(label_str, type(result) is str and result == expected))
    sendable = all(type(text(value, 'ERR_placeholder').encode('utf-8')) is bytes for _, value, _ in cases_lst)
    results_lst.append(_report('every result encodes as UTF-8 (what D-Bus requires)', sendable))
    return _finish('test_text_or_placeholder', results_lst)


def main() -> int:
    tests_lst = [
        test_null_string_workaround,
        test_invalid_utf8_workaround,
        test_short_decoder_result_raises,
        test_start_up_check,
        test_text_or_placeholder,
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

# End of File #
