# 
# File names here are relative to the folder 'app' at the top of the repository.
# 
# MAINTENANCE NOTE: When adding new systemd services, update both the
# "enable" and "disable" lists (enable_services() and disable_services())
# in 'toshy_common/service_manager.py', which the tray indicator app
# (toshy_tray.py) and the preferences app call.
# 
# How the units work together at a login and at a restart: 'docs/login-and-restart-flow.md'
# at the top of the repository. Update its tables with a new unit, marker file or exit status.
# 
# A new D-Bus service is also listed, next to the existing D-Bus services, in:
#   scripts/bin/toshy-systemd-setup.sh, toshy-systemd-setup-debug.sh, toshy-systemd-remove.sh
#   scripts/bin/toshy-services-{start,stop,restart,status,enable,disable}.sh
#   scripts/bin/toshy-config-start.sh and toshy-config-start-verbose.sh (no-systemd start)
#   scripts/toshy-bincommands-setup.sh and toshy-bincommands-remove.sh (its launcher command)
#   scripts/tshysvc-sessmon and scripts/toshy-service-session-monitor-dbus.sh
#   scripts/toshy-login-kickstart.sh (DBUS_UNITS)
#   toshy_common/keycheck.py (_COMPANION_DBUS_COMMANDS)
#   scripts/toshy_versions.py (versions report)
#   the unit file itself: the ExecCondition= line and its comment, as in the other units
# 
# 'toshy-start-notice.service' is static (no [Install] section): 'tshysvc-config' starts it,
# so it is in no enable or disable list. It is copied by the systemd setup scripts, stopped
# and removed by toshy-systemd-remove.sh, and stopped by toshy-services-stop.sh and
# scripts/tshysvc-sessmon; toshy-services-status.sh shows it, toshy-services-log finds it.
# 
# 'toshy-session-env.service' (the session environment gate) is static as well: the four D-Bus
# services, the config service and the start notice have 'Wants=' and 'After=' on it, so they
# start only once its script ('scripts/tshysvc-session-env') lets them through: at once when
# the user manager has the desktop session's environment, after a quiet period when a display
# is in evidence but the values are not complete (a compositor started from a text console):
# 3 s for a display socket that is up, 30 s for weaker evidence (a display variable whose
# socket cannot be confirmed, an own 'wayland-*' socket with no display variable, or type
# 'x11' with an own X socket and no DISPLAY), which counts only with a session type set; and
# not while no display is in evidence. It waits with no time limit and stops by itself when
# none of them runs ('StopWhenUnneeded='). While it waits, 'systemctl --user
# is-system-running' reports 'starting'. A stop while it waits is a clean end: its script
# exits with status 4, which the unit lists in 'SuccessExitStatus=', so the unit ends
# inactive, not failed. A new unit that needs the session's environment gets the same two
# lines, and, when 'default.target' wants it, 'After=' on
# 'default.target' too, or 'default.target' and the session monitor wait while the gate waits.
# The gate is copied by the systemd setup scripts, stopped and removed (after the other units)
# by toshy-systemd-remove.sh, stopped after the units behind it by toshy-services-restart.sh,
# and stopped by toshy-services-stop.sh and scripts/tshysvc-sessmon; toshy-services-status.sh
# shows it and says what it waits for. The start commands
# (toshy-services-start/-restart, the systemd setup scripts) ask its script once with
# '--before-start' and start the units with '--no-block' unless the session is fully ready, so
# they never sit behind it. The config service's first-start pause is skipped only when the
# gate ended with status 0 and the gate's script judges the config's own environment complete
# ('--judge-self'), a skip that rests on guest logins (KDE, COSMIC on Fedora and Pop!_OS,
# Xfce) with no window context errors in the keymapper's first seconds; the login kickstart
# restarts the config once when the keymapper's environment is not complete by that rule and
# the manager's is ('--judge-file').
# Where the gate's unit or script is missing (an install from before it), the scripts that
# read it start the units, pause and recover as they did before the gate. Some things differ
# from before all the same: the start commands and the login kickstart reset failed window
# context D-Bus services; the kickstart also resets and starts a config service that is
# failed (loaded, enabled, no job queued); the kickstart's restart for an
# incomplete environment needs the gate's script, so it does nothing without it; and the
# session monitor waits with no time limit for a login session of its user (a lingering user
# manager starts it before anyone logs in), where it used to give up after 20 s.
# 
# 'toshy-remote-keys.service' (the remote keys helper) and the portal's drop-in
# 'toshy-remote-keys-portal.conf' are in the user's folder only while the user has them on.
# 'toshy-remote-keys' alone copies, starts, stops and removes them; the systemd setup scripts only
# have it renew what is there ('refresh'), toshy-systemd-remove.sh leaves them alone, and the
# uninstall calls 'toshy-remote-keys off'. They are in no other list.
# 
# The session monitor never stops itself. When no login session of its user is left (a full
# logout; with linger the user manager lives on), it waits for the next login session the
# same way (a look every 2 s, with no time limit, and lines saying what it waits for). At the
# logout and on every look of that wait it stops the units and the gate if the config is
# active, activating or reloading, so a config that comes up later in the wait does not go on
# running at the login screen. Once a session is active it starts what it stopped, if the
# config is inactive then; the gate, stopped with the units, looks at the new session's
# environment. It does not rely on the login kickstart for this, as the kickstart's autostart
# entry does not run again at a second login in the same user manager on every desktop
# (COSMIC). A config it did not stop (one that had failed, one stopped by hand) it does not
# start, nor one that its stop left failed.
# Without linger the user manager stops the monitor at the logout; a stop during the wait is a
# clean end at once. A new unit that the monitor should stop and start goes into
# stop_toshy_services() and start_toshy_services() in scripts/tshysvc-sessmon.
# 
