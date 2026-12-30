# Toshy, Game Mode and Desktop Mode (gamescope sessions)

This note explains how Toshy behaves on SteamOS (the Steam Deck's system) and on other systems
with a "Game Mode" made by gamescope (Bazzite, ChimeraOS, Nobara, Jovian-NixOS), and why it
behaves that way. It is written for users who wonder why Toshy stops in Game Mode, and for anyone
who later wants to change that.

The facts below are marked by where they come from: **measured** in a virtual machine running
SteamOS 3.9.10, **read from code** (Toshy's own, in this repository), or **needs a real Deck**.
The section "How this was measured" at the end says what the virtual machine could and could not
show.

[login-and-restart-flow.md](login-and-restart-flow.md) describes an ordinary login and all the parts
that are named here. File names are relative to the folder `app` in the repository, and to
`~/.config/toshy/app` in an installed Toshy.

## The short version

- Switching between Game Mode and Desktop Mode is a logout and a new login, done for you by the
  login manager. In the virtual machine the gap between the old login session ending and the new
  one beginning was well under a second.
- Toshy runs only in Desktop Mode. When you switch to Game Mode, Toshy's keymapper is stopped
  about a second after Game Mode's session begins. When you come back to Desktop Mode, it starts
  again on its own; in the virtual machine it was remapping well within half a minute of the
  desktop session beginning.
- On a Steam Deck, Toshy does not take the Deck's own controls (the controller's built-in
  keyboard interface and the power and volume buttons). It matters only with an external keyboard.
- Leaving the keymapper running through Game Mode, doing nothing there, and taking over again on
  the way back would save some of those seconds. The process itself would survive the switch
  (measured), but it would come back with an out-of-date idea of the desktop around it, and while
  it stays it would still sit between your keyboard and the game. That is why Toshy stops instead.
  The section "Why the keymapper does not stay running through Game Mode" has the details.

## How the two modes work

On SteamOS each mode is its own login session. The login manager (SDDM) logs the `deck` user in
automatically, into whichever session was chosen last:

- Game Mode: the session file `gamescope-wayland.desktop` (gamescope and Steam).
- Desktop Mode: the session file `plasma.desktop` (KDE Plasma on Wayland), or `plasmax11.desktop`
  for X11.

Steam's "Switch to Desktop" runs `steamos-session-select`, which asks SteamOS's own manager
service (through `steamosctl`) to switch. The "Return to Gaming Mode" icon on the desktop does the
same (`steamosctl switch-to-game-mode`) when the default login mode is "desktop"; otherwise it
logs out of Plasma, and SDDM logs in again into Game Mode, the default.

What happens then, as observed on SteamOS 3.9.10 (systemd 261) in the virtual machine:

1. The programs of the old session are stopped (for Plasma: KWin, plasmashell and the other
   desktop services), and the old login session ends.
2. SDDM itself keeps running (the same process throughout). It sets up a new display and logs
   the user in again, into the other session file.
3. A new login session begins, with a new session number. In the system log the gap between
   "Removed session" and "New session" was well under a second.

What survives a switch, and what does not (measured over three visits to Game Mode and back and
one Desktop-to-Desktop switch, with an observer that ran as root, outside the user's own
sessions):

| What | After a switch |
|---|---|
| The user's service manager (`systemctl --user`) | Keeps running: same process before and after |
| Programs started as user services (Toshy's services, for example) | Keep running, unless something stops them (Toshy stops its own; see below) |
| Programs started from a Konsole window on Plasma 6 | Keep running: Plasma starts them inside the user's service manager, not in the login session |
| Programs that belong to the login session itself | Killed: SteamOS sets `KillUserProcesses=yes` in `/etc/systemd/logind.conf.d/killuserprocesses.conf` |
| The login session number (`XDG_SESSION_ID`) | New |
| The Wayland display name | `wayland-0` again in Desktop Mode, but it is a new compositor |
| The X11 (Xwayland) authorization file (`XAUTHORITY`) | New file name in each desktop session |

The user's service manager survives because the user is without a session only briefly: systemd
stops it only after the user has had no session at all for `UserStopDelaySec` (10 seconds, the
default, unchanged on SteamOS), and a switch leaves a gap of a fraction of a second. "Linger"
(`loginctl enable-linger`, which a user may turn on for themselves on SteamOS) made no difference:
the service manager survived with and without it. For the same reason, Toshy's installer does not
offer to set that time to 0 (`--end-services-at-logout`) on a system with gamescope sessions.

Booting straight into Desktop Mode is a setting of SteamOS:

```
steamos-session-select plasma-wayland-persistent
```

sets the default login mode to "desktop" (`steamosctl get-default-login-mode` then says
`desktop`) and writes `Session=plasma.desktop` into `/etc/sddm.conf.d/zz-holo-autologin.conf`.
`steamos-session-select gamescope`, which Steam uses, sets it back to "game". A boot into Desktop
Mode followed by a visit to Game Mode and back behaved the same way as the switches above.

## What Toshy does at each point

**Entering Game Mode** (a switch, or a boot straight into Game Mode):

- Toshy's session monitor (`scripts/tshysvc-sessmon`, which looks at the login sessions every
  2 seconds) sees that the display session has changed, asks `toshy_common/gamescope_session.py`
  whether the new one is a gamescope session, and if so, when the keymapper runs, stops it
  ('toshy-config.service'), the window context services and the start notice, and leaves a
  marker (below). In the virtual machine this happened about a second after the Game Mode session
  began, with log lines like these:

  ```
  SESSMON_SVC: Stopping config service because the new display session is a gamescope session (Session check: session '144' is a gamescope session (desktop 'gamescope').)
  toshy-config: (-K) Ungrabbing: 'QEMU QEMU USB Keyboard' (removed)
  ```

- A Toshy service that tries to start while Game Mode is on (after a boot into Game Mode, or a
  restart) runs the start condition `scripts/tshysvc-session-check` first (the `ExecCondition=`
  line of each unit), and is skipped: systemd leaves it "inactive", not "failed", and does not
  restart it. The log says, for example:

  ```
  Toshy session check (20261222): Session check: Toshy does not start now, because this is a gamescope session (Game Mode): session '146' is a gamescope session (desktop 'gamescope'). Toshy starts at the next login to a desktop session (the 'Toshy Systemd Services Kickstart' login entry starts it).
  ```

- Either way, a marker file `toshy-gamescope-refusal` is left in `$XDG_RUNTIME_DIR`, so that Toshy
  knows to start again in the next desktop session.

How a session is recognised as Game Mode (read from code): first by the "Desktop" property of the
user's display session in logind, which the login manager sets from the session file (SDDM gives
`gamescope` for SteamOS's Game Mode; LightDM and GDM give the session file's name, such as
`gamescope-session-steam`). It can be read with `loginctl show-session <ID> -p Desktop`. Only when
that property is empty or cannot be read does Toshy look further: at running user units named
`gamescope-session*`, at the desktop name in the environment, and at whether the system has
gamescope sessions installed at all. The start condition also holds Toshy back in a desktop
session for as long as the environment it was started with still names gamescope (the desktop
has not yet given the user's service manager its own). Running `gamescope` as a window inside
Plasma, or as a Steam launch option, does not count as Game Mode: Toshy keeps running there. On a
system with no trace of gamescope sessions, and an environment that does not name gamescope,
the start condition lets Toshy start at once, without starting Python.

**Arriving in Desktop Mode** (a switch back):

- Plasma runs Toshy's login entry "Toshy Systemd Services Kickstart"
  (`scripts/toshy-login-kickstart.sh`). It waits 5 seconds, and when the session monitor runs,
  the marker is there and the keymapper's service is stopped (or failed, for example with its
  "unsupported session" status, 78), it starts the window context services and the keymapper again
  and removes the marker. The start condition now finds a desktop session and lets them start.
