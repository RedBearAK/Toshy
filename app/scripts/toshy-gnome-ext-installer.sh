#!/usr/bin/env bash

# Installs the GNOME Shell extensions Toshy uses by downloading them from extensions.gnome.org
# and unpacking them with 'gnome-extensions install', for the cases the Toshy installer cannot
# serve: it asks the running GNOME Shell over D-Bus, which needs a GNOME session (not ssh, a TTY or
# another desktop). An extension unpacked this way is loaded by GNOME Shell only at the next login,
# so this script switches it on for that login and says so.
#
# Toshy's own window context extension is not on extensions.gnome.org: the Toshy installer puts it in
# place, and this script only sees whether it is there.
#
# Installs one window context extension, as Toshy needs only one: none when Toshy's own or one of
# the three others is installed already and supports the installed GNOME Shell, else the first
# missing one in the list that has a release for it. Installs the tray icon extension when no known
# tray icon extension is installed that supports it. An extension already installed (in the user's
# folder or a system folder) is left alone; one whose release does not support this GNOME Shell
# (left behind by a GNOME upgrade) is reported and does not count.
#
# Needs: bash, curl, python3 (for the JSON), gnome-shell, gnome-extensions (GNOME 3.34 and later).
#
# NOTE:
# Avoid defining and assigning local variables at the same time if it
# may hide a return code/error value. (Prevent Shellcheck warning SC2155.)


OWN_EXTENSION="window-info@toshy.app|Toshy Window Info"

# "<UUID>|<name>" for the window context extensions, in the order of the README
WINDOW_CONTEXT_EXTENSIONS=(
    "${OWN_EXTENSION}"
    "xremap@k0kubun.com|Xremap"
    "window-calls-extended@hseliger.eu|Window Calls Extended"
    "focused-window-dbus@flexagoon.com|Focused Window D-Bus"
)

TRAY_EXTENSION="appindicatorsupport@rgcjonas.gmail.com|AppIndicator and KStatusNotifierItem Support"

KNOWN_TRAY_EXTENSIONS=(
    "appindicatorsupport@rgcjonas.gmail.com"
    "ubuntu-appindicators@ubuntu.com"
    "zorin-appindicator@zorinos.com"
    "TopIcons@phocean.net"
    "top-icons-redux@pop-planet.info"
    "trayIconsReloaded@selfmade.pl"
)

EGO_URL="https://extensions.gnome.org"
CONNECT_TIMEOUT=10      # seconds to reach extensions.gnome.org
INFO_MAX_TIME=30        # seconds for the whole info request
DOWNLOAD_MAX_TIME=120   # seconds for the whole download


# True when the desktop is GNOME Shell (any session type: an X11 user can log in to Wayland later).
# Decided by the first name in 'XDG_CURRENT_DESKTOP' (else 'XDG_SESSION_DESKTOP', else
# 'DESKTOP_SESSION'), as the Toshy installer does: Budgie and Unity list GNOME after their own name
# ('Budgie:GNOME', 'Unity:Unity7:ubuntu') but do not run GNOME Shell. A name counts when it stands
# alone or between separators ('GNOME-Classic', 'gnome-xorg'); digits may follow it.
is_gnome_desktop() {
    local desktop first_name
    local unity_rgx='(^|[^a-z0-9])unity([^a-z]|$)'
    local gnome_rgx='(^|[^a-z0-9])(gnome|ubuntu|pop|zorin|anduinos)([^a-z]|$)'
    desktop="${XDG_CURRENT_DESKTOP:-${XDG_SESSION_DESKTOP:-${DESKTOP_SESSION:-}}}"
    first_name="$(printf '%s' "${desktop%%:*}" | tr '[:upper:]' '[:lower:]')"
    [[ "${first_name}" =~ ${unity_rgx} ]] && return 1
    [[ "${first_name}" =~ ${gnome_rgx} ]]
}


# Folders GNOME Shell loads extensions from: the user's own, then the system ones
extension_dirs() {
    local data_dirs data_dir
    local -a dir_list
    printf '%s\n' "${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions"
    data_dirs="${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
    IFS=':' read -r -a dir_list <<< "${data_dirs}"
    for data_dir in "${dir_list[@]}"; do
        [[ -n "${data_dir}" ]] && printf '%s\n' "${data_dir%/}/gnome-shell/extensions"
    done
}


