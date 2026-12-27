#!/usr/bin/env python3
"""
tests/test_remotekeys_parts.py

The parts of 'app/remotekeys' that need no D-Bus: the message parser, the virtual keyboard's
rules and the relay between a program and the compositor.

The keyboard device is an object that records what is written to it, the clock and the timers are
the test's own, and the two sides of the relay are socket pairs. No device is made and nothing
outside the process is touched. The messages come from 'tests/ei_wire.py'.
"""
__version__ = '20261227'

import os
import sys
import array
import select
import socket
import struct
import types
import pytest
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import ei_wire as wire               # noqa: E402
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR   # noqa: E402

sys.path.insert(0, os.path.join(SHIPPED_DIR, 'remotekeys'))
import ei_relay                                 # noqa: E402
import ei_messages                              # noqa: E402
import virtual_keyboard                         # noqa: E402

SHIFT, CONTROL, LETTER_A, LETTER_C, CAPS_LOCK, RIGHT_CONTROL = 42, 29, 30, 46, 58, 97


# --- Messages

def split(splitter):
    found = []
    while True:
        message = splitter.peek()
        if message is None:
            return found
        splitter.drop(message)
        found.append(message.raw)


@pytest.mark.parametrize('piece_size', [1, 7, 16, 17, 4096])
def test_messages_come_out_whole_whatever_the_pieces(piece_size):
    messages = [*wire.announcements(), wire.key(LETTER_A, 1), wire.frame(), wire.message(5, 9, b'x' * 301)]
    stream = b''.join(messages)
    splitter, found = ei_messages.MessageSplitter(), []
    for start in range(0, len(stream), piece_size):
        splitter.feed(stream[start:start + piece_size])
        found += split(splitter)
    assert found == messages


@pytest.mark.parametrize('length, good', [(0, False), (15, False), (16, True), (1 << 20, True),
                                          ((1 << 20) + 1, False), (0xffffffff, False)])
def test_length_limits(length, good):
    splitter = ei_messages.MessageSplitter()
    splitter.feed(struct.pack('=QII', 3, length, 1))
    if not good:
        with pytest.raises(ei_messages.BadStream):
            splitter.peek()
        return
    splitter.feed(b'z' * (length - 16))
    assert len(splitter.peek().raw) == length


def objects_after(messages):
    objects, answers = ei_messages.EiObjects(), []
    splitter = ei_messages.MessageSplitter()
    for raw in messages:
        splitter.feed(raw)
        message = splitter.peek()
        splitter.drop(message)
        answers.append(objects.learn(message))
    return objects, answers


def one(raw):
    splitter = ei_messages.MessageSplitter()
    splitter.feed(raw)
    return splitter.peek()


def test_keys_clicks_and_characters_are_recognised_by_the_object_only():
    objects, answers = objects_after(wire.announcements())
    assert not any(answers)
    assert objects.key_of(one(wire.key(LETTER_A, 1))) == (LETTER_A, True)
    assert objects.key_of(one(wire.key(LETTER_C, 0, wire.SECOND_KEYBOARD))) == (LETTER_C, False)
    assert objects.key_of(one(wire.key(LETTER_A, 1, keyboard=0xff13))) is None
    assert objects.key_of(one(wire.key(LETTER_A, 1, keyboard=wire.BUTTON))) is None
    assert objects.goes_with_modifiers(one(wire.click()))
    assert objects.goes_with_modifiers(one(wire.scroll()))
    assert objects.goes_with_modifiers(one(wire.keysym(0x63, 1))) and objects.goes_with_modifiers(one(wire.utf8('c')))
    assert not objects.goes_with_modifiers(one(wire.message(wire.TEXT, 0)))
    assert objects.key_of(one(wire.keysym(0x63, 1))) is None
    assert not objects.goes_with_modifiers(one(wire.message(wire.BUTTON, 0)))
    assert not objects.goes_with_modifiers(one(wire.key(LETTER_A, 1)))
    assert objects.stops_typing(one(wire.stop_emulating()))
    assert not objects.stops_typing(one(wire.stop_emulating(wire.POINTING_DEVICE)))


@pytest.mark.parametrize('body', [b'', struct.pack('=I', 30), struct.pack('=IIB', 30, 1, 0),
                                  struct.pack('=II', 30, 2), struct.pack('=II', 30, 0xffffffff)])
