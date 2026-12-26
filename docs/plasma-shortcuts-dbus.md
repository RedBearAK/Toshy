# Plasma global shortcuts and task switcher settings over D-Bus

Technical notes behind `plasma-shortcut-keys.sh`, `plasma-task-switcher-fixer.sh`,
`kglobalaccel-current-app.sh` and the KDE Meta key tweak in `setup_toshy.py`. They explain how a
script can change Plasma 6 global shortcuts and task switcher settings in the running session,
without a logout, and why the obvious ways do not work.

Seen on Plasma 6.8.4 (Fedora 45, Wayland) and Plasma 6.6.6 (Tuxedo OS 24.04, Wayland and X11)
in December 2026. Line numbers in KDE sources are those of the `master` branch at that time unless
a branch is named.

## Where the shortcut service runs

The global shortcut service is kglobalacceld. Its D-Bus name is `org.kde.kglobalaccel`, its
object `/kglobalaccel`, its interface `org.kde.KGlobalAccel`.

| Plasma | Session | Who owns `org.kde.kglobalaccel` |
|---|---|---|
| 5 | any | the separate `kglobalaccel5` process |
| 6.0 to 6.7 | Wayland | `kwin_wayland` itself (kwin `src/globalshortcuts.cpp` line 101); the standalone `kglobalacceld` and `plasma-kglobalaccel.service` exist but exit at once |
| 6.0 to 6.7 | X11 | the standalone `kglobalacceld` (`plasma-kglobalaccel.service`) |
| 6.8 | Wayland | `kwin_wayland`; the standalone daemon and its unit were removed (kglobalacceld `src/CMakeLists.txt` on the Plasma/6.8 branch) |

`busctl --user status org.kde.kglobalaccel` shows the owner (`Comm=kwin_wayland` or
`Comm=kglobalacceld`). There is no `kglobalaccel6` program on any Plasma 6 system.

The calls below are the same whoever owns the name; scripts should rely on the D-Bus name, not on
the session type.

## What does not work, and why

- **Editing `kglobalshortcutsrc`.** The service reads the file once, when it starts (kglobalacceld
  `src/kglobalacceld.cpp` line 186; `GlobalShortcutsRegistry::loadSettings` says it "isn't
  designed to be called in between"). An edit with `kwriteconfig6` does nothing to the running
  session; `org.kde.KWin.reconfigure` does not reload shortcuts. The edit is read at the next
  login: an edit made with no D-Bus call was in effect after a reboot (Fedora 6.8.4); KWin did
  not write over it at shutdown.
- **Restarting the service.** On Wayland it lives inside KWin. `systemctl --user restart
  plasma-kglobalaccel.service` starts a daemon that exits at once (6.6.6) or finds no unit
  (6.8.4); `killall kglobalaccel6` finds nothing; Plasma 6's `kstart` rejects `--windowclass`;
  `kquitapp6 kglobalaccel` fails. KWin's shortcuts keep their old keys through all of these.
- **Restarting KWin.** `gdbus call --session --dest org.kde.KWin --object-path /KWin --method
  org.kde.KWin.replace` makes KWin exit and `kwin_wayland_wrapper` start a new one, which reads
  the file, but the user's application windows are closed with it. Never do this from a script.
- **qdbus.** `qdbus6`, `qdbus-qt6` and `qdbus-qt5` cannot pass `a(ai)` (nor the `ai` of the old
  `setForeignShortcut`); every syntax fails with `Sorry, can't pass arg of type ...`. qdbus is
  fine for calls without these types, such as `qdbus6 org.kde.KWin /KWin reconfigure`.
- **`setShortcutKeys`.** See the next section.

## `setShortcutKeys` against `setForeignShortcutKeys`

Signatures (introspection, the same on 6.6.6 and 6.8.4):

| Method | Signature | Returns |
|---|---|---|
| `setShortcutKeys` | `asa(ai)u` | `a(ai)` |
| `setForeignShortcutKeys` | `asa(ai)` | nothing |
| `shortcutKeys` | `as` | `a(ai)` |
| `defaultShortcutKeys` | `as` | `a(ai)` |
| `allActionsForComponent` | `as` | `aas` |
| `allMainComponents` | none | `aas` |
| `setInverseShortcutActions` | `sssu` | `b` |
| `yourShortcutsChanged` | `asa(ai)` | a signal, not a method |

Both setters change the service's registry and make it rewrite `kglobalshortcutsrc` (a few seconds
later). Only `setForeignShortcutKeys` sends the `yourShortcutsChanged` signal to the program that
owns the action (kglobalacceld `src/kglobalacceld.cpp` lines 557 to 569 at tag v6.8.4); the KDE
Frameworks client library turns that signal into `KGlobalAccel::globalShortcutChanged`
(frameworks kglobalaccel `src/kglobalaccel.cpp` lines 171 to 173). System Settings' Shortcuts page sends
`setForeignShortcutKeys` on Apply (plasma-desktop `kcms/keys/globalaccelmodel.cpp` line 273).

