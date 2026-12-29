"""Runs in a container: starts a GNOME Shell without a screen on private buses and talks to it. Python 3.6 or later."""
import glob, json, os, re, shutil, signal, subprocess, time
import dbus

UUID = 'window-info@toshy.app'
IFACE = 'app.toshy.GnomeWindowInfo'
OBJECT_PATH = '/app/toshy/GnomeWindowInfo'
COPIES, OUT = '/copies', '/out'
HOME = os.environ['HOME']
RUNTIME = os.environ['XDG_RUNTIME_DIR']
EXT_DIR = os.path.join(HOME, '.local/share/gnome-shell/extensions')
results = []


def note(name, ok, detail=''):
    results.append({'check': name, 'ok': ok, 'detail': detail})
    print('%-5s %-46s %s' % ('ok' if ok else ('info' if ok is None else 'FAIL'), name, detail), flush=True)


def finish(file_name, **extra):
    with open(os.path.join(OUT, file_name), 'w') as handle:
        json.dump(dict(extra, version=VERSION, copy=COPY, results=results), handle, indent=1, ensure_ascii=False)
    failed = [r['check'] for r in results if r['ok'] is False]
    print('%s: %d checks passed, %d failed %s' % (VERSION, sum(1 for r in results if r['ok']), len(failed), failed))


def wait_for(read, wanted, seconds=5):
    """The last value read, once it equals the wanted one or the time is up."""
    end = time.monotonic() + seconds
    value = None
    while time.monotonic() < end:
        try:
            value = read()
        except Exception as err:
            value = 'error: %s' % err
        if value == wanted:
            return value
        time.sleep(0.1)
    return value


text = subprocess.run(['gnome-shell', '--version'], stdout=subprocess.PIPE).stdout.decode()
VERSION = re.search(r'\d[\w.]*', text).group(0)
parts = VERSION.split('.')
RELEASE = '.'.join(parts[:2]) if parts[0] == '3' else parts[0]
MODERN = parts[0] != '3' and int(parts[0]) >= 45
COPY, OTHER_COPY = ('from-45', 'from-3.32')[::1 if MODERN else -1]
HEADLESS = parts[0] != '3'
# The test drives the shell through its Eval call, which needs this option from 41 on.
UNSAFE = HEADLESS and int(parts[0]) >= 41