def test_malformed_keys_are_no_keys(body):
    objects, _answers = objects_after(wire.announcements())
    assert objects.key_of(one(wire.message(wire.KEYBOARD, 1, body))) is None


@pytest.mark.parametrize('body', [
    b'', b'\1' * 11,
    struct.pack('=QI', 0xff40, 0),                                  # a name without its zero byte
    struct.pack('=QI', 0xff40, 0xffffffff) + b'ei_keyboard\0',      # longer than the message
    struct.pack('=QI', 0xff40, 13) + b'ei_keyboard\0',              # by one
    struct.pack('=Q', 0xff40) + wire.wire_string('ei_keyboard2'),
])
def test_malformed_announcements_teach_nothing(body):
    before, _answers = objects_after(wire.announcements())
    after, answers = objects_after([*wire.announcements(), wire.message(wire.TYPING_DEVICE, 5, body)])
    assert len(after) == len(before) and not any(answers)
    assert after.key_of(one(wire.key(LETTER_A, 1, keyboard=0xff40))) is None


def test_short_announcements_of_every_kind_are_survived():
    for opcode, object_id in ((2, 0), (1, wire.CONNECTION), (4, wire.SEAT)):
        for size in (0, 3, 7):
            objects_after([*wire.announcements(), wire.message(object_id, opcode, b'\2' * size)])


@pytest.mark.parametrize('raw, ends_keys', [
    (wire.paused(), True), (wire.paused(wire.POINTING_DEVICE), False),
    (wire.destroyed(wire.TYPING_DEVICE), True), (wire.destroyed(wire.KEYBOARD), True),
    (wire.destroyed(wire.BUTTON), False), (wire.destroyed(wire.POINTING_DEVICE), False),
    (wire.destroyed(0xabcdef), False),
])
def test_what_ends_the_keys_held(raw, ends_keys):
    _objects, answers = objects_after([*wire.announcements(), raw])
    assert answers[-1] is ends_keys


def test_a_destroyed_device_takes_its_keyboard_along_and_ids_can_be_used_again():
    objects, _answers = objects_after([*wire.announcements(), wire.destroyed(wire.TYPING_DEVICE)])
    assert objects.key_of(one(wire.key(LETTER_A, 1))) is None
    assert objects.key_of(one(wire.key(LETTER_A, 1, wire.SECOND_KEYBOARD))) == (LETTER_A, True)
    objects, _answers = objects_after([
        *wire.announcements(), wire.interface_event(wire.TYPING_DEVICE, wire.KEYBOARD, 'ei_button')])
    assert objects.key_of(one(wire.key(LETTER_A, 1))) is None
    assert objects.goes_with_modifiers(one(wire.message(wire.KEYBOARD, 1)))


def test_objects_are_followed_up_to_the_limit():
    known = len(objects_after(wire.announcements())[0])
    room = ei_messages.OBJECT_LIMIT - known
    keyboards = [wire.interface_event(wire.TYPING_DEVICE, 0x10000 + number, 'ei_keyboard')
                 for number in range(room + 1)]
    objects, _answers = objects_after([*wire.announcements(), *keyboards])
    assert len(objects) == ei_messages.OBJECT_LIMIT
    assert objects.key_of(one(wire.key(LETTER_A, 1, 0x10000 + room - 1))) == (LETTER_A, True)
    assert objects.key_of(one(wire.key(LETTER_A, 1, 0x10000 + room))) is None


# --- The virtual keyboard

class RecordingDevice:
    def __init__(self):
        self.written = []

    def write_key(self, code, pressed):
        self.written.append((code, pressed))

    def held(self):
        down = set()
        for code, pressed in self.written:
            assert (code in down) != pressed, f'key {code} written twice as {pressed}'
            (down.add if pressed else down.discard)(code)
        return down


class Bench:
    def __init__(self):
        self.now = 100.0
        self.front = True
        self.device = RecordingDevice()
        self.keyboard = virtual_keyboard.VirtualKeyboard(self.device, lambda: self.front, lambda: self.now)


@pytest.fixture
def bench():
    return Bench()


def test_key_goes_the_way_of_its_press(bench):
    program = bench.keyboard.new_program()
    assert program.take(LETTER_A, True) is True
    bench.front = False
    assert program.take(LETTER_A, False) is True
    assert bench.device.written == [(LETTER_A, True), (LETTER_A, False)]
    assert program.take(LETTER_C, True) is False
    bench.front = True
    assert program.take(LETTER_C, True) is False        # a repeated press keeps its way
    assert program.take(LETTER_C, False) is False
    assert len(bench.device.written) == 2


