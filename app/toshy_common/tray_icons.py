"""
The tray icon's icon sets, and which icon the tray shows.

toshy_common/tray_icons.py

Single source of truth for the icon names of the tray, the valid values of the tray icon set
preference, and the desktops that need special handling. Imported by the Settings class (to
validate the stored value), the tray, and the preferences app (values and labels).

The color and grayscale icons have fixed colors. The symbolic ones are recolored by the panel, to
fit its theme, which some panels do badly.

Only the tray icon itself changes with the preference. Launchers, dialogs, notifications and
window icons always use the color icons.

A name that ends in '-symbolic' makes panels recolor the icon, so only the symbolic set has it. And
no symbolic icon may be named like another icon with '-symbolic' added: Plasma would then show it
in place of the other one. 'tests/test_tray_icon_sets.py' checks that each name has
a file in 'assets' and is in the lists of 'scripts/toshy-desktopapps-setup.sh' and '-remove.sh'.
"""

__version__ = '20261226'

# Valid values for cnfg.set_tray_icon_set(), in UI display order.
TRAY_ICON_SETS = (
    'auto',
    'color',
    'grayscale',
    'symbolic',
)

TRAY_ICON_SET_DEFAULT = 'auto'

# Display labels for the preference UIs. Trailing '*' marks the default, as in the other lists.
TRAY_ICON_SET_LABELS = {
    'auto':         'Auto*',
    'color':        'Color',
    'grayscale':    'Grayscale',
    'symbolic':     'Symbolic',
}

TRAY_ICON_SET_HELP_TITLE = 'Tray Icon Set'

TRAY_ICON_SET_HELP_TEXT = (
    'Choose how the Toshy icon in the system tray should look:\n\n'
    '• Auto: Symbolic on desktops known to have trouble with the color icons, '
    'color on all others\n'
    '• Color: Always use the color icons\n'
    '• Grayscale: Gray icons with fixed colors, for panels that show the '
    'symbolic ones badly\n'
    "• Symbolic: Single-color icons that follow the panel's theme "
    '(LXDE cannot show them and uses the color icons)\n\n'
    'The choice is remembered for each desktop environment. '
    'Other Toshy icons are not affected.')

# Icon names (without '.svg') of each set, by the state of the Toshy services. The tray icon is
# always set by name, never by path: COSMIC draws a color icon given as a path as a solid block.
# A changed drawing needs a new name: a running Plasma panel keeps the picture it has loaded for
# a name, and shows the old one until the next login.
TRAY_ICON_NAMES = {
    'color': {
        'active':       'toshy_tray_active_color',
        'inactive':     'toshy_tray_inactive_color',
        'undefined':    'toshy_tray_undefined_color',
    },
    'grayscale': {
        'active':       'toshy_tray_active_grayscale',
        'inactive':     'toshy_tray_inactive_grayscale',
        'undefined':    'toshy_tray_undefined_grayscale',
    },
    'symbolic': {
        'active':       'toshy_tray_active-symbolic',
        'inactive':     'toshy_tray_inactive-symbolic',
        'undefined':    'toshy_tray_undefined-symbolic',
    },
}

# 'auto' means the symbolic set on these desktops, and the color set on all others. Values of
# 'env_ctx.DESKTOP_ENV', one per line.
SYMBOLIC_ICON_DESKTOPS = (
    'cosmic',       # its applet drew every color icon as a solid block before 1.0.2 (January 2026)
)

# Desktops that cannot show the symbolic set. The UIs do not offer it there, or say so, and a stored
# 'symbolic' means the color set.
NO_SYMBOLIC_ICON_DESKTOPS = (
    'lxde',         # lxpanel paints symbolic icons black, and each new one on top of the last
)

# Desktops where a new set is shown at once, without the steps through the icons of all sets.
NO_ICON_STEPS_DESKTOPS = (
    'lxqt',         # the symbolic icons can hardly be seen on a dark panel, nor can their steps
)


def resolve_icon_set(preference: 'str', desktop_env: 'str') -> 'str':
    """The icon set (a key of TRAY_ICON_NAMES) for a preference on a desktop. Anything
    that is not the name of a set is treated as 'auto'."""
    if preference == 'symbolic' and desktop_env in NO_SYMBOLIC_ICON_DESKTOPS:
        return 'color'
    if preference in TRAY_ICON_NAMES:
        return preference
    return 'symbolic' if desktop_env in SYMBOLIC_ICON_DESKTOPS else 'color'


def tray_icon_name(preference: 'str', desktop_env: 'str', gets_status: 'bool',
                    state: 'str') -> 'str':
    """The name of the icon the tray shows for a state ('active', 'inactive' or 'undefined').
    When nothing reports the state (no systemd, 'gets_status' is False) it is always the active
    one, because a permanent 'inactive' or question mark would be wrong most of the time."""
    icon_names = TRAY_ICON_NAMES[resolve_icon_set(preference, desktop_env)]
    if not gets_status:
        return icon_names['active']
    return icon_names.get(state, icon_names['undefined'])


# End of file #
