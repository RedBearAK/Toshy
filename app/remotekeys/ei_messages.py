__version__ = '20261227'

# remotekeys/ei_messages.py
#
# What this program has to understand of the EI protocol (libei's, version 1), which a program
# with remote control and the compositor speak on their socket. No input or output here: bytes
# come in, answers go out.
#
# A message is a header (object id, 8 bytes; length with the header, 4; opcode, 4; all in the
# machine's byte order) and its arguments. Objects are made by the compositor, which says what
# each one is; the header names only the id. So the compositor's announcements are followed as far
# as needed to know which objects are keyboards, buttons, scroll wheels and text inputs.
#
# Protocol: https://libinput.pages.freedesktop.org/libei/ ('proto/protocol.xml' in libei).
#
# Nothing in a message is trusted. Only a length that cannot be right ends the connection
# (BadStream): what follows it cannot be told apart any more. Everything else that is short,
# malformed or unknown is no key to us and passes on unchanged, so its receiver judges it as it
# would without this program.

import struct

from collections import namedtuple


HEADER              = struct.Struct('=QII')
MESSAGE_LIMIT       = 1 << 20       # the longest message libei itself accepts, header included
OBJECT_LIMIT        = 1024          # objects followed in one connection; a desktop has a handful

HANDSHAKE_ID        = 0             # the one object that exists from the start

_ID                 = struct.Struct('=Q')
_SERIAL_AND_ID      = struct.Struct('=IQ')
_ID_AND_LENGTH      = struct.Struct('=QI')
_KEY_AND_STATE      = struct.Struct('=II')

# Opcodes by interface. Events come from the compositor, requests from the program.
_HANDSHAKE_CONNECTION_EVENT = 2
_CONNECTION_SEAT_EVENT      = 1
_SEAT_DEVICE_EVENT          = 4
_DEVICE_INTERFACE_EVENT     = 5
_DEVICE_PAUSED_EVENT        = 8
_DESTROYED_EVENT            = 0     # the same in every interface followed here
_DEVICE_STOP_REQUEST        = 2     # stop_emulating
_KEYBOARD_KEY_REQUEST       = 1
_RELEASE_REQUEST            = 0     # the same in every part of a device: the object goes, not a button

# The interfaces of a device that matter here, by their name in the protocol
_DEVICE_PARTS       = {b'ei_keyboard': 'keyboard', b'ei_button': 'button', b'ei_scroll': 'scroll',
                       b'ei_text': 'text'}


class BadStream(Exception):
    """The bytes cannot be split into messages any further."""


Message = namedtuple('Message', 'object_id opcode body raw')


class MessageSplitter:
    """Bytes in the pieces they arrive in, whole messages out, one at a time."""

    def __init__(self):
        self._buffer = bytearray()

    def feed(self, data: 'bytes') -> 'None':
        self._buffer += data

    def peek(self) -> 'Message | None':
        """The next message, left in place; None until all of it is there. BadStream when its
        length is shorter than a header or longer than MESSAGE_LIMIT."""
        if len(self._buffer) < HEADER.size:
            return None
        object_id, length, opcode = HEADER.unpack_from(self._buffer)
        if not HEADER.size <= length <= MESSAGE_LIMIT:
            raise BadStream(f'a message with the length {length}')
        if len(self._buffer) < length:
            return None
        raw = bytes(self._buffer[:length])
        return Message(object_id, opcode, raw[HEADER.size:], raw)

    def drop(self, message: 'Message') -> 'None':
        """Take away the message that peek() gave."""
        del self._buffer[:len(message.raw)]