def test_repeated_presses_and_stray_releases_write_nothing(bench):
    program = bench.keyboard.new_program()
    assert program.take(LETTER_C, False) is False
    assert [program.take(LETTER_A, True) for _count in range(3)] == [True] * 3
    assert program.take(LETTER_A, False) is True
    assert program.take(LETTER_A, False) is False
    assert bench.device.written == [(LETTER_A, True), (LETTER_A, False)]


@pytest.mark.parametrize('code, carried', [(0, False), (1, True), (98, True), (99, False), (116, False),
                                           (142, False), (143, False), (205, False), (248, True),
                                           (249, False), (0x110, False), (0xffffffff, False), (-1, False)])
def test_only_keyboard_keys_without_the_systems_own(bench, code, carried):
    program = bench.keyboard.new_program()
    assert program.take(code, True) is carried
    assert program.take(code, False) is carried
    assert len(bench.device.written) == (2 if carried else 0)


def test_a_key_held_by_two_programs_is_down_until_both_let_go(bench):
    first, second = bench.keyboard.new_program(), bench.keyboard.new_program()
    for program in (first, second):
        program.take(SHIFT, True)
    first.take(LETTER_A, True)
    bench.keyboard.forget_program(first)
    assert bench.device.held() == {SHIFT}
    second.take(SHIFT, False)
    assert bench.device.held() == set()


def test_letting_go_drops_the_late_releases(bench):
    first, second = bench.keyboard.new_program(), bench.keyboard.new_program()
    first.take(SHIFT, True)
    first.take(LETTER_A, True)
    second.take(LETTER_C, True)
    bench.front = False
    bench.keyboard.let_go()
    assert bench.device.held() == set()
    written = len(bench.device.written)
    assert first.take(LETTER_A, False) is True          # the desktop never saw the press
    assert first.take(SHIFT, True) is False             # a new press goes by the state now
    assert first.take(SHIFT, False) is False
    assert len(bench.device.written) == written


def test_clicks_wait_after_modifiers_only(bench):
    program = bench.keyboard.new_program()
    program.take(LETTER_A, True)
    assert program.wait_ms(bench.now) == 0
    for code, pressed in ((CONTROL, True), (CAPS_LOCK, True), (CONTROL, False)):
        bench.now += 1
        program.take(code, pressed)
        assert program.wait_ms(bench.now) == 60
        bench.now += 0.0595
        assert program.wait_ms(bench.now) == 1
        bench.now += 0.001
        assert program.wait_ms(bench.now) == 0


def test_clicks_wait_for_the_programs_own_modifiers_only(bench):
    first, second = bench.keyboard.new_program(), bench.keyboard.new_program()
    first.take(CONTROL, True)
    for code, pressed in ((SHIFT, True), (SHIFT, False), (CAPS_LOCK, True), (CONTROL, True), (SHIFT, True)):
        bench.now += 0.025
        second.take(code, pressed)
    assert first.wait_ms(bench.now) == 0 and second.wait_ms(bench.now) == 60
    first.take(SHIFT, True)                             # held by the other one already
    assert first.wait_ms(bench.now) == 60
    bench.now += 1
    bench.keyboard.let_go()
    assert first.wait_ms(bench.now) == 60


def test_no_wait_is_longer_than_the_limit(bench):
    program = bench.keyboard.new_program()
    program.take(SHIFT, True)
    assert [program.wait_ms(bench.now - age) for age in (0.5, 0.96, 1.0, 7.0)] == [60, 40, 0, 0]


class StandInEvdev(types.ModuleType):
    """As much of 'evdev' as the real device needs. No device is made."""

    class UInputError(Exception):
        pass

    def __init__(self, refuses=''):
        super().__init__('evdev')
        self.ecodes = types.SimpleNamespace(EV_KEY=1)
        self.refuses, self.made, self.written = refuses, [], []

    def UInput(self, events, name):                     # noqa: N802
        if self.refuses:
            raise self.UInputError(self.refuses)
        self.made.append((events, name))
        return types.SimpleNamespace(write=lambda *event: self.written.append(event),
                                     syn=lambda: self.written.append('syn'))


