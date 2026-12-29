"""Two tiny window clients that talk the Wayland and X11 wire protocols directly, so that one file runs on every
distro and can send what no toolkit would (no app id, a title that is not valid UTF-8). Python 3.6 or later."""
import array, glob, os, select, socket, struct, tempfile, time


class WaylandClient:
    def __init__(self, path):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(path)
        self.next_id = 2
        self.buf = b''
        self.handlers = {}          # object id -> function(opcode, payload)
        self.globals = {}
        self.keys = []              # (surface id, key code, state)
        self.key_serial = None      # of the last key event; a popup menu needs one
        self.entered = None
        self.errors = []
        self.handlers[1] = self._display_event
        self.registry = self.new_id(self._registry_event)
        self.send(1, 1, struct.pack('<I', self.registry))
        self.roundtrip()
        self.compositor = self.bind('wl_compositor', 1)
        self.shm = self.bind('wl_shm', 1)
        self.unanswered = None      # a list while the program plays dead, see hang()
        self.wm_base = self.bind('xdg_wm_base', 1, self._ping_event)
        self.keyboard = None
        self.seat = self.bind('wl_seat', 1, self._seat_event)
        self.roundtrip()

    def new_id(self, handler=None):
        number = self.next_id
        self.next_id += 1
        if handler:
            self.handlers[number] = handler
        return number

    @staticmethod
    def text(value):
        if value is None:
            return struct.pack('<I', 0)
        raw = value + b'\0'
        return struct.pack('<I', len(raw)) + raw + b'\0' * (-len(raw) % 4)

    def send(self, obj, opcode, payload=b'', fds=()):
        data = struct.pack('<II', obj, ((8 + len(payload)) << 16) | opcode) + payload
        extra = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array('i', fds))] if fds else []
        self.sock.sendmsg([data], extra)

    def bind(self, iface, version, handler=None):
        name = self.globals[iface]
        number = self.new_id(handler)
        self.send(self.registry, 0, struct.pack('<I', name) + self.text(iface.encode())
                  + struct.pack('<II', version, number))
        return number

    def _display_event(self, op, data):
        if op == 0:
            self.errors.append(data)

    def _registry_event(self, op, data):
        if op == 0:
            name, size = struct.unpack('<II', data[:8])
            self.globals[data[8:8 + size - 1].decode()] = name

    def _ping_event(self, op, data):
        if self.unanswered is None:
            self.send(self.wm_base, 3, data[:4])
        else:
            self.unanswered.append(data[:4])

    def hang(self):
        """Leave the shell's "are you alive" questions without an answer until recover()."""
        self.unanswered = []

    def recover(self):
        for serial in self.unanswered or []:
            self.send(self.wm_base, 3, serial)
        self.unanswered = None
        self.roundtrip()

    def _seat_event(self, op, data):
        # Asking a seat without a keyboard for one crashes mutter 49 (its keymap file does not exist yet).
        if op == 0 and struct.unpack('<I', data[:4])[0] & 2 and self.keyboard is None:
            self.keyboard = self.new_id(self._keyboard_event)
            self.send(self.seat, 1, struct.pack('<I', self.keyboard))

    def _keyboard_event(self, op, data):
        if op == 1:
            self.entered = struct.unpack('<II', data[:8])[1]
        elif op == 2:
            self.entered = None
        elif op == 3:
            self.key_serial, _time, key, state = struct.unpack('<IIII', data[:16])
            self.keys.append((self.entered, key, state))

    def pump(self, seconds=0.0):
        """Handle what arrives within the given time; a closed connection ends it."""
        end = time.monotonic() + seconds
        while True:
            ready = select.select([self.sock], [], [], max(0, end - time.monotonic()))[0]
            if not ready:
                return
            chunk, anc, _flags, _addr = self.sock.recvmsg(65536, 256)
            for _level, _kind, raw in anc:
                for fd in array.array('i', raw[:len(raw) - len(raw) % 4]):
                    os.close(fd)
            if not chunk:
                raise ConnectionError('the compositor closed the connection: %r' % self.errors)
            self.buf += chunk
            while len(self.buf) >= 8:
                obj, word = struct.unpack('<II', self.buf[:8])
                size = word >> 16
                if len(self.buf) < size:
                    break
                payload, self.buf = self.buf[8:size], self.buf[size:]
                if obj in self.handlers:
                    self.handlers[obj](word & 0xffff, payload)

    def roundtrip(self):
        done = []
        callback = self.new_id(lambda op, data: done.append(1))
        self.send(1, 0, struct.pack('<I', callback))
        end = time.monotonic() + 10
        while not done:
            if time.monotonic() > end:
                raise TimeoutError('no answer from the compositor')
            self.pump(0.05)

    def window(self, title, app_id, parent=None):
        return Toplevel(self, title, app_id, parent)