- Times in the first runs in the virtual machine (later runs were often a few seconds faster),
  counted from the moment the desktop session began: the login entry ran after 2 to 3 seconds,
  started the services after about 8 seconds, the keymapper process was running after 9 to 10
  seconds, and it was remapping (its "Ready to process input" line) after 15 to 17 seconds. About
  6 of those seconds were the keymapper setting up its devices, which is likely faster on real
  hardware.

**Booting straight into Desktop Mode** is the ordinary case: the services start as on any other
system (in the virtual machine, the keymapper was running 4 seconds after the desktop session
began, and remapping after 18 seconds, part of the boot).

**Devices left alone on a Steam Deck** (read from code, `toshy_common/builtin_input_devices.py`):
the controller's emulated keyboard ('Valve Software Steam Deck Controller', on some units 'Valve
Software Steam Controller'), and on Valve hardware (Jupiter, Galileo) also 'AT Translated Set 2
keyboard', which carries the power and volume buttons. On other machines that last name is the
ordinary laptop keyboard and is remapped as usual. Pointing devices are only read, not grabbed.

## Why the keymapper does not stay running through Game Mode

The idea: start the keymapper once in Desktop Mode, let it stay through Game Mode doing nothing
("passive"), and let it take over again at once on the way back, saving most of the time a restart
takes. Each reason below is marked **measured**, **read from code**, or **needs a real Deck**. They
are in order of weight.

