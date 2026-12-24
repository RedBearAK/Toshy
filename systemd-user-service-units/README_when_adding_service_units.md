# 
# MAINTENANCE NOTE: When adding new systemd services, update both the
# "enable" and "disable" lists (enable_services() and disable_services())
# in 'toshy_common/service_manager.py', which the tray indicator app
# (toshy_tray.py) and the preferences app call.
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
# start only once its script ('scripts/tshysvc-session-env') finds the desktop session's
# environment in the user manager. It waits with no time limit and stops by itself when none
# of them runs ('StopWhenUnneeded='). A new unit that needs the session's environment gets the
# same two lines. The gate is copied by the systemd setup scripts, stopped and removed by
# toshy-systemd-remove.sh, and stopped by toshy-services-stop.sh and scripts/tshysvc-sessmon;
# toshy-services-status.sh shows it and says what it waits for. The start commands
# (toshy-services-start/-restart, the systemd setup scripts) ask it once with '--check' and
# start the units with '--no-block' while it would wait, so they never sit behind it. The
# config service's first-start pause is skipped only when the gate ended with status 0.
# Every consumer treats a missing gate unit or script as "no gate" (behaviour as before it).
# 
