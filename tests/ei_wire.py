#!/usr/bin/env python3
"""
tests/ei_wire.py

Messages of the EI protocol for the tests of 'app/remotekeys', built here from the protocol's
description and not with the code under test: a header (object id u64, length u32 with the header,
opcode u32, native byte order) and the arguments. Not a test module.

A connection as a compositor announces it: seat 0xff01, a device with a keyboard and a text input, a
device with a button and a scroll wheel, and a second keyboard on a device of its own.
"""
__version__ = '20261227'

import struct

CONNECTION, SEAT, TYPING_DEVICE, POINTING_DEVICE = 0xff00, 0xff01, 0xff02, 0xff03
KEYBOARD, BUTTON, SCROLL                         = 0xff10, 0xff11, 0xff12
SECOND_DEVICE, SECOND_KEYBOARD, TEXT             = 0xff20, 0xff21, 0xff22


def message(object_id, opcode, body=b''):
    return struct.pack('=QII', object_id, 16 + len(body), opcode) + body


def wire_string(text):
    raw = text.encode() + b'\0'
    return struct.pack('=I', len(raw)) + raw + b'\0' * (-len(raw) % 4)


def seat_event(seat=SEAT):
    return message(CONNECTION, 1, struct.pack('=QI', seat, 1))


def device_event(device, seat=SEAT):
    return message(seat, 4, struct.pack('=QI', device, 2))


def interface_event(device, object_id, name):
    return message(device, 5, struct.pack('=Q', object_id) + wire_string(name) + struct.pack('=I', 1))


def announcements():
    """What a compositor sends until a program can type and click, as a list of messages."""
    return [
        message(0, 0, struct.pack('=I', 1)),
        message(0, 1, wire_string('ei_keyboard') + struct.pack('=I', 1)),
        message(0, 2, struct.pack('=IQI', 7, CONNECTION, 1)),
        seat_event(),
        message(SEAT, 1, wire_string('default')),
        message(SEAT, 3),
        device_event(TYPING_DEVICE),
        message(TYPING_DEVICE, 1, wire_string('typing')),
        interface_event(TYPING_DEVICE, KEYBOARD, 'ei_keyboard'),
        interface_event(TYPING_DEVICE, TEXT, 'ei_text'),
        message(TYPING_DEVICE, 6),
        device_event(POINTING_DEVICE),
        interface_event(POINTING_DEVICE, 0xff13, 'ei_pointer'),
        interface_event(POINTING_DEVICE, BUTTON, 'ei_button'),
        interface_event(POINTING_DEVICE, SCROLL, 'ei_scroll'),
        message(POINTING_DEVICE, 6),
        device_event(SECOND_DEVICE),
        interface_event(SECOND_DEVICE, SECOND_KEYBOARD, 'ei_keyboard'),
        message(TYPING_DEVICE, 7, struct.pack('=I', 8)),
    ]


def key(code, state, keyboard=KEYBOARD):
    return message(keyboard, 1, struct.pack('=II', code, state))


def click(state=1, button=0x110):
    return message(BUTTON, 1, struct.pack('=II', button, state))


def keysym(symbol, state):
    return message(TEXT, 1, struct.pack('=II', symbol, state))


def utf8(text):
    return message(TEXT, 2, wire_string(text))


def scroll(horizontal=0.0, vertical=15.0):
    return message(SCROLL, 1, struct.pack('=ff', horizontal, vertical))


def frame(device=TYPING_DEVICE, when=123456):
    return message(device, 3, struct.pack('=IQ', 8, when))


def stop_emulating(device=TYPING_DEVICE):
    return message(device, 2, struct.pack('=I', 8))


def paused(device=TYPING_DEVICE):
    return message(device, 8, struct.pack('=I', 9))


def destroyed(object_id):
    return message(object_id, 0, struct.pack('=I', 10))

# End of file #
