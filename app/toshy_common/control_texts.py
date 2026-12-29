"""
Labels and help texts of the controls that both preferences apps have (GTK 4 and Tk).

toshy_common/control_texts.py

Here are the controls that are not plain preferences: the service buttons, the autostart settings,
the tools and the overlay presets. The labels and help texts of the preferences are in
'preference_items.py', those of the overlay flags in 'overlay_context.py', and those of the tray
icon set in 'tray_icons.py'.
"""

__version__ = '20261226'

from dataclasses import dataclass

from toshy_common.overlay_context import OVL_PRESET_FULL, OVL_PRESET_MINIMAL, OVL_PRESET_NONE


@dataclass
class ControlText:
    """What a control says. 'tooltip' is one short line; 'help_title' and 'help_text' are for the
    dialog behind a '?' button, and empty for a control without one."""

    label:          str
    tooltip:        str = ''
    help_title:     str = ''
    help_text:      str = ''


# ---- Services ---------------------------------------------------------------

SERVICES_STATUS = ControlText(
    label='Toshy Services Status',
    tooltip='Show help for service status',
    help_title='Toshy Services Status',
    help_text=(
        'Shows the current status of Toshy services:\n\n'
        '• Toshy Config: The main keymapping service that handles keyboard shortcuts\n'
        '• Session Monitor: Stops keymapper if user session becomes inactive (to support '
        'a multi-user environment). Handles "switch user" scenario, login screen, '
        'and screensaver/lock screen.\n\n'
        'When Toshy is working properly in its automatic mode on a distro that uses '
        'systemd as the init system, both services should show a status of "Active". '
        'An error in determining the service states will show as "Unknown", and if '
        'the services are stopped the statuses will be "Inactive". If the "Config-Only" '
        'option is used to run just the keymapper process manually, the service status '
        'will show as "Inactive".'),
)

SERVICES_START = ControlText(
    label='Re/Start Toshy Services',
    tooltip='Start or restart both config and session monitor services',
)

SERVICES_STOP = ControlText(
    label='Stop Toshy Services',
    tooltip='Stop both config and session monitor services',
)

CONFIG_ONLY_START = ControlText(
    label='Re/Start Config-Only',
    tooltip='Start only the config service (for testing)',
)

CONFIG_ONLY_STOP = ControlText(
    label='Stop Config-Only',
    tooltip='Stop only the config service',
)

SERVICES_NEED_SYSTEMD_TOOLTIP = 'Service controls not available (no systemd user services)'


# ---- Autostart settings -----------------------------------------------------

AUTOSTART_SETTINGS = ControlText(
    label='Autostart Settings',
    tooltip='Show help for autostart settings',
    help_title='Autostart Settings',
    help_text=(
        'Control what starts automatically when you log in, and what Toshy\n'
        'shows when it starts:\n\n'
        '• Autostart Toshy: \n'
        '    Start Toshy in the background at login. On systemd systems this\n'
        '    enables the Toshy user services. Where there are none, it adds\n'
        '    an autostart entry that starts the config process (config-only mode).\n\n'
        '• Autoload Tray Icon: \n'
        '    Show Toshy indicator app in your system tray\n\n'
        '• Start Splash: \n'
        '    Show a splash window when Toshy starts, until the keymapper\n'
        '    is ready (with the services, and with the config-only start)'),
)

AUTOSTART_TOSHY = ControlText(
    label='Autostart Toshy',
    tooltip='Enable/disable Toshy services to start automatically at login',
)

AUTOSTART_TOSHY_NO_SYSTEMD_TOOLTIP = (
    'Start the Toshy config process automatically at login (no systemd user services)')

AUTOLOAD_TRAY_ICON = ControlText(label='Autoload Tray Icon')

# Shown by the config service with systemd and by the config-only start without it.
START_SPLASH = ControlText(
    label='Start Splash',
    tooltip='Show a splash window when Toshy starts',
)


# ---- Tools ------------------------------------------------------------------

CONFIG_FOLDER = ControlText(
    label='Open Config Folder',
    tooltip='Open the Toshy configuration folder in your file manager',
    help_title='Open Config Folder',
    help_text=(
        'Opens the Toshy configuration folder in your default file manager.\n\n'
        'User config file to edit is:\n\n  ~/.config/toshy/toshy_config.py\n\n'
        'DO NOT edit the files in the `app` folder. '
        'They are replaced at every update.'),
)

SERVICES_LOG = ControlText(
    label='Show Services Log',
    tooltip='Open the Toshy systemd services log in a terminal',
    help_title='Show Services Log',
    help_text=(
        'Opens the Toshy systemd services log in a terminal window.\n\n'
        'The log shows real-time information like:\n'
        '• Service start/stop events\n'
        '• Window context provider errors\n'
        '• Service/permission errors\n\n'
        'Note: This feature REQUIRES systemd.'),
)

SERVICES_LOG_NEEDS_SYSTEMD_TOOLTIP = 'Services log not available (no systemd user services)'


# ---- Overlays ---------------------------------------------------------------

OVERLAYS_HELP_TITLE = 'Toggle Overlays'

# The GTK 4 app has a dialog for the overlays, and says so in a line before this text
OVERLAYS_HELP_TEXT = (
    'Use this to:\n'
    '• Disable Mac-style shortcuts in specific app categories\n'
    '  (browsers, file managers, VSCode, etc.)\n'
    '• Switch to a minimal configuration with only terminal handling\n'
    '• Enable user-defined custom overlays\n\n'
    'Changes apply immediately and persist across restarts.')

OVERLAYS_SUBHEADING = 'Toggle which groups of Mac-style remaps are active.'
OVERLAYS_USER_FLAGS_HEADING = 'User Flags'

# (label and tooltip, overlay mask), in the order of the buttons
OVERLAY_PRESETS = (
    (ControlText(label='All On', tooltip='Enable all built-in overlays'), OVL_PRESET_FULL),
    (ControlText(label='Minimal',
                    tooltip='Enable only Terminal Ergonomics; disable everything else'),
        OVL_PRESET_MINIMAL),
    (ControlText(label='All Off', tooltip='Disable all overlays'), OVL_PRESET_NONE),
)


SETTINGS_IMMEDIATE_TEXT = 'Settings changes take effect immediately'

# End of file #