Why it matters for the task switcher: KWin's TabBox keeps its own copy of the keys of its actions
(kwin `src/tabbox/tabbox.cpp` lines 354 to 371) and refreshes it only on `globalShortcutChanged`
(lines 349 to 351). After `setShortcutKeys` (with flag 4, `NoAutoloading`; flags in kglobalacceld
`src/kglobalacceld.h` lines 41 to 43) the copy is stale, often empty. KWin then thinks the
shortcut has no modifier and takes the branch "if the shortcut has no modifiers, don't show the
tabbox" (lines 701 to 749): each key press jumps straight to the next window and the switcher never
appears, with the modifier held or not. Any later `setForeignShortcutKeys` on the same actions
cures it, which is why an "Apply" in System Settings seemed to reset something.

### Which setter is for whom

The names are written from the side of the program that owns an action, which is easy to miss
from a script. The daemon's header (kglobalacceld `src/kglobalacceld.h`; the same two comments
are in the KDE 4 header, above the older `setShortcut` and `setForeignShortcut`) has one comment
on each:

```
// to be called by main components owning the action
... setShortcutKeys(...)
// this is used if application A wants to change shortcuts of application B
... setForeignShortcutKeys(...)
```

- **"Foreign" means "not mine".** A program that sets its own action's keys already knows them
  and needs no notice, so `setShortcutKeys` sends none. A settings page or a script that changes
  another program's action is the foreign case, and the notice exists for it.
- **"Your" in `yourShortcutsChanged` addresses the owner.** It is the daemon telling KWin or
  plasmashell that someone else changed its shortcuts. A script neither calls it nor receives it.
- **A script is an outsider.** It changes actions that a running KWin or plasmashell owns, so it
  uses `setForeignShortcutKeys`. This is what was verified live and after a reboot on Plasma
  6.6.6 and 6.8.4.

### Creating a shortcut that does not exist yet

Run on Fedora 45 KDE with Plasma 6.8.4 (kf6-kglobalaccel 6.33.0, Qt 6.12.1) in a Wayland session,
where `kwin_wayland` owns the service, in December 2026. "Fired" below means a key press sent to
the guest ran the command. A statement read from the source and not seen in behaviour says "from
the source". Line numbers in this section are those of tag v6.8.4.

Neither setter creates an action. Both begin by looking the action up and return without storing
anything when the service does not know it (kglobalacceld `src/kglobalacceld.cpp` at tag v6.8.4:
`setShortcutKeys` lines 495 to 544, the lookup at 502 to 505; `setForeignShortcutKeys` lines 557
to 569, the lookup at 561 to 564); only `doRegister` (lines 360 to 385) adds one. That is the
silent no-op on a wrong name described under "Arguments". `setForeignShortcutKeys` also never
makes an action present: it calls `setShortcutKeys` with `NoAutoloading` alone (line 566). On an
action that a running program owns it changes the keys live, as above; on an action of one's own
that is not present it stores keys that do not fire (seen).

Three routes gave a key that fired live, from a script alone, with no logout:

| Route | What it needs | After logout | After reboot | Removal |
|---|---|---|---|---|
| Command | a desktop file with `X-KDE-Shortcuts=` in `~/.local/share/applications/`, nothing else | fired | fired | `cleanUp` on the component, then delete the file |
| KWin script | a KWin script that calls `registerShortcut`, the `<id>Enabled` key in `kwinrc` `[Plugins]`, then `org.kde.KWin.reconfigure` | fired | fired | `unloadScript`, delete the `Enabled` key, `unregister kwin <action>`, delete the files |
| Listener | `doRegister`, then `setShortcutKeys` with flag 2 (`SetPresent`), and a running program of one's own that listens for `globalShortcutPressed` on `/component/<name>` | dormant until the flag 2 call again | dormant until the flag 2 call again | `unregister <component> <action>` |

