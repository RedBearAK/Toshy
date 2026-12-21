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
owns the action (kglobalacceld `src/kglobalacceld.cpp` lines 577 to 589); the KDE Frameworks
client library turns that signal into `KGlobalAccel::globalShortcutChanged` (frameworks
kglobalaccel `src/kglobalaccel.cpp` lines 171 to 173). System Settings' Shortcuts page sends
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

### An action the service does not know, or whose owner is not running

Neither setter creates an action. Both begin by looking the action up and return without storing
anything when the service does not know it (kglobalacceld `src/kglobalacceld.cpp`,
`setShortcutKeys` lines 511 to 521 and `setForeignShortcutKeys` lines 577 to 589); only
`doRegister` (lines 370 to 382), which a program's own KGlobalAccel code calls when it sets up
its actions, adds one. That is the silent no-op on a wrong name described under "Arguments".

Reported by two third-party projects in 2026 and not tested here: for an action that is
registered but whose owner is not present (a program's own new action, or a program that is not
running), `setForeignShortcutKeys` stores the keys but the key does not fire until the next
login; they have the owner set the keys itself with `setShortcutKeys` and its "set present" flag.
Toshy changes only actions that a running KWin or plasmashell owns, so this was not tried in the
guests. Before relying on either setter for another kind of action, test it and read the keys
back.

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
gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel --method org.kde.KGlobalAccel.globalShortcutsByKey '([134217824, 0, 0, 0],)' 0
```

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
groups. The effect is also what the Task Manager's "Highlight windows when hovering over task
tooltips" option uses (off by default): with the option on and the effect loaded, hovering a
window thumbnail in a task's tooltip hid the other windows; with the effect unloaded it did
nothing (Fedora 6.8.4). The fixer keeps the `kwinrc` key and does not unload the effect live.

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
