__version__ = '20261226'

# The icon a GTK 4 window names for itself: on X11 only.
#
# On Wayland the compositor finds the window's icon through its application id, in the desktop entry of that
# name, and can draw a scalable icon sharp at any size. A window that names an icon gets in the way of that:
# GTK sends a scalable icon as a bitmap of 48 pixels (the 'xdg_toplevel_icon_v1' protocol), and KWin prefers
# the bitmap and scales it up. On X11 the window's own icon is what a task bar or switcher may show, so it is
# kept there.
#
# No GTK import here: the start splash loads its toolkit late, and only if it has it.

# GDK's name for its Wayland display type. The type is asked, not the environment: GTK can run on X11
# (XWayland) in a Wayland session.
WAYLAND_DISPLAY_TYPE = 'GdkWaylandDisplay'


def is_wayland_display(display) -> 'bool':
    """Whether a Gdk.Display is a Wayland one. False when that cannot be told."""
    return getattr(getattr(display, '__gtype__', None), 'name', None) == WAYLAND_DISPLAY_TYPE


def set_window_icon(window, icon_name: 'str') -> 'bool':
    """Name the icon of a GTK 4 window, unless it is on a Wayland display. Returns whether it was named."""
    if is_wayland_display(window.get_display()):
        return False
    window.set_icon_name(icon_name)
    return True


# End of file #