# Prints the folder of an installed extension; fails when it is not installed
installed_extension_dir() {
    local uuid="$1" ext_dir
    while IFS= read -r ext_dir; do
        if [[ -f "${ext_dir}/${uuid}/metadata.json" ]]; then
            printf '%s\n' "${ext_dir}/${uuid}"
            return 0
        fi
    done < <(extension_dirs)
    return 1
}


# The user's 'enabled-extensions' list as one UUID per line (the shell's own list, when a shell
# answers; otherwise the setting, which is what the shell reads at login). Untranslated either way.
enabled_extensions() {
    if gnome-extensions list --enabled 2>/dev/null; then
        return 0
    fi
    gsettings get org.gnome.shell enabled-extensions 2>/dev/null | tr -d "[]' " | tr ',' '\n'
}


# One UUID per line from a GNOME Shell string list setting ('enabled-extensions' or
# 'disabled-extensions')
setting_uuids() {
    gsettings get org.gnome.shell "$1" 2>/dev/null | sed 's/^@as //' | tr -d "[]' " | tr ',' '\n'
}


# True when the UUID will be enabled at the next login: it is in the user's 'enabled-extensions'
# setting and not in 'disabled-extensions', which takes precedence in GNOME Shell
in_enabled_setting() {
    local uuid="$1"
    setting_uuids enabled-extensions | grep -qxF -- "${uuid}" || return 1
    ! setting_uuids disabled-extensions | grep -qxF -- "${uuid}"
}


# Also true for one that a running GNOME Shell will know only from the next login on
is_enabled() {
    local uuid="$1"
    enabled_extensions | grep -qxF -- "${uuid}" || in_enabled_setting "${uuid}"
}


# Adds a UUID to 'enabled-extensions' and takes it out of 'disabled-extensions' (which takes
# precedence), so GNOME Shell enables it at the next login
enable_at_next_login() {
    local uuid="$1" current new_list kept_uuid
    local -a kept_list=()
    current="$(gsettings get org.gnome.shell disabled-extensions 2>/dev/null)" || return 1
    if [[ "${current}" == *"'${uuid}'"* ]]; then
        while IFS= read -r kept_uuid; do
            [[ -n "${kept_uuid}" && "${kept_uuid}" != "${uuid}" ]] && kept_list+=("'${kept_uuid}'")
        done < <(setting_uuids disabled-extensions)
        new_list="[$(printf '%s, ' "${kept_list[@]}")"
        new_list="${new_list%, }]"
        gsettings set org.gnome.shell disabled-extensions "${new_list}" || return 1
    fi
    current="$(gsettings get org.gnome.shell enabled-extensions 2>/dev/null)" || return 1
    if [[ "${current}" == *"'${uuid}'"* ]]; then
        return 0
    fi
    case "${current}" in
        "@as []"|"[]")  new_list="['${uuid}']" ;;
        "["*"]")        new_list="${current%]}, '${uuid}']" ;;
        *)              return 1 ;;
    esac
    gsettings set org.gnome.shell enabled-extensions "${new_list}"
}


# The installed GNOME Shell version, e.g. '49.1' or '3.38.4'
shell_version() {
    local version_line
    version_line="$(gnome-shell --version 2>/dev/null)" || return 1
    version_line="${version_line##* }"
    [[ "${version_line}" =~ ^[0-9]+(\.[0-9A-Za-z]+)*$ ]] || return 1
    printf '%s\n' "${version_line}"
}