#### The command route

This is the route for a key that runs a command. Writing the file is all it takes: the key fired
about 3 s later, with no D-Bus call and no `kbuildsycoca6`, and nothing has to keep running. The
KSycoca cache in `~/.cache/` was rebuilt about 2 s after the file was written, and the service
registered the component then (from the source: the registry listens to `KSycoca::databaseChanged`,
`src/globalshortcutsregistry.cpp` line 233, and adds applications whose desktop file has
`X-KDE-Shortcuts`). The component is named after the file (`net.local.toshy-example.desktop`) and
has the action `_launch`, plus one per `[Desktop Action]` of the file (from the source:
`KServiceActionComponent::loadSettings`, `src/kserviceactioncomponent.cpp` line 130).
`X-KDE-Shortcuts` takes KDE key names, comma-separated for more than one key.

```
mkdir -p ~/.local/share/applications
cat > ~/.local/share/applications/net.local.toshy-example.desktop <<'EOT'
[Desktop Entry]
Type=Application
Name=Toshy example marker
Exec=/home/user/bin/mark service-example
NoDisplay=true
StartupNotify=false
X-KDE-GlobalAccel-CommandShortcut=true
X-KDE-Shortcuts=Meta+Shift+F10
EOT
for try in 1 2 3 4 5 6 7 8 9 10; do
    keys=$(gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel \
        --method org.kde.KGlobalAccel.shortcutKeys \
        "['net.local.toshy-example.desktop', '_launch', '', '']")
    [ "$keys" != '(@a(ai) [],)' ] && break
    sleep 1
done
echo "after $try s: $keys"
```

Output: `after 3 s: ([([318767161, 0, 0, 0],)],)`. `mark` is a two-line script that appends a time
and its argument to a file; the run gave its full path in `Exec=`.

System Settings' own command shortcuts take another path (from the source: plasma-desktop
`kcms/keys/kcm_keys.cpp` `addCommand`, line 240; the page itself was not driven). It writes
`~/.local/share/applications/net.local.<program>.desktop` with
`X-KDE-GlobalAccel-CommandShortcut=true` and no `X-KDE-Shortcuts`, calls `doRegister` with
`[<file name>, <display name>, '', '']`, and on Apply `setForeignShortcutKeys` on `_launch`. That
sequence, run by hand, fired and survived a logout and a reboot. `setForeignShortcutKeys` alone on
such a file, with no `doRegister`, stored nothing and did not fire.

A desktop file in `~/.local/share/kglobalaccel/` instead is not picked up live, not even after
`kbuildsycoca6`; `doRegister` with the file name as the component loads it. At the next start the
service reads that folder but skips a file with `NoDisplay=true` (from the source:
`src/globalshortcutsregistry.cpp` line 772; seen: with `NoDisplay=true` the read-back after a
reboot was empty, without it the key fired).

#### The KWin script route

```
mkdir -p ~/.local/share/kwin/scripts/toshyexample/contents/code
cat > ~/.local/share/kwin/scripts/toshyexample/metadata.json <<'EOT'
{
    "KPlugin": {
        "Id": "toshyexample",
        "Name": "Toshy example",
        "Description": "A global shortcut that writes a marker line",
        "Authors": [{"Name": "example"}],
        "License": "GPL",
        "Version": "1"
    },
    "X-Plasma-API": "javascript",
    "KPackageStructure": "KWin/Script"
}
EOT
cat > ~/.local/share/kwin/scripts/toshyexample/contents/code/main.js <<'EOT'
registerShortcut("ToshyExampleMarker", "Toshy example: write a marker line", "Meta+Alt+F11", function () {
    callDBus("org.freedesktop.systemd1", "/org/freedesktop/systemd1",
             "org.freedesktop.systemd1.Manager", "StartUnit",
             "toshytest-mark@example.service", "replace");
});
EOT
kwriteconfig6 --file kwinrc --group Plugins --key toshyexampleEnabled true
gdbus call --session --dest org.kde.KWin --object-path /KWin --method org.kde.KWin.reconfigure
sleep 1
gdbus call --session --dest org.kde.KWin --object-path /Scripting \
    --method org.kde.kwin.Scripting.isScriptLoaded toshyexample
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel \
    --method org.kde.KGlobalAccel.shortcutKeys "['kwin', 'ToshyExampleMarker', '', '']"
```

