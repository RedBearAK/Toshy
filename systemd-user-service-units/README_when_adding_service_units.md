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
