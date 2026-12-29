__version__ = '20261229'

import os
import time
import subprocess
from subprocess import DEVNULL, PIPE

from toshy_common.logger import debug, error
from toshy_common.notification_manager import NotificationManager
from toshy_common.proc_launcher import launch_detached


CONFIG_UNIT             = 'toshy-config.service'
SESSION_ENV_UNIT        = 'toshy-session-env.service'   # the gate that the other units wait behind

# The tray and the GTK 4 app call the actions from their UI thread, so these stay short.
SERVICES_WAIT_SECS      = 3         # before the first look at the result of an action
CONFIG_STOP_WAIT_SECS   = 1
LOOK_AGAIN_SECS         = 2         # how long to look again while the result is not there yet
LOOK_PAUSE_SECS         = 0.25
LOOK_TIMEOUT_SECS       = 2         # the most that one look may take

# In place of a state of the config service. The states of systemd are single words.
NO_USER_SERVICES        = 'no user services'
NO_ANSWER               = 'no answer'


def ask_service_states():
    """
    Ask systemd for the states of the config service and of the session environment gate.

    Returns:
        tuple: Two states ('active', 'inactive', 'failed', 'activating', ...). The first is
                NO_USER_SERVICES when there is no 'systemctl' or it can't reach a user manager
                (it prints no state then, as on CentOS 7), or NO_ANSWER when it can't be run or
                doesn't answer in time. The second is '' when it is not known.
    """
    try:
        # The exit status is not used: it is also a failure for a service that is not active.
        result = subprocess.run(['systemctl', '--user', 'is-active', CONFIG_UNIT, SESSION_ENV_UNIT],
                                stdin=DEVNULL, stdout=PIPE, stderr=DEVNULL, timeout=LOOK_TIMEOUT_SECS)
    except FileNotFoundError:
        return NO_USER_SERVICES, ''
    except (OSError, subprocess.SubprocessError) as look_err:
        debug(f"Could not ask for the state of '{CONFIG_UNIT}': {look_err}")
        return NO_ANSWER, ''
    states = result.stdout.decode('utf-8', errors='replace').split()
    if not states:
        return NO_USER_SERVICES, ''
    return states[0][:40], states[1] if len(states) > 1 else ''


def is_keymapper_running():
    """
    Whether this user has a keymapper process, by the same pattern that 'toshy-config-stop'
    and 'toshy-idempotent-autostart' use. None when 'pgrep' can't tell.
    """
    try:
        status = subprocess.run(['pgrep', '-u', str(os.getuid()), '-f', '/bin/xwaykeyz'],
                                stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL,
                                timeout=LOOK_TIMEOUT_SECS).returncode
    except (OSError, subprocess.SubprocessError) as look_err:
        debug(f"Could not look for the keymapper process: {look_err}")
        return None
    return {0: True, 1: False}.get(status)


def look_until(look, is_final):
    """Repeat 'look' until 'is_final' accepts its answer or LOOK_AGAIN_SECS have passed.
    Returns the last answer."""
    deadline = time.monotonic() + LOOK_AGAIN_SECS
    while True:
        answer = look()
        if is_final(answer) or time.monotonic() >= deadline:
            return answer
        time.sleep(LOOK_PAUSE_SECS)


