__version__ = '20261225'

# The exit statuses with a number of their own that Toshy's services, their start scripts and
# the commands give each other or systemd, each with its one meaning. This module is their home.
# Python code imports them from here; a bash script (it cannot import), the installer and the
# start notice (it also loads without this folder) repeat the number as a constant of their own;
# a systemd unit names the number. Tests hold them equal ('tests/test_exit_statuses.py'; the
# installer's two are in 'tests/test_runtime_unusable_status.py'). A new status that goes from
# one program to another gets its line here first.
#
# The ranges: 'sysexits.h' gives 64 to 78 a standard meaning, so a number from there is used
# only for that meaning. Toshy's own begin at 79. 124 and up belong to others ('timeout', the
# shell, signals; systemd from 200). 0 is success, 1 a failure or "no" without more to say, 2 a
# wrong call or a check that could not be made. Not listed: statuses that stay inside one program
# or between a program and its own helper (the splash window's 5 for the start notice, the 0, 1
# and 2 of 'gamescope_session.py session-desktop' for the session monitor), and those of the
# installer with its helper scripts, which no service reads.
#
# Who gives and reads each one, as a table: 'docs/login-and-restart-flow.md' in the Toshy
# repository (the folder is not installed).

# EX_TEMPFAIL of 'sysexits.h' ("temporary failure, the user is invited to retry"). A window
# context service that cannot tell yet whether the session is its own ends with it; its unit
# does not list it, so systemd starts the service again.
TOO_EARLY_EXIT_STATUS           = 75

# EX_CONFIG of 'sysexits.h' ("configuration error"). The keymapper has no window context
# method for this session, or the config refused it (a gamescope session). The number is the
# keymapper's ('EXIT_UNSUPPORTED_ENVIRONMENT' in xwaykeyz), and the only one it passes on from
# a config. The config service is not restarted on it.
UNSUPPORTED_SESSION_EXIT_STATUS = 78

# The Toshy Python runtime is missing or does not start. The launchers of the services end
# with it when 'toshy-runtime-env.sh' fails; no unit is restarted on it.
RUNTIME_UNUSABLE_EXIT_STATUS    = 79

# The session check's answer "a gamescope session ('Game Mode'), Toshy does not start here"
# ('check-start' also gives it for a session that cannot be identified on a system with
# gamescope sessions). It goes from script to script only: as a unit's start condition
# ('ExecCondition=') the check turns it into 1.
GAMESCOPE_EXIT_STATUS           = 80

# The session environment gate ('scripts/tshysvc-session-env') has these two besides 0 (ready)
# and 1 (would wait); its unit lists 3 and 4 as successes. 3: let through, or to be let through,
# on lesser evidence of a display, with values missing. 4: stopped while it waited, no ready at
# all.
GATE_SOFT_READY_EXIT_STATUS     = 3
GATE_STOPPED_EXIT_STATUS        = 4

# End of file #