1. **It would come back tied to the old desktop.** *Measured, and read from code.* The keymapper
   learns which window has focus through a method chosen once, when it starts, from the session it
   starts in (Wayland or X11, KDE or another desktop; the `environ_api()` call in the Toshy config
   file), with the help of companion services that talk to that desktop's compositor (for Plasma,
   a KWin script and 'toshy-kwin-dbus.service'). After a visit to Game Mode the desktop is a new
   one: new compositor, new session. A process that stayed running keeps the environment it was
   started with; a later change to the service manager's environment reaches only programs started
   after it. In the virtual machine, a test service started in the first desktop session found,
   after the return:
   - the Wayland socket under the same name (`wayland-0`), so a Wayland client worked again;
   - the X11 display refused: "Authorization required, but no authorization protocol specified",
     because the X11 authorization file has a new name in each desktop session;
   - its `XDG_SESSION_ID` still naming the old session.

   So the per-application remaps (which need the focused window's name) would depend on whether
   each part reconnects to the new compositor. Restarting the keymapper and its companions in the
   new session is the reliable way to get them right, and that is what Toshy does. Whether each
   companion reconnects on its own was not tested.

2. **"Doing nothing" is not free while it holds the keyboard.** *Read from code; the effect in
   games needs a real Deck.* The keymapper works by taking exclusive hold of a keyboard ("grab")
   and sending the keys on through its own virtual keyboard. In the virtual machine a test
   program's grab and its virtual keyboard both survived a visit to Game Mode (measured). So a
   passive keymapper would still be in the path of the keys typed on an external keyboard in a
   game, adding a step and a chance of a stuck key at the moment of the switch, just to pass keys
   through unchanged. To truly get out of the way it would have to let go of the keyboards on
   entering Game Mode and grab them again on the way back, which is most of what a restart does.

3. **The risk of being wrong is borne by games.** *Needs a real Deck.* A remapper that keeps
   devices in Game Mode can break input there in ways that are hard for a user to connect to
   Toshy: Steam's own handling of keyboards, the on-screen keyboard, the long press of the power
   button. Stopping removes the question.

4. **The process would survive, so that is not the obstacle.** *Measured.* For completeness: on
   stock SteamOS 3.9.10 the user's service manager and a program started as a user service
   survived each measured switch, with and without linger; programs that belong to the login
   session itself were killed. So a passive mode would not need linger or any setting to stay
   alive. This could change if a future SteamOS left the user without a session for more than 10
   seconds during a switch, or changed `UserStopDelaySec`.

### What a passive mode would need (an open design note, not a plan)

If someone wants to try it, the measurements suggest it would need at least:

- the keymapper to let go of the keyboards it holds when a gamescope session begins, and to grab
  them again only after a desktop session is confirmed (the session monitor already detects both);
- the window context method and its companions to be chosen again, or reconnected, for the new
  desktop session (a provider that finds the new compositor's companion), including the case of a
  return to a different session type (Wayland after X11, or the reverse);
- the new session's display access (`WAYLAND_DISPLAY`, `DISPLAY`, `XAUTHORITY`) to be read again
  instead of the values from the keymapper's start;
- testing on a real Deck: Game Mode with Steam reading input, an external keyboard in a game, the
  power button's long press, and suspend and resume.

The likely gain is most of the time Toshy takes to return (the times under "Arriving in Desktop
Mode" above), of which 5 seconds are the fixed wait in the login entry and a good part of the rest
is device setup; part of that could also be won by shortening those two steps, without keeping
anything running through Game Mode.

## How this was measured

In a virtual machine (QEMU/KVM) running SteamOS 3.9.10 (build 20261217.1, systemd 261), installed
from Valve's recovery image, with Toshy installed by the Nix route of `nix/README.md`.

The limit of these measurements: Game Mode itself does not come up steadily in that virtual
machine (gamescope cannot start on its virtual graphics), so each Game Mode session there ended
after a second or two and SDDM logged in again. The session switching, the user's service manager
and Toshy's own services could be observed; Steam reading input, an external keyboard in a game
and the Deck's own buttons could not.

Commands that show the same facts on a real Deck:

```
loginctl list-sessions
loginctl show-user deck -p Linger -p State -p Sessions -p Display
loginctl show-session "$(loginctl show-user deck -p Display --value)" -p Desktop -p Timestamp
systemctl show user@1000.service -p MainPID -p ActiveEnterTimestamp
systemctl --user show -p MainPID -p ActiveEnterTimestamp toshy-config.service
journalctl --user -b -o short-monotonic -u toshy-config -u toshy-session-monitor
steamosctl get-default-login-mode
```

Run the first five before and after a switch: the user's service manager keeps its `MainPID`, and
the session number changes.