# Reads extensions.gnome.org's extension-info JSON on stdin; prints the download path of the
# release for this shell version, or fails with a reason: exit 2 for "no release for this shell
# version" (a release exists only when the map names the same major from 40 on, or the same
# major.minor before; extensions.gnome.org itself answers with its nearest release), 3 for an
# answer that cannot be read.
pick_release() {
    python3 -I -c '
import json, sys
uuid, shell_version = sys.argv[1], sys.argv[2]
try:
    answer = json.loads(sys.stdin.buffer.read(262145).decode("utf-8"))
except (UnicodeDecodeError, ValueError):
    sys.exit(3)
if not isinstance(answer, dict) or answer.get("uuid") != uuid:
    sys.exit(3)
version_map = answer.get("shell_version_map")
url = answer.get("download_url")
if not isinstance(version_map, dict) or not isinstance(url, str) or not url.startswith("/download-extension/"):
    sys.exit(3)
def parts(text):
    pieces = text.split(".") if isinstance(text, str) else []
    if not pieces or not pieces[0].isdigit():
        return None
    if int(pieces[0]) >= 40:
        return (pieces[0], "")
    if len(pieces) < 2 or not pieces[1].isdigit():
        return None
    return (pieces[0], pieces[1])
running = parts(shell_version)
if running is None or not any(parts(key) == running for key in version_map):
    sys.exit(2)
print(url)
' "$1" "$2"
}


# True when the installed extension in folder $1 supports GNOME Shell version $2: its
# metadata.json lists that version in 'shell-version' by the rule of pick_release() (the same
# major from 40 on, the same major.minor before). A metadata file that cannot be read, is larger
# than 64 KiB or has no such list counts as "does not support".
extension_supports_shell() {
    python3 -I -c '
import json, sys
metadata_path, shell_version = sys.argv[1], sys.argv[2]
try:
    with open(metadata_path, "rb") as metadata_file:
        raw = metadata_file.read(65537)
    if len(raw) > 65536:
        sys.exit(1)
    metadata = json.loads(raw.decode("utf-8"))
except (OSError, UnicodeDecodeError, ValueError, RecursionError):
    sys.exit(1)
listed = metadata.get("shell-version") if isinstance(metadata, dict) else None
if not isinstance(listed, list):
    sys.exit(1)
def parts(text):
    pieces = text.split(".") if isinstance(text, str) else []
    if not pieces or not pieces[0].isdigit():
        return None
    if int(pieces[0]) >= 40:
        return (pieces[0], "")
    if len(pieces) < 2 or not pieces[1].isdigit():
        return None
    return (pieces[0], pieces[1])
running = parts(shell_version)
sys.exit(0 if running is not None and any(parts(item) == running for item in listed) else 1)
' "$1/metadata.json" "$2"
}


# Prints the folder of an installed extension that supports GNOME Shell version $2; fails when it
# is not installed or its release does not support that version
supported_extension_dir() {
    local uuid="$1" gnome_version="$2" ext_path
    ext_path="$(installed_extension_dir "${uuid}")" || return 1
    extension_supports_shell "${ext_path}" "${gnome_version}" || return 1
    printf '%s\n' "${ext_path}"
}


# One line for an installed extension whose release does not support this GNOME Shell
report_unsupported() {
    local uuid="$1" name="$2" gnome_version="$3" ext_path
    ext_path="$(installed_extension_dir "${uuid}")" || return 0
    echo "'${name}' ('${uuid}') is installed in '${ext_path}', but its release does not support GNOME Shell '${gnome_version}'."
}


# Private folder for the current download, made with mktemp so no file another user put at
# a guessable name in /tmp is installed. Removed after each try and on every exit path.
ext_tmp_dir=""

remove_ext_tmp_dir() {
    if [[ -n "${ext_tmp_dir}" ]]; then
        rm -rf "${ext_tmp_dir}"
        ext_tmp_dir=""
    fi
}

trap remove_ext_tmp_dir EXIT
trap 'exit 1' INT TERM


RELOGIN_NEEDED=0