Output: `()`, `(true,)`, `([([419430458, 0, 0, 0],)],)`. The key fired at once. The folder name,
`KPlugin.Id` and the `kwinrc` key prefix are the same word. The callback runs inside KWin and
reaches the outside only through `callDBus`; here it starts a user unit (`Type=oneshot`, its
`ExecStart` runs the marker script), which needs no listener. The action belongs to component
`kwin` under the name given as `registerShortcut`'s first argument, and its default keys read back
as empty.

The key given to `registerShortcut` applies only when the action is new: after the key was changed
in `main.js` and the script reloaded, the stored key stayed. `org.kde.KWin.reconfigure` loads a
newly enabled script and unloads a disabled one (from the source: `Workspace::configChanged` runs
`Scripting::start`, kwin `src/scripting/scripting.cpp` line 672). A script loaded with `/Scripting`
`loadScript` and not enabled in `kwinrc` fired, but the next `reconfigure` or `/Scripting` `start`
unloaded it and it was not loaded after a reboot. `kpackagetool6 --type KWin/Script --install
<folder>` only copies the package to `~/.local/share/kwin/scripts/`. Fedora 45 has `qdbus-qt6` and
no `qdbus6`; `qdbus-qt6 org.kde.KWin /KWin reconfigure` exits 0.

#### The listener route

The service only emits the D-Bus signal `globalShortcutPressed`; a program of one's own must be
running to act on it. The registration is the same two calls at the first run and after every
login:

```
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel \
    --method org.kde.KGlobalAccel.doRegister \
    "['toshyexample', 'marker', 'Toshy Example', 'Write a marker line']"
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel \
    --method org.kde.KGlobalAccel.setShortcutKeys \
    "['toshyexample', 'marker', 'Toshy Example', 'Write a marker line']" \
    "[([352321592, 0, 0, 0],)]" 2
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel \
    --method org.kde.KGlobalAccel.shortcutKeys \
    "['toshyexample', 'marker', '', '']"
```

Output: `()`, then `([([352321592, 0, 0, 0],)],)` twice. A listener in shell, which must keep
running:

```
gdbus monitor --session --dest org.kde.kglobalaccel --object-path /component/toshyexample |
while read -r line; do
    case $line in
        *globalShortcutPressed*"'marker'"*) "$HOME/bin/mark" "dbus-shell-listener" ;;
    esac
done
```

`gdbus monitor` prints `/component/toshyexample: org.kde.kglobalaccel.Component.globalShortcutPressed
('toshyexample', 'marker', int64 0)` and a matching `globalShortcutReleased` line per press. The
object path is the component's unique name with `.` and `-` turned into `_`
(`net.local.toshytest-kcm.desktop` is `/component/net_local_toshytest_kcm_desktop`);
`getComponent <name>` returns it. A dbus-python listener with `add_signal_receiver(...,
signal_name='globalShortcutPressed', dbus_interface='org.kde.kglobalaccel.Component')` worked the
same. `doRegister` ignores an action ID shorter than four strings (from the source, line 366). A
component whose unique name ends in `.desktop` is a desktop-file component, not a listener one: the
service looks the file up and launches it on a press (from the source: `getOrCreateComponent`,
`src/globalshortcutsregistry.cpp` line 306).

What each call after `doRegister` gave:

| Call | Read back | Fired live | After logout | After reboot |
|---|---|---|---|---|
| `setShortcutKeys` flag 0 (new action) | keys stored | no | not tried | not tried |
| `setShortcutKeys` flag 2 (`SetPresent`) | keys stored | yes | no, until flag 2 again | no, until flag 2 again |
| `setShortcutKeys` flag 4 (`NoAutoloading`) | keys stored | no | not tried | not tried |
| `setShortcutKeys` flag 6 (both) | keys stored | yes | not pressed before flag 2 again; fired after it | no, until flag 2 again |
| `setForeignShortcutKeys` | keys stored | no | not tried | not tried |
| any of the silent ones, then `setShortcutKeys` flag 2 | stored keys kept | yes | as above | as above |