def test_device_writes_each_key_with_a_syn(monkeypatch):
    evdev = StandInEvdev()
    monkeypatch.setitem(sys.modules, 'evdev', evdev)
    device = virtual_keyboard.UinputDevice()
    assert evdev.made == [({1: sorted(virtual_keyboard.CARRIED_KEYS)}, virtual_keyboard.KEYBOARD_NAME)]
    for code, pressed in ((SHIFT, True), (LETTER_A, True), (SHIFT, False)):
        device.write_key(code, pressed)
    assert evdev.written == [(1, SHIFT, 1), 'syn', (1, LETTER_A, 1), 'syn', (1, SHIFT, 0), 'syn']


def test_device_that_cannot_be_made_is_an_ordinary_error(monkeypatch):
    monkeypatch.setitem(sys.modules, 'evdev', StandInEvdev(refuses='"/dev/uinput" cannot be opened for writing'))
    with pytest.raises(OSError, match='cannot be opened for writing'):
        virtual_keyboard.UinputDevice()


KEYMAPPER_CHECK = """
import sys
sys.path[:0] = sys.argv[1:]
from evdev import ecodes
from xwaykeyz.devices import Devices, VIRT_DEVICE_PREFIX
from virtual_keyboard import CARRIED_KEYS, KEYBOARD_NAME

class Keyboard:
    name = KEYBOARD_NAME
    def capabilities(self, verbose):
        return {ecodes.EV_KEY: sorted(CARRIED_KEYS)}

sys.exit(0 if Devices.is_keyboard(Keyboard()) and VIRT_DEVICE_PREFIX not in KEYBOARD_NAME else 1)
"""