class Toplevel:
    def __init__(self, client, title, app_id, parent=None):
        self.client = client
        self.surface = client.new_id()
        client.send(client.compositor, 0, struct.pack('<I', self.surface))
        self.xdg = client.new_id(self._configure)
        client.send(client.wm_base, 2, struct.pack('<II', self.xdg, self.surface))
        self.top = client.new_id()
        client.send(self.xdg, 1, struct.pack('<I', self.top))
        if parent:
            client.send(self.top, 1, struct.pack('<I', parent.top))
        if title is not None:
            self.set_title(title)
        if app_id is not None:
            self.set_app_id(app_id)
        self.mapped = False
        client.send(self.surface, 6)
        client.roundtrip()
        client.roundtrip()

    def set_title(self, title):
        self.client.send(self.top, 2, self.client.text(title))

    def set_app_id(self, app_id):
        self.client.send(self.top, 3, self.client.text(app_id))

    def _configure(self, op, data):
        client = self.client
        client.send(self.xdg, 4, data[:4])
        if not self.mapped:
            self.mapped = True
            width, height = 300, 200
            with tempfile.TemporaryFile() as pixels:
                pixels.write(b'\x80\x80\x80\xff' * (width * height))
                pixels.flush()
                pool, buffer_id = client.new_id(), client.new_id()
                client.send(client.shm, 0, struct.pack('<Ii', pool, width * height * 4), [pixels.fileno()])
                client.send(pool, 0, struct.pack('<IiiiiI', buffer_id, 0, width, height, width * 4, 0))
            client.send(self.surface, 1, struct.pack('<Iii', buffer_id, 0, 0))
            client.send(self.surface, 2, struct.pack('<iiii', 0, 0, width, height))
        client.send(self.surface, 6)

    def close(self):
        # A configure event that is still on its way must not be answered for a destroyed surface: the shell
        # ends a client that does that.
        self.client.handlers.pop(self.xdg, None)
        for obj, opcode in ((self.top, 0), (self.xdg, 0), (self.surface, 0)):
            self.client.send(obj, opcode)
        self.client.roundtrip()


class Popup(Toplevel):
    """A program's own popup menu, with the grab that a menu takes."""

    def __init__(self, client, parent):
        self.client = client
        self.mapped = self.done = False
        self.surface = client.new_id()
        client.send(client.compositor, 0, struct.pack('<I', self.surface))
        self.xdg = client.new_id(self._configure)
        client.send(client.wm_base, 2, struct.pack('<II', self.xdg, self.surface))
        positioner = client.new_id()
        client.send(client.wm_base, 1, struct.pack('<I', positioner))
        client.send(positioner, 1, struct.pack('<ii', 300, 200))
        client.send(positioner, 2, struct.pack('<iiii', 10, 10, 20, 20))
        self.top = client.new_id(self._popup_event)
        client.send(self.xdg, 2, struct.pack('<III', self.top, parent.xdg, positioner))
        client.send(self.top, 1, struct.pack('<II', client.seat, client.key_serial))
        client.send(self.surface, 6)
        client.roundtrip()
        client.roundtrip()

    def _popup_event(self, op, data):
        if op == 1:
            self.done = True


class X11Window:
    """One mapped X11 window with a WM_CLASS pair and a title."""

    def __init__(self, display_number, title, instance, klass, override_redirect=False):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(60)
        try:
            self.sock.connect('/tmp/.X11-unix/X%d' % display_number)
        except OSError:
            self.sock.connect('\0/tmp/.X11-unix/X%d' % display_number)
        name, cookie = self._cookie()
        self.sock.sendall(struct.pack('<BxHHHHxx', 0x6c, 11, 0, len(name), len(cookie))
                          + name + b'\0' * (-len(name) % 4) + cookie + b'\0' * (-len(cookie) % 4))
        head = self._read(8)
        body = self._read(struct.unpack('<H', head[6:8])[0] * 4)
        if head[0] != 1:
            raise ConnectionError('X server refused: %r' % body)
        base = struct.unpack('<I', body[4:8])[0]
        vendor = struct.unpack('<H', body[16:18])[0]
        formats = body[21]
        screen = 32 + vendor + (-vendor % 4) + 8 * formats
        root = struct.unpack('<I', body[screen:screen + 4])[0]
        self.window = base + 1
        # CreateWindow; value mask: background pixel, override redirect
        self.sock.sendall(struct.pack('<BBHIIhhHHHHIIII', 1, 0, 10, self.window, root, 50, 50, 300, 200, 0, 1, 0,
                                      0x2 | 0x200, 0xffffff, 1 if override_redirect else 0))
        self._property(67, instance + b'\0' + klass + b'\0')
        self._property(39, title)
        self.sock.sendall(struct.pack('<BxHI', 8, 2, self.window))

    @staticmethod
    def _cookie():
        """The newest cookie mutter wrote for its Xwayland, or two empty strings."""
        files = glob.glob(os.environ['XDG_RUNTIME_DIR'] + '/.mutter-Xwaylandauth.*')
        if not files:
            return b'', b''
        with open(max(files, key=os.path.getmtime), 'rb') as handle:
            data = handle.read()
        fields, pos = [], 2
        for _field in range(4):         # address, display number, name, cookie
            size = struct.unpack('>H', data[pos:pos + 2])[0]
            fields.append(data[pos + 2:pos + 2 + size])
            pos += 2 + size
        return fields[2], fields[3]

    def _read(self, count):
        data = b''
        while len(data) < count:
            chunk = self.sock.recv(count - len(data))
            if not chunk:
                raise ConnectionError('X server closed the connection')
            data += chunk
        return data

    def _property(self, atom, value):
        padded = value + b'\0' * (-len(value) % 4)
        self.sock.sendall(struct.pack('<BBHIIIBxxxI', 18, 0, 6 + len(padded) // 4, self.window, atom, 31, 8,
                                      len(value)) + padded)

    def close(self):
        self.sock.close()

# End of file #