class ServiceManager:
    """
    Manages Toshy systemd services and config-only operations.
    
    Provides common service control functionality shared between 
    GUI and tray applications.
    """
    
    def __init__(self, notification_manager: NotificationManager=None, 
                    icon_active=None, icon_inactive=None, icon_grayscale=None):
        """
        Initialize service manager.
        
        Args:
            notification_manager: NotificationManager instance for sending notifications
            icon_active: Icon to use for "services started" notifications
            icon_inactive: Icon to use for "services stopped" notifications
            icon_grayscale: Icon to use for "services disabled/unknown" notifications
        """
        self.ntfy               = notification_manager
        self.icon_active        = icon_active
        self.icon_inactive      = icon_inactive
        self.icon_grayscale     = icon_grayscale
        
        # Set up paths
        self.home_dir = os.path.expanduser("~")
        self.home_local_bin = os.path.join(self.home_dir, '.local', 'bin')
        
        # CLI command paths
        self.toshy_svcs_restart_cmd     = os.path.join(self.home_local_bin, 'toshy-services-restart')
        self.toshy_svcs_stop_cmd        = os.path.join(self.home_local_bin, 'toshy-services-stop')
        self.toshy_cfg_restart_cmd      = os.path.join(self.home_local_bin, 'toshy-config-restart')
        self.toshy_cfg_stop_cmd         = os.path.join(self.home_local_bin, 'toshy-config-stop')

    def _report(self, message: str, icon):
        """Log the result of an action and show it as a notification."""
        debug(message)
        if self.ntfy:
            self.ntfy.send_notification(message, icon)

    def restart_services(self):
        """
        (Re)Start Toshy services with CLI command.
        
        Starts both the config service and session monitor service.
        Shows notification if notification manager is available.
        """
        debug("Starting Toshy services...")

        if not launch_detached([self.toshy_svcs_restart_cmd], stdout=DEVNULL, stderr=DEVNULL):
            message = f"Failed to start Toshy services: {self.toshy_svcs_restart_cmd} not found"
            error(message)
            if self.ntfy:
                self.ntfy.send_notification(message, self.icon_grayscale)
            return

        time.sleep(SERVICES_WAIT_SECS)

        # 'failed' is looked at again too: it can be left from before this start.
        state, gate_state = look_until(
            ask_service_states,
            lambda states: states[0] in ('active', NO_USER_SERVICES, NO_ANSWER))

        if state == 'active':
            self._report('Toshy systemd services (re)started.', self.icon_active)
        elif state == NO_USER_SERVICES:
            self._report("Toshy services not started: systemd user services are not available on "
                            "this system. Use 'Re/Start Config-Only' instead.", self.icon_grayscale)
        elif state == NO_ANSWER:
            self._report("Could not find out whether the Toshy services started. "
                            "Try 'toshy-services-status'.", self.icon_grayscale)
        elif gate_state == 'activating':
            # The start is queued behind the gate, and the config service still 'inactive'
            self._report("Toshy services are waiting for the desktop session, and start by themselves "
                            "when it is ready. 'toshy-services-status' shows more.", self.icon_grayscale)
        elif state == 'failed':
            self._report("The Toshy config service is not running (state 'failed'). "
                            "'toshy-services-log' shows why.", self.icon_inactive)
        else:
            # Still on its way, or refused in a gamescope session
            self._report(f"The Toshy config service is not running yet (state '{state}'). "
                            "See 'toshy-services-status' or 'toshy-services-log'.", self.icon_inactive)

    def stop_services(self):
        """
        Stop Toshy services with CLI command.

        Stops both the config service and session monitor service.
        Shows notification if notification manager is available.
        """
        debug("Stopping Toshy services...")

        if not launch_detached([self.toshy_svcs_stop_cmd], stdout=DEVNULL, stderr=DEVNULL):
            message = f"Failed to stop Toshy services: {self.toshy_svcs_stop_cmd} not found"
            error(message)
            if self.ntfy:
                self.ntfy.send_notification(message, self.icon_grayscale)
            return

        time.sleep(SERVICES_WAIT_SECS)

        state, _gate_state = look_until(
            ask_service_states,
            lambda states: states[0] in ('inactive', 'failed', NO_USER_SERVICES, NO_ANSWER))

        if state in ('inactive', 'failed'):
            self._report('Toshy systemd services stopped.', self.icon_inactive)
        elif state == NO_USER_SERVICES:
            self._report("No Toshy services to stop: systemd user services are not available on "
                            "this system. Use 'Stop Config-Only' instead.", self.icon_grayscale)
        elif state == NO_ANSWER:
            self._report("Could not find out whether the Toshy services stopped. "
                            "Try 'toshy-services-status'.", self.icon_grayscale)
        else:
            self._report(f"The Toshy config service has not stopped yet (state '{state}'). "
                            "See 'toshy-services-status'.", self.icon_active)

    def restart_config_only(self):
        """
        Start the config service only (manual run mode).

        This is used for testing or when running config independently
        of the full systemd service setup.
        """
        debug("Starting Toshy config only...")

        if not launch_detached([self.toshy_cfg_restart_cmd], stdout=DEVNULL, stderr=DEVNULL):
            message = f"Failed to start Toshy config-only: {self.toshy_cfg_restart_cmd} not found"
            error(message)
            if self.ntfy:
                self.ntfy.send_notification(message, self.icon_grayscale)
            return

        time.sleep(SERVICES_WAIT_SECS)

        running = look_until(is_keymapper_running, lambda answer: answer is not False)

        if running:
            self._report('Toshy config-only process (re)started.', self.icon_active)
        elif running is None:
            self._report("Could not find out whether the Toshy config-only process started.",
                            self.icon_grayscale)
        else:
            self._report("The Toshy config-only process is not running yet. If it stays off, run "
                            "'toshy-config-start' in a terminal to see why.", self.icon_inactive)

    def stop_config_only(self):
        """
        Stop the config service only (manual run mode).

        This stops the config service without affecting other services.
        """
        debug("Stopping Toshy config-only process...")

        if not launch_detached([self.toshy_cfg_stop_cmd], stdout=DEVNULL, stderr=DEVNULL):
            message = f"Failed to stop Toshy config-only: {self.toshy_cfg_stop_cmd} not found"
            error(message)
            if self.ntfy:
                self.ntfy.send_notification(message, self.icon_grayscale)
            return

        time.sleep(CONFIG_STOP_WAIT_SECS)

        running = look_until(is_keymapper_running, lambda answer: answer is not True)

        if running:
            self._report("A Toshy keymapper process is still running.", self.icon_active)
        elif running is None:
            self._report("Could not find out whether the Toshy config-only process stopped.",
                            self.icon_grayscale)
        else:
            self._report('Toshy config-only process stopped.', self.icon_inactive)

    def enable_services(self):
        """
        Enable all Toshy systemd services for autostart at login.
        
        Enables services in the correct order:
        1. Session monitor
        2. D-Bus services (e.g., COSMIC, KWin, Wlroots)
        3. Config service (last, as it depends on others)
        
        Raises:
            subprocess.CalledProcessError: If any systemctl command fails
        """
        # Service names (should match the tray app's service variables)
        services_to_enable = [
            'toshy-session-monitor.service',
            'toshy-cosmic-dbus.service', 
            'toshy-polo-dbus.service',
            'toshy-kwin-dbus.service',
            'toshy-wlroots-dbus.service',
            'toshy-config.service',  # Last, as it may depend on others
        ]
        
        enable_cmd_base = ["systemctl", "--user", "enable"]
        
        for service in services_to_enable:
            try:
                debug(f"Enabling service: {service}")
                subprocess.run(enable_cmd_base + [service], check=True)
            except subprocess.CalledProcessError as e:
                error(f"Failed to enable service {service}: {e}")
                raise  # Re-raise to let caller handle the error
                
        time.sleep(1)
        message = "Toshy services ENABLED. Will autostart at login."
        debug(message)
        if self.ntfy:
            self.ntfy.send_notification(message, self.icon_active)

    def disable_services(self):
        """
        Disable all Toshy systemd services from autostart at login.
        
        Disables services in reverse order (config first, then dependencies):
        1. Config service (first, as others support it)
        2. D-Bus services (e.g., COSMIC, KWin, Wlroots)
        3. Session monitor (last)
        
        Raises:
            subprocess.CalledProcessError: If any systemctl command fails
        """
        # Service names in reverse order for clean shutdown
        services_to_disable = [
            'toshy-config.service',  # First, as others support it
            'toshy-cosmic-dbus.service',
            'toshy-polo-dbus.service',
            'toshy-kwin-dbus.service', 
            'toshy-wlroots-dbus.service',
            'toshy-session-monitor.service',  # Last
        ]
        
        disable_cmd_base = ["systemctl", "--user", "disable"]
        
        for service in services_to_disable:
            try:
                debug(f"Disabling service: {service}")
                subprocess.run(disable_cmd_base + [service], check=True)
            except subprocess.CalledProcessError as e:
                error(f"Failed to disable service {service}: {e}")
                raise  # Re-raise to let caller handle the error
                
        time.sleep(1)
        message = "Toshy systemd services DISABLED. Will not autostart."
        debug(message)
        if self.ntfy:
            self.ntfy.send_notification(message, self.icon_inactive)

    def check_commands_exist(self):
        """
        Check if all required CLI commands exist.
        
        Returns:
            dict: Status of each command (True if exists, False otherwise)
        """
        commands = {
            'toshy-services-restart': self.toshy_svcs_restart_cmd,
            'toshy-services-stop': self.toshy_svcs_stop_cmd,
            'toshy-config-restart': self.toshy_cfg_restart_cmd,
            'toshy-config-stop': self.toshy_cfg_stop_cmd,
        }
        
        status = {}
        for name, path in commands.items():
            status[name] = os.path.exists(path) and os.access(path, os.X_OK)
            if not status[name]:
                debug(f"Command not found or not executable: {path}")
                
        return status


# End of file #
