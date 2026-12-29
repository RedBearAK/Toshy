#!/usr/bin/env bash
# Repo location: toshy/app/scripts/toshy-user-services.sh

# Sourced-only helper: the second question behind "is systemd the init system?". The same rule as
# 'toshy_common/user_services.py', where the reasons are; 'tests/test_user_services.py' holds the
# two equal. A script that can't find this file goes on as if the answer were no.


# Guard: this file must be sourced, not executed.
if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    echo "toshy-user-services.sh is meant to be sourced by other scripts, not executed." >&2
    exit 1
fi


# Return 0 only on CentOS 7, whose systemd has no user services. The file is read, not sourced.
toshy_systemd_lacks_user_services() {
    local os_release_path="${1:-/etc/os-release}" line value distro_id='' distro_version=''
    [[ -f "$os_release_path" && -r "$os_release_path" ]] || return 1
    while read -r line || [[ -n "$line" ]]; do
        value="${line#*=}"
        value="${value//[\"\']/}"
        case "$line" in
            ID=*)           distro_id="$value" ;;
            VERSION_ID=*)   distro_version="$value" ;;
        esac
    done < "$os_release_path"
    [[ "$distro_id" == 'centos' && "${distro_version%%.*}" == '7' ]]
}

# End of file #