# Download and install one extension. Prints what happened; fails when it was not installed.
install_extension() {
    local uuid="$1" name="$2" gnome_version="$3"
    local info_url info_json download_path curl_status pick_status zip_file

    echo "Asking extensions.gnome.org for the release of '${name}' for GNOME Shell ${gnome_version} (up to ${INFO_MAX_TIME} s)..."
    info_url="${EGO_URL}/extension-info/?uuid=${uuid}&shell_version=${gnome_version}"
    info_json="$(curl -sS --fail --proto '=https' --connect-timeout "${CONNECT_TIMEOUT}" \
                    --max-time "${INFO_MAX_TIME}" "${info_url}")"
    curl_status=$?
    if [[ ${curl_status} -ne 0 ]]; then
        echo "  Could not get the information about '${name}' (curl exit status ${curl_status})."
        return 1
    fi

    download_path="$(printf '%s' "${info_json}" | pick_release "${uuid}" "${gnome_version}")"
    pick_status=$?
    if [[ ${pick_status} -eq 2 ]]; then
        echo "  No release of '${name}' supports GNOME Shell ${gnome_version}. Not installed."
        return 1
    elif [[ ${pick_status} -ne 0 ]]; then
        echo "  The answer from extensions.gnome.org about '${name}' could not be read. Not installed."
        return 1
    fi

    if ! ext_tmp_dir="$(mktemp -d /tmp/toshy-gnome-ext-XXXXXX)"; then
        ext_tmp_dir=""
        echo "  Could not create a temporary folder in '/tmp'."
        return 1
    fi
    zip_file="${ext_tmp_dir}/${uuid}.shell-extension.zip"

    echo "  Downloading '${name}' (up to ${DOWNLOAD_MAX_TIME} s)..."
    curl -sS --fail -L --proto '=https' --proto-redir '=https' --connect-timeout "${CONNECT_TIMEOUT}" \
        --max-time "${DOWNLOAD_MAX_TIME}" -o "${zip_file}" "${EGO_URL}${download_path}"
    curl_status=$?
    if [[ ${curl_status} -ne 0 ]]; then
        echo "  The download of '${name}' failed (curl exit status ${curl_status})."
        remove_ext_tmp_dir
        return 1
    fi

    # 'gnome-extensions install' checks the bundle's metadata itself
    if ! gnome-extensions install "${zip_file}"; then
        echo "  'gnome-extensions install' did not install '${name}'."
        remove_ext_tmp_dir
        return 1
    fi
    remove_ext_tmp_dir

    # A running GNOME Shell does not load an extension unpacked behind its back (on X11 either), so
    # it starts at the next login at the earliest. Without a running shell 'gnome-extensions enable'
    # writes the setting itself; with one it is refused for an extension the shell has not loaded,
    # and the setting is written here instead.
    RELOGIN_NEEDED=1
    gnome-extensions enable "${uuid}" >/dev/null 2>&1 || enable_at_next_login "${uuid}"
    if in_enabled_setting "${uuid}"; then
        echo "  Installed: '${name}' ('${uuid}'). It is switched on and starts at your next login."
    else
        echo "  Installed: '${name}' ('${uuid}'), but it could not be switched on."
        echo "  Enable it in the Extensions app after your next login."
    fi
    return 0
}


# Handle one extension: report it when installed, install it otherwise
ensure_extension() {
    local uuid="$1" name="$2" gnome_version="$3" ext_path

    if ext_path="$(installed_extension_dir "${uuid}")"; then
        if is_enabled "${uuid}"; then
            echo "'${name}' ('${uuid}') is installed and enabled."
        else
            echo "'${name}' ('${uuid}') is installed in '${ext_path}', but not enabled."
            echo "  Enable it in the Extensions app (or: gnome-extensions enable ${uuid})."
        fi
        return 0
    fi
    install_extension "${uuid}" "${name}" "${gnome_version}"
}