- Every `gdbus call` is its own connection, which ends at once; the flag 2 registration kept firing
  all the same. With no listener running, a key press still emits `globalShortcutPressed` (seen in
  `dbus-monitor`) and nothing happens. `/component/<name>` `invokeShortcut <action>` emits the same
  signal without a key press.
- After a logout or a reboot the action and its keys are still in the registry and the rc file,
  `/component/<name>` `isActive` is `false`, and the key does nothing even with the listener
  running. `setShortcutKeys` with flag 2 makes it fire again whatever keys it carries: an empty list
  and a different key list both left the stored keys in place. A key the user changed with
  `setForeignShortcutKeys` survived a re-run of the whole sequence with the original key in it.

#### Changing the key later

`setForeignShortcutKeys` re-keyed a present action of each of the three kinds live: the old key
stopped and the new one fired. For the command route the action is `_launch` of the file's
component, for the KWin script route `['kwin', '<action>', '', '']`:

```
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel \
    --method org.kde.KGlobalAccel.setForeignShortcutKeys \
    "['net.local.toshy-example.desktop', '_launch', '', '']" \
    "[([184549428, 0, 0, 0],)]"
```

For a command, the rc file then holds `[services][<file name>]` `_launch=<keys>`; a key equal to
the file's `X-KDE-Shortcuts` is not written there.

#### Removing it

The block below ran in two parts (the first five commands, then the four KWin lines); afterwards no
line with the test names was left in `kglobalshortcutsrc` or `kwinrc`, and the keys did nothing:

```
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel \
    --method org.kde.KGlobalAccel.unregister toshyexample marker
component=$(gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel \
    --method org.kde.KGlobalAccel.getComponent net.local.toshy-example.desktop |
    sed -n "s/^(objectpath '\(.*\)',)$/\1/p")
gdbus call --session --dest org.kde.kglobalaccel --object-path "$component" \
    --method org.kde.kglobalaccel.Component.cleanUp
rm ~/.local/share/applications/net.local.toshy-example.desktop
gdbus call --session --dest org.kde.KWin --object-path /Scripting \
    --method org.kde.kwin.Scripting.unloadScript toshyexample
kwriteconfig6 --file kwinrc --group Plugins --key toshyexampleEnabled --delete
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel \
    --method org.kde.KGlobalAccel.unregister kwin ToshyExampleMarker
rm -r ~/.local/share/kwin/scripts/toshyexample
```

- `unregister <component> <action>` removes the action from the registry and the rc file at once
  and returns `true`; the component goes with its last action.
- `/component/<name>` `cleanUp` removes only actions that are not present: on a listener component
  it kept the present action and dropped the others. On a desktop-file component it removes every
  action (from the source: `KServiceActionComponent::cleanUp`, `src/kserviceactioncomponent.cpp`
  line 81, marks them all absent first), which is what System Settings does before it deletes a
  command's file.
- Deleting a command's desktop file alone also removes the component live and the key stops, but a
  key changed with `setForeignShortcutKeys` stays in the rc file as `[services][<file name>]`
  `_launch=...`, and a new file of the same name later got that old key back. So: `cleanUp` first,
  then delete the file.
- Deleting a KWin script's files right after `reconfigure` left the script loaded (the reconfigure
  is applied a moment later and then no longer finds the package); `unloadScript` first avoids that.
  Disabling the script (`Enabled false` and `reconfigure`) also unloads it. The action stays in the
  registry until `unregister kwin <action>`.
- `~/.local/state/kglobalshortcutsstaterc` keeps a `[services][<file name>]` serial line for a
  desktop file whose component went away with its file. It holds no keys.

#### Failure signs

| What the read-back shows | Meaning |
|---|---|
| `shortcutKeys` gives `(@a(ai) [],)` | the service does not know the action: no `doRegister`, a wrong name, or a desktop file it has not picked up (yet) |
| keys read back, the key does nothing, `/component/<name>` `isActive` is `(false,)` | listener route: no action of the component is present; call `setShortcutKeys` with flag 2 |
| keys read back, the signal shows in `gdbus monitor`, nothing happens | listener route: no listener running |
| `allMainComponents` lacks the desktop file name | command route: the file is not in `applications/` or has no `X-KDE-Shortcuts`; in `kglobalaccel/` it needs `doRegister` |
| `isScriptLoaded` gives `(false,)` after `reconfigure` | KWin script: missing `"X-Plasma-API": "javascript"`, an `Id` that differs from the folder name, or the `Enabled` key not `true` |