def test_xwaykeyz_takes_the_keyboard_for_one():
    pytest.importorskip('evdev')
    result = subprocess.run(
        [sys.executable, '-B', '-c', KEYMAPPER_CHECK, os.path.join(SHIPPED_DIR, 'remotekeys'),
         os.path.join(REPO_DIR, 'vendors', 'xwaykeyz-main', 'src')], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


# --- The relay

class HandLoop:
    """Watches and timers as the relay needs them, turned by hand."""

    def __init__(self, bench):
        self.bench, self.watches, self.timers, self.number = bench, {}, {}, 0

    def watch(self, fd, read, write, callback):
        self.number += 1
        self.watches[self.number] = (fd, read, write, callback)
        return self.number

    def unwatch(self, number):
        del self.watches[number]

    def later(self, delay_ms, callback):
        self.number += 1
        self.timers[self.number] = (self.bench.now + delay_ms / 1000, callback)
        return self.number

    def cancel(self, number):
        del self.timers[number]

    def turn(self, limit=10000):
        """Until nothing is ready; a loop that spins fails."""
        for _count in range(limit):
            for number, (due, callback) in list(self.timers.items()):
                if due <= self.bench.now + 1e-9:
                    del self.timers[number]
                    callback()
            poll = select.poll()
            for fd, read, write, _callback in self.watches.values():
                poll.register(fd, select.POLLIN * read | select.POLLOUT * write)
            ready = dict(poll.poll(0))
            if not ready:
                return
            for number, (fd, _read, _write, callback) in list(self.watches.items()):
                if number in self.watches and fd in ready:
                    events = ready[fd]
                    callback(bool(events & select.POLLIN), bool(events & select.POLLOUT),
                             bool(events & (select.POLLHUP | select.POLLERR)))
        pytest.fail('the relay spins')


class RelayBench(Bench):
    def __init__(self):
        super().__init__()
        self.loop, self.log, self.ended = HandLoop(self), [], []
        self.program, program_side = socket.socketpair()
        self.compositor, compositor_side = socket.socketpair()
        self.keys = self.keyboard.new_program()
        self.relay = ei_relay.EiRelay(self.loop, program_side, compositor_side, self.keys,
                                      self.ended.append, self.log.append, lambda: self.now)
        for sock in (self.program, self.compositor):
            sock.setblocking(False)

    def close(self):
        self.relay.close()
        self.program.close()
        self.compositor.close()

    def announce(self):
        announced = b''.join(wire.announcements())
        self.compositor.sendall(announced)
        self.loop.turn()
        assert self.program.recv(1 << 16) == announced

    def from_program(self, *messages):
        """What of these messages reaches the compositor."""
        self.program.sendall(b''.join(messages))
        self.loop.turn()
        return received(self.compositor)

    def is_over(self):
        return self.ended == [self.relay] and not self.loop.watches and not self.loop.timers


def received(sock):
    data = b''
    try:
        while True:
            piece = sock.recv(1 << 16)
            if not piece:
                return data
            data += piece
    except BlockingIOError:
        return data


@pytest.fixture
def relay_bench():
    bench = RelayBench()
    yield bench
    bench.close()


def test_relay_takes_the_keys_and_nothing_else(relay_bench):
    relay_bench.announce()
    odd = wire.message(wire.KEYBOARD, 1, struct.pack('=I', LETTER_A))
    unknown = wire.message(0x999, 77, b'some bytes and more')
    assert relay_bench.from_program(
        wire.key(LETTER_A, 1), wire.frame(), unknown, wire.key(LETTER_A, 0), odd, wire.click(),
        wire.key(99, 1), wire.scroll()) == b''.join(
            [wire.frame(), unknown, odd, wire.click(), wire.key(99, 1), wire.scroll()])
    assert relay_bench.device.written == [(LETTER_A, True), (LETTER_A, False)]


def test_relay_leaves_keys_with_the_desktop_while_not_in_front(relay_bench):
    relay_bench.announce()
    relay_bench.front = False
    keys = [wire.key(LETTER_A, 1), wire.key(SHIFT, 1), wire.key(LETTER_A, 0)]
    assert relay_bench.from_program(*keys) == b''.join(keys)
    assert relay_bench.device.written == []


@pytest.mark.parametrize('ending', [wire.paused(), wire.destroyed(wire.KEYBOARD),
                                    wire.destroyed(wire.TYPING_DEVICE)])
def test_compositor_taking_the_keyboard_away_releases_the_keys(relay_bench, ending):
    relay_bench.announce()
    relay_bench.from_program(wire.key(SHIFT, 1), wire.key(LETTER_A, 1))
    assert relay_bench.device.held() == {SHIFT, LETTER_A}
    relay_bench.compositor.sendall(ending)
    relay_bench.loop.turn()
    assert received(relay_bench.program) == ending
    assert relay_bench.device.held() == set()


def test_program_that_stops_typing_releases_the_keys(relay_bench):
    relay_bench.announce()
    assert relay_bench.from_program(wire.key(CONTROL, 1), wire.stop_emulating()) == wire.stop_emulating()
    assert relay_bench.device.held() == set()


@pytest.mark.parametrize('who', ['program', 'compositor'])
def test_either_side_gone_ends_all_and_releases_the_keys(relay_bench, who):
    relay_bench.announce()
    relay_bench.from_program(wire.key(SHIFT, 1), wire.key(LETTER_C, 1))
    getattr(relay_bench, who).close()
    relay_bench.loop.turn()
    assert relay_bench.is_over() and relay_bench.device.held() == set()


@pytest.mark.parametrize('who', ['program', 'compositor'])
@pytest.mark.parametrize('length', [0, 15, (1 << 20) + 1])
def test_impossible_length_ends_the_connection(relay_bench, who, length):
    relay_bench.announce()
    relay_bench.from_program(wire.key(LETTER_A, 1))
    getattr(relay_bench, who).sendall(struct.pack('=QII', 0xdead, length, 1))
    relay_bench.loop.turn()
    assert relay_bench.is_over() and relay_bench.device.held() == set()
    assert len(relay_bench.log) == 1 and who in relay_bench.log[0] and str(length) in relay_bench.log[0]


def test_error_in_the_relay_ends_only_the_connection_and_logs_no_content(relay_bench):
    relay_bench.announce()

    def broken(code, pressed):
        raise ValueError(f'key {code}')
    relay_bench.keys.take = broken
    relay_bench.from_program(wire.key(LETTER_A, 1))
    assert relay_bench.is_over()
    assert 'ValueError' in relay_bench.log[0] and str(LETTER_A) not in relay_bench.log[0]


def test_click_waits_for_the_modifier_and_all_behind_it_too(relay_bench):
    relay_bench.announce()
    assert relay_bench.from_program(wire.key(SHIFT, 1), wire.frame(), wire.click(), wire.key(LETTER_A, 1),
                                    wire.click(0), wire.frame()) == wire.frame()
    assert relay_bench.device.written == [(SHIFT, True)]
    relay_bench.now += 0.059
    assert relay_bench.from_program(wire.scroll()) == b''
    relay_bench.now += 0.002
    relay_bench.loop.turn()
    assert received(relay_bench.compositor) == b''.join(
        [wire.click(), wire.click(0), wire.frame(), wire.scroll()])
    assert relay_bench.device.written == [(SHIFT, True), (LETTER_A, True)]


def test_characters_wait_for_the_modifier_too(relay_bench):
    relay_bench.announce()
    characters = [wire.keysym(0x63, 1), wire.keysym(0x63, 0), wire.utf8('é')]
    assert relay_bench.from_program(wire.key(CONTROL, 1), *characters, wire.key(CONTROL, 0)) == b''
    assert relay_bench.device.written == [(CONTROL, True)]
    relay_bench.now += 0.061
    relay_bench.loop.turn()
    assert received(relay_bench.compositor) == b''.join(characters)
    assert relay_bench.device.held() == set()


def test_clicks_and_modifiers_without_end_wait_a_second_at_most(relay_bench):
    relay_bench.announce()
    flood, clicks, held = [], [], set()
    for number in range(1700):                          # more than one read takes
        code = (SHIFT, CONTROL, SHIFT, CAPS_LOCK)[number % 4]
        flood.append(wire.key(code, int(code not in held)))
        held ^= {code}
        clicks += [wire.click(number % 2)] * (1 + number % 2)
        flood += clicks[-1 - number % 2:]
    assert len(b''.join(flood)) > 1.5 * ei_relay.READ_SIZE
    there = relay_bench.from_program(*flood)
    for _step in range(100):
        relay_bench.now += 0.01
        relay_bench.loop.turn()
        there += received(relay_bench.compositor)
    assert there == b''.join(clicks)
    # And after that, and after a time with nothing, a click waits for its modifier as before
    for pause in (0.3, 5.0, 1.5):
        relay_bench.now += pause
        assert relay_bench.from_program(wire.key(RIGHT_CONTROL, 1), wire.click(), wire.key(RIGHT_CONTROL, 0)) == b''
        relay_bench.now += 0.061
        relay_bench.loop.turn()
        assert received(relay_bench.compositor) == wire.click()


def test_side_that_does_not_read_costs_no_memory(relay_bench):
    relay_bench.announce()
    sent, stuck = 0, 0
    piece = wire.message(0x777, 3, b'm' * 5000)
    while stuck < 3:
        try:
            sent += relay_bench.program.send(piece[sent % len(piece):])
            stuck = 0
        except BlockingIOError:
            stuck += 1
        assert sent < 1 << 23, 'the relay takes in without end'
        relay_bench.loop.turn()
    waiting = len(relay_bench.relay._compositor.unsent) + len(relay_bench.relay._program.received._buffer)
    assert waiting <= ei_relay.READ_SIZE + len(piece)
    while sent > 0:
        relay_bench.loop.turn()
        data = received(relay_bench.compositor)
        assert data
        sent -= len(data)
    assert sent == 0


def send_with_fds(sock, data, fds):
    sock.sendmsg([data], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array('i', fds))])