main() {

    echo "GNOME Shell extensions for Toshy"
    echo "================================"

    if [[ ${EUID} -eq 0 ]]; then
        echo "Run this as the user who logs in to GNOME, not as root."
        exit 1
    fi

    if ! is_gnome_desktop; then
        echo "Not a GNOME desktop ('XDG_CURRENT_DESKTOP' is '${XDG_CURRENT_DESKTOP:-}'). Nothing to do."
        exit 0
    fi

    local missing_tools=() tool
    for tool in curl python3 gnome-shell gnome-extensions; do
        command -v "${tool}" >/dev/null 2>&1 || missing_tools+=("${tool}")
    done
    if [[ ${#missing_tools[@]} -gt 0 ]]; then
        echo "Missing command(s) this script needs: ${missing_tools[*]}"
        exit 1
    fi

    local gnome_version
    if ! gnome_version="$(shell_version)"; then
        echo "Could not read the GNOME Shell version from 'gnome-shell --version'."
        exit 1
    fi
    echo "GNOME Shell version: ${gnome_version}"
    echo

    # One window context extension is enough, as in the Toshy installer: an enabled one ends the
    # search, else the first one installed already, else the first one installed now. An installed
    # one counts only when its release supports this GNOME Shell; one that does not is reported
    # here once and not installed over (it is not missing).
    local entry uuid name pass wc_ok=0
    for entry in "${WINDOW_CONTEXT_EXTENSIONS[@]}"; do
        uuid="${entry%%|*}"
        if installed_extension_dir "${uuid}" >/dev/null \
                && ! supported_extension_dir "${uuid}" "${gnome_version}" >/dev/null; then
            report_unsupported "${uuid}" "${entry#*|}" "${gnome_version}"
        fi
    done
    for pass in enabled installed missing; do
        for entry in "${WINDOW_CONTEXT_EXTENSIONS[@]}"; do
            uuid="${entry%%|*}"
            name="${entry#*|}"
            case "${pass}" in
                enabled)    { supported_extension_dir "${uuid}" "${gnome_version}" >/dev/null && is_enabled "${uuid}"; } || continue ;;
                installed)  supported_extension_dir "${uuid}" "${gnome_version}" >/dev/null || continue ;;
                missing)    [[ "${entry}" == "${OWN_EXTENSION}" ]] && continue
                            installed_extension_dir "${uuid}" >/dev/null && continue ;;
            esac
            if ensure_extension "${uuid}" "${name}" "${gnome_version}"; then
                wc_ok=1
                break 2
            fi
        done
    done
    if [[ ${wc_ok} -eq 1 ]]; then
        echo "Toshy needs only one window context extension, so the script looks no further."
    fi

    echo
    # The first known tray icon extension installed that supports this GNOME Shell counts; the
    # installed ones that do not are reported and do not count. AppIndicator is installed only when
    # it is missing: an installed copy that does not support this GNOME Shell is not replaced.
    local tray_uuid tray_name tray_present=""
    for tray_uuid in "${KNOWN_TRAY_EXTENSIONS[@]}"; do
        installed_extension_dir "${tray_uuid}" >/dev/null || continue
        if supported_extension_dir "${tray_uuid}" "${gnome_version}" >/dev/null; then
            tray_present="${tray_uuid}"
            break
        fi
        tray_name="${tray_uuid}"
        [[ "${tray_uuid}" == "${TRAY_EXTENSION%%|*}" ]] && tray_name="${TRAY_EXTENSION#*|}"
        report_unsupported "${tray_uuid}" "${tray_name}" "${gnome_version}"
    done
    if [[ -n "${tray_present}" && "${tray_present}" != "${TRAY_EXTENSION%%|*}" ]]; then
        ensure_extension "${tray_present}" "${tray_present}" "${gnome_version}"
    elif [[ -n "${tray_present}" ]] || ! installed_extension_dir "${TRAY_EXTENSION%%|*}" >/dev/null; then
        ensure_extension "${TRAY_EXTENSION%%|*}" "${TRAY_EXTENSION#*|}" "${gnome_version}"
    else
        echo "  Update it in the Extensions app, or install a release that supports GNOME Shell '${gnome_version}'."
    fi

    echo
    if [[ ${RELOGIN_NEEDED} -eq 1 ]]; then
        echo "Log out and back in to start the extensions installed now."
    fi
    if [[ ${wc_ok} -eq 0 ]]; then
        echo "No window context extension that supports GNOME Shell '${gnome_version}' is installed."
        echo "The Toshy installer, run inside the GNOME session, installs Toshy's own if it has one for this version."
        echo "Or install one of these by hand:"
        echo "  - https://extensions.gnome.org/extension/5060/xremap/"
        echo "  - https://extensions.gnome.org/extension/4974/window-calls-extended/"
        echo "  - https://extensions.gnome.org/extension/5592/focused-window-d-bus/"
        exit 1
    fi
    exit 0
}


main "$@"
