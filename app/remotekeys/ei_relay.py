__version__ = '20261227'

# remotekeys/ei_relay.py
#
# One program's connection to the compositor, passed on in both directions message by message.
# The keys are taken out on the way (see 'virtual_keyboard.py'); all else goes on unchanged, with
# the open files that travel along (the compositor sends its keymap as one).
#
# Memory is bounded by reading: nothing more is read from one end while something waits to be sent
# to the other, or while a click or a character waits for its modifier. What is kept is then at
# most one message of the longest size and one read. A side that stops reading only stops its own
# stream, as it would without this program in between.

import os
import time
import array
import socket

from ei_messages import MessageSplitter, EiObjects, BadStream


READ_SIZE           = 65536
FDS_PER_READ        = 253           # the most the kernel passes in one message (SCM_MAX_FD)
FDS_WAITING_LIMIT   = FDS_PER_READ


class _End:
    """One end of the relay: its socket, what was read from it and not passed on yet, and what
    waits to be sent to it."""

    def __init__(self, sock: 'socket.socket'):
        sock.setblocking(False)
        self.sock = sock
        self.received = MessageSplitter()
        self.received_fds = []
        self.unsent = bytearray()
        self.unsent_fds = []
        self.watch = None
        self.watched_for = None


class EiRelay:
    """Passes on between 'program' and 'compositor' (connected stream sockets, which it closes)
    until one of them is gone or close() is called, and then calls on_end(self) once. 'keys' is
    the program's ProgramKeys; whatever it holds is released at the end."""

    def __init__(self, loop, program: 'socket.socket', compositor: 'socket.socket', keys, on_end, log,
                 clock=time.monotonic):
        self._loop = loop
        self._keys = keys
        self._on_end = on_end
        self._log = log
        self._clock = clock
        self._objects = EiObjects()
        self._program = _End(program)
        self._compositor = _End(compositor)
        self._wait_timer = None
        self._came_at = 0.0             # when what was read from the program last came, at the earliest
        self._waited_from = None        # since the first wait after that; nothing is read meanwhile
        self._closed = False
        self._watch_ends()

    def close(self) -> 'None':
        if self._closed:
            return
        self._closed = True
        if self._wait_timer is not None:
            self._loop.cancel(self._wait_timer)
            self._wait_timer = None
        for end in (self._program, self._compositor):
            if end.watch is not None:
                self._loop.unwatch(end.watch)
                end.watch = None
            _close_all(end.received_fds)
            _close_all(end.unsent_fds)
            end.sock.close()
        self._keys.let_go()
        self._on_end(self)

    def _other(self, end: '_End') -> '_End':
        return self._compositor if end is self._program else self._program

    def _may_read(self, end: '_End') -> 'bool':
        return not self._other(end).unsent and not (end is self._program and self._wait_timer is not None)

    def _watch_ends(self) -> 'None':
        """Have the loop look for what each end is good for now. The end of a connection is
        noticed in any case."""
        if self._closed:
            return
        for end in (self._program, self._compositor):
            wanted = (self._may_read(end), bool(end.unsent))
            if wanted == end.watched_for:
                continue
            if end.watch is not None:
                self._loop.unwatch(end.watch)
            end.watched_for = wanted
            end.watch = self._loop.watch(
                end.sock.fileno(), *wanted,
                lambda *state, end=end: self._safely(self._ready, end, *state))

    def _safely(self, step, *arguments) -> 'None':
        """Whatever goes wrong in one connection ends that connection, not the program. Only the
        kind of the problem is logged: a message could hold what was typed."""
        try:
            step(*arguments)
        except Exception as problem:
            self._log(f'Ending a connection after an error in the relay ({type(problem).__name__}).')
            self.close()

    def _ready(self, end: '_End', readable: 'bool', writable: 'bool', gone: 'bool') -> 'None':
        if self._closed:
            return
        if writable:
            self._send(end)
        if readable and not self._closed and self._may_read(end):
            self._receive(end)
        elif gone:
            self.close()
        self._watch_ends()

    def _receive(self, end: '_End') -> 'None':
        try:
            data, ancillary, flags, _address = end.sock.recvmsg(
                READ_SIZE, socket.CMSG_SPACE(FDS_PER_READ * array.array('i').itemsize),
                getattr(socket, 'MSG_CMSG_CLOEXEC', 0))
        except (BlockingIOError, InterruptedError):
            if end is self._program:
                self._waited_from = None
            return
        except OSError:
            self.close()
            return
        if end is self._program:
            self._came_at = self._clock() if self._waited_from is None else self._waited_from
            if len(data) < READ_SIZE:           # that was all; what is read next is new
                self._waited_from = None
        end.received_fds += _fds_in(ancillary)
        if not data or flags & socket.MSG_CTRUNC or len(end.received_fds) > FDS_WAITING_LIMIT:
            self.close()
            return
        end.received.feed(data)
        self._pass_on(end)

    def _pass_on(self, source: '_End') -> 'None':
        """Take the messages of 'source' as far as they may go now, and send them."""
        target = self._other(source)
        take = self._goes_on_from_program if source is self._program else self._goes_on_from_compositor
        try:
            while self._wait_timer is None or source is not self._program:
                message = source.received.peek()
                if message is None:
                    break
                goes_on = take(message)
                if goes_on is None:
                    break
                source.received.drop(message)
                if goes_on:
                    target.unsent += message.raw
        except BadStream as problem:
            who = 'the program' if source is self._program else 'the compositor'
            self._log(f'Ending a connection: {who} sent {problem}.')
            self.close()
            return
        if target.unsent:
            # They must not come later than the message they belong to; earlier is fine.
            target.unsent_fds += source.received_fds
            source.received_fds.clear()
            self._send(target)

    def _goes_on_from_program(self, message) -> 'bool | None':
        """Does this message go on to the compositor? None: not yet, it stays where it is."""
        if self._objects.goes_with_modifiers(message):
            wait_ms = self._keys.wait_ms(self._came_at)
            if wait_ms > 0:
                if self._waited_from is None:
                    self._waited_from = self._clock()
                self._wait_timer = self._loop.later(
                    wait_ms, lambda: self._safely(self._modifier_has_settled))
                return None
        key = self._objects.key_of(message)
        if key is not None:
            return not self._keys.take(*key)
        if self._objects.stops_typing(message):
            self._keys.let_go()
        return True

    def _goes_on_from_compositor(self, message) -> 'bool':
        if self._objects.learn(message):
            self._keys.let_go()
        return True

    def _modifier_has_settled(self) -> 'None':
        self._wait_timer = None
        if self._closed:
            return
        self._pass_on(self._program)
        if not self._closed and self._may_read(self._program):
            self._receive(self._program)        # what came during the wait
        self._watch_ends()

    def _send(self, end: '_End') -> 'None':
        while end.unsent:
            rights = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array('i', end.unsent_fds))] \
                if end.unsent_fds else []
            try:
                sent = end.sock.sendmsg([end.unsent], rights)
            except (BlockingIOError, InterruptedError):
                return
            except OSError:
                self.close()
                return
            _close_all(end.unsent_fds)          # sent with the first byte
            del end.unsent[:sent]


def _fds_in(ancillary) -> 'list[int]':
    fds = array.array('i')
    for level, kind, payload in ancillary:
        if (level, kind) == (socket.SOL_SOCKET, socket.SCM_RIGHTS):
            fds.frombytes(payload[:len(payload) - len(payload) % fds.itemsize])
    return list(fds)


def _close_all(fds: 'list[int]') -> 'None':
    for fd in fds:
        os.close(fd)
    fds.clear()

# End of file #
