# How Toshy starts at a login, and again after a restart

This document describes what happens between logging in and the moment the keyboard is remapped,
and what happens when the Toshy services are restarted. The first part is an overview. The rest
is a reference: each part on its own, the logins that are not ordinary, and how to find out why
Toshy did not start.

- [The short version](#the-short-version)
- [The parts, one by one](#the-parts-one-by-one)
- [Tables: units, marker files, exit statuses](#tables)
- [Logins that are not ordinary](#logins-that-are-not-ordinary)
- [How to find out why it did not start](#how-to-find-out-why-it-did-not-start)
- [Older workarounds behind the gate](#older-workarounds-behind-the-gate)

File names are relative to the folder `app` in the repository. An installed Toshy has the same
files in `~/.config/toshy/app`. The user's own files, such as `toshy_config.py`, are one folder up,
in `~/.config/toshy`. The units and the login entries start their programs in
`~/.config/toshy/app/scripts`.

## The short version

Toshy remaps keys with a program called the **keymapper** (`xwaykeyz`), which reads the Toshy
config. It can do its work once three things are true:

1. **The desktop is known.** The keymapper needs the session type (X11 or Wayland), the display
   and the name of the desktop. It runs as a systemd user service, so it gets these values from
   the systemd *user manager*, and the desktop hands them to the user manager during the login,
   sometimes in several steps.
2. **The focused window can be asked for.** Shortcuts differ between a terminal and a browser. On
   X11 the keymapper asks the X server. On some Wayland desktops a small helper service, called a
   **companion** here, has to answer.
3. **This is a session Toshy works in.** It does not start in a gamescope session ("Game Mode"),
   and it stops while another user has the screen.

These parts act, roughly in this order:

| Part | What it does |
|---|---|
| Session check | Says no in a gamescope session. Asked before every part below except the monitor and the kickstart. |
| Gate | Waits until the user manager knows the desktop session, then lets the others start. |
| Companions | Four services, for KWin, COSMIC, Polo and wlroots compositors. The ones that do not belong to the session leave again. |
| Config service | Starts the keymapper with the Toshy config. |
| Start notice | Shows the "Toshy is starting" splash, then "ready" or "did not start". |
| Session monitor | Stops Toshy when the session is left or switched away from, and starts it again. |
| Login kickstart | Looks once, about 5 seconds after the desktop has started, and repairs what an earlier session left behind. |

### An ordinary login

```mermaid
flowchart TD
    login["You log in"] --> manager["systemd starts Toshy's enabled services"]
    manager --> gate{"Gate: is the desktop<br/>session known yet?"}
    gate -->|"not yet"| gate
    desktop["The desktop hands over<br/>its environment"] -.-> gate
    gate -->|"yes"| companions["Companions start;<br/>those of other desktops leave"]
    gate -->|"yes"| config["Config service starts<br/>and the splash appears"]
    companions -.->|"which window has focus"| keymapper
    config --> keymapper["Keymapper waits for its companion,<br/>if it needs one, then takes the keyboards"]
    keymapper --> ready["Splash: Toshy is ready"]
```

The session monitor starts beside all this and keeps watching. In an ordinary login the login
kickstart finds nothing to do.

With "Autostart Toshy" switched off (`toshy-services-disable`), none of the services is enabled and
Toshy does not start at a login. An update keeps it switched off; it only starts the services for
the session it runs in. `toshy-systemd-setup`, run by hand, enables them again.

### A restart by hand

`toshy-services-restart` does this:

```mermaid
flowchart TD
    look["Look once: is the session ready?"] --> stops["Stop the monitor, the config<br/>service and the companions"]
    stops --> gate["Stop the gate, so that it<br/>looks at the session afresh"]
    gate --> clear["Clear companions that had failed"]
    clear --> starts["Start the companions, the config<br/>service and the monitor"]
    starts --> message["Say how it ended: restarted, queued,<br/>or not running and why"]
```

When the session was ready, the command waits for each start. When it was not, it only queues the
starts and returns; they go on by themselves once the gate opens.

## The parts, one by one

### Session check

- **File:** `scripts/tshysvc-session-check`, which uses `toshy_common/gamescope_session.py`.
- **When it runs:** as the start condition (`ExecCondition=`) of the gate, the companions, the
  config service, the start notice and the remote keys helper.
- **What it decides:** whether this is a gamescope session. On a system with no trace of
  gamescope it answers at once, without starting Python. On a system with gamescope sessions it
  also says no when it cannot identify the session or the check fails (but not for an unusable
  Python runtime, which the service then reports itself).
- **What it leaves:** exit status 0 (start) or 1 (skip). A skipped unit is `inactive`, not
  `failed`. After a refusal the marker `toshy-gamescope-refusal` is there.
- **Asked by a command:** with `--session-kind` it only says what the session is, and answers 80
  for a gamescope session. The start commands use that for their messages. systemd never sees
  the 80.

[gamescope-sessions.md](gamescope-sessions.md) explains why Toshy does not run in Game Mode.

### The gate

- **Files:** `toshy-session-env.service`, `scripts/tshysvc-session-env`.
- **Started by:** the units that want it. It is not enabled for login itself.
- **What it waits for:** it reads the user manager's environment again and again: every quarter
  of a second for 10 seconds, every second up to a minute, then every 5 seconds.

| What it sees | What it does | Exit status |
|---|---|---|
| Session type, the display variable for it (on Wayland its socket too), and a desktop name ("ready") | Opens at once | 0 |
| Some of that is missing, but a display is up ("soft-ready") | Opens after 3 seconds without a change | 3 |
| A session type and weaker signs of a display ("weak-ready") | Opens after 30 seconds without a change | 3 |
| No sign of a display, or only weaker signs and no session type | Waits, with no time limit | |
| It is stopped while waiting | Ends cleanly | 4 |

- **After it opened:** it stays active while any of the units behind it runs and then stops by
  itself, so that the next start looks at the session again.
- **If it fails:** the units behind it start anyway (`Wants=`, not `Requires=`).
- **In the log:** lines beginning with `Toshy session env:`, such as `waiting for the desktop
  session's environment`, `still waiting after 30 s` and `ready after ... s`. The waiting lines
  name the missing values.

### The companions

- **Files:** `toshy-kwin-dbus.service`, `toshy-cosmic-dbus.service`, `toshy-polo-dbus.service`,
  `toshy-wlroots-dbus.service`; their programs in `kwin-dbus-service` and the similar folders;
  the common start decision in `toshy_common/companion_gate.py`.
- **What each decides at its start:**
  - *Mine:* it runs and answers on D-Bus which window has focus.
  - *Not mine* (X11, or another desktop): it exits with status 0 and stays `inactive`. That is
    normal for most of the four in any session.
  - *Too early to tell:* it exits with status 75 and systemd starts it again.
- The wlroots companion starts in every Wayland session and exits with status 0 if the
  compositor does not have the protocol it needs.
- **Restarts:** after a failure, 5 seconds later, at most 25 starts in 300 seconds. Status 79 (no
  usable Python runtime) is not retried.
- **Who needs one:** the keymapper on KWin, COSMIC, Polo and most wlroots compositors. On GNOME
  it asks a shell extension, Toshy's own first; on Cinnamon, Cutefish, Pantheon, sway and Hyprland
  it has its own way to ask.
- **On KWin** the companion loads a small script into KWin, which reports the focused window.
  Until the first report has come, the companion says that it has no window yet. If the script
  cannot be loaded directly, or reports no window within 15 seconds, a helper checks it, installs
  it with KDE's package tool if needed, and loads it again. If there is still no window, a short
  dialog may appear, to make KWin report one. The wlroots companion runs the same dialog script
  at its start; the dialog appears only if no window is known. The script logs under
  `journalctl --user -t toshy-kwin-kickstart`.

### The config service and the keymapper

- **Files:** `toshy-config.service`, `scripts/toshy-service-config-execstartpre.sh`,
  `scripts/tshysvc-config`, `toshy_config.py`.
- **Order of a start:**

```mermaid
flowchart TD
    pre["Start check: up to 5 s,<br/>only with no session type"] --> pause["First start in the session: 3 s pause,<br/>skipped when the gate reported ready"]
    pause --> notice["Ask for the splash,<br/>in the background"]
    notice --> runtime{"Python runtime<br/>usable?"}
    runtime -->|"no"| stop79["Exit 79, stays failed"]
    runtime -->|"yes"| display["X11: wait for the X server.<br/>No session type: exit 1, tried again"]
    display --> keymapper["Stop any older keymapper and<br/>become the keymapper"]
    keymapper --> supported{"Session<br/>supported?"}
    supported -->|"no"| stop78["Exit 78, stays failed"]
    supported -->|"yes"| context["Wait for the companion, if one is<br/>needed, then take the keyboards"]
```

- **The wait for the companion** has no time limit, and no keyboard is taken before it ends. You
  can type normally meanwhile, without remapping. After about a second the log says
  `CTX_WAIT: Waiting for ...`, with reminders later, and at the end `answered on D-Bus ...
  remapping starts`.
- **Ready:** the log line `Ready to process input.`
- **Restarts:** always, 5 seconds after it ended, except after status 78 or 79. The unit sets no
  start limit of its own, so a config that keeps failing is tried again for as long as the
  session lasts.
- **A session it cannot identify:** the config exits with status 1, which is tried again. The log
  names the settings that help (`OVERRIDE_WINDOW_MGR`, `wlroots_compositors`).
- **What it leaves:** the marker `toshy-service-config.start` after its first start.

### The start notice

- **Files:** `toshy-start-notice.service`, `scripts/toshy-start-notice.py`.
- **Started by:** `tshysvc-config`, at each start of the keymapper. It then stays for the
  session. The config service never waits for it.
- **What it shows:** "Toshy is starting", then "ready", or "did not start" when the keymapper is
  not up after 45 seconds or the config service has failed. After status 79 it only closes the
  splash, because `tshysvc-config` reports that failure itself. It uses a notification when it
  cannot show a window. The preference "Start Splash" turns it off.
- **Restarts:** after a failure, 2 seconds later, at most 5 starts in 60 seconds. Not after
  status 79.
- **In the log:** lines beginning with `Toshy start notice:`.

### The session monitor

- **Files:** `toshy-session-monitor.service`, `scripts/tshysvc-sessmon`.
- **Not behind the gate.** It waits by itself, with no time limit, until the user has a login
  session (a look every 2 seconds, every 5 after two minutes), and then looks every 2 seconds.
- **It stops** the config service, the companions, the start notice and the gate when
  - no login session of the user is left,
  - the user has logged out at the machine, and only logins without a seat are left, which have no
    part in its screen and keyboards (ssh, or a remote desktop such as xrdp or VNC),
  - the session is not the active one (another user has the screen), or
  - the display session has become a gamescope session.
- **It starts them again** when a session is active, if it was the one that stopped them. It
  does not start a config service that you stopped by hand or that had failed.
- **Which session it looks at:** the user's display session, as logind names it
  (`loginctl show-user`, property `Display`). One that is closing counts as logged out. If the
  display session has no seat, logind calls it active at all times, so the monitor looks for a session of the user that
  has a seat and goes by that one. If the user's sessions cannot be read, nothing is stopped for that reason.
- **A desktop without a seat**, for example one started over ssh and used through virtual keyboards,
  keeps Toshy as long as the monitor has not seen the user log in at the machine. After a login and
  logout there, Toshy stays off for it, also with linger. `toshy-services-restart` brings it back,
  because it starts a new monitor; `toshy-services-start` does not.
- **Restarts:** always, after 5 seconds. It never stops itself. Without `loginctl` or `systemctl`
  it cannot work and exits with status 1 each time.
- **What it leaves:** the marker `toshy-service-sessmon.start` after its first start.
- **In the log:** lines beginning with `SESSMON_SVC:`.

### The login kickstart

- **Files:** `desktop-files/Toshy_Systemd_Service_Kickstart.desktop`, an autostart entry, so the
  desktop runs it; `scripts/toshy-login-kickstart.sh`.
- **When:** once, 5 seconds after the desktop starts it. It does nothing if systemd is not in
  use or the session monitor is not enabled.
- **What it does, in this order:**
  1. Starts companions that are `failed`.
  2. Starts the config service if it is `failed` and enabled.
  3. If the gate was still waiting and the config service is on its way, stops here (and starts
     the monitor if it is down).
  4. If the monitor is not running, runs `toshy-services-restart` and stops here.
  5. If the keymapper started with an incomplete environment and the user manager's is complete
     now, restarts the config service, once per login, and stops here.
  6. If a gamescope session kept Toshy from running, starts it.
- **In the log:** lines beginning with `Toshy login kickstart:`. They go where the desktop puts
  the output of autostart programs, not under a unit that `toshy-services-log` shows. Where that
  is the journal, `journalctl --user -b | grep 'login kickstart'` finds them; elsewhere look in
  the desktop's own session log.

### Other autostart entries

- `Toshy_Import_Vars.desktop` waits 3 seconds and hands the session's variables to the user
  manager, for desktops that do not do it completely themselves.
- `Toshy_Config_Autostart.desktop` is for systems without systemd, and for CentOS 7, whose systemd has no user services. It does nothing on others.
- `Toshy_Tray.desktop` starts the tray icon, which shows and controls the services.

The entries are in `~/.config/autostart`. A session can have another folder for them: Q4OS sets
`XDG_CONFIG_HOME` to `~/.configtde` for Trinity, which then reads `~/.configtde/autostart`. Toshy
writes the entries to both folders and removes them from both. `toshy_common/autostart_folders.py`
and `scripts/toshy-autostart-folders.sh` say which folders these are.

### The commands

| Command | What it does |
|---|---|
| `toshy-services-start` | Starts the companions, the config service and the monitor, after one look at the session |
| `toshy-services-restart` | The same, after stopping everything but the start notice and the remote keys helper |
| `toshy-services-stop` | Stops everything but the remote keys helper, the monitor first, so that it cannot start something again |
| `toshy-services-status` | Shows every unit but the remote keys helper, and first what the gate or the KWin companion waits for, if one does |
| `toshy-services-log` | Follows the log of the Toshy units |
| `toshy-config-start` | Stops the services and runs the keymapper without systemd. From a terminal, it runs in the background and the terminal can be closed. With systemd (other than on CentOS 7) it may keep running after a logout, so run `toshy-services-start` afterwards. |
| `toshy-config-restart` | The same, always in the background |
| `toshy-debug` | Stops the services and runs the keymapper in the terminal with all its messages. Run `toshy-services-start` afterwards. |
| `toshy-remote-keys on`, `off`, `status`, `check` | Turns the remote keys helper on or off, shows how it stands, or looks whether it can work here (changes nothing) |

The look before a start or restart takes at most about 10 seconds. Ctrl+C during it leaves the
services as they were.

### The remote keys helper

- **Files:** `toshy-remote-keys.service`, `toshy-remote-keys-portal.conf`; the program in
  `remotekeys`; the command `toshy-remote-keys`.
- It puts the keys of remote control programs (Deskflow, Input Leap and others) on a virtual
  keyboard in Wayland sessions, so that the keymapper sees them. It is off until the user runs
  `toshy-remote-keys on`. Until then only the command itself, a link in `~/.local/bin` like those
  of the other commands, is outside Toshy's folder.
- **At login:** the desktop portal starts after it and waits for it, 12 seconds at most. When it
  fails, the portal goes by the desktop's own files, and remote control works as without Toshy.
- **When it ends while the portal uses it,** for whatever reason, the portal is started again and
  brings it back. After three starts in a minute it stays away, and the portal goes by the
  desktop's own files.

## Tables

### Units

All are systemd user units in `systemd-user-service-units`.

| Unit | Started by | Behind the gate | Restarted by systemd | Not restarted after |
|---|---|---|---|---|
| `toshy-session-env.service` | The units behind it | It is the gate | No | |
| `toshy-kwin-dbus.service`, `toshy-cosmic-dbus.service`, `toshy-polo-dbus.service`, `toshy-wlroots-dbus.service` | Login | Yes | On failure, after 5 s, 25 starts in 300 s | 79 |
| `toshy-config.service` | Login | Yes | Always, after 5 s | 78, 79 |
| `toshy-start-notice.service` | `tshysvc-config` | Yes | On failure, after 2 s, 5 starts in 60 s | 79 |
| `toshy-session-monitor.service` | Login | No | Always, after 5 s | |
| `toshy-remote-keys.service` (only after `toshy-remote-keys on`) | The desktop portal, which waits for it | No | No; the portal starts again and brings it back, 3 starts in 60 s | |

"Login" means that `default.target` of the user manager wants the unit. The user manager starts
at the first login of the user, or at boot with linger. `graphical-session.target` is not used
because some desktops do not activate it.

[README_when_adding_service_units.md](../app/systemd-user-service-units/README_when_adding_service_units.md)
lists what else to change when a unit is added.

### Marker files

All are in `$XDG_RUNTIME_DIR`, which the system removes some time after the user's last session
has ended, or keeps until shutdown with linger.

| File | Written by | Read by | Meaning and lifetime |
|---|---|---|---|
| `toshy-service-config.start` | `tshysvc-config` | `tshysvc-config`, `toshy-service-config-execstartpre.sh` | The config service has started once: no first-start pause or start check any more. Stays. |
| `toshy-service-sessmon.start` | `tshysvc-sessmon` | `tshysvc-sessmon` | The monitor has started once: no 3 s pause any more. Stays. |
| `toshy-gamescope-refusal` | `tshysvc-session-check` (also when the monitor asks it to) | Login kickstart, start commands | A gamescope session (or one that could not be checked on a system with gamescope sessions) kept Toshy from running. Removed by the login kickstart in a later desktop session. |
| `toshy-kickstart-env-restart.<session id>` | Login kickstart | Login kickstart | This login had its one restart for an incomplete environment. Stays. |
| `remotekeys/portal-attached` | Remote keys helper | `toshy-remote-keys` | The desktop portal that runs uses the helper, so it has to be started again when the helper ends. Removed then. |
| `remotekeys/sessions` | Remote keys helper | `toshy-remote-keys` | The sessions that programs have at the desktop's back end, one per line. After a crash of the helper they are closed there. |
| `toshy-runtime-failed.notified` | `tshysvc-config` | `tshysvc-config` | The user was told that the Python runtime does not start. Removed when it works again. |

### Exit statuses

These are the statuses that one part gives and another part reads. Their one home is
`toshy_common/exit_statuses.py`; scripts and units repeat the numbers, and
`tests/test_exit_statuses.py` holds them equal.

| Status | Meaning | Given by | What the reader does |
|---|---|---|---|
| 3 | The gate opened without a full ready | Gate | systemd counts it as a success; the config service keeps its first-start pause; the start commands, which ask the gate script, queue the starts; the login kickstart may restart the config service |
| 4 | The gate was stopped while it waited | Gate | systemd counts it as a clean end |
| 75 | Too early to tell, start me again | Companions | systemd starts the companion again |
| 78 | This session is not supported | Keymapper, config | systemd leaves the config service `failed`; the installer (also without systemd) and the login kickstart recognize it |
| 79 | The Python runtime does not start | Start scripts of the companions, the config service, the start notice and the remote keys helper | systemd leaves the unit `failed`; the start notice closes the splash; the installer says how to repair it. For the remote keys helper it is a failed start like any other. |
| 80 | This is a gamescope session | Session check and gate script, when a command asks them; inside the session check also for a session it cannot identify | The command says that Toshy does not start here; as a start condition the session check turns it into 1 |

75 and 78 have their usual meaning from `sysexits.h` (`EX_TEMPFAIL`, `EX_CONFIG`). The others are
Toshy's own: 3 and 4 of the gate, and from 79 on, after the range of `sysexits.h`. 0 is success, 1
a failure or "no" without more to say, 2 a wrong call or a check that could not be made.

## Logins that are not ordinary

### A compositor started from a text console

The user manager hears of the session only if the compositor's start-up tells it. Most desktops
do; a compositor started by hand needs a line like this in its start-up file:

```
systemctl --user import-environment XDG_SESSION_TYPE WAYLAND_DISPLAY DISPLAY XDG_CURRENT_DESKTOP
```

With the line, the gate opens as soon as the values are complete. Without it, the user manager may
have neither a session type nor a display variable, and then the gate keeps waiting: the user sees
no splash and no remapping, `toshy-services-status` says `WAITING` and what is missing, and the
log names the command above. The status line may also name the compositor's Wayland socket, "with
no display variable set"; without a session type that is not enough to open the gate. If only some
values arrive, it may open after its quiet time, and the checks behind it decide. Such compositors
may not run autostart entries, so do not count on the login kickstart there.

### Linger, and an ssh login before the graphical one

With linger (`loginctl enable-linger`) the user manager starts at boot; an ssh login starts it
too. The services are started then, before there is a desktop. The gate waits as long as it
takes, and at the graphical login it opens and Toshy starts as usual. The user notices nothing.
Ssh logins that are open beside the desktop change nothing either.

### Logging out and in again

- **Without linger** the user manager normally ends shortly after the logout and everything
  begins afresh. If you log in again before it has ended, services can be left stopped; the
  login kickstart finds the monitor down and restarts them.
- **With linger** the user manager lives on. The monitor stops the services at the logout, waits
  for the next login and starts them again. The gate, stopped with them, looks at the new
  session, which may be another desktop.
- **With an ssh login or a remote desktop still open** the user manager lives on as well. The
  monitor stops the services at the logout, as with linger, and starts them at the next login.

If you had stopped the services by hand, the monitor is stopped as well. With linger, the login
kickstart then restarts them at the next login, if the desktop runs the autostart entry again.
Not every desktop does at a second login in the same user manager (COSMIC does not), which is why
the monitor does not rely on it.

### Switching users

The monitor stops Toshy while another user has the screen, and starts it again when you come
back. Without systemd [another monitor](#no-systemd) does the same.

### A wrong or late environment

A service keeps the environment it was started with. If the gate opened early, the keymapper may
have started with incomplete values. Either the checks behind the gate notice it, and systemd
starts the service again 5 seconds later with newer values, or the login kickstart does, and
restarts the config service once. The user may see the splash a second time. If the values stay
wrong, the config service goes on being restarted; the splash says "did not start" once and is
then quiet.

### Game Mode (gamescope)

The session check skips every unit but the monitor. If Toshy was still running from a desktop
session, the monitor stops it. The start commands say that Toshy starts at the next login to a
desktop session, and there the login kickstart starts it. The details are in
[gamescope-sessions.md](gamescope-sessions.md).

### No systemd

CentOS 7 goes this way too: its systemd has no user services.

There is no gate and no automatic restart. The desktop runs
`toshy-idempotent-autostart` (on antiX, a block in `~/.desktop-session/startup` does), and that
runs `toshy-config-start` unless the keymapper is running already in this session (one from
another session of the same user, normally left over from a logout, is replaced). This starts the four companions in the
background and becomes the keymapper. Typed in a terminal, or run by `toshy-config-restart`
(also from the tray icon), it runs itself again in a session of its own, waits until the keymapper
is ready, and ends. The messages of such a start are in `~/.local/state/toshy/config-start.log`. A
small program shows the same splash.

The installer runs `toshy-config-restart` when it is done, whether or not Toshy starts at login. It
does this only in the user's own desktop session (not over ssh, on a text console or in Game Mode),
and only when the user can open `/dev/uinput` and the input devices: right after a first install
that often needs a reboot, unless a session manager such as elogind gives the user access at once
(the `uaccess` tag in Toshy's udev rules). It then watches the keymapper for 5 seconds and looks
whether it has a keyboard. If all is well, no reboot is asked for. Otherwise the last lines of the
installer say what to do.

A session monitor of its own (`scripts/toshy-session-monitor-no-systemd.py`) is started with each
keymapper, and waits for one of these:

- **A logout.** The process of the display server (the X server or the Wayland compositor) ends. The
  monitor stops the keymapper, which would otherwise keep the keyboard at the login screen and in
  the next user's session, and then ends too. XDM normally keeps its X server for the next login, so
  a logout there is not noticed.
- **Another session in front.** Each session, login screen and text console is on a virtual terminal
  of its own, and the kernel says which one is shown. After a second of another one, the monitor
  stops the keymapper. When its own session has been back for two seconds, it runs
  `toshy-config-start` again, without the splash.
- **The keymapper ends.** You stopped it or started it again: the monitor ends. It never starts a
  keymapper that it did not stop, and `toshy-config-stop` during another user's turn keeps it off.

A screen lock changes nothing, unless the lock is a login screen on another virtual terminal. What
the monitor does and why is in `~/.local/state/toshy/session-monitor.log`, and
`toshy-services-status` says whether it runs. If it cannot tell for certain which process the display
server is, it says so in the log and leaves the keymapper alone; if only the virtual terminal is
uncertain, it watches for a logout alone. `toshy-debug` runs without the monitor: it ends with its
terminal, but keeps the keyboard while another user has the screen.

### Uninstall

The uninstaller stops the keymapper (without systemd, its session monitor first), then the services
with the monitor first, disables and removes the units, and has the user manager reload. It then
removes the autostart entries. A gate that is still waiting ends cleanly.

## How to find out why it did not start

Begin with `toshy-services-status`, then `toshy-services-log`.

| What you see | Look at | What it means |
|---|---|---|
| `WAITING: the Toshy services wait for the desktop session` | The rest of that line | The gate is waiting. The line names the values the desktop has not handed over. See [a compositor started from a text console](#a-compositor-started-from-a-text-console). |
| `WAITING: Toshy's KWin script has not reported a window` | `toshy-services-log`: the lines of `toshy-kwin-dbus` | The KWin companion runs, but knows no window, so keys are not remapped. Shown from 30 seconds after the companion's start. Focus another window; if the line stays, `toshy-services-restart` loads the KWin script again. |
| Config service active, keys not remapped | `toshy-services-log`: `CTX_WAIT: Waiting for` | The companion does not answer. Look at that companion's own lines and status. |
| A companion is `inactive` | Its log | Normal, if it is for another desktop. |
| A companion is `failed` | Its log: `Too early to start` | 25 starts were not enough. `toshy-services-restart` clears the limit. |
| Config service `failed`, status 78 | Its log, just before the end | The keymapper has no way to ask this compositor for the focused window, or this is Game Mode. |
| Config service or a companion `failed`, status 79 | Its log | The Python runtime does not start, often after a system update. The log says what to do, mostly `toshy-reinstall`. |
| The config service starts every few seconds | Its log, or `toshy-debug` (it stops the services) | An error in the config file, or a session that could not be identified. |
| `Waiting for 'xset -q'` in the log | The `DISPLAY` value in that line | The X server does not answer there. |
| Everything but the monitor is `inactive` | `toshy-services-log`: `SESSMON_SVC: Stopping` | The monitor stopped Toshy; the line says why. |
| The same, in or after Game Mode | What `toshy-services-start` says | Toshy does not run in Game Mode and starts at the next desktop login. |
| Without systemd: no remapping after another user's turn, or it stops unexpectedly | `~/.local/state/toshy/session-monitor.log` | The [session monitor](#no-systemd) names each stop and start and the reason. |
| It works only after a second start | `toshy-services-log`: `Toshy start canary`; for the login kickstart's own line see [there](#the-login-kickstart) | One of the older workarounds below had to act. |

To see what the gate sees, without waiting:

```
~/.config/toshy/app/scripts/tshysvc-session-env --check
```

## Older workarounds behind the gate

These are older than the gate, or cover what it lets through, and were left in place behind it.
Those marked "yes" write a line with `Toshy start canary` when they act, so that logs show whether
they are still needed. A login with a full ready should show no such line.

| Workaround | What it still protects | Canary line | What would have to be shown before it could go |
|---|---|---|---|
| Companion units: exit when the session type is empty | A start after a soft-ready with no session type, or after a failed gate | Yes | No line in console-started sessions, or another part handling an empty type |
| Companions: exit 75, up to 25 starts | A start between two steps of the environment | Yes | No line on desktops that hand it over in steps, such as COSMIC |
| Config service: start check of up to 5 s | A first start with no session type | Yes | No line after a soft-ready |
| Config service: 3 s pause at the first start | A start on a soft-ready, while values may still arrive; already skipped after a full ready | No, but a line says whether it paused | Soft-ready logins that work without it |
| Config service: wait for the X server | X11 sessions where `DISPLAY` is set before the server answers | Yes | No line in X11 logins, console-started ones included |
| Config service: exit 1 when the session type is empty | The same case as the start check, on every start | Yes | No line after a soft-ready |
| Login kickstart: one restart for an incomplete environment | A keymapper that started on a soft-ready before the last values came | Yes, in the kickstart's own output | No line in logins with a soft-ready |
| Login kickstart: restart when the monitor is down | A quick logout and login | No, but a line says that it restarts | Quick logins on the supported systemd versions with no such line |
| `Toshy_Import_Vars.desktop` | Desktops that hand over only some of the variables | No | A ready gate on such desktops without the entry |

A missing line says something only about the desktops and systemd versions it was looked for on,
and only on installs that have the gate.
