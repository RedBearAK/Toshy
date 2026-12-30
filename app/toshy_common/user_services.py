__version__ = '20261229'

# The second question behind "is systemd the init system?": does this systemd lack user services?
# That is so on CentOS 7, whose systemd package leaves out the user manager: Toshy's services can't
# work there. Its relatives of version 7 (RHEL 7) are left out on purpose: nobody is expected to use
# Toshy on them. So the question is literally "is this CentOS 7?". Ask it only where systemd is the init system.
#
# 'scripts/toshy-user-services.sh' is the same rule for the shell scripts;
# 'tests/test_user_services.py' holds the two equal.
#
# The installer imports this, so it keeps to Python 3.6 and the standard library.

OS_RELEASE_PATH = '/etc/os-release'

# Services whose 'enabled' state stands for "Autostart Toshy" on systemd. Here, and not in
# 'autostart_manager.py', because the installer needs the list and cannot import that module.
AUTOSTART_SERVICES = [
    'toshy-config.service',
    'toshy-session-monitor.service',
]


def systemd_lacks_user_services(os_release_path: 'str' = OS_RELEASE_PATH) -> 'bool':
    """True only on CentOS 7. A file that is missing or can't be read means False."""
    values = {}
    try:
        with open(os_release_path, encoding='utf-8', errors='replace') as release_file:
            for line in release_file:
                name, _, value = line.strip().partition('=')
                values[name] = value.strip('"\'')
    except OSError:
        return False
    return values.get('ID') == 'centos' and values.get('VERSION_ID', '').partition('.')[0] == '7'


# End of file #