class EiObjects:
    """The objects of one connection that matter here, and what a message to them means."""

    def __init__(self):
        self._kinds = {HANDSHAKE_ID: 'handshake'}
        self._device_of = {}        # id of a part (a keyboard, a button, ...) -> its device's

    def __len__(self):
        return len(self._kinds)

    def learn(self, message: 'Message') -> 'bool':
        """Follow a message of the compositor. True when it takes a keyboard away or resets its
        keys, so that keys held on it count as released."""
        kind = self._kinds.get(message.object_id)
        if kind is None:
            return False
        if message.opcode == _DESTROYED_EVENT and kind != 'handshake':
            return self._forget(message.object_id)
        if kind == 'device' and message.opcode == _DEVICE_PAUSED_EVENT:
            return self._has_keyboard(message.object_id)
        if kind == 'handshake' and message.opcode == _HANDSHAKE_CONNECTION_EVENT:
            if len(message.body) >= _SERIAL_AND_ID.size:
                self._add(_SERIAL_AND_ID.unpack_from(message.body)[1], 'connection')
        elif kind == 'connection' and message.opcode == _CONNECTION_SEAT_EVENT:
            self._add_first_argument(message, 'seat')
        elif kind == 'seat' and message.opcode == _SEAT_DEVICE_EVENT:
            self._add_first_argument(message, 'device')
        elif kind == 'device' and message.opcode == _DEVICE_INTERFACE_EVENT:
            self._add_part(message)
        return False

    def key_of(self, message: 'Message') -> 'tuple[int, bool] | None':
        """(key code, is it pressed) when this message of the program is a well-formed key."""
        if (self._kinds.get(message.object_id) != 'keyboard' or message.opcode != _KEYBOARD_KEY_REQUEST
                or len(message.body) != _KEY_AND_STATE.size):
            return None
        code, state = _KEY_AND_STATE.unpack(message.body)
        return (code, bool(state)) if state in (0, 1) else None

    def goes_with_modifiers(self, message: 'Message') -> 'bool':
        """Is this a click, a scroll or a character, which a modifier before it changes?"""
        return (self._kinds.get(message.object_id) in ('button', 'scroll', 'text')
                and message.opcode != _RELEASE_REQUEST)

    def stops_typing(self, message: 'Message') -> 'bool':
        """Does the program say with this message that it is done with a keyboard for now?"""
        return (message.opcode == _DEVICE_STOP_REQUEST
                and self._has_keyboard(message.object_id))

    def _has_keyboard(self, device_id: 'int') -> 'bool':
        return any(device == device_id and self._kinds.get(part) == 'keyboard'
                   for part, device in self._device_of.items())

    def _add(self, object_id: 'int', kind: 'str') -> 'None':
        # Past the limit an object stays unknown: its messages pass on unchanged.
        if object_id == HANDSHAKE_ID:
            return
        self._forget(object_id)
        if len(self._kinds) < OBJECT_LIMIT:
            self._kinds[object_id] = kind

    def _add_first_argument(self, message: 'Message', kind: 'str') -> 'None':
        if len(message.body) >= _ID.size:
            self._add(_ID.unpack_from(message.body)[0], kind)

    def _add_part(self, message: 'Message') -> 'None':
        """A device says that it has a keyboard, a button, ...: its id, the interface's name (its
        length with the closing zero byte, the bytes, padding) and its version."""
        if len(message.body) < _ID_AND_LENGTH.size:
            return
        object_id, length = _ID_AND_LENGTH.unpack_from(message.body)
        name = message.body[_ID_AND_LENGTH.size:_ID_AND_LENGTH.size + length]
        if length < 1 or len(name) != length:
            return
        kind = _DEVICE_PARTS.get(name[:-1])
        if kind is None:
            return
        self._add(object_id, kind)
        if object_id in self._kinds:
            self._device_of[object_id] = message.object_id

    def _forget(self, object_id: 'int') -> 'bool':
        """Drop an object, and with a device its parts. True when a keyboard went."""
        gone = [part for part, device in self._device_of.items() if object_id in (part, device)]
        kinds = [self._kinds.pop(part, None) for part in gone]
        for part in gone:
            del self._device_of[part]
        self._kinds.pop(object_id, None)
        return 'keyboard' in kinds

# End of file #