Nothing crashed: no core dumps, and the journals of `kwin_wayland`, `plasmashell` and `kded6`
showed nothing from these calls, apart from one line per key press of a file in
`~/.local/share/kglobalaccel/`: `Access to "<path>" denied, not owned by root and executable flag
not set.` from `kwin_wayland`, after which the command ran anyway.

#### Not established

- Plasma 5, Plasma before 6.8, X11 sessions and other distributions: only Plasma 6.8.4 on Wayland
  was run.
- Whether listener-route components and desktop files in `~/.local/share/kglobalaccel/` show up in
  System Settings' Shortcuts page, and the page's own "Add Command" (read from the source, not
  driven).
- The logout test covered one present listener action, two command files and one KWin script; the
  other rows of the tables were checked after a reboot only, or not at all where a table says so.
- A key already held by another action, for any of the routes.

### Where this is written down (checked 2026-12-21)

KDE's API reference for `KGlobalAccel`, the D-Bus interface file `org.kde.KGlobalAccel.xml` and
the System Settings Shortcuts handbook do not describe `setForeignShortcutKeys`; the two header
comments above are the only hint in KDE's own files, and they give the purpose, not the signal
or the live effect. The mechanism in this document was read from the source files cited here.

## Arguments

- **Action ID**: four strings, `[component, action, component friendly name, action friendly
  name]`. Only the first two, the unique names, are used for the lookup; the friendly names may
  be empty strings. Unique names are the group and key names in `kglobalshortcutsrc` (`kwin`,
  `Walk Through Windows of Current Application Alternative`; `plasmashell`, `activate
  application launcher`) and stay English in every language: in a German session
  `allActionsForComponent` gives `['kwin', 'Walk Through Windows of Current Application',
  'KWin', 'Zwischen Fenstern der aktuellen Anwendung wechseln']`.
- **A wrong name is a silent no-op.** A set call on a name the service does not know returns
  success and changes nothing; a read returns an empty list. Read the keys back after setting
  them.
- **Keys**: an array of structs, each holding an array of exactly four integers, one per chord of
  a key sequence (`Meta+K, Meta+L` is two chords; a single combination uses the first and leaves
  three zeros). An empty array clears the action. Clear with an empty array, not with a key of
  zeros: Plasma 6.6.6 stores `[0, 0, 0, 0]` as a key.
- **Always four integers.** A struct with fewer than four integers, such as `[([42],)]`, sent to
  `setForeignShortcutKeys`, aborts `kwin_wayland` and ends the session on KDE Frameworks releases
  before the fix of [bug 524700](https://bugs.kde.org/show_bug.cgi?id=524700) (frameworks
  kglobalaccel commit 3a8789dd on the 6.24 branch).
- **A key another action holds** comes back as zeros: setting `Meta+Grave, Alt+Grave` on one
  action while another action still held `Alt+Grave` was read back as `Meta+Grave, [0, 0, 0, 0]`
  (6.6.6). Clear the old holder first.
- **Order**: the service may keep a key the action already had in its place and add new ones
  after it (asked for `Meta, Alt+F1` while the action held `Alt+F1`, 6.8.4 reports `Alt+F1,
  Meta`). Compare keys without regard to order.

### Key codes

Each integer is a Qt modifier mask plus a Qt key code (Qt `src/corelib/global/qnamespace.h`):

| Modifier | Mask |
|---|---|
| Shift | `0x02000000` |
| Ctrl | `0x04000000` |
| Alt | `0x08000000` |
| Meta | `0x10000000` |

| Keys | Integer | Parts |
|---|---|---|
| Alt+Grave | 134217824 | `0x08000000` + `Key_QuoteLeft` `0x60` |
| Alt+Tilde | 134217854 | `0x08000000` + `Key_AsciiTilde` `0x7e` |
| Meta+Grave | 268435552 | `0x10000000` + `0x60` |
| Meta+Tilde | 268435582 | `0x10000000` + `0x7e` |
| Alt+Tab | 150994945 | `0x08000000` + `Key_Tab` `0x01000001` |
| Alt+F1 | 150994992 | `0x08000000` + `Key_F1` `0x01000030` |
| Meta alone | 16777250 | `Key_Meta` `0x01000022`, no modifier |