class Shell:
    def __init__(self, label):
        before = set(glob.glob(RUNTIME + '/wayland-*'))
        cmd = ['gnome-shell', '--wayland']
        env = dict(os.environ)
        if HEADLESS:
            cmd += ['--headless', '--virtual-monitor', '1280x800'] + (['--unsafe-mode'] if UNSAFE else [])
        else:
            cmd += ['--nested']
            env['DISPLAY'] = ':99'
        self.label = label
        self.log_path = '%s/shell-%s.log' % (OUT, label)
        self.proc = subprocess.Popen(cmd, stdout=open(self.log_path, 'w'), stderr=subprocess.STDOUT, env=env)
        self.bus = dbus.SessionBus(private=True)
        end = time.monotonic() + 90
        while not self.bus.name_has_owner('org.gnome.Shell'):
            if self.proc.poll() is not None or time.monotonic() > end:
                raise SystemExit('gnome-shell did not start, see %s' % self.log_path)
            time.sleep(0.2)
        self.obj = self.bus.get_object('org.gnome.Shell', '/org/gnome/Shell', introspect=False)
        started = wait_for(lambda: self.js('!Main.layoutManager._startingUp'), True, 60)
        note('shell started (%s)' % label, started is True, VERSION)
        sockets = [p for p in set(glob.glob(RUNTIME + '/wayland-*')) - before if not p.endswith('.lock')]
        self.wayland = sockets[0] if sockets else RUNTIME + '/wayland-0'
        time.sleep(1.5)

    def js(self, code):
        ok, out = self.obj.Eval(code, dbus_interface='org.gnome.Shell')
        if not ok:
            raise RuntimeError(str(out))
        return json.loads(out) if out else None

    def js_module(self, path, name):
        """Keep a shell module under the given name for later js() calls, on either side of GNOME 45."""
        if MODERN:
            self.js("import('resource:///org/gnome/shell/%s.js').then(m => { global.%s = m; }); 0" % (path, name))
            wait_for(lambda: self.js('typeof global.%s' % name), 'object')
        else:
            self.js('global.%s = imports.%s; 0' % (name, path.replace('/', '.')))

    def ext(self, method, *args):
        return self.obj.get_dbus_method(method, 'org.gnome.Shell.Extensions')(*args)

    def state(self):
        info = self.ext('GetExtensionInfo', UUID)
        return int(info['state']) if 'state' in info else None

    def info(self):
        service = self.bus.get_object('org.gnome.Shell', OBJECT_PATH, introspect=False)
        return {str(k): str(v) for k, v in service.GetWindowInfo(dbus_interface=IFACE, timeout=5).items()}

    def prop(self, name):
        service = self.bus.get_object('org.gnome.Shell', OBJECT_PATH, introspect=False)
        return service.Get(IFACE, name, dbus_interface='org.freedesktop.DBus.Properties')

    def stop(self):
        """End the shell and note how it ended: gone before it was told to, or by which signal afterwards."""
        died_early = self.proc.poll()
        self.bus.close()
        if died_early is None:
            self.proc.send_signal(signal.SIGTERM)
        try:
            self.proc.wait(15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        note('still running until told to stop (%s)' % self.label, died_early is None or self.label == 'abort',
             'exit status after SIGTERM: %s' % self.proc.returncode if died_early is None else 'gone by itself: %s' % died_early)


def gsettings(*args):
    run = subprocess.run(['gsettings'] + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return run.stdout.decode().strip()


# GNOME 40 has no '--unsafe-mode' and yet refuses Eval, so there a second, test-only extension allows it.
HELPER = 'eval-for-tests@example.org' if HEADLESS and not UNSAFE else None
if HELPER:
    os.makedirs(os.path.join(EXT_DIR, HELPER), exist_ok=True)
    with open(os.path.join(EXT_DIR, HELPER, 'metadata.json'), 'w') as handle:
        json.dump({'uuid': HELPER, 'name': 'Eval for tests', 'description': 'Test only', 'shell-version': [RELEASE]}, handle)
    with open(os.path.join(EXT_DIR, HELPER, 'extension.js'), 'w') as handle:
        handle.write("function init() { return {enable() { global.context.unsafe_mode = true; }, disable() {}}; }\n")


def set_enabled(uuids):
    names = [uuid for uuid in uuids + [HELPER] if uuid]
    gsettings('set', 'org.gnome.shell', 'enabled-extensions', '[%s]' % ', '.join("'%s'" % name for name in names))


set_enabled([])


def enable_in_settings():
    set_enabled([UUID])
    return UUID in gsettings('get', 'org.gnome.shell', 'enabled-extensions')


def install_files(copy, versions=None, code_change=None):
    """Copy one of the two copies into the user's extension folder. A test may set another version list or change the
    code by replacing one piece of text, which must be there."""
    target = os.path.join(EXT_DIR, UUID)
    if os.path.isdir(target):
        shutil.rmtree(target)
    os.makedirs(target)
    for name in os.listdir(os.path.join(COPIES, copy)):
        # The contents only: Python 3.6 fails on attributes that the checkout's files may have
        shutil.copyfile(os.path.join(COPIES, copy, name), os.path.join(target, name))
    if versions is not None:
        with open(target + '/metadata.json') as handle:
            data = json.load(handle)
        data['shell-version'] = versions
        with open(target + '/metadata.json', 'w') as handle:
            json.dump(data, handle)
    if code_change:
        with open(target + '/extension.js') as handle:
            code = handle.read()
        assert code_change[0] in code, 'the text to change is not in the file'
        with open(target + '/extension.js', 'w') as handle:
            handle.write(code.replace(code_change[0], code_change[1], 1))


def dbus_error(call):
    try:
        return 'answered: %s' % json.dumps(call(), default=str)
    except dbus.DBusException as err:
        return err.get_dbus_name().rsplit('.', 1)[-1]

# End of file #
