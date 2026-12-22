# src/xwaykeyz/lib/exit_status.py
#
# Process exit statuses with a meaning of their own.
#
# EXIT_UNSUPPORTED_ENVIRONMENT: the config asked for a session type and window
# manager pair that no window context provider supports. Starting again cannot
# change that, so a service manager should not keep restarting the keymapper:
# a systemd unit can list this status in 'RestartPreventExitStatus=', and an
# installer can recognise it. 78 is the conventional EX_CONFIG ("configuration
# error") of sysexits.h.
#
# Every other exit keeps the status it had before.

EXIT_UNSUPPORTED_ENVIRONMENT    = 78

# End of file #