KDE matches Alt+Shift+Grave on a US layout as Alt+Tilde (`Key_AsciiTilde`); Alt+Shift+Grave
encoded with the Shift bit (167772256) never matches.

## Working command lines

gdbus (GLib), set one key, then clear, then read back:

```
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel --method org.kde.KGlobalAccel.setForeignShortcutKeys "['kwin', 'Walk Through Windows of Current Application Alternative', '', '']" "[([134217824, 0, 0, 0],)]"
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel --method org.kde.KGlobalAccel.setForeignShortcutKeys "['kwin', 'Walk Through Windows of Current Application', '', '']" '@a(ai) []'
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel --method org.kde.KGlobalAccel.shortcutKeys "['kwin', 'Walk Through Windows of Current Application Alternative', '', '']"
```

The set prints `()`; the read prints `([([134217824, 0, 0, 0],)],)`, or `(@a(ai) [],)` for no keys.

busctl (systemd): the action ID is `as 4` and four strings; the keys are the count of structs,
then for each struct `4` and its four integers (`0` structs to clear):

```
busctl --user call org.kde.kglobalaccel /kglobalaccel org.kde.KGlobalAccel setForeignShortcutKeys 'asa(ai)' 4 kwin 'Walk Through Windows of Current Application Alternative (Reverse)' '' '' 1 4 134217854 0 0 0
busctl --user call org.kde.kglobalaccel /kglobalaccel org.kde.KGlobalAccel setForeignShortcutKeys 'asa(ai)' 4 kwin 'Walk Through Windows of Current Application (Reverse)' '' '' 0
busctl --user call org.kde.kglobalaccel /kglobalaccel org.kde.KGlobalAccel shortcutKeys as 4 plasmashell 'activate application launcher' '' ''
```

The read prints `a(ai) 2 4 16777250 0 0 0 4 150994992 0 0 0`.

Python with dbus-python:

```
import dbus
iface = dbus.Interface(dbus.SessionBus().get_object('org.kde.kglobalaccel', '/kglobalaccel'), 'org.kde.KGlobalAccel')
action_id = dbus.Array(['kwin', 'Walk Through Windows of Current Application Alternative', '', ''], signature='s')
iface.setForeignShortcutKeys(action_id, dbus.Array([dbus.Struct([dbus.Array([134217824, 0, 0, 0], signature='i')])], signature='(ai)'))
iface.setForeignShortcutKeys(action_id, dbus.Array([], signature='(ai)'))
print([[int(value) for value in key[0]] for key in iface.shortcutKeys(action_id)])
```

Listing what exists:

```
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel --method org.kde.KGlobalAccel.allMainComponents
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel --method org.kde.KGlobalAccel.allActionsForComponent "['kwin']"
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel --method org.kde.KGlobalAccel.defaultShortcutKeys "['plasmashell', 'activate application launcher', '', '']"
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel --method org.kde.KGlobalAccel.globalShortcutsByKey '([134217824, 0, 0, 0],)' '(0,)'
```

`globalShortcutsByKey` takes the match type as a struct, `'(0,)'`, and gives `(@a(ssssssaiai) [],)`
when no action holds the key; a bare `0` as the second argument fails with `Error parsing parameter
2 of type "(i)"` (Fedora 6.8.4).

`plasma-shortcut-keys.sh get|get-default|set <component> <action> [<key> ...]` wraps these, tries
gdbus, then busctl, then Python, pads every key to four integers, and reads back after a set.

## Task switcher settings

The switcher settings live in `kwinrc`, groups `[TabBox]` (the main switcher) and
`[TabBoxAlternative]`. After writing them, `org.kde.KWin.reconfigure` makes KWin read them again
(kwin `src/workspace.cpp` lines 1087 to 1097 emit `configChanged`; `src/tabbox/tabbox.cpp`
`TabBox::reconfigure` and `loadConfig`, lines 517 to 608). `ApplicationsMode`, `LayoutName` and
`HighlightWindows` were seen to change live. The Task Switcher page of System Settings does the
same on Apply: it sends the `reloadConfig` signal on `/KWin`, which is the same as `reconfigure`
(kwin `src/kcms/taskswitching/kcm.cpp` lines 111 and 112).

