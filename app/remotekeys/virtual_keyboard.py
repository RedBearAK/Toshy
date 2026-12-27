__version__ = '20261227'

# remotekeys/virtual_keyboard.py
#
# The keyboard that remote keys come out of: one uinput device for all programs, which a
# keymapper takes hold of like any other keyboard, and for each program the record of the keys it
# holds.
#
# The rules, all in ProgramKeys.take():
#   - A key goes to the virtual keyboard only while 'may_type' says yes at its press; otherwise it
#     stays in the desktop's own stream.
#   - A release goes the way its press went, whatever has changed in between.
#   - A key that two programs hold is down until both have let go of it.
#   - let_go() releases all that a program holds. A release that still comes for such a key is
#     dropped: the desktop never saw its press.

import time


# The name a user sees and may have put in a keymapper's settings (as the type of the keyboard,
# in a list of devices): not to be changed.
KEYBOARD_NAME       = 'Toshy Remote Input Keyboard'

# Keys that never go to the virtual keyboard, as the kernel or the system acts on them itself when
# they come from a device: Print/SysRq (with Alt, the kernel's emergency keys), power, sleep, wake
# up and suspend. The device is made without them.
SYSTEM_KEYS         = frozenset((99, 116, 142, 143, 205))

# The key codes of 'linux/input-event-codes.h' that are keys of a keyboard: from Escape to the
# end of the range that every program and X11 can take.
CARRIED_KEYS        = frozenset(range(1, 249)) - SYSTEM_KEYS

# Ctrl, Shift, Alt and Super on both sides, and Caps Lock, which keymappers often make a modifier
MODIFIER_KEYS       = frozenset((29, 42, 54, 56, 58, 97, 100, 125, 126))

# A modifier takes the long way round, through the keymapper. What the desktop gets right behind it
# (a click, a scroll, a character) takes the short one, so it waits for this time first. Measured
# with modifier and click sent together: with a wait of 40 ms one click in fifteen lost its
# modifier on GNOME, with 60 ms none in 120 on GNOME and Plasma.
SETTLE_SECS         = 0.060
# Nothing waits longer than this after it came. A program that sends clicks and modifiers without
# end would otherwise fall further and further behind.
WAIT_LIMIT_SECS     = 1.0

_DESKTOP, _KEYBOARD, _DROPPED = 'desktop', 'keyboard', 'dropped'


class UinputDevice:
    """The kernel's side: a keyboard made through '/dev/uinput'. It is gone with the process, and
    the kernel then releases what is still held on it."""

    def __init__(self):
        from evdev import UInput, UInputError, ecodes   # here, so that the rules above need no evdev
        try:
            self._device = UInput({ecodes.EV_KEY: sorted(CARRIED_KEYS)}, name=KEYBOARD_NAME)
        except UInputError as problem:
            raise OSError(str(problem)) from problem
        self._key_event = ecodes.EV_KEY

    def write_key(self, code: 'int', pressed: 'bool') -> 'None':
        self._device.write(self._key_event, code, int(pressed))
        self._device.syn()


class VirtualKeyboard:
    """One device, shared by the programs. 'may_type' is asked at each press."""

    def __init__(self, device, may_type, clock=time.monotonic):
        self._device = device
        self._may_type = may_type
        self._clock = clock
        self._holders = {}          # key code -> the programs that hold it
        self._programs = set()

    def new_program(self) -> 'ProgramKeys':
        program = ProgramKeys(self, self._clock)
        self._programs.add(program)
        return program

    def forget_program(self, program: 'ProgramKeys') -> 'None':
        program.let_go()
        self._programs.discard(program)

    def let_go(self) -> 'None':
        """Release everything, for all programs."""
        for program in list(self._programs):
            program.let_go()

    def may_type(self) -> 'bool':
        return bool(self._may_type())

    def hold(self, code: 'int', program: 'ProgramKeys') -> 'None':
        holders = self._holders.setdefault(code, set())
        if not holders:
            self._device.write_key(code, True)
        holders.add(program)

    def release(self, code: 'int', program: 'ProgramKeys') -> 'None':
        holders = self._holders.get(code, set())
        if program in holders:
            holders.discard(program)
            if not holders:
                self._device.write_key(code, False)


class ProgramKeys:
    """The keys of one program."""

    def __init__(self, keyboard: 'VirtualKeyboard', clock):
        self._keyboard = keyboard
        self._clock = clock
        self._ways = {}             # carried key code that is down -> the way its press went
        self._settled_at = clock()

    def take(self, code: 'int', pressed: 'bool') -> 'bool':
        """A key of the program. True when it was dealt with here; False when it has to go on to
        the desktop."""
        if code not in CARRIED_KEYS:
            return False
        if not pressed:
            way = self._ways.pop(code, _DESKTOP)
            if way == _KEYBOARD:
                self._change(self._keyboard.release, code)
            return way != _DESKTOP
        # A press of a key that is down already (a program repeating it) changes nothing.
        if self._ways.get(code) not in (_DESKTOP, _KEYBOARD):
            self._ways[code] = _KEYBOARD if self._keyboard.may_type() else _DESKTOP
            if self._ways[code] == _KEYBOARD:
                self._change(self._keyboard.hold, code)
        return self._ways[code] == _KEYBOARD

    def let_go(self) -> 'None':
        """Release what this program holds on the virtual keyboard."""
        for code, way in list(self._ways.items()):
            if way == _KEYBOARD:
                self._ways[code] = _DROPPED
                self._change(self._keyboard.release, code)

    def _change(self, hold_or_release, code: 'int') -> 'None':
        hold_or_release(code, self)
        if code in MODIFIER_KEYS:
            self._settled_at = self._clock() + SETTLE_SECS

    def wait_ms(self, came_at: 'float') -> 'int':
        """How long a click or character of this program that came at 'came_at' (by the clock) still
        has to wait, so that it does not overtake one of the program's own modifiers. Those of
        other programs do not count."""
        until = min(self._settled_at, came_at + WAIT_LIMIT_SECS)
        return max(0, int((until - self._clock()) * 1000 + 0.999))

# End of file #