def open_fds():
    return len(os.listdir('/proc/self/fd'))


def test_open_file_arrives_with_a_message_that_comes_in_pieces(relay_bench, tmp_path):
    relay_bench.announce()
    keymap = tmp_path / 'keymap'
    keymap.write_text('a keymap')
    raw = wire.message(wire.KEYBOARD, 1, struct.pack('=III', 1, 8, 9))
    before = open_fds()
    with open(keymap, 'rb') as keymap_file:
        send_with_fds(relay_bench.compositor, raw[:9], [keymap_file.fileno()])
        relay_bench.loop.turn()
        relay_bench.compositor.sendall(raw[9:])
        relay_bench.loop.turn()
    data, ancillary, _flags, _address = relay_bench.program.recvmsg(4096, socket.CMSG_SPACE(64))
    assert data == raw and len(ancillary) == 1
    fds = array.array('i', ancillary[0][2])
    assert len(fds) == 1
    with os.fdopen(fds[0], 'rb') as arrived:
        assert os.pread(arrived.fileno(), 100, 0) == b'a keymap'
    assert open_fds() == before


def test_open_files_without_messages_are_limited_and_closed(relay_bench):
    relay_bench.announce()
    before = open_fds()
    start = wire.message(0x55, 1, b'n' * 600)
    with open(os.devnull, 'rb') as null_file:
        for count, still_there in ((200, True), (53, True), (1, False)):
            send_with_fds(relay_bench.program, start[:1], [null_file.fileno()] * count)
            relay_bench.loop.turn()
            assert (not relay_bench.ended) is still_there
    assert relay_bench.is_over()
    assert open_fds() == before - 2             # the relay's two sockets

# End of file #