`DelayTime` is read only from `[TabBox]` (tabbox.cpp line 532, and the same on Plasma 5.27);
`loadConfig`, which reads both groups, never reads it, so `[TabBoxAlternative] DelayTime` has no
effect, although System Settings writes it.

### The Highlight Window effect

`[Plugins] highlightwindowEnabled=false` in `kwinrc` takes effect when KWin starts; a reconfigure
leaves the effect loaded. It can be unloaded live:

```
gdbus call --session --dest org.kde.KWin --object-path /Effects --method org.kde.kwin.Effects.unloadEffect highlightwindow
```

The switcher's own highlighting is already off with `HighlightWindows=false` in the switcher
groups. The effect is also what the Task Manager's "Hide other windows when hovering over
previews" option uses (off by default): with the option on and the effect loaded, hovering a
window thumbnail in a task's tooltip hid the other windows; with the effect unloaded it did
nothing (Fedora 6.8.4). The fixer therefore leaves the effect alone; earlier versions wrote the
`kwinrc` key. KWin marks the effect as internal: System Settings on Plasma 6 does not list it, and
Plasma 5 lists it only with a filter changed. Deleting the key turns it on again on both.

## The Meta key from Plasma 6.2 on

Up to Plasma 6.1, a tap of Meta opening the launcher is a KWin modifier-only shortcut, configured
by `kwinrc` `[ModifierOnlyShortcuts] Meta=` (kwin Plasma/6.0 `src/modifier_only_shortcuts.cpp`,
and `src/options.cpp` lines 716 to 727). That file is gone from Plasma/6.2: Meta is then an
ordinary global shortcut of plasmashell, `activate application launcher`, default keys Meta and
Alt+F1 (`[16777250, 150994992]`, the same on 6.6.6 and 6.8.4), and the `kwinrc` key does
nothing, even after a logout.

To stop a tap of Meta from opening the launcher on 6.2 and later, set the action's keys without
the bare Meta key and keep the others (read them first; a user may have added keys):

```
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel --method org.kde.KGlobalAccel.setForeignShortcutKeys "['plasmashell', 'activate application launcher', '', '']" "[([150994992, 0, 0, 0],)]"
```

To put it back, include `([16777250, 0, 0, 0],)` again. Toshy decides which way to go by the
action's default keys (`defaultShortcutKeys`): when they hold a bare Meta, Meta belongs to this
shortcut on this system. The current keys cannot tell, because after the tweak they no longer
hold Meta.

## Persistence

After `setForeignShortcutKeys` the service rewrites `kglobalshortcutsrc` within seconds, and the
keys were the same after a reboot (Fedora 6.8.4, Tuxedo 6.6.6). Keys set in Tuxedo's X11 session
(standalone daemon) were in effect in its Wayland session after the switch. An extra
`kwriteconfig6` write of the same keys after the call is redundant: the file held what
`kwriteconfig6` wrote until the service saved again, and the keys after a reboot were the same.
A logout and login through the display manager was not tried; a reboot was.

## Sources

- kglobalacceld: invent.kde.org/plasma/kglobalacceld, `src/kglobalacceld.cpp`,
  `src/kglobalacceld.h`, `src/globalshortcutsregistry.cpp`, `src/CMakeLists.txt` (Plasma/6.0 to
  6.8 branches).
- kwin: invent.kde.org/plasma/kwin, `src/globalshortcuts.cpp`, `src/tabbox/tabbox.cpp`,
  `src/workspace.cpp`, `src/kcms/taskswitching/kcm.cpp`, Plasma/6.0 `src/modifier_only_shortcuts.cpp`
  and `src/options.cpp`, Plasma/5.27 `src/tabbox/tabbox.cpp`.
- frameworks kglobalaccel: invent.kde.org/frameworks/kglobalaccel, `src/kglobalaccel.cpp`,
  `src/org.kde.KGlobalAccel.xml`.
- plasma-desktop: `kcms/keys/globalaccelmodel.cpp` lines 262 to 288.
- KDE bug 524700: https://bugs.kde.org/show_bug.cgi?id=524700
- Forum question this answers:
  https://discuss.kde.org/t/plasma-6-method-to-refresh-kglobalaccel-shortcuts/17995
