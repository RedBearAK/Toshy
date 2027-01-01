#!/usr/bin/env bash
#
# Builds the Cutefish desktop (https://github.com/cutefishos) from source on
# Fedora, packs it into RPM packages and installs those with dnf, so that
# "Cutefish (Wayland)" can be chosen at the login screen, and removed again.
#
# Run it as your normal user. The build runs in a rootless podman container and
# leaves the system alone. sudo is used only for dnf, and announced before.
#
# Usage: cutefish_build_install_fedora.sh [build|backup|install|restore|uninstall|status] [options]
#        cutefish_build_install_fedora.sh --help

set -euo pipefail

# As it was typed, so that the commands shown to the user can be copied
script_name=$0

# ---------------------------------------------------------------------------
# What is built. These commits were built, installed and used on Fedora 44 on
# 2026-12-31. With the compositor's commit before this one, and all the others the
# same, they were used on Fedora 44 and 45 on 2026-12-29. '--newest' takes the
# newest commits instead, untried.
# ---------------------------------------------------------------------------

pinned_date='2026-12-31'
tried_releases=(44 45)
repo_base_url='https://github.com/cutefishos'

# <repository> <commit> <package it goes into>, in build order: each one needs
# some of those above it. Left out: 'cutefish-dm' (Cutefish's own login screen,
# whose PAM files are for Debian; the login screen of this system stays),
# 'qt-plugins' (tied to one exact Qt version) and 'cutefish-computer-use'.
components=(
    'cutefish-toolkit            6c8e76b97a6916f22db1ad47e849cb8795d8ec56 desktop'
    'cutefish-framework          60d51bc5b8f078bdf02e86c9161fa7ba614c00c4 desktop'
    'icons                       e8cd78d458b1405aa50afa1074c360eed7d7faf5 desktop'
    'cutefish-core               5db7496e881c5856eef68b04cd3fad52613eb035 desktop'
    'filemanager                 66cca9387b6fb4054b6923ac68abddfddfd0552a desktop'
    'terminal                    263de86ac4e396c95d19fc889e7a41155e3ce242 desktop'
    'xdg-desktop-portal-cutefish 00b5828a55b5f103cfbe84dc91ee7011c965b1bb desktop'
    'settings                    af7816e4c4ed0f44afbb34aed36d8de6eacf1cf3 desktop'
    'cutefish-compositor         f1c5c57c9e568bedfbdda40887c6b5fcda099dee desktop'
    'wallpapers                  d0e37fb7e9a6498b0d5f31c51a7df3facbae15c9 desktop'
    'system-monitor              30991b89ad2345632716cc5d8ff7b3cb9a1e3ad1 apps'
    'text-editor                 8761b5b90c4117fc5eb5248e9ebe0ba5b34fa4eb apps'
    'video-player                6d8b46a1bec13b392584b0db9b8c60d63993ed67 apps'
    'calendar                    8a61133b670160ec7247908455305533ff6d268a apps'
    'calculator                  64108a808b11a234a04659680d50d75433e0e6fc apps'
    'clock                       1c19161b022875a6d1029b365e934e8fd3245286 apps'
    'disk-utility                130a2a8ef0c216615308adfc87f0f5a53c25986a apps'
    'preview                     80fbd6871b882c386d174c3f24b6f2b5a5e70b5b apps'
)

# The terminal needs libghostty-vt, which is built with Zig. Both are signed
# with minisign; the checksums are of the files whose signatures were checked.
zig_version='0.17.1'
zig_sha256='3581863e3cbcfd0fce0efc682ce7e9e93da96668a977791d356a26d2a7e9b17a'
zig_public_key='RWSGOq2NVecA2UPNdBUZykf1CCb147pkmdtYxgb3Ti+JO/wCYvhbAb/U'
ghostty_version='1.0.1'
ghostty_sha256='333dfce97641ef9b536bb9e08907ad86abaaada50e8f7417b70d9284adef37aa'
ghostty_deps_sha256='91a4e10960a52bf5bf4b15aa2a2cddaff8a89d6cd903d3055bda4fd17de3356d'
ghostty_public_key='RWQlAjJC23149WL2sEpT/l0QKy7hMIFhYdQOFy0Z7z7PbneUgvlsnYcV'

# Cutefish's own scripts fetch Skia and PDFium as git commits, which git checks,
# and three things that nobody signs: the program 'gn' and a few files of
# Chromium's, dragonbox's and fast_float's sources. These are their checksums.
gn_sha256='8fa12442a4d0fc4d754e89ec732aa015cdaf8d4bcbbedf68468c652531ea482c'
pdfium_deps_sha256='6a5bf8a295fe30181f30485b6dc7ba7323cb8fa6fca4ab610b4676d68c866807'

# Raise this when the build steps below change, so that old results are not used.
build_recipe=1

# Packages of the build container, not of this system. 'authselect' and 'pam'
# are there for '/etc/pam.d/system-auth': the build looks for that file to choose
# the lock screen's PAM file for Fedora instead of the one for Debian.
build_packages=(
    git cmake ninja-build pkgconf-pkg-config gcc-c++ clang python3 gettext
    curl minisign rpm-build xz tar findutils diffutils procps-ng
    gtk-update-icon-cache desktop-file-utils systemd authselect pam pam-devel
    wayland-devel wayland-protocols-devel libglvnd-devel mesa-libgbm-devel libdrm-devel
    libxkbcommon-devel libinput-devel libseat-devel systemd-devel libxcb-devel libXcursor-devel
    fontconfig-devel freetype-devel harfbuzz-devel libicu-devel expat-devel
    libpng-devel libjpeg-turbo-devel libwebp-devel libtiff-devel libheif-devel libjxl-devel
    lcms2-devel openjpeg-devel highway-devel abseil-cpp-devel zlib-ng-compat-devel
    pipewire-devel libva-devel mpv-devel
    libavcodec-free-devel libavformat-free-devel libavutil-free-devel libswscale-free-devel
    libarchive-devel libzip-devel lzfse-devel xz-devel bzip2-devel
    fuse3-devel libmtp-devel libsmbclient-devel libssh-devel
    libxcrypt-devel pcre2-devel libcurl-devel libical-devel
)

# What the installed desktop needs beyond the libraries that rpm finds itself.
runtime_packages=(
    accountsservice acl polkit gsettings-desktop-schemas xdg-user-dirs dbus-tools
    NetworkManager bluez upower ppd-service udisks2 fuse3 eject
    pipewire pipewire-pulseaudio wireplumber
    xdg-desktop-portal xdg-desktop-portal-gtk desktop-file-utils
    xorg-x11-server-Xwayland adwaita-icon-theme adwaita-cursor-theme
    google-noto-sans-mono-fonts libjxl procps-ng python3
)
recommended_packages=(
    rsms-inter-fonts sound-theme-freedesktop wl-clipboard PackageKit perl-File-MimeInfo
)
recommended_for_apps=(dosfstools exfatprogs btrfs-progs xfsprogs e2fsprogs)

desktop_package='cutefish-local'
apps_package='cutefish-local-apps'
session_file='/usr/share/wayland-sessions/cutefish-wayland.desktop'

# Free space needed, in MiB. Measured for one Fedora release: 1.7 GiB of sources,
# build files and packages, plus dnf's downloads for a while; 1.6 GiB for the
# build container; and between 0.1 GiB (Plasma is there) and 0.9 GiB (a minimal
# system) for the installed desktop. The numbers leave room on top of that.
min_build_mib=3000
min_container_mib=3000
min_install_mib=2000

command_name=''
build_dir="${XDG_CACHE_HOME:-$HOME/.cache}/cutefish-build"
backup_dir="$HOME/cutefish-backups"
restore_from=''
undo=false
backup_excludes=()
backup_includes=()
assume_yes=false
dry_run=false
newest=false

scratch_file=''
backup_target=''
container_name=''
container_started=false
job_pid=''
lock_held=false
release=''
work_dir=''
source_dir=''
build_key=''

say()  { printf '\n==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '\n*** WARNING: %s\n' "$*" >&2; }
fail() { printf '\n*** ERROR: %s\n' "$*" >&2; exit 1; }

show_help() {
    cat <<EOF
Usage: $script_name [command] [options]

Builds the Cutefish desktop from source on Fedora ${tried_releases[*]}, packs it into RPM
packages and installs them, so that "Cutefish (Wayland)" can be chosen at the
login screen. Your present desktop and login screen stay.

Commands:
  (none)      walk through it: build, offer a backup, install
  build       build Cutefish in a podman container and make the packages;
              changes nothing on the system
  backup      copy the settings, password stores and logins in your home
              folder, for the way back from Cutefish; shows the size first and asks.
              Not a full backup: documents, Thunderbird's mail, games, themes and
              caches are not in it
  install     install the packages made by 'build'
  restore     put a backup back; asks first, and keeps what it replaces;
              after a stop, offers to carry on or to take it back
  uninstall   remove the packages and what came along with them, and take
              Cutefish's look out of the settings in your home folder
  status      show what is built, installed and backed up; changes nothing

Options:
  --dry-run          check everything, say what would be done, change nothing
  --build-dir DIR    where the sources, the build and the packages live
                     (default: '\${XDG_CACHE_HOME:-\$HOME/.cache}/cutefish-build')
  --backup-dir DIR   where backups are kept (default: '\$HOME/cutefish-backups')
  --exclude PATH     leave PATH, relative to your home folder, out of the backup;
                     may be given more than once
  --include PATH     take PATH into the backup, with all that is in it, although it
                     is usually left out; 'backup --dry-run' lists what is left
                     out. May be given more than once
  --from DIR         the backup that 'restore' puts back (default: the last one)
  --undo             with 'restore': take the last restore back
  --newest           build the newest commits of Cutefish instead of the ones of
                     $pinned_date that were tried; they may not build, or not work,
                     and two of the checksums are only shown, not required
  --yes              answer yes to the script's questions and to dnf's, except to
                     those that say that '--yes' does not answer them
  --help             show this text

The build takes 25 minutes on a processor with 4 cores and 8 threads, and an
hour or more on a small one. It can be stopped with Ctrl+C at any time: the same
command carries on where it was. If in doubt, start with '--dry-run'.
EOF
}

while (( $# > 0 )); do
    case $1 in
        --help|-h) show_help; exit 0 ;;
        --yes|-y) assume_yes=true ;;
        --dry-run|-n) dry_run=true ;;
        --newest) newest=true ;;
        --undo) undo=true ;;
        --build-dir) (( $# >= 2 )) || fail "'--build-dir' needs a value"; build_dir=$2; shift ;;
        --build-dir=*) build_dir=${1#--build-dir=} ;;
        --backup-dir) (( $# >= 2 )) || fail "'--backup-dir' needs a value"; backup_dir=$2; shift ;;
        --backup-dir=*) backup_dir=${1#--backup-dir=} ;;
        --exclude) (( $# >= 2 )) || fail "'--exclude' needs a value"; backup_excludes+=("$2"); shift ;;
        --exclude=*) backup_excludes+=("${1#--exclude=}") ;;
        --include) (( $# >= 2 )) || fail "'--include' needs a value"; backup_includes+=("$2"); shift ;;
        --include=*) backup_includes+=("${1#--include=}") ;;
        --from) (( $# >= 2 )) || fail "'--from' needs a value"; restore_from=$2; shift ;;
        --from=*) restore_from=${1#--from=} ;;
        build|backup|install|restore|uninstall|status)
            [[ -z $command_name ]] || fail "two commands given, '$command_name' and '$1'; give one"
            command_name=$1 ;;
        *) fail "unknown command or option '$1' (see '$script_name --help')" ;;
    esac
    shift
done
[[ -n $command_name ]] || command_name='walkthrough'
[[ $undo == false || $command_name == restore ]] || fail "'--undo' belongs to 'restore'"

# absolute_folder <option> <path>: the path without a trailing slash, made absolute
absolute_folder() {
    local path=$2
    [[ -n $path ]] || fail "'$1' needs a folder, got an empty text"
    [[ $path == /* ]] || path="$PWD/$path"
    while [[ $path == */ && $path != / ]]; do path=${path%/}; done
    # podman reads commas and colons in the paths it is given as separators.
    [[ $path != *[,:$'\n']* ]] || fail "'$1' cannot be a path with a comma, a colon or a line break: '$path'"
    [[ $path != / && $path != "$HOME" ]] || fail "'$1' cannot be '$path' itself; name a folder inside it"
    printf '%s' "$path"
}
build_dir=$(absolute_folder '--build-dir' "$build_dir")
backup_dir=$(absolute_folder '--backup-dir' "$backup_dir")
[[ -z $restore_from ]] || restore_from=$(absolute_folder '--from' "$restore_from")

# podman leaves a helper process running. It must not inherit file 9, the lock
# on the build folder, or the folder would stay locked.
podman_unlocked() { podman "$@" 9>&-; }

# ---------------------------------------------------------------------------
# Questions, root, and long steps
# ---------------------------------------------------------------------------

# ask <question> <may --yes answer it: true|false>; returns 0 for yes, 1 for no
ask() {
    local question=$1 yes_allowed=$2 answer=''
    printf '\n    %s\n' "$question"
    if $assume_yes && [[ $yes_allowed == true ]]; then
        note "'--yes' given: yes."
        return 0
    fi
    $assume_yes && note "('--yes' does not answer this question.)"
    printf "    Waiting for your answer: 'y' or 'yes' for yes, anything else for no [y/N]: "
    # A last line without a newline still counts as an answer.
    read -r answer || true
    printf '\n'
    [[ $answer == [yY] || $answer == [yY][eE][sS] ]]
}

need_sudo() {
    say "The next command needs root (sudo): $1"
    note "sudo may now wait for your password."
}

minutes_since() { printf '%d min' $(( (SECONDS - $1 + 30) / 60 )); }

# last_step <log file>: 'step 12 of 340', from the counter '[12/340]' that ninja and
# dnf begin their lines with; nothing when there is none
last_step() {
    local logs=("$1") counter=''
    [[ -e $work_dir/logs/current.log ]] && logs=("$work_dir/logs/current.log")
    counter=$(tail -q -n 20 "${logs[@]}" 2>/dev/null | grep -aoE '^\[ *[0-9]+/[0-9]+\]' | tail -n 1 | tr -d '[] ') || true
    [[ -z $counter ]] || printf 'step %s of %s' "${counter%/*}" "${counter#*/}"
}

# run_long <title> <log file> <command...>: runs the command in the background,
# shows what the build writes into its progress file, and a line every minute
# while nothing changes. On failure, shows the log's end and stops the script.
run_long() {
    local title=$1 log=$2; shift 2
    local started=$SECONDS shown=$SECONDS progress='' last='' step=''
    : > "$work_dir/progress"
    rm -f "$work_dir/logs/current.log"
    note "$title; the full log is '$log'"
    ( exec 9>&-; exec "$@" ) > "$log" 2>&1 </dev/null &
    job_pid=$!
    while kill -0 "$job_pid" 2>/dev/null; do
        sleep 1
        progress=$(tail -n 1 "$work_dir/progress" 2>/dev/null || true)
        if [[ $progress != "$last" ]]; then
            note "[$(minutes_since "$started")] $progress"
            last=$progress shown=$SECONDS
        elif (( SECONDS - shown >= 60 )); then
            step=$(last_step "$log")
            note "[$(minutes_since "$started")] still waiting for: ${last:-$title}${step:+, at $step}"
            shown=$SECONDS
        fi
    done
    local result=0
    wait "$job_pid" || result=$?
    job_pid=''
    container_started=false
    (( result == 0 )) && return 0
    printf '\n    The last lines of the log:\n' >&2
    tail -n 25 "$log" | sed 's/^/    | /' >&2
    fail "$title: failed with exit code '$result'${last:+ at: $last}. Finished steps are kept: after a passing problem, such as a lost connection, the same command carries on from there."
}

# shellcheck disable=SC2317,SC2329  # called by the traps
stop_running_build() {
    trap '' INT TERM HUP
    set +e
    printf '\n\n*** Stopped. Waiting up to 20 s for the build container to end ...\n' >&2
    $container_started && timeout 20 podman rm --force --time 5 "$container_name" >/dev/null 2>&1
    [[ -n $job_pid ]] && kill "$job_pid" 2>/dev/null
    printf '    The finished steps are kept. Run the same command again to carry on.\n' >&2
    exit 130
}

# ---------------------------------------------------------------------------
# Checks: they run before anything is asked or changed, and change nothing.
# ---------------------------------------------------------------------------

check_line() { printf '    check %-20s %s\n' "$1:" "$2"; }

check_user() {
    check_line 'user' "'$(id -un)' (uid $EUID)"
    (( EUID != 0 )) || fail "run this script as your normal user, not as root; it calls sudo itself for the steps that need it"
    [[ -d $HOME && -w $HOME ]] || fail "the home folder '$HOME' is missing or not writable"
}

check_system() {
    [[ -r /etc/os-release ]] || fail "cannot read '/etc/os-release'; this script is for Fedora ${tried_releases[*]}"
    local os_id os_name machine_arch tried=false known
    # shellcheck disable=SC1091  # a file of the system
    os_id=$(. /etc/os-release && printf '%s' "${ID:-}")
    # shellcheck disable=SC1091
    release=$(. /etc/os-release && printf '%s' "${VERSION_ID:-}")
    # shellcheck disable=SC1091
    os_name=$(. /etc/os-release && printf '%s' "${PRETTY_NAME:-unknown}")
    machine_arch=$(uname -m)
    check_line 'system' "'$os_name', '$machine_arch'"
    [[ $os_id == fedora && $release =~ ^[0-9]+$ ]] || fail "this script is for Fedora, and this system is '$os_name'"
    [[ $machine_arch == x86_64 ]] || fail "this script was tried on 'x86_64' only, and this machine is '$machine_arch'"
    if [[ -e /run/.containerenv || -e /run/.toolboxenv || -e /.dockerenv || -n ${container:-} ]]; then
        fail "this looks like a container or toolbox; run the script on the system itself"
    fi
    if [[ -e /run/ostree-booted ]] || { command -v bootc >/dev/null 2>&1 && bootc status >/dev/null 2>&1; }; then
        fail "this is an image-based Fedora, such as Silverblue or Kinoite; this script installs with dnf and does not support it"
    fi
    local needed
    for needed in dnf rpm sudo tar zstd flock timeout python3 sha256sum rpm2archive; do
        command -v "$needed" >/dev/null 2>&1 || fail "the program '$needed' is missing; install it first ('sudo dnf install $needed')"
    done
    work_dir="$build_dir/fedora-$release"
    source_dir="$build_dir/sources"
    # One name per build folder, so that two of them do not stop each other's container.
    container_name="cutefish-build-$release-$(printf '%s' "$build_dir" | sha256sum | cut -c1-8)"
    for known in "${tried_releases[@]}"; do [[ $release == "$known" ]] && tried=true; done
    $tried || warn "this was tried on Fedora ${tried_releases[*]} only, not on '$release'; it may not build or not work"
}

# free_mib <path>: free MiB on the filesystem that holds path (or its nearest existing parent)
free_mib() {
    local probe=$1
    while [[ ! -e $probe ]]; do probe=$(dirname "$probe"); done
    df -Pm "$probe" | awk 'NR==2 {print $4}'
}

# device_of <path>: the filesystem that holds path (or its nearest existing parent)
device_of() {
    local probe=$1
    while [[ ! -e $probe ]]; do probe=$(dirname "$probe"); done
    stat -c '%d' "$probe"
}

# readable_size <MiB>: '812 MiB', or from 1 GiB up '39.6 GiB', rounded down
readable_size() {
    if [[ ! $1 =~ ^[0-9]+$ ]]; then printf 'unknown size'
    elif (( $1 < 1024 )); then printf '%d MiB' "$1"
    else printf '%d.%d GiB' $(( $1 / 1024 )) $(( $1 % 1024 * 10 / 1024 )); fi
}

# check_space <what for> <folder> <MiB needed>
check_space() {
    local free
    free=$(free_mib "$2")
    [[ $free =~ ^[0-9]+$ ]] || fail "cannot read how much space is free for '$2'"
    check_line "space for $1" "$(readable_size "$free") of disk space free for '$2', $(readable_size "$3") needed"
    (( free >= $3 )) || fail "too little space for $1: $(readable_size "$free") free on the filesystem of '$2', and $(readable_size "$3") are needed. Free some space${4:+, or $4}. Nothing was changed."
}

check_podman() {
    local subids
    if ! command -v podman >/dev/null 2>&1; then
        check_line 'podman' "'not installed'; the script will offer to install it"
        return 0
    fi
    [[ $(timeout 60 podman info --format '{{.Host.Security.Rootless}}' 2>/dev/null) == true ]] ||
        fail "podman does not work without root for the user '$(id -un)'; 'podman info' shows why"
    subids=$(grep -cE "^($(id -un)|$EUID):" /etc/subuid 2>/dev/null || true)
    check_line 'podman' "'$(podman --version)', without root"
    [[ ${subids:-0} != 0 ]] || fail "the user '$(id -un)' has no range in '/etc/subuid', which containers without root need; see 'man usermod', '--add-subuids' and '--add-subgids'"
}

container_storage() {
    local store=''
    command -v podman >/dev/null 2>&1 && store=$(timeout 60 podman info --format '{{.Store.GraphRoot}}' 2>/dev/null || true)
    printf '%s' "${store:-${XDG_DATA_HOME:-$HOME/.local/share}/containers/storage}"
}

image_name() { printf 'localhost/cutefish-build:%s' "$release"; }

package_list_key() { printf '%s\n' "$release" "${build_packages[@]}" | sha256sum | cut -c1-16; }

image_is_ready() {
    command -v podman >/dev/null 2>&1 || return 1
    [[ $(podman_unlocked image inspect --format '{{index .Labels "cutefish.packages"}}' "$(image_name)" 2>/dev/null) == "$(package_list_key)" ]]
}

check_build_folder() {
    if [[ -d $build_dir && ! -e $build_dir/.made-by-cutefish-build && -n $(ls -A "$build_dir") ]]; then
        fail "'$build_dir' has other files in it; name an empty or a new folder with '--build-dir'"
    fi
    check_line 'build folder' "'$build_dir' $([[ -d $build_dir ]] && echo '(exists)' || echo '(will be made)')"
}

check_build_space() {
    local store build_need=$min_build_mib container_need=$min_container_mib
    store=$(container_storage)
    image_is_ready && container_need=500
    [[ -e $source_dir/.fetched ]] && build_need=1000
    if [[ $(device_of "$build_dir") == "$(device_of "$store")" ]]; then
        check_space 'the build' "$build_dir" $(( build_need + container_need )) "name a folder on another drive with '--build-dir'"
    else
        check_space 'the build' "$build_dir" "$build_need" "name a folder on another drive with '--build-dir'"
        check_space 'containers' "$store" "$container_need"
    fi
}

check_network() {
    # bash's own /dev/tcp: nothing needs to be installed for this.
    if timeout 30 bash -c 'exec 3<>/dev/tcp/github.com/443' 2>/dev/null; then
        check_line 'network' "'github.com' answers"
    else
        fail "'github.com' does not answer within 30 s; check the network connection"
    fi
}

check_other_cutefish() {
    local owner
    [[ -e /usr/bin/cutefish-compositor ]] || return 0
    owner=$(rpm -qf --qf '%{NAME}' /usr/bin/cutefish-compositor 2>/dev/null) || owner='no package'
    [[ $owner == "$desktop_package" ]] ||
        fail "a Cutefish that this script did not install is there: '/usr/bin/cutefish-compositor' belongs to '$owner'; remove it first"
}

installed_version() { rpm -q --qf '%{VERSION}-%{RELEASE}' "$1" 2>/dev/null; }

# The accounts that are logged in to Cutefish now, all users, on one line.
# The kernel keeps 15 letters of a program's name.
cutefish_users() {
    local process
    for process in $(pgrep -x cutefish-compos 2>/dev/null); do
        ps -o user:64= -p "$process" 2>/dev/null || true
    done | tr -d ' ' | LC_ALL=C sort -u | paste -sd' '
}

# refuse_while_cutefish_runs <what cannot be done>
refuse_while_cutefish_runs() {
    local users
    users=$(cutefish_users)
    [[ -z $users ]] || fail "$1 while someone is logged in to Cutefish: '${users// /"', '"}'. Log out there first, and run this again from another desktop. Nothing was changed."
}

display_manager() {
    local unit
    unit=$(readlink /etc/systemd/system/display-manager.service 2>/dev/null || true)
    unit=${unit##*/}
    printf '%s' "${unit%.service}"
}

# The desktop sessions of this user that are open now, one 'type (session id)' a line
desktop_sessions() {
    local id details
    command -v loginctl >/dev/null 2>&1 || return 0
    while read -r id _; do
        [[ -n $id ]] || continue
        details=$(loginctl show-session "$id" -p User -p Class -p Type -p State 2>/dev/null) || continue
        [[ $details == *"User=$EUID"$'\n'* || $details == *"User=$EUID" ]] || continue
        [[ $details == *'Class=user'* && $details != *'State=closing'* ]] || continue
        [[ $details == *'Type=wayland'* || $details == *'Type=x11'* ]] || continue
        printf '%s\n' "'$(sed -n 's/^Type=//p' <<< "$details")' session '$id'"
    done < <(loginctl list-sessions --no-legend 2>/dev/null)
}

# ---------------------------------------------------------------------------
# Files that go into the build container or into the packages
# ---------------------------------------------------------------------------

# Runs in the container with network access: sources at their commits, checked.
write_fetch_step() {
    cat <<'EOF'
#!/bin/bash
set -Eeuo pipefail
export HOME=/work/home GIT_TERMINAL_PROMPT=0
export GIT_HTTP_LOW_SPEED_LIMIT=1000 GIT_HTTP_LOW_SPEED_TIME=60
mkdir -p "$HOME"
progress() { printf '%s\n' "$*" | tee -a /work/progress; }

# three_times <command...>: tries again after 20 s when a server does not answer
three_times() {
    local try
    for try in 1 2 3; do
        "$@" && return 0
        (( try == 3 )) || { progress "try $try of 3 failed; waiting 20 s before the next: '$*'"; sleep 20; }
    done
    return 1
}

cd /sources
# What a download that was stopped can leave behind, and git would wait for
find . -path '*/.git/*' -name '*.lock' -delete
total=$(wc -l < /work/components.txt) count=0
while read -r name commit _; do
    count=$((count + 1))
    progress "downloading source $count of $total: '$name'"
    [[ -d $name/.git ]] || git init --quiet "$name"
    if [[ $(git -C "$name" rev-parse --verify --quiet HEAD || true) != "$commit" ]]; then
        git -C "$name" cat-file -e "$commit^{commit}" 2>/dev/null ||
            three_times git -C "$name" fetch --quiet --depth 1 "$REPO_BASE_URL/$name" "$commit"
        git -C "$name" -c advice.detachedHead=false checkout --quiet --force --detach "$commit"
    fi
    [[ $(git -C "$name" rev-parse HEAD) == "$commit" ]]
done < /work/components.txt

progress "downloading Skia, the drawing library (the largest download)"
three_times cutefish-toolkit/scripts/fetch-skia.sh ||
    { rm -rf cutefish-toolkit/third_party/skia; progress "downloading Skia failed; the next run starts it anew"; exit 1; }
progress "downloading PDFium, the PDF library"
three_times cutefish-framework/scripts/fetch-pdfium.sh ||
    { rm -rf cutefish-framework/third_party/pdfium; progress "downloading PDFium failed; the next run starts it anew"; exit 1; }

# check_sum <what> <found> <expected>
check_sum() {
    if [[ $2 == "$3" ]]; then
        progress "checksum of '$1' is right"
    elif [[ $NEWEST == true ]]; then
        progress "NOTE: '$1' is not the one that was tried: checksum '$2', known is '$3'"
    else
        progress "WRONG CHECKSUM of '$1': '$2', expected '$3'; deleted, nothing was built with it"
        return 1
    fi
}
gn=cutefish-toolkit/third_party/skia/bin/gn
check_sum gn "$(sha256sum "$gn" | cut -d' ' -f1)" "$GN_SHA256" || { rm -f "$gn"; exit 1; }
deps=cutefish-framework/third_party/pdfium-deps
found=$(cd "$deps" && find . -type f ! -name .revision -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | cut -d' ' -f1)
check_sum 'pdfium-deps' "$found" "$PDFIUM_DEPS_SHA256" || { rm -f "$deps/.revision"; exit 1; }

# download_on <address> <file>: carries on with a file that was stopped halfway
download_on() {
    local result=0
    curl -fsSL --connect-timeout 30 --speed-limit 1000 --speed-time 60 --continue-at - -o "$2" "$1" || result=$?
    # 22, 33: the server does not know this part of the file; begin again
    (( result != 22 && result != 33 )) || rm -f "$2"
    return "$result"
}

# signed_archive <file> <address> <sha256> <public key> <unpacked folder>
signed_archive() {
    local file=$1 url=$2 sum=$3 key=$4 folder=$5
    progress "downloading '$file' and checking its signature"
    if [[ ! -f $file || $(sha256sum "$file" | cut -d' ' -f1) != "$sum" ]]; then
        three_times download_on "$url/$file" "$file.partial"
        mv "$file.partial" "$file"
    fi
    three_times curl -fsSL --connect-timeout 30 --max-time 60 -o "$file.minisig" "$url/$file.minisig"
    if ! minisign -V -m "$file" -P "$key" || [[ $(sha256sum "$file" | cut -d' ' -f1) != "$sum" ]]; then
        progress "WRONG SIGNATURE OR CHECKSUM of '$file'; deleted, nothing was built with it"
        rm -f "$file"
        exit 1
    fi
    if [[ ! -e $folder/.unpacked ]]; then
        rm -rf "$folder"
        tar --no-same-owner -xf "$file"
        touch "$folder/.unpacked"
    fi
}
mkdir -p ghostty-vt
cd ghostty-vt
signed_archive "zig-x86_64-linux-$ZIG_VERSION.tar.xz" "https://ziglang.org/download/$ZIG_VERSION" \
    "$ZIG_SHA256" "$ZIG_PUBLIC_KEY" "zig-x86_64-linux-$ZIG_VERSION"
ghostty_url="https://release.files.ghostty.org/libghostty-vt/$GHOSTTY_VERSION"
signed_archive "libghostty-vt-$GHOSTTY_VERSION.tar.gz" "$ghostty_url" \
    "$GHOSTTY_SHA256" "$GHOSTTY_PUBLIC_KEY" "libghostty-vt-$GHOSTTY_VERSION"
signed_archive "libghostty-vt-$GHOSTTY_VERSION-deps.tar.gz" "$ghostty_url" \
    "$GHOSTTY_DEPS_SHA256" "$GHOSTTY_PUBLIC_KEY" "libghostty-vt-$GHOSTTY_VERSION-deps"
progress "all sources are there"
EOF
}

# Runs in the container without network access. Every finished component leaves
# its installed files in 'stage' and a stamp that names all that went into it,
# so a second run builds only what is missing or came after a change.
write_build_step() {
    cat <<'EOF'
#!/bin/bash
set -Eeuo pipefail
export HOME=/work/home ZIG_GLOBAL_CACHE_DIR=/work/zig-cache
mkdir -p "$HOME" /work/build /work/stage /work/stamps /work/logs
progress() { printf '%s\n' "$*" | tee -a /work/progress; }
total=$(( $(wc -l < /work/components.txt) + 1 )) count=0
key=$BUILD_KEY_START

# next_key <text...>: a key made from the one before and everything named here
next_key() { key=$(printf '%s\n' "$key" "$@" | sha256sum | cut -c1-32); }

# put_in_place <name>: into the container's own '/usr', for the components after it.
# Not 'cp -a': access lists of the build folder's drive can be invalid in here.
put_in_place() {
    cp -rd "/work/stage/$1/." /
    ldconfig
}

# is_done <name>: true when this very thing was finished before; it is then put in place
is_done() {
    count=$((count + 1))
    if [[ $(cat "/work/stamps/$1" 2>/dev/null) == "$key" ]]; then
        progress "component $count of $total: '$1' is already built"
        put_in_place "$1"
        return 0
    fi
    rm -f "/work/stamps/$1"
    # An unfinished build of the same thing is carried on; of another one it is not.
    [[ $(cat "/work/build/$1.key" 2>/dev/null) == "$key" ]] || rm -rf "/work/build/$1"
    rm -rf "/work/stage/$1"
    mkdir -p "/work/build/$1" "/work/stage/$1"
    printf '%s\n' "$key" > "/work/build/$1.key"
    progress "building component $count of $total: '$1'"
    return 1
}

finish() {
    put_in_place "$1"
    printf '%s\n' "$key" > "/work/stamps/$1.partial"
    mv "/work/stamps/$1.partial" "/work/stamps/$1"
}

next_key ghostty-vt "$GHOSTTY_VERSION" "$ZIG_VERSION"
if ! is_done ghostty-vt; then
    built=/work/build/ghostty-vt/installed usr=/work/stage/ghostty-vt/usr
    (
        cd "/sources/ghostty-vt/libghostty-vt-$GHOSTTY_VERSION"
        DESTDIR=$built "../zig-x86_64-linux-$ZIG_VERSION/zig" build --prefix /usr \
            --prefix-lib-dir lib/cutefish-ghostty-vt --prefix-include-dir include/cutefish-ghostty-vt \
            --system "../libghostty-vt-$GHOSTTY_VERSION-deps" -Doptimize=ReleaseFast -Dcpu=baseline
    )
    install -Dm644 -t "$usr/lib/cutefish-ghostty-vt" "$built/usr/lib/cutefish-ghostty-vt/libghostty-vt.a"
    mkdir -p "$usr/include" "$usr/share/pkgconfig"
    cp -R "$built/usr/include/cutefish-ghostty-vt" "$usr/include/"
    cat > "$usr/share/pkgconfig/cutefish-ghostty-vt.pc" <<'PC'
libdir=/usr/lib/cutefish-ghostty-vt
includedir=/usr/include/cutefish-ghostty-vt

Name: cutefish-ghostty-vt
Description: libghostty-vt, static, for building Cutefish
Version: 1.0.1
Cflags: -I${includedir} -DGHOSTTY_STATIC
Libs: -L${libdir} -lghostty-vt -lm
PC
    finish ghostty-vt
fi

while read -r name commit _; do
    [[ $(git -C "/sources/$name" rev-parse HEAD) == "$commit" ]] || { echo "'$name' is not at '$commit'"; exit 1; }
    git -C "/sources/$name" diff --quiet HEAD || { echo "the source of '$name' was changed"; exit 1; }
    next_key "$name" "$commit"
    is_done "$name" && continue
    log="/work/logs/$name.log"
    : > "$log"
    ln -sfn "$name.log" /work/logs/current.log
    if ! {
        cmake -G Ninja -S "/sources/$name" -B "/work/build/$name" -DCMAKE_INSTALL_PREFIX=/usr \
            -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF &&
        cmake --build "/work/build/$name" --parallel "$JOBS" &&
        DESTDIR="/work/stage/$name" cmake --install "/work/build/$name"
    } > "$log" 2>&1 </dev/null; then
        echo "building '$name' failed; from its log 'logs/$name.log':"
        grep -nE 'error:|Error|not found|No package|Killed' "$log" | head -n 12 || true
        tail -n 12 "$log"
        exit 1
    fi
    finish "$name"
done < /work/components.txt
printf '%s\n' "$key" > /work/build-key
progress "all components are built"
EOF
}

# Runs in the container without network access: packs 'stage' into RPM packages.
write_package_step() {
    cat <<'EOF'
#!/bin/bash
set -Eeuo pipefail
export HOME=/work/home
progress() { printf '%s\n' "$*" | tee -a /work/progress; }
progress "making the packages"
tree=/work/tree
rm -rf "$tree" /work/rpms.new
mkdir -p "$tree/desktop" "$tree/apps" /work/rpms.new

while read -r name _ package; do cp -rd "/work/stage/$name/." "$tree/$package/"; done < /work/components.txt

# Fedora's part of the session, and the checks that run around it
install -Dm755 /recipes/cutefish-local-session "$tree/desktop/usr/bin/cutefish-local-session"
install -Dm755 /recipes/cutefish-local-home-files "$tree/desktop/usr/libexec/cutefish-local-home-files"
install -Dm644 /recipes/cutefish-local-session.target "$tree/desktop/usr/lib/systemd/user/cutefish-local-session.target"
install -Dm644 /recipes/50-cutefish-noto-mono.conf "$tree/desktop/etc/fonts/conf.d/50-cutefish-noto-mono.conf"
session="$tree/desktop/usr/share/wayland-sessions/cutefish-wayland.desktop"
sed -i 's|^Exec=.*|Exec=/usr/bin/cutefish-local-session|' "$session"
grep -q '^Exec=/usr/bin/cutefish-local-session$' "$session"

for package in desktop apps; do
    cd "$tree/$package"
    # Out: files for building only, a font rule that would change the sans-serif
    # font of every account and desktop, and a D-Bus service file that would
    # answer for the file manager in other desktops.
    rm -rf usr/include usr/lib64/cmake usr/lib/cmake usr/share/pkgconfig usr/lib64/pkgconfig
    find . \( -name '*.a' -o -name '56-cutefish-sans.conf' -o -name 'org.cutefish.FileManager1.service' \) -delete
    chmod -R u=rwX,go=rX,-s .
    {
        # Of the folders, the package owns only Cutefish's own.
        find . -mindepth 1 -type d \( -iname '*cutefish*' -o -ipath '*cutefish*/*' -o -name 'xdg-document-portal.service.d' \) -printf '%%dir "/%P"\n'
        find . \( -type f -o -type l \) -path './etc/*' -printf '%%config "/%P"\n'
        find . \( -type f -o -type l \) ! -path './etc/*' -printf '"/%P"\n'
    } > "/work/$package.files"
done
mkdir -p "$tree/desktop/Applications" "$tree/desktop/Volumes"
printf '%%attr(2775,root,wheel) %%dir /Applications\n%%attr(1777,root,root) %%dir /Volumes\n' >> /work/desktop.files

cat > /work/cutefish-local.spec <<SPEC
%global debug_package %{nil}
%global _build_id_links none
%global __brp_mangle_shebangs %{nil}
Name:       cutefish-local
Version:    $PACKAGE_VERSION
Release:    $PACKAGE_RELEASE%{?dist}
Summary:    Cutefish desktop, built locally from source
License:    BSD-3-Clause AND GPL-3.0-or-later
URL:        https://github.com/cutefishos
Requires:   $RUNTIME_PACKAGES
Recommends: $RECOMMENDED_PACKAGES
%description
The Cutefish desktop for the "Cutefish (Wayland)" session, without its login screen.
%package apps
Summary:    Cutefish applications, built locally from source
Requires:   %{name} = %{version}-%{release}
Recommends: $RECOMMENDED_FOR_APPS
%description apps
Text editor, video player, calendar, calculator, clock, disk utility, preview and system monitor.
%install
cp -rd $tree/desktop/. $tree/apps/. %{buildroot}/
chmod -R u=rwX,go=rX,-s %{buildroot}
%files -f /work/desktop.files
%defattr(-,root,root,0755)
%files apps -f /work/apps.files
%defattr(-,root,root,0755)
SPEC
rpmbuild -bb --define '_topdir /work/rpmbuild' --define '_rpmdir /work/rpms.new' \
    --define '_rpmfilename %%{NAME}-%%{VERSION}-%%{RELEASE}.%%{ARCH}.rpm' /work/cutefish-local.spec
rm -rf /work/rpmbuild "$tree"
cp /work/build-key /work/rpms.new/build-key
rm -rf /work/rpms
mv /work/rpms.new /work/rpms
progress "the packages are ready"
EOF
}

# The program that the login screen starts.
write_session_wrapper() {
    cat <<'EOF'
#!/bin/sh
# Starts Cutefish on Fedora, with what Cutefish does not do itself:
# - graphical-session.target runs while the session does. Fedora's desktop portal,
#   and other services of the user, start only with it.
# - A KWallet that the login unlocked learns of the session before the first
#   applications ask for a password. Only for users who have a wallet.
# - Cutefish's look, which it writes into settings that other desktops read too,
#   is taken out again after the session, or before the next one after a crash.
# Not every login screen keeps what a session prints: 'journalctl -t cutefish-local'
home_files() { /usr/libexec/cutefish-local-home-files "$1" 2>&1 | systemd-cat -t cutefish-local; }
socket="$XDG_RUNTIME_DIR/cutefish-0"
# A socket that a crashed session left would look like a compositor that is ready.
[ -S "$socket" ] && ! pgrep -u "$(id -u)" -x cutefish-compos >/dev/null && rm -f "$socket"
pgrep -u "$(id -u)" -x cutefish-compos >/dev/null || home_files begin

has_wallet() {
    for wallet in "${XDG_DATA_HOME:-$HOME/.local/share}"/kwalletd/*.kwl; do [ -e "$wallet" ] && return 0; done
    return 1
}
(
    tries=0
    until [ -S "$socket" ]; do
        tries=$((tries + 1))
        [ "$tries" -gt 300 ] && { echo "cutefish-local-session: no compositor socket '$socket' after 15 s" >&2; exit 1; }
        sleep 0.05
    done
    export WAYLAND_DISPLAY=cutefish-0 XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Cutefish
    unset DISPLAY XAUTHORITY
    [ -n "$PAM_KWALLET5_LOGIN" ] && [ -x /usr/libexec/pam_kwallet_init ] && has_wallet && /usr/libexec/pam_kwallet_init
    systemctl --user start cutefish-local-session.target
) &
starter=$!
/usr/bin/cutefish-wayland-session "$@" &
session=$!
trap 'kill -TERM "$session" 2>/dev/null' TERM INT HUP
while kill -0 "$session" 2>/dev/null; do wait "$session"; status=$?; done
kill "$starter" 2>/dev/null
# The service that writes the look can take a moment longer to end.
tries=0
while pgrep -u "$(id -u)" -x cutefish-servic >/dev/null && [ "$tries" -lt 50 ]; do tries=$((tries + 1)); sleep 0.1; done
home_files end
systemctl --user stop cutefish-local-session.target graphical-session.target
exit "${status:-0}"
EOF
}

write_session_target() {
    cat <<'EOF'
[Unit]
Description=Cutefish session
BindsTo=graphical-session.target
Wants=graphical-session-pre.target
After=graphical-session-pre.target
EOF
}

# Cutefish asks for the font 'Noto Mono', which Fedora has as 'Noto Sans Mono'.
write_font_alias() {
    cat <<'EOF'
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
    <match target="pattern">
        <test name="family"><string>Noto Mono</string></test>
        <edit name="family" mode="assign" binding="strong"><string>Noto Sans Mono</string></edit>
    </match>
</fontconfig>
EOF
}

# Takes Cutefish's look out of the settings that it shares with other desktops.
# Installed with the packages, and used from here by 'uninstall' and 'status'.
write_home_files_tool() {
    cat <<'EOF'
#!/usr/bin/python3 -I
"""Usage: cutefish-local-home-files begin|end|count

Cutefish writes its look into four files that other desktops and applications
read too. This program takes it out again. It knows these four files only, and
changes one only where the text in it is Cutefish's own:
  gtk-3.0/gtk.css, gtk-4.0/gtk.css   Cutefish adds one line, which is removed
  fontconfig/conf.d/99-cutefish.conf Cutefish's own file, which is deleted
  gtk-3.0/settings.ini               Cutefish replaces it; the older one comes back
A file with any other text in it is the user's, and stays as it is.

  begin  before a session: do what 'end' does, in case the last session ended in
         a crash, then keep a dated copy of each file
  end    after a session, and at the removal of Cutefish
  count  print how many files 'end' would change
"""
import hashlib
import os
import re
import sys
import tempfile
import time

HOME = os.path.expanduser("~")
# Cutefish does not look at XDG_CONFIG_HOME.
CONFIG = HOME + "/.config"
STATE = (os.environ.get("XDG_STATE_HOME") or HOME + "/.local/state") + "/cutefish-local"
COPIES = STATE + "/copies"
# What gtk-3.0/settings.ini was before the session: the name of its copy, 'none'
# when there was no file, or 'unknown' when the copy failed.
RECORD = STATE + "/settings-before"
COPIES_KEPT = 5

SETTINGS = "gtk-3.0/settings.ini"
STYLES = ("gtk-3.0/gtk.css", "gtk-4.0/gtk.css")
FONTS = "fontconfig/conf.d/99-cutefish.conf"

SETTINGS_KEYS = {
    b"gtk-font-name", b"gtk-xft-antialias", b"gtk-xft-hinting", b"gtk-xft-hintstyle",
    b"gtk-xft-rgba", b"gtk-application-prefer-dark-theme", b"gtk-icon-theme-name",
    b"gtk-cursor-theme-name", b"gtk-cursor-theme-size", b"gtk-enable-animations",
    b"gtk-theme-name", b"gtk-decoration-layout",
}
# Cutefish fills its choices into these lines (from 0) of a fixed text, which has
# this checksum without them.
FONTS_LINES = (8, 16, 24, 25, 82, 87, 92, 97)
FONTS_SHA256 = "7b058b7caceec728a6ef97be96bd53c1a821832c629133689f818d1326372a72"


def say(text):
    print("    " + text)


def full(name):
    return CONFIG + "/" + name


def read(path):
    """The content; None when there is no such file. Other errors are the caller's."""
    try:
        with open(path, "rb") as file:
            return file.read()
    except (FileNotFoundError, NotADirectoryError):
        return None


def write(path, content, like=None):
    """Replaces the file as a whole. A link stays: the file it leads to is replaced."""
    path = os.path.realpath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".cutefish-local-", dir=os.path.dirname(path))
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
            if os.path.exists(path):
                os.fchmod(file.fileno(), os.stat(path).st_mode & 0o7777)
            elif like:
                os.fchmod(file.fileno(), os.stat(like).st_mode & 0o7777)
            file.flush()
            os.fsync(file.fileno())
        if like:
            os.utime(temporary, ns=(os.stat(like).st_atime_ns, os.stat(like).st_mtime_ns))
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise
    sync_folder(os.path.dirname(path))


def sync_folder(folder):
    handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def style_line(name):
    folder = name.split("/")[0]
    return b'@import url("file:///usr/share/cutefish-services/gtk/%s.css");' % folder.encode()


def is_cutefishs(name, content):
    """Whether Cutefish's own text is in the file: a line in the styles, all of the others."""
    if content is None:
        return False
    lines = content.split(b"\n")
    if name in STYLES:
        return style_line(name) in lines
    if name == FONTS:
        for number in FONTS_LINES:
            if number >= len(lines):
                return False
            lines[number] = re.sub(rb">[^<>]*<", b"><", lines[number])
        return hashlib.sha256(b"\n".join(lines)).hexdigest() == FONTS_SHA256
    lines = [line for line in lines if line.strip()]
    keys = [line.partition(b"=")[0] for line in lines[1:]]
    return (lines[:1] == [b"[Settings]"] and len(keys) == len(SETTINGS_KEYS) and set(keys) == SETTINGS_KEYS
            and any(line.replace(b'"', b"") == b"gtk-decoration-layout=close,minimize,maximize:" for line in lines))


def copies_of(name):
    """The names of the copies of a file, the oldest first."""
    prefix = name.replace("/", "_") + "."
    try:
        return sorted(copy for copy in os.listdir(COPIES) if copy.startswith(prefix))
    except FileNotFoundError:
        return []


def keep_copy(name, content):
    """Keeps a dated copy, unless the newest one is the same; returns its name."""
    older = copies_of(name)
    if older and read(COPIES + "/" + older[-1]) == content:
        return older[-1]
    stamp = time.strftime("%Y-%m-%d_%H%M%S") + "-%09d" % (time.time_ns() % 10**9)
    copy = name.replace("/", "_") + "." + stamp
    write(COPIES + "/" + copy, content, like=full(name))
    if read(COPIES + "/" + copy) != content:
        raise OSError("the copy '%s/%s' is not the same as the file" % (COPIES, copy))
    for old in older[:-(COPIES_KEPT - 1)]:
        os.unlink(COPIES + "/" + old)
    return copy


def take_out_settings(content):
    record = read(RECORD)
    record = record.decode().strip() if record else "unknown"
    path = full(SETTINGS)
    before = None
    if record not in ("none", "unknown"):
        before = read(COPIES + "/" + record)
    if not is_cutefishs(SETTINGS, content):
        if content is None and before is not None:
            say("is gone since the session began: '%s' (the older one: '%s/%s')" % (path, COPIES, record))
        elif before not in (None, content):
            say("stays, it was changed since the session began: '%s' (the older one: '%s/%s')" % (path, COPIES, record))
    elif before is not None:
        write(path, before, like=COPIES + "/" + record)
        say("put back as it was before Cutefish: '%s'" % path)
    elif record == "none":
        os.unlink(os.path.realpath(path))
        say("taken away, there was none before Cutefish: '%s'" % path)
    else:
        say("stays as Cutefish wrote it, since there is no copy of the older one: '%s'" % path)
    if os.path.exists(RECORD):
        os.unlink(RECORD)


def take_out(name, content):
    path = full(name)
    if name == SETTINGS:
        take_out_settings(content)
    elif not is_cutefishs(name, content):
        if name == FONTS and content is not None:
            say("stays, its text is not the one Cutefish writes: '%s'" % path)
    elif name == FONTS:
        os.unlink(os.path.realpath(path))
        say("taken away: '%s'" % path)
    else:
        rest = b"\n".join(line for line in content.split(b"\n") if line != style_line(name))
        if rest.strip() or os.path.islink(path):
            write(path, rest)
            say("Cutefish's line taken out: '%s'" % path)
        else:
            os.unlink(path)
            say("taken away, nothing else was in it: '%s'" % path)


def each_file(action):
    """One file that cannot be read or written does not keep the others from their turn."""
    good = True
    for name in (SETTINGS, *STYLES, FONTS):
        try:
            action(name, read(full(name)))
        except (OSError, ValueError) as error:
            print("    stays as it is, because of an error: '%s': %s" % (full(name), error), file=sys.stderr)
            good = False
    return good


def keep(name, content):
    if is_cutefishs(name, content):
        return
    record = "unknown"
    try:
        record = "none" if content is None else keep_copy(name, content)
    finally:
        if name == SETTINGS:
            write(RECORD, record.encode() + b"\n")


def main():
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    os.umask(0o077)
    if command == "count":
        found = []
        each_file(lambda name, content: is_cutefishs(name, content) and found.append(name))
        print(len(found))
        return 0
    if command not in ("begin", "end"):
        print(__doc__)
        return 2
    good = each_file(take_out)
    if command == "begin":
        good = each_file(keep) and good
    return 0 if good else 1


sys.exit(main())

# End of File #
EOF
}

# ---------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------

lock_build_folder() {
    $lock_held && return 0
    mkdir -p "$build_dir" "$work_dir/logs" "$source_dir" "$build_dir/recipes" 2>/dev/null ||
        fail "cannot make folders in '$build_dir'; name another folder with '--build-dir'"
    : >> "$build_dir/.made-by-cutefish-build"
    exec 9>"$build_dir/lock"
    flock --nonblock 9 || fail "another run of this script is working in '$build_dir'; wait until it has ended, or name another folder with '--build-dir'"
    lock_held=true
    local probe="$build_dir/link-probe"
    rm -f "$probe"
    ln -s target "$probe" 2>/dev/null || fail "the filesystem of '$build_dir' has no symbolic links, which the build needs; name another folder with '--build-dir'"
    rm -f "$probe"
}

# The commits of this script, as lines of '<repository> <commit> <package>'
pinned_commits() {
    local line name commit package
    for line in "${components[@]}"; do
        read -r name commit package <<< "$line"
        printf '%s %s %s\n' "$name" "$commit" "$package"
    done
}

# With --newest: look up the commits once, and keep them until they are packed,
# so that a build that was stopped carries on with the same ones.
choose_commits() {
    local list="$build_dir/newest-commits.txt" line name package commit count=0
    if $newest; then
        if [[ ! -s $list ]]; then
            note "asking '$repo_base_url' for the newest commit of ${#components[@]} repositories ..."
            : > "$list.partial"
            for line in "${components[@]}"; do
                read -r name _ package <<< "$line"
                count=$((count + 1))
                commit=$(timeout 60 podman run --rm "$(image_name)" git ls-remote "$repo_base_url/$name" HEAD </dev/null 2>/dev/null 9>&- | cut -f1) || true
                [[ $commit =~ ^[0-9a-f]{40}$ ]] || fail "got no answer for '$name' ($count of ${#components[@]}); run the same command again"
                printf '%s %s %s\n' "$name" "$commit" "$package" >> "$list.partial"
            done
            mv "$list.partial" "$list"
        else
            note "using the newest commits as they were looked up on $(date -r "$list" '+%Y-%m-%d %H:%M'), for the build that is not finished"
        fi
        cp "$list" "$work_dir/components.txt"
    else
        pinned_commits > "$work_dir/components.txt"
    fi
}

# start_container <title> <log name> <network: true|false> <step file> [podman option...]
start_container() {
    local title=$1 log=$2 network=$3 step=$4; shift 4
    local options=(run --rm --init --name "$container_name" --pull never
        --volume "$work_dir:/work:z" --volume "$source_dir:/sources:z" --volume "$build_dir/recipes:/recipes:ro,z")
    $network || options+=(--network none)
    # One that an earlier run left behind, after a power cut or a kill
    podman_unlocked rm --force --time 5 "$container_name" >/dev/null 2>&1 || true
    container_started=true
    run_long "$title" "$work_dir/logs/$log" podman "${options[@]}" "$@" "$(image_name)" bash "/recipes/$step"
}

make_build_image() {
    if image_is_ready; then
        note "the build container is already there: '$(image_name)'"
        return 0
    fi
    say "Step 1 of 4: the build container (a few minutes, about 700 MB to download)"
    local base="registry.fedoraproject.org/fedora:$release"
    run_long "downloading '$base'" "$work_dir/logs/base-image.log" podman pull "$base"
    podman_unlocked rm --force --time 5 "$container_name" >/dev/null 2>&1 || true
    container_started=true
    # Not '--rm': the container with the packages in it becomes the image. What dnf
    # downloads is kept outside of it, so that a second try need not download it again.
    mkdir -p "$work_dir/dnf-cache"
    run_long "installing ${#build_packages[@]} build packages in the container" "$work_dir/logs/build-packages.log" \
        podman run --init --name "$container_name" --volume "$work_dir/dnf-cache:/var/cache/libdnf5:z" "$base" \
        dnf -y --setopt=install_weak_deps=False --setopt=keepcache=True install "${build_packages[@]}"
    podman_unlocked commit --quiet --change "LABEL cutefish.packages=$(package_list_key)" "$container_name" "$(image_name)" >/dev/null
    podman_unlocked rm --force "$container_name" >/dev/null
    rm -rf -- "${work_dir:?}/dnf-cache"
}

packages_are_ready() {
    [[ -s $work_dir/rpms/build-key && -s $work_dir/build-key ]] || return 1
    cmp -s "$work_dir/rpms/build-key" "$work_dir/build-key" || return 1
    compgen -G "$work_dir/rpms/$desktop_package-1*.rpm" >/dev/null && compgen -G "$work_dir/rpms/$apps_package-1*.rpm" >/dev/null
}

# packages_origin: which commits the finished packages were made from: 'newest', by
# '--newest'; 'same', the ones of this script; 'other'; or 'unknown', by a script that
# did not write them down yet, or that was stopped right before it did. Not read from
# "$work_dir/components.txt": a build that was stopped leaves its new list there, beside
# the old packages.
packages_origin() {
    if [[ -s $work_dir/rpms/newest-commits.txt ]]; then
        printf 'newest'
    elif [[ ! -s $work_dir/rpms/components.txt ]]; then
        printf 'unknown'
    elif cmp -s "$work_dir/rpms/components.txt" <(pinned_commits); then
        printf 'same'
    else
        printf 'other'
    fi
}

run_build() {
    local started=$SECONDS image_id fetch_key jobs memory_mib version
    say "Building Cutefish for Fedora $release"
    if $newest; then
        warn "'--newest': these commits were not tried. They may not build, or build and not work. Two checksums, of the tool 'gn' and of PDFium's files, are then only compared and shown, since newer commits can name newer files. The signatures of Zig and libghostty-vt are checked all the same. Without the option, the ones of $pinned_date are built."
        ask "Build the newest commits?" true || fail "stopped; nothing was changed"
    fi
    if ! command -v podman >/dev/null 2>&1; then
        ask "The build runs in a container, and 'podman' is not installed. Install it with 'sudo dnf install podman'?" true ||
            fail "stopped: 'podman' is needed for the build; nothing was changed"
        need_sudo "'dnf install podman'"
        local dnf_yes=()
        $assume_yes && dnf_yes=(--assumeyes)
        sudo dnf install "${dnf_yes[@]}" podman
        check_podman
    fi
    lock_build_folder
    trap stop_running_build INT TERM HUP

    write_fetch_step > "$build_dir/recipes/fetch.sh"
    write_build_step > "$build_dir/recipes/build.sh"
    write_package_step > "$build_dir/recipes/package.sh"
    write_session_wrapper > "$build_dir/recipes/cutefish-local-session"
    write_session_target > "$build_dir/recipes/cutefish-local-session.target"
    write_font_alias > "$build_dir/recipes/50-cutefish-noto-mono.conf"
    write_home_files_tool > "$build_dir/recipes/cutefish-local-home-files"

    make_build_image
    image_id=$(podman_unlocked image inspect --format '{{.Id}}' "$(image_name)")
    choose_commits

    fetch_key=$( { cat "$work_dir/components.txt"; printf '%s\n' "$zig_sha256" "$ghostty_sha256" "$ghostty_deps_sha256" "$gn_sha256" "$pdfium_deps_sha256"; } | sha256sum | cut -c1-32)
    if [[ $(cat "$source_dir/.fetched" 2>/dev/null) == "$fetch_key" ]]; then
        note "the sources are already there: '$source_dir'"
    else
        say "Step 2 of 4: the sources (a few minutes, about 1 GB)"
        rm -f "$source_dir/.fetched"
        start_container 'downloading the sources' fetch.log true fetch.sh \
            --env "REPO_BASE_URL=$repo_base_url" --env "NEWEST=$newest" \
            --env "GN_SHA256=$gn_sha256" --env "PDFIUM_DEPS_SHA256=$pdfium_deps_sha256" \
            --env "ZIG_VERSION=$zig_version" --env "ZIG_SHA256=$zig_sha256" --env "ZIG_PUBLIC_KEY=$zig_public_key" \
            --env "GHOSTTY_VERSION=$ghostty_version" --env "GHOSTTY_SHA256=$ghostty_sha256" \
            --env "GHOSTTY_DEPS_SHA256=$ghostty_deps_sha256" --env "GHOSTTY_PUBLIC_KEY=$ghostty_public_key"
        printf '%s\n' "$fetch_key" > "$source_dir/.fetched"
    fi

    # The heaviest files need about 1 GiB each to compile.
    memory_mib=$(awk '/^MemTotal:/ {print int($2 / 1024)}' /proc/meminfo)
    jobs=$(( memory_mib / 1024 ))
    (( jobs > $(nproc) )) && jobs=$(nproc)
    (( jobs >= 1 )) || jobs=1
    say "Step 3 of 4: the build, without network, $jobs compiler(s) at a time (25 minutes to over an hour)"
    build_key="recipe $build_recipe image $image_id"
    start_container 'building' build.log false build.sh --env "BUILD_KEY_START=$build_key" --env "JOBS=$jobs" \
        --env "ZIG_VERSION=$zig_version" --env "GHOSTTY_VERSION=$ghostty_version"

    say "Step 4 of 4: the packages"
    # The release number is the time, so that a later build always counts as newer.
    version="1.0~git${pinned_date//-/}"
    $newest && version="1.0~git$(date -r "$build_dir/newest-commits.txt" +%Y%m%d)"
    if packages_are_ready && [[ $(cat "$work_dir/rpms/recipes-key" 2>/dev/null) == "$(recipes_key)" ]]; then
        note "the packages are already made"
    else
        start_container 'making the packages' package.log false package.sh \
            --env "PACKAGE_VERSION=$version" --env "PACKAGE_RELEASE=$(date +%Y%m%d%H%M%S)" \
            --env "RUNTIME_PACKAGES=${runtime_packages[*]}" --env "RECOMMENDED_PACKAGES=${recommended_packages[*]}" \
            --env "RECOMMENDED_FOR_APPS=${recommended_for_apps[*]}"
        recipes_key > "$work_dir/rpms/recipes-key"
    fi
    if $newest; then
        mv -f "$build_dir/newest-commits.txt" "$work_dir/rpms/newest-commits.txt"
    else
        rm -f "$work_dir/rpms/newest-commits.txt"
    fi
    cp "$work_dir/components.txt" "$work_dir/rpms/components.txt"
    check_packages false
    trap - INT TERM HUP
    say "The build is finished, after $(minutes_since "$started")"
    note "packages, in '$work_dir/rpms/':"
    find "$work_dir/rpms" -name '*.rpm' -printf '    %f (%k KiB)\n' | LC_ALL=C sort
}

recipes_key() {
    { cat "$build_dir/recipes/package.sh" "$build_dir/recipes/"*cutefish*; printf '%s\n' "${runtime_packages[@]}" "${recommended_packages[@]}" "${recommended_for_apps[@]}"; } | sha256sum | cut -c1-32
}

package_files() {
    local file
    for file in "$work_dir/rpms/$desktop_package"-1*.rpm "$work_dir/rpms/$apps_package"-1*.rpm; do printf '%s\n' "$file"; done
}

# The rules of the lock screen's two PAM files as they were tried
tried_pam_rules() {
    case $1 in
        cutefish-auth) printf '%s\n' 'auth requisite pam_nologin.so' 'auth include system-auth' 'account include system-auth' ;;
        cutefish-auth-fingerprint) printf '%s\n' 'auth required pam_fprintd.so max-tries=1 timeout=20' 'account include system-auth' ;;
    esac
}

# A wrong PAM file would lock the user out of a locked screen, or let others in.
# So both files have to have the rules that were tried, or the user is asked, and
# every file and module they name has to be on this system.
# check_packages <true: ask about other rules | false: only show them>
check_packages() {
    local asking=$1 entry file rules name packages=() other=false
    mapfile -t packages < <(package_files)
    for entry in "${packages[@]}"; do [[ -s $entry ]] || fail "the package '$entry' is missing or empty; run '$script_name build'"; done
    for file in cutefish-auth cutefish-auth-fingerprint; do
        rules=$(rpm2archive --nocompression - < "${packages[0]}" 2>/dev/null | tar -xO "./etc/pam.d/$file" 2>/dev/null |
            sed -e 's/#.*//' -e 's/[[:space:]]\{1,\}/ /g' -e 's/^ //' -e 's/ $//' -e '/^$/d') || true
        [[ -n $rules ]] || fail "the package '${packages[0]}' has no rules for the lock screen in '/etc/pam.d/$file'; it is not installed"
        while IFS= read -r name; do
            case $name in
                /*) [[ -e $name ]] ;;
                *.so) [[ -e /usr/lib64/security/$name ]] ;;
                *) [[ -n $name && -e /etc/pam.d/$name ]] ;;
            esac && continue
            if [[ $file == cutefish-auth-fingerprint ]]; then
                note "the lock screen will not take fingerprints: this system does not have '$name'. The password works."
            else
                fail "the lock screen's PAM file names '$name', which this system does not have; with it, no password would unlock the screen. The package is not installed."
            fi
        done < <(sed -E -e 's/^@include +//;t' -e 's/^-?[a-z]+ +(\[[^]]*\]|[^ ]+) +//' -e 's/ .*//' <<< "$rules")
        [[ $rules == "$(tried_pam_rules "$file")" ]] && continue
        other=true
        warn "the lock screen's rules in '/etc/pam.d/$file' are not the ones that were tried. With wrong rules, no password unlocks the screen, or anyone can unlock it:"
        while IFS= read -r name; do printf '    | %s\n' "$name" >&2; done <<< "$rules"
    done
    if ! $other; then
        check_line 'lock screen' "its PAM files are the ones that were tried, and fit this system"
    elif $asking; then
        ask "Install with these rules for the lock screen?" false || fail "stopped; nothing was installed"
    fi
}

# ---------------------------------------------------------------------------
# backup and restore
# ---------------------------------------------------------------------------

# The backup is for the way back from Cutefish: the settings of the desktop, the
# password stores, and the logins of apps that a login to another desktop can
# damage. Everything hidden in the home folder is copied, so that an app this
# script does not know is never missed without a word. Left out is what no desktop
# touches, or a program makes or downloads again. A restore does not change what was
# left out. The caches inside app profiles, stored mail, Wine prefixes and
# the extensions of VS Code are found by 'survey', in the restore tool below.
usually_left_out=(
    # caches, the trash and the file index
    .cache '.var/app/*/cache' .local/share/Trash .local/share/baloo
    # keys that should not have a second copy
    .ssh .gnupg
    # containers, Flatpak's apps, virtual machines
    .local/share/containers .local/share/flatpak .local/share/gnome-boxes/images .local/share/libvirt/images .android/avd
    .var/app/org.gnome.Boxes/data/gnome-boxes/images
    # Bottles, games and launchers; Steam as a whole, of the others the settings and logins are copied
    .local/share/bottles .var/app/com.usebottles.bottles/data/bottles
    .steam .local/share/Steam .var/app/com.valvesoftware.Steam/{.steam,.local/share/Steam,data/Steam}
    .local/share/lutris/{runners,runtime} .var/app/net.lutris.Lutris/data/lutris/{runners,runtime}
    .config/heroic/tools .var/app/com.heroicgameslauncher.hgl/config/heroic/tools
    .local/share/PrismLauncher/{instances,libraries,assets}
    .var/app/org.prismlauncher.PrismLauncher/data/PrismLauncher/{instances,libraries,assets}
    # icons, cursors, fonts, themes and wallpapers
    .icons .themes .fonts .local/share/{icons,themes,fonts,wallpapers,backgrounds}
    # what developer tools and Ollama download again; their settings and logins are copied
    .cargo/registry .cargo/git .rustup/toolchains .rustup/downloads .npm/_cacache
    .gradle/caches .gradle/wrapper/dists .gradle/jdks .m2/repository .ollama/models
)

# What is never in a backup, as patterns for tar: what the user names, and the
# script's own files. A named path can have '*', '?', '[' and backslashes in it, so
# they are escaped. The script's notes tell what is installed now, so a restore
# leaves them as they are.
always_left_out() {
    local path
    printf '%s\n' '.cutefish-restore-*'
    for path in "${backup_excludes[@]}" "$build_dir" "$backup_dir" "${XDG_STATE_HOME:-$HOME/.local/state}/cutefish-local"; do
        path=${path#"$HOME"/}
        [[ $path == /* ]] || printf '%s\n' "$path" | sed 's/[][\\*?]/\\&/g'
    done
}

# clean_paths <option> <its array>: checks the paths, and makes them relative to the home folder
clean_paths() {
    local -n paths=$2
    local number path
    for number in "${!paths[@]}"; do
        path=${paths[number]#"$HOME"/}
        while [[ $path == *//* ]]; do path=${path//\/\//\/}; done
        while [[ $path == */./* ]]; do path=${path//\/.\//\/}; done
        while [[ $path == ./* ]]; do path=${path#./}; done
        while [[ $path == */ ]]; do path=${path%/}; done
        [[ -n $path && $path != /* && /$path/ != */../* && $path != *$'\n'* ]] ||
            fail "'$1' needs a path inside your home folder, got '${paths[number]}'"
        [[ -e $HOME/$path || -L $HOME/$path ]] ||
            fail "'$1' names '$path', which is not in your home folder; it is a path, not a pattern"
        [[ $path == .* ]] || note "'$1' names '$path', which is not hidden, so it is not in the backup anyway"
        paths[number]=$path
    done
}

check_backup_paths() {
    clean_paths '--exclude' backup_excludes
    clean_paths '--include' backup_includes
}

# shellcheck disable=SC2317,SC2329  # called by the traps
stop_running_backup() {
    trap '' INT TERM HUP
    set +e
    if [[ -z $backup_target ]]; then
        printf '\n\n*** Stopped. No backup was made, and nothing was changed.\n' >&2
        exit 130
    fi
    printf '\n\n*** Stopped. Ending the packing, and deleting the unfinished backup ...\n' >&2
    if [[ -n $job_pid ]]; then
        kill "$job_pid" 2>/dev/null
        wait "$job_pid" 2>/dev/null
    fi
    # Only the files that this run makes, by their names
    local name
    for name in home.tar.zst.partial home.tar.zst home.tar.zst.sha256 left-out.txt packages.txt messages.txt; do
        rm -f -- "${backup_target:?}/$name"
    done
    if rmdir -- "$backup_target"; then
        printf "    No backup was made; the unfinished one in '%s' was deleted. Earlier backups were not touched.\n" "$backup_target" >&2
    else
        printf "    No backup was made. The folder '%s' is not empty and stays; what is in it is not a usable backup.\n" "$backup_target" >&2
    fi
    exit 130
}

# survey_home: looks at the home folder, and puts what the tool prints into 'survey'
survey_home() {
    local path options=()
    while IFS= read -r path; do options+=(--own "$path"); done < <(always_left_out)
    for path in "${usually_left_out[@]}"; do options+=(--usual "$path"); done
    for path in "${backup_includes[@]}"; do options+=(--include "$path"); done
    survey=$(restore_tool survey "$HOME" "${options[@]}") || exit 1
}

# wait_for_job <what>: waits for the job in 'job_pid', with a line every 30 seconds; returns its result
wait_for_job() {
    local started=$SECONDS shown=$SECONDS result=0 written
    while kill -0 "$job_pid" 2>/dev/null; do
        sleep 0.5
        if (( SECONDS - shown >= 30 )); then
            written=$(du -m --apparent-size "$backup_target"/home.tar.zst* 2>/dev/null | sort -rn | head -n 1 | cut -f1)
            note "[$(minutes_since "$started")] still $1: the packed file has $(readable_size "${written:-0}")"
            shown=$SECONDS
        fi
    done
    wait "$job_pid" || result=$?
    job_pid=''
    return "$result"
}

# Returns 1 when the user says no, or goes on without a backup in the walk-through.
run_backup() {
    local patterns=() left_paths=() parts=() elsewhere=() links=() other_links=() entries=() sessions='' survey='' line value path
    local size_mib='' unreadable=0 free target result=0 folder question
    say "Backup of the settings, password stores and logins in '$HOME'"
    note "It is for the way back, if a login to Cutefish damages the settings of your"
    note "desktop or the logins of your apps. It is not a full backup of your home folder."
    note "Not in it, and not touched by a restore: documents, caches, Thunderbird's mail,"
    note "Wine, Bottles, Steam and games, virtual machines, icons, fonts, themes, wallpapers,"
    note "VS Code's extensions, downloads of developer tools, and SSH and GnuPG keys."
    check_backup_paths
    trap stop_running_backup INT TERM HUP
    note "Adding up the size, file by file; nothing is copied yet. This can take some minutes ..."
    survey_home
    while IFS= read -r line; do
        value=${line#* }
        case ${line%% *} in
            pattern) patterns+=("$value") ;;
            path) left_paths+=("$value") ;;
            part) parts+=("$value") ;;
            size) size_mib=$value ;;
            unreadable) unreadable=$value ;;
            elsewhere) elsewhere+=("$value") ;;
            link) links+=("$value") ;;
            otherlink) other_links+=("$value") ;;
        esac
    done <<< "$survey"
    [[ $size_mib =~ ^[0-9]+$ ]] || fail "could not add up the size of '$HOME'"
    free=$(free_mib "$backup_dir")
    [[ $free =~ ^[0-9]+$ ]] || fail "cannot read how much space is free for '$backup_dir'"

    printf '\n    Size:  %s, less when packed\n' "$(readable_size "$size_mib")"
    note "Place: '$backup_dir/', with $(readable_size "$free") free"
    if (( ${#parts[@]} )); then
        note "The largest parts:"
        printf '      %s\n' "${parts[@]}"
        note "To leave one out, start again with '--exclude PATH', with a path from this list;"
        note "its settings and logins are then not in the backup."
    fi
    (( unreadable == 0 )) || note "Files or folders that you cannot read, and that will be missing: $unreadable"
    for path in "${elsewhere[@]}"; do note "On another filesystem or btrfs subvolume, and not in the backup: '$path'"; done
    $dry_run && links+=("${other_links[@]}") other_links=()
    if (( ${#links[@]} + ${#other_links[@]} )); then
        warn "these folders are links. Only the links are in the backup, not the files they lead to; if a browser or an app keeps its logins there, they are not in it:"
        (( ${#links[@]} == 0 )) || printf "      '%s'\n" "${links[@]}" >&2
        (( ${#other_links[@]} == 0 )) ||
            printf "      %d in other places, where apps don't usually keep logins; '%s backup --dry-run' names them\n" "${#other_links[@]}" "$script_name" >&2
    fi
    if $dry_run; then
        if (( ${#left_paths[@]} )); then
            note "Left out, and to be taken in with '--include' if you want:"
            printf "      '%s'\n" "${left_paths[@]}"
        fi
    else
        note "The list of all that is left out is shown by: $script_name backup --dry-run"
    fi
    if (( free < size_mib + 200 )) && [[ $command_name == walkthrough ]] && ! $dry_run; then
        trap - INT TERM HUP
        warn "there is too little space for the backup: $(readable_size $(( size_mib + 200 ))) needed, $(readable_size "$free") free. You can stop here and run '$script_name' again with '--exclude' or '--backup-dir'; the finished build is kept."
        ask "Go on without a backup?" false || fail "stopped; no backup was made, and nothing was installed"
        return 1
    fi
    (( free >= size_mib + 200 )) ||
        check_space 'the backup' "$backup_dir" $(( size_mib + 200 )) "leave a large part out with '--exclude', or name another drive with '--backup-dir'"
    if $dry_run; then
        trap - INT TERM HUP
        note "dry run: no backup is made."
        return 0
    fi
    question="Make this backup now?"
    sessions=$(desktop_sessions)
    if [[ -n $sessions ]]; then
        warn "you are logged in to a desktop. Browsers, wallets and other running programs write their files at any time, so this backup can be incomplete or have a file in the middle of a change. For a complete one: log out, press Ctrl+Alt+F3, log in there, and run '$script_name backup'."
        question="Make this backup now, although you are logged in to a desktop?"
    fi
    if ! ask "$question" true; then
        trap - INT TERM HUP
        note "no backup was made."
        return 1
    fi

    for path in "${patterns[@]}"; do entries+=("--exclude=$path"); done
    entries+=(-C "$HOME" --one-file-system --acls --xattrs)
    target="$backup_dir/$(date +%Y-%m-%d_%H%M%S)"
    (
        umask 077
        mkdir -p "$backup_dir" && mkdir "$target"
    ) || fail "cannot make the folder '$target'"
    backup_target=$target
    # Only the folder made just now. Five digits also take away a group rule that
    # it got from the folder above.
    chmod 00700 "$target"
    folder=$(stat -c '%a %u' "$target")
    [[ $folder == "700 $EUID" ]] || fail "the folder '$target' cannot be kept private (it has '$folder'): its filesystem has no permissions. Name another place with '--backup-dir'."
    note "packing into '$target'; this waits for the drive, about a minute for each 5 GB. Ctrl+C stops it ..."
    # In the background, so that a stop is answered at once
    (
        umask 077
        exec 9>&-
        printf '%s\n' "${patterns[@]}" > "$target/left-out.txt"
        rpm -qa --qf '%{NAME} %{EVR} %{ARCH}\n' | LC_ALL=C sort > "$target/packages.txt"
        cd "$HOME" || exit 3
        hidden=()
        while IFS= read -r -d '' path; do hidden+=("$path"); done < <(find . -mindepth 1 -maxdepth 1 -name '.*' -printf '%P\0')
        export LC_ALL=C
        exec tar --create --zstd --anchored --no-wildcards-match-slash "${entries[@]}" \
            --file="$target/home.tar.zst.partial" -- "${hidden[@]}" 2> "$target/messages.txt"
    ) </dev/null &
    job_pid=$!
    wait_for_job 'packing' || result=$?
    # 1: a file changed while it was read; 2: something could not be read
    if (( result <= 2 )); then
        note "reading the packed file twice more, to see that it is whole and for its checksum ..."
        tar --list --file="$target/home.tar.zst.partial" > /dev/null 2>&1 </dev/null &
        job_pid=$!
        wait_for_job 'reading it' || result=3
    fi
    if (( result > 2 )); then
        rm -f -- "$target/home.tar.zst.partial"
        fail "the backup failed, and its unfinished file was deleted; what tar said is in '$target/messages.txt'"
    fi
    mv "$target/home.tar.zst.partial" "$target/home.tar.zst" || fail "the backup in '$target' could not be finished. It is not a usable backup."
    ( cd "$target" && umask 077 && exec sha256sum home.tar.zst > home.tar.zst.sha256 ) </dev/null &
    job_pid=$!
    wait_for_job 'adding up its checksum' || fail "the checksum of '$target/home.tar.zst' could not be written. It is not a usable backup."
    trap - INT TERM HUP
    backup_target=''
    grep -v 'socket ignored' "$target/messages.txt" > "$target/problems.txt" || true
    if (( result != 0 )); then
        warn "some files changed while they were read, or could not be read; they may be missing or broken in the backup. They are named in '$target/problems.txt'; the first ones:"
        head -n 5 "$target/problems.txt" | sed 's/^/    | /' >&2
    fi
    say "The backup is '$target/'"
    note "size: $(readable_size "$(du -sm "$target" | cut -f1)"). Only you can open the folder: it holds your logins."
    note "What was left out is listed in '$target/left-out.txt'."
    note "Put it back with: $script_name restore --from '$target'"
    note "It stays until you delete it."
}

last_backup() {
    local folder last=''
    for folder in "$backup_dir"/*/; do [[ -s ${folder}home.tar.zst.sha256 ]] && last=${folder%/}; done
    printf '%s' "$last"
}

write_restore_tool() {
    cat <<'EOF'
"""survey HOME OPTIONS | plan ARCHIVE HOME LEFT_OUT | apply ARCHIVE HOME LEFT_OUT |
unfinished HOME | finish HOME | undo HOME

'survey' looks at a home folder before a backup. The others put a backup back. All of it happens in one folder, '.cutefish-restore-<date>',
in the home folder:
  new/      the unpacked backup; its parts move from here to the home folder
  before/   the parts that were in their places, moved away and kept
  between/  what a running program made in a place while it was empty
  plan.json what is to be moved; 'state' says how far it came
Every step looks at what is where, so 'finish' and 'undo' can carry on after a
stop at any point.
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

sys.stdout.reconfigure(errors="backslashreplace", line_buffering=True)
# These folders are shared by many programs. They are opened up, so that what is
# not in the backup stays where it is; everything else is exchanged as a whole.
OPENED = ("", ".config", ".local", ".local/share", ".var", ".var/app")
SHOWN = 12
# A link to a folder in one of these leads to what a package installed, not to data of the user's.
SYSTEM = ("/usr/", "/etc/", "/opt/", "/proc/", "/sys/", "/dev/", "/var/lib/", "/nix/")
# Where the settings and logins of apps lie, and what a browser or mail profile has in it
APP_FOLDERS = (".config", ".local/share", ".mozilla", ".thunderbird", ".var/app")
PROFILE_SIGNS = {"prefs.js", "profiles.ini", "logins.json", "key4.db", "Preferences", "Local State", "Cookies"}

# Folders that a program fills again by itself. The name alone proves nothing, as
# 'Cache' can be a folder of the user's: one of the files or folders that the program
# keeps beside it has to be there too. Cookies, 'Local Storage', 'IndexedDB',
# 'Service Worker/Database' and the like hold logins and data, and are never named here.
MADE_AGAIN = (
    # Chromium, Electron and Qt WebEngine, in every profile; the last two are VS Code's
    (("Preferences", "Local State", "Local Storage", "Cookies", "Network Persistent State"),
     ("Cache", "Code Cache", "GPUCache", "DawnCache", "DawnGraphiteCache", "DawnWebGPUCache", "ShaderCache",
      "GrShaderCache", "GraphiteDawnCache", "GPUPersistentCache", "Service Worker/CacheStorage",
      "CachedData", "CachedExtensionVSIXs")),
    # Firefox and Thunderbird. The mail is not made again, but no desktop touches it, and it stays in its place.
    (("prefs.js",), ("cache2", "startupCache", "shader-cache", "OfflineCache", "ImapMail", "Mail", "News")),
)


def say(text=""):
    print("    " + text if text else "")


def stop(text):
    print("\n*** ERROR: " + text, file=sys.stderr)
    sys.exit(1)


def real_folder(path):
    return os.path.isdir(path) and not os.path.islink(path)


def show_list(items):
    for item in items[:SHOWN]:
        say("  '%s'" % item)
    if len(items) > SHOWN:
        say("  and %d more" % (len(items) - SHOWN))


def read_archive(archive):
    """{path: (kind, size, whole seconds of the time or the link's target)} of all in the backup"""
    found = {}
    unpack = subprocess.Popen(["zstd", "-dcq", "--", archive], stdout=subprocess.PIPE)
    with tarfile.open(fileobj=unpack.stdout, mode="r|", errorlevel=1) as members:
        for member in members:
            path = member.name.rstrip("/")
            if path.startswith("/") or ".." in path.split("/"):
                stop("the backup has a path that leads out of the home folder: '%s'. Nothing was changed." % path)
            if member.isdir():
                found[path] = ("folder", 0, 0)
            elif member.issym():
                found[path] = ("link", 0, member.linkname)
            elif member.islnk() and member.linkname in found:
                found[path] = found[member.linkname]
            else:
                found[path] = ("file", member.size, int(member.mtime))
    if unpack.wait() != 0:
        stop("the backup '%s' cannot be read. Nothing was changed." % archive)
    return found


def look_at(path):
    """The same three values of what is there now, or None"""
    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if stat.S_ISDIR(info.st_mode):
        return ("folder", 0, 0)
    if stat.S_ISLNK(info.st_mode):
        return ("link", 0, os.readlink(path))
    return ("file", info.st_size, int(info.st_mtime))


def parts_of(found):
    """The paths that are exchanged as a whole, from the paths in the backup"""
    parts = set()
    for path in found:
        pieces, part = path.split("/"), ""
        for piece in pieces:
            part = part + "/" + piece if part else piece
            if part not in OPENED or found.get(part, ("folder",))[0] != "folder":
                parts.add(part)
                break
    return sorted(parts)


def matches(base, pattern):
    """The paths below base that a pattern of tar means: '*' and '?' stop at '/', a backslash escapes."""
    paths = [""]
    for piece in re.split(r"/", pattern):
        rule, escaped = "", False
        for letter in piece:
            if escaped:
                rule, escaped = rule + re.escape(letter), False
            elif letter == "\\":
                escaped = True
            else:
                rule += {"*": ".*", "?": "."}.get(letter) or re.escape(letter)
        rule, below = re.compile(rule + r"\Z", re.DOTALL), []
        for path in paths:
            folder = os.path.join(base, path)
            if real_folder(folder) and os.access(folder, os.R_OK | os.X_OK):
                below += [os.path.join(path, name) for name in os.listdir(folder) if rule.match(name)]
        paths = below
    return sorted(paths)


def left_out_below(base, patterns):
    """What the patterns mean below base, without what is inside of another one"""
    roots = []
    for path in sorted({path for pattern in patterns for path in matches(base, pattern)}, key=lambda path: path.split("/")):
        if not roots or not is_inside(path, roots[-1]):
            roots.append(path)
    return roots


def is_inside(path, folder):
    return path.startswith(folder + "/")


def readable_size(size):
    mib = size // 2**20 + 1
    return "%d MiB" % mib if mib < 1024 else "%.1f GiB" % (mib / 1024)


def printable(path):
    return "".join(letter if letter.isprintable() else "?" for letter in path)


def find_made_again(home, skipped, wanted):
    """(the caches, stored mail, Wine prefixes and VS Code extensions in the hidden folders, wherever they are;
    the folders on other filesystems, also btrfs subvolumes; the links to folders that are not in the backup)"""
    found, elsewhere, links = [], [], []
    device, top, count, shown = os.stat(home).st_dev, os.path.realpath(home), 0, time.monotonic()
    folders = [name for name in os.listdir(home) if name.startswith(".")]
    while folders:
        path = folders.pop()
        full = os.path.join(home, path)
        # A line break cannot be written in the list of patterns: such a folder is copied.
        if path in skipped:
            continue
        if os.path.islink(full) and os.path.isdir(full):
            target = os.path.realpath(full)
            if not target.startswith(top + "/.") and not target.startswith(SYSTEM):
                links.append(path)
        if "\n" in path or not real_folder(full):
            continue
        try:
            if os.lstat(full).st_dev != device:
                elsewhere.append(path)
                continue
            entries = {entry.name: entry for entry in os.scandir(full)}
            inside = {name: entry.is_dir(follow_symlinks=False) for name, entry in entries.items()}
        except OSError:
            continue
        count += 1
        if time.monotonic() - shown > 10:
            print("    still looking for caches: %d folders so far, now in '%s'" % (count, printable(path)), file=sys.stderr)
            shown = time.monotonic()
        folders += [path + "/" + name for name, entry in entries.items() if inside[name] or entry.is_symlink()]
        if any(path == one or is_inside(path, one) for one in wanted):
            continue
        wine = inside.get("drive_c") and ("system.reg" in inside or "user.reg" in inside)
        extensions = os.path.basename(path) == "extensions" and inside.get("extensions.json") is False
        if (wine or extensions) and path not in OPENED:
            found.append(path)
            skipped = skipped | {path + "/" + name for name in entries}
            continue
        here = set()
        for signs, names in MADE_AGAIN:
            if any(sign in inside for sign in signs):
                here.update(path + "/" + name for name in names if real_folder(full + "/" + name))
        here -= skipped.union(wanted)
        found += here
        skipped = skipped | here
    return sorted(found), sorted(elsewhere), sorted(links)


def may_hold_logins(home, path):
    """Whether a link lies where apps keep settings and logins, or leads to a profile. One at the top of the home
    folder, or right below that, always counts: it can belong to a program that is not known here."""
    if path.count("/") < 2 or any(is_inside(path, folder) for folder in APP_FOLDERS):
        return True
    try:
        return not PROFILE_SIGNS.isdisjoint(os.listdir(os.path.join(home, path)))
    except OSError:
        return True


def survey(home, options):
    """Prints, a line each: what a backup leaves out as patterns and as paths, its size in MiB, and its parts.

    Options: --own PATTERN (always left out), --usual PATTERN (left out unless included), --include PATH"""
    given = {"--own": [], "--usual": [], "--include": []}
    for option, value in zip(options[::2], options[1::2]):
        given[option].append(value)
    wanted, patterns, skipped = given["--include"], [], set()

    def refuse_inside(folders):
        for path in wanted:
            for folder in folders:
                if is_inside(path, folder):
                    stop("'--include' names '%s', which is inside of '%s'. That is left out as a whole; take it in "
                         "as a whole, or not at all. Nothing was copied." % (path, folder))

    for pattern in given["--own"]:
        meant = matches(home, pattern)
        for path in wanted:
            if path in meant:
                stop("'%s' cannot be taken in: it is left out by '--exclude', or belongs to this script. Nothing was copied." % path)
        refuse_inside(meant)
        patterns.append(pattern)
        skipped.update(meant)
    for pattern in given["--usual"]:
        meant = matches(home, pattern)
        refuse_inside(meant)
        others = [path for path in meant if not any(path == one or is_inside(path, one) for one in wanted)]
        # A pattern that also means an included path is replaced by the other paths it means.
        patterns += [pattern] if others == meant else [escape(path) for path in others if "\n" not in path]
        skipped.update(others)
    # Nothing in an included folder is left out, except what is on another filesystem.
    found, elsewhere, links = find_made_again(home, skipped, wanted)
    refuse_inside(found + elsewhere)
    # Named here, so that an empty folder in its place is not in the backup, and a restore leaves it alone.
    usual = left_out_below(home, patterns[len(given["--own"]):] + [escape(path) for path in found])
    patterns += [escape(path) for path in found + elsewhere]
    size, parts, unreadable = add_up(home, patterns)
    lines = ["pattern " + pattern for pattern in patterns]
    lines += ["path " + printable(path) for path in usual]
    lines += ["elsewhere " + printable(path) for path in elsewhere]
    lines += [("link " if may_hold_logins(home, path) else "otherlink ") + printable(path) for path in links]
    lines += ["unreadable %d" % unreadable, "size %d" % (size // 2**20 + 1)]
    largest = sorted(parts.items(), key=lambda part: -part[1])[:6]
    lines += ["part %8s  '%s'" % (readable_size(size), printable(name)) for name, size in largest if size >= 2**20]
    sys.stdout.buffer.write(os.fsencode("\n".join(lines) + "\n"))


def escape(path):
    return re.sub(r"([][\\*?])", r"\\\1", path)


def add_up(home, patterns):
    """(size, {part: size}, number of unreadable files) of a backup. tar itself counts, so that exactly the
    same files are meant, and each with the size it has in the backup, also one with holes."""
    entries = sorted(name for name in os.listdir(home) if name.startswith("."))
    if not entries:
        stop("found no settings in '%s'" % home)
    line_form = re.compile(rb"[-dlhbcps][-rwxsStT]{9}\S* \S+ +(\d+) \S+ \S+ (.+)")
    parts, part_names, files, total, shown = {}, {}, 0, 0, time.monotonic()
    with tempfile.TemporaryFile() as messages:
        command = ["tar", "--create", "-vv", "--totals", "--quoting-style=literal", "--anchored", "--no-wildcards-match-slash"]
        command += ["--exclude=" + pattern for pattern in patterns]
        command += ["-C", home, "--one-file-system", "--file=/dev/null", "--"] + entries
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=messages, env=dict(os.environ, LC_ALL="C")) as tar:
            for line in tar.stdout:
                entry = line_form.match(line)
                if not entry:
                    continue
                size, pieces = int(entry[1]), entry[2].rstrip(b"/").split(b"/", 3)
                start = b"/".join(pieces[:3])
                if start not in part_names:
                    part_names[start] = parts_of({os.fsdecode(start): ("file",)})[0]
                part = part_names[start]
                parts[part] = parts.get(part, 0) + size
                files, total = files + 1, total + size
                if time.monotonic() - shown > 10:
                    print("    still adding up: %d files, %s so far, now in '%s'" % (files, readable_size(total), printable(part)), file=sys.stderr)
                    shown = time.monotonic()
        messages.seek(0)
        told = messages.read()
    counted = re.search(rb"^Total bytes written: (\d+)", told, re.MULTILINE)
    if not counted:
        stop("could not add up the size of '%s': %s" % (home, os.fsdecode(told[-300:])))
    return int(counted[1]), parts, len(re.findall(rb"(?:Cannot|Permission denied)[^\n]*$", told, re.MULTILINE))


def files_below(base, part, skipped=()):
    """The files and links in a part, without the skipped paths"""
    if part in skipped or not os.path.lexists(os.path.join(base, part)):
        return
    if not real_folder(os.path.join(base, part)):
        yield part
        return
    for folder, folders, files in os.walk(os.path.join(base, part)):
        inner = os.path.relpath(folder, base)
        for name in list(folders):
            path = os.path.join(inner, name)
            if path in skipped:
                folders.remove(name)
            elif os.path.islink(os.path.join(folder, name)):
                yield path
        for name in files:
            kind = os.lstat(os.path.join(folder, name)).st_mode
            # Sockets and pipes hold nothing, and no backup has them.
            if os.path.join(inner, name) not in skipped and (stat.S_ISREG(kind) or stat.S_ISLNK(kind)):
                yield os.path.join(inner, name)


def cannot_move(home, part):
    """Why a part cannot be moved out of or into its place, or None"""
    device, path = os.stat(home).st_dev, os.path.join(home, part)
    parent = os.path.dirname(path)
    while not os.path.lexists(parent):
        parent = os.path.dirname(parent)
    if not os.path.isdir(parent):
        return "'%s' is not a folder" % parent
    if os.stat(parent).st_dev != device:
        return "'%s' is on another filesystem" % parent
    if not os.access(parent, os.W_OK | os.X_OK):
        return "'%s' cannot be written" % parent
    if os.path.lexists(path):
        info = os.lstat(path)
        if info.st_dev != device or os.path.ismount(path):
            return "'%s' is on another filesystem" % path
        # A folder's own entry for its parent changes when it moves.
        if stat.S_ISDIR(info.st_mode) and not os.access(path, os.W_OK) and info.st_uid != os.geteuid():
            return "'%s' belongs to another account, probably root" % path
        if info.st_uid != os.geteuid() and os.stat(parent).st_mode & stat.S_ISVTX and os.stat(parent).st_uid != os.geteuid():
            return "'%s' belongs to another account" % path
        inside = [place for place in mounted() if is_inside(place, os.path.join(os.path.realpath(home), part))]
        if inside:
            return "'%s' is another filesystem; unmount it first" % inside[0]
    return None


def mounted():
    """Where other filesystems are mounted. One inside of a folder would move away with it."""
    try:
        with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as file:
            places = [line.split(" ")[4] for line in file]
    except OSError:
        return []
    return [re.sub(r"\\([0-7]{3})", lambda code: chr(int(code[1], 8)), place) for place in places]


def compare(found, home, parts, left_out):
    """What in the parts is not in the backup, and what is another version there"""
    skipped = set(left_out_below(home, left_out))
    new, changed = [], []
    for part in parts:
        for path in files_below(home, part, skipped):
            if path not in found:
                new.append(path)
            elif found[path] != look_at(os.path.join(home, path)):
                changed.append(path)
    return new, changed


def make_plan(archive, home, left_out):
    found = read_archive(archive)
    parts = parts_of(found)
    if not parts:
        stop("the backup is empty. Nothing was changed.")
    blocked = [reason for reason in (cannot_move(home, part) for part in parts) if reason]
    if blocked:
        print("\n    These cannot be moved:")
        for reason in dict.fromkeys(blocked):
            say("  " + reason)
        stop("the backup cannot be put back while these are in the way. Nothing was changed.")
    return found, parts


def describe(found, home, parts, left_out):
    present = [part for part in parts if os.path.lexists(os.path.join(home, part))]
    say("The backup has '%d' parts: files, and whole folders of programs such as '%s'." % (len(parts), parts[0]))
    say("'%d' of them are in your home folder now. They are moved aside as a whole, with all" % len(present))
    say("that is in them, and are kept in '%s/.cutefish-restore-<date>/before/'." % home)
    new, changed = compare(found, home, parts, left_out)
    if new:
        say("'%d' files in them are not in the backup, and will be there only:" % len(new))
        show_list(new)
    if changed:
        say("'%d' files are another version than in the backup, mostly newer ones, which will be there only:" % len(changed))
        show_list(changed)
    if not new and not changed:
        say("All files in them are the same as in the backup.")
    say("What the backup left out, and documents, stay in their places.")


def save(path, text):
    with open(path + ".partial", "w", encoding="utf-8", errors="surrogateescape") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    os.replace(path + ".partial", path)


def state_of(work):
    try:
        with open(work + "/state", encoding="utf-8") as file:
            return file.read().strip()
    except OSError:
        return ""


def restores(home, *states):
    """The folders of earlier restores in one of these states, the oldest first"""
    names = sorted(name for name in os.listdir(home) if name.startswith(".cutefish-restore-"))
    return [home + "/" + name for name in names if state_of(home + "/" + name) in states]


def move(source, target):
    """Renames, and makes the folders above. Folders of the user's that are read-only are opened for it."""
    os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
    parents = [(path, mode_if_read_only(path)) for path in (os.path.dirname(source), os.path.dirname(target))]
    mode = mode_if_read_only(source)
    try:
        for path, closed in parents + [(source, mode)]:
            if closed is not None:
                os.chmod(path, closed | stat.S_IWUSR)
        os.rename(source, target)
        source = target
    finally:
        for path, closed in [(source, mode)] + parents:
            if closed is not None:
                os.chmod(path, closed)


def mode_if_read_only(path):
    if real_folder(path) and not os.access(path, os.W_OK):
        return stat.S_IMODE(os.lstat(path).st_mode)
    return None


def close_again(folder, modes):
    """A stop in 'move' can have left a read-only folder open."""
    for part, mode in modes.items():
        if mode is not None and real_folder(folder + "/" + part):
            os.chmod(folder + "/" + part, mode)


def aside(work, home, part):
    """Moves away what stands in a place where nothing should be"""
    number = 1
    while os.path.lexists("%s/between/%d/%s" % (work, number, part)):
        number += 1
    move(os.path.join(home, part), "%s/between/%d/%s" % (work, number, part))


def load_plan(work):
    with open(work + "/plan.json", encoding="utf-8", errors="surrogateescape") as file:
        return json.load(file)


def finish(work, home):
    plan = load_plan(work)
    save(work + "/state", "moving\n")
    for part in plan["parts"]:
        new, before, place = work + "/new/" + part, work + "/before/" + part, os.path.join(home, part)
        if not os.path.lexists(new):
            continue
        if os.path.lexists(place):
            if part in plan["absent"] or os.path.lexists(before):
                aside(work, home, part)
            else:
                move(place, before)
        move(new, place)
    # What the backup left out inside an exchanged folder goes back to its place, by
    # renaming, whatever its size. All of it is noted first; 'undo' looks at what moved.
    back = [path for path in left_out_below(work + "/before", plan["left_out"]) if place_is_free(home, path)]
    plan["returned"] = sorted(set(plan.get("returned", []) + back))
    save(work + "/plan.json", json.dumps(plan))
    for path in back:
        move(work + "/before/" + path, os.path.join(home, path))
    close_again(home, plan["modes_new"])
    close_again(work + "/before", plan["modes_before"])
    if shutil.which("restorecon"):
        subprocess.run(["restorecon", "-R", "--"] + [os.path.join(home, part) for part in plan["parts"]],
                       stderr=subprocess.DEVNULL, check=False)
    save(work + "/state", "done\n")
    report(work, home, plan)


def place_is_free(home, path):
    """Nothing is there, and no link or file is where a folder above it should be"""
    if os.path.lexists(os.path.join(home, path)):
        return False
    while path:
        path = os.path.dirname(path)
        if os.path.lexists(os.path.join(home, path)) and not real_folder(os.path.join(home, path)):
            return False
    return True


def report(work, home, plan):
    only_there = []
    for folder in [work + "/before"] + sorted(work + "/between/" + name for name in listing(work + "/between")):
        for path in files_below(folder, "."):
            path = os.path.normpath(path)
            if look_at(folder + "/" + path) != look_at(os.path.join(home, path)):
                only_there.append(os.path.relpath(folder, work) + "/" + path)
    print("\n==> '%d' parts were put back" % len(plan["parts"]))
    say("What was in their places is in '%s/before/'." % work)
    if only_there:
        save(work + "/only-there.txt", "\n".join(only_there) + "\n")
        say("'%d' files, or versions of files, exist only in '%s/':" % (len(only_there), work))
        show_list(only_there)
        say("The whole list is '%s/only-there.txt'. Copy back what you need." % work)
    else:
        say("All of it is in your home folder too, so '%s/' can be deleted when all is well." % work)


def listing(folder):
    return os.listdir(folder) if os.path.isdir(folder) else []


def undo(work, home):
    plan = load_plan(work)
    save(work + "/state", "undoing\n")
    for path in plan.get("returned", []):
        if os.path.lexists(os.path.join(home, path)) and not os.path.lexists(work + "/before/" + path):
            move(os.path.join(home, path), work + "/before/" + path)
    # Not again after a stop: they are at home in both states of the parts below.
    plan["returned"] = []
    save(work + "/plan.json", json.dumps(plan))
    for part in plan["parts"]:
        new, before, place = work + "/new/" + part, work + "/before/" + part, os.path.join(home, part)
        # A part that was not reached yet has nothing of the backup in its place.
        if os.path.lexists(before) or (part in plan["absent"] and not os.path.lexists(new)):
            if os.path.lexists(place):
                if os.path.lexists(new):
                    aside(work, home, part)
                else:
                    move(place, new)
            if os.path.lexists(before):
                move(before, place)
    close_again(home, plan["modes_before"])
    close_again(work + "/new", plan["modes_new"])
    save(work + "/state", "undone\n")
    print("\n==> The restore was taken back: your home folder has the files from before it")
    say("What the restore had put there is in '%s/new/', with the changes made since." % work)
    if listing(work + "/between"):
        say("Files that programs made while it was moving are in '%s/between/'." % work)


def apply(archive, home, left_out):
    for work in restores(home, "unpacking"):
        say("deleting the half unpacked copy of a restore that was stopped before it moved anything: '%s'" % work)
        remove_unpacked(work)
    found, parts = make_plan(archive, home, left_out)
    work = home + "/.cutefish-restore-" + time.strftime("%Y-%m-%d_%H%M%S")
    os.mkdir(work, 0o700)
    save(work + "/state", "unpacking\n")
    os.mkdir(work + "/new", 0o700)
    say("unpacking into '%s/new/' ..." % work)
    result = subprocess.run(["tar", "--extract", "--zstd", "--file=" + archive, "-C", work + "/new",
                             "--acls", "--xattrs", "--same-permissions"], check=False)
    missing = [part for part in parts if not os.path.lexists(work + "/new/" + part)]
    if result.returncode != 0 or missing:
        remove_unpacked(work)
        stop("could not unpack the backup. The unpacked part was deleted again, and nothing else was changed.")
    absent = [part for part in parts if not os.path.lexists(os.path.join(home, part))]
    plan = {"parts": parts, "absent": absent, "left_out": left_out}
    for name, folder in (("modes_new", work + "/new"), ("modes_before", home)):
        plan[name] = {part: mode_if_read_only(folder + "/" + part) for part in parts}
    save(work + "/plan.json", json.dumps(plan))
    finish(work, home)


def remove_unpacked(work):
    """Only for a restore that has moved nothing yet: all in it comes from the backup."""
    if state_of(work) != "unpacking" or os.path.lexists(work + "/before"):
        stop("'%s' is not only an unpacked backup; it stays" % work)
    for folder, folders, _ in os.walk(work + "/new"):
        for name in folders:
            if not os.path.islink(os.path.join(folder, name)):
                os.chmod(os.path.join(folder, name), 0o700)
    shutil.rmtree(work)


def main():
    command, *rest = sys.argv[1:]
    os.umask(0o077)
    if command in ("plan", "apply"):
        archive, home, left_out_file = rest
        with open(left_out_file, encoding="utf-8", errors="surrogateescape") as file:
            left_out = [line for line in file.read().split("\n") if line]
        if command == "apply":
            apply(archive, home, left_out)
        else:
            found, parts = make_plan(archive, home, left_out)
            describe(found, home, parts, left_out)
        return
    home = rest[0]
    if command == "survey":
        survey(home, rest[1:])
        return
    if command == "unfinished":
        for work in restores(home, "moving", "undoing")[-1:]:
            print(state_of(work) + "\t" + work)
        return
    works = restores(home, "moving", "undoing") or (restores(home, "done") if command == "undo" else [])
    if not works:
        stop("found no restore in '%s' to %s" % (home, "take back" if command == "undo" else "finish"))
    {"finish": finish, "undo": undo}[command](works[-1], home)


try:
    main()
except KeyboardInterrupt:
    if sys.argv[1] == "survey":
        sys.exit(130)
    stop("stopped. If files were being moved already: the same command again offers to carry on, or to take it all back.")
except OSError as error:
    stop("%s. If files were being moved already: the same command again offers to carry on, or to take it all back." % error)
EOF
}

restore_tool() { python3 -I <(write_restore_tool) "$@"; }

run_restore() {
    local archive unfinished state size_mib
    if [[ -n $(desktop_sessions) ]]; then
        warn "you are logged in to a desktop. Its programs would write over the restored files, and could break them. Log out, press Ctrl+Alt+F3, log in there, and run the same command."
        $dry_run || fail "stopped; nothing was changed"
    fi
    unfinished=$(restore_tool unfinished "$HOME")
    if [[ -n $unfinished ]]; then
        state=${unfinished%%$'\t'*} unfinished=${unfinished#*$'\t'}
        say "A restore was stopped before it was done"
        note "Some files are from the backup and some are from before it. All of them are there, in their places or in '$unfinished/'."
        if $dry_run; then
            note "dry run: nothing is moved. Without it, the script asks whether to carry on or to take it back."
        elif ! $undo && [[ $state == moving ]] && ask "Carry on, and put back the rest of the backup?" false; then
            restore_tool finish "$HOME"
            after_restore
        elif ask "Take the restore back, so that all files are as they were before it?" false; then
            restore_tool undo "$HOME"
            after_restore
        else
            fail "stopped; the restore is still halfway"
        fi
        return 0
    fi
    if $undo; then
        say "Taking back the last restore"
        note "The files that it moved aside go back to their places. What is there now is kept too."
        if $dry_run; then
            note "dry run: nothing is moved."
            return 0
        fi
        ask "Take the last restore back?" false || fail "stopped; nothing was changed"
        restore_tool undo "$HOME"
        after_restore
        return 0
    fi

    [[ -n $restore_from ]] || restore_from=$(last_backup)
    [[ -n $restore_from ]] || fail "found no backup in '$backup_dir'; name its folder with '--from'"
    archive="$restore_from/home.tar.zst"
    [[ -s $archive && -s $archive.sha256 && -s $restore_from/left-out.txt ]] || fail "'$restore_from' is not a finished backup of this script"
    say "Putting back the backup '$restore_from/'"
    note "checking that it is undamaged ..."
    ( cd "$restore_from" && sha256sum --check --status home.tar.zst.sha256 ) || fail "the backup '$archive' is damaged: its checksum is wrong. Nothing was changed."
    size_mib=$(zstd -dc -- "$archive" | wc -c | awk '{print int($1 / 1048576) + 1}')
    check_space 'the restored files' "$HOME" $(( size_mib + 200 ))
    note "comparing it with your home folder ..."
    restore_tool plan "$archive" "$HOME" "$restore_from/left-out.txt"
    if $dry_run; then
        note "dry run: nothing is put back."
        return 0
    fi
    ask "Put the backup back?" false || fail "stopped; nothing was changed"
    restore_tool apply "$archive" "$HOME" "$restore_from/left-out.txt"
    note "To take it all back: $script_name restore --undo"
    after_restore
}

after_restore() { note "Now restart the computer, so that no program goes on with the old files."; }

# ---------------------------------------------------------------------------
# install
# ---------------------------------------------------------------------------

warn_about_logins() {
    warn "browsers and apps can lose their logins in Cutefish."
    note "Browsers and many apps encrypt their logins with a key that they keep in the"
    note "password store of the desktop: KWallet in Plasma, GNOME Keyring in most others."
    note "In a desktop they do not know, such as Cutefish, they may look in another store"
    note "or in none, find no key, and delete the logins they can no longer read. They are"
    note "then gone in your present desktop too: you have to log in to each site again."
    note ""
    note "For now, the safe way is a test account of its own:"
    note "    sudo useradd --create-home cutefishtest"
    note "    sudo passwd cutefishtest"
    note "Log in to Cutefish with that account only. Your own files are not touched then."
    note "If you use your own account all the same: have a backup made just before, and do"
    note "not open browsers, mail or chat programs in Cutefish."
}

# read_dnf_plan <dnf's output>: fails when the plan removes or downgrades
# something, or when it cannot be read. Prints the names of the new packages.
# read_dnf_plan <dnf's output> remove: fails when the plan does more than remove
# packages. Prints those packages as 'name.arch'.
read_dnf_plan() {
    python3 -I -c '
import re, sys
section, last, new, bad, count, seen = "", "", [], [], 0, False
removing = sys.argv[1:] == ["remove"]
for line in sys.stdin.read().splitlines():
    if line.startswith("Transaction Summary"):
        seen = True
        break
    heading = re.match(r"^ ?([A-Z][A-Za-z ]+):$", line)
    if heading:
        section = heading.group(1)
        continue
    package = re.match(r"^ (\S+) +(\S+) +(\S+) +\S+", line)
    replaced = re.match(r"^ +replacing (\S+) ", line)
    if replaced:
        if replaced.group(1) != last:
            bad.append("replace " + replaced.group(1) + " with " + last)
    elif package and package.group(2) in ("x86_64", "noarch", "i686"):
        last = package.group(1)
        count += 1
        if not removing and section.startswith(("Installing", "Upgrading", "Reinstalling")):
            if section.startswith("Installing"):
                new.append(last)
        elif removing and section.startswith("Removing"):
            new.append(last + "." + package.group(2))
        else:
            bad.append((section.lower() or "unknown") + " " + last)
if bad or not seen or not count:
    sys.exit("; ".join(bad) or "its list of packages cannot be read")
print("\n".join(new))
' "${2:-install}" <<< "$1"
}

installed_names() { rpm -qa --qf '%{NAME}.%{ARCH}\n' | LC_ALL=C sort -u; }

added_packages_file() { printf '%s' "${XDG_STATE_HOME:-$HOME/.local/state}/cutefish-local/added-packages.txt"; }

# remember_added_packages <names before the install>: writes down what came along,
# so that the removal takes these packages only, and none that was there before
remember_added_packages() {
    local file older=''
    file=$(added_packages_file)
    # A list from an earlier build counts only while Cutefish stayed installed.
    grep -q "^$desktop_package\." <<< "$1" && [[ -r $file ]] && older=$(<"$file")
    if ! { mkdir -p "$(dirname "$file")" &&
        { printf '%s\n' "$older"; LC_ALL=C comm -13 <(printf '%s\n' "$1") <(installed_names); } | sed '/^$/d' | LC_ALL=C sort -u > "$file.partial" &&
        mv -f "$file.partial" "$file"; }
    then
        warn "could not write '$file'. 'uninstall' will then remove Cutefish, and leave the packages that came along with it."
    fi
}

# Without this, 'install' of a new version of this script would say that Cutefish is
# already installed, and mean the old one.
refuse_packages_of_other_commits() {
    case $(packages_origin) in
        other) fail "nothing was installed: the finished packages in '$work_dir/rpms/' were made from other commits than the ones in this script, usually by an older version of it. Run '$script_name build' first; it keeps what is already built and still fits." ;;
        unknown) fail "nothing was installed: it isn't known which commits the finished packages in '$work_dir/rpms/' were made from; probably an older version of this script made them. Run '$script_name build' first; it keeps what is already built and still fits." ;;
    esac
}

run_install() {
    local packages=() plan='' result=0 new_packages problem keyrings found dnf_yes=() packages_before
    say "Installing the packages of Cutefish"
    packages_are_ready || fail "no finished packages for Fedora $release in '$work_dir/rpms/'; run '$script_name build' first"
    refuse_packages_of_other_commits
    mapfile -t packages < <(package_files)
    if [[ $(installed_version "$desktop_package") == "$(rpm -qp --qf '%{VERSION}-%{RELEASE}' "${packages[0]}" 2>/dev/null)" ]] && rpm -q "$apps_package" >/dev/null 2>&1; then
        note "this build is already installed."
        return 0
    fi
    refuse_while_cutefish_runs "Cutefish cannot be installed or exchanged"
    check_packages true
    warn_about_logins
    ask "Go on and install Cutefish?" true || fail "stopped; nothing was installed. The packages stay in '$work_dir/rpms/'."

    need_sudo "'dnf install --assumeno', which only works out what dnf would do and installs nothing"
    note "Waiting for dnf's answer, usually less than a minute."
    plan=$(sudo env LC_ALL=C dnf install --assumeno "${packages[@]}" 2>&1) || result=$?
    if ! new_packages=$(read_dnf_plan "$plan" 2>"$work_dir/plan-problem.txt"); then
        problem=$(<"$work_dir/plan-problem.txt")
        printf '%s\n' "$plan" | tail -n 25 | sed 's/^/    | /' >&2
        fail "nothing was installed: dnf would do more than add packages, or cannot do it (exit code '$result'): $problem. If another build of Cutefish is installed, remove it first: '$script_name uninstall'."
    fi
    # A second password store would take over from the one that holds the logins now.
    note "asking dnf which packages are password stores; the first time it downloads its file lists, about a minute ..."
    keyrings=$(dnf --quiet repoquery --qf '%{name}\n' --whatprovides /usr/share/dbus-1/services/org.freedesktop.secrets.service </dev/null 2>/dev/null) ||
        fail "nothing was installed: dnf could not say which packages are password stores"
    found=$(grep -Fx -f <(printf '%s\n' "$keyrings" gnome-keyring gnome-keyring-pam | sed '/^$/d') <<< "$new_packages" || true)
    [[ -z $found ]] || fail "nothing was installed: dnf would add the password store '${found//$'\n'/ }', which can take over from the one that holds your logins now"
    note "dnf would install '$(sed '/^$/d' <<< "$new_packages" | wc -l)' new packages, remove none, and add no password store."

    $assume_yes && dnf_yes=(--assumeyes)
    result=0
    need_sudo "'dnf install' of the ${#packages[@]} Cutefish packages and what they need"
    note "dnf shows its list and asks once more."
    refuse_while_cutefish_runs "Cutefish cannot be installed or exchanged"
    packages_before=$(installed_names) || fail "nothing was installed: rpm could not list the installed packages"
    sudo dnf install "${dnf_yes[@]}" "${packages[@]}" || result=$?
    remember_added_packages "$packages_before"
    (( result == 0 )) || fail "dnf did not install the packages; the same command tries again"
    rpm -q "$desktop_package" "$apps_package" >/dev/null || fail "the packages are not installed, though dnf reported no error"
    [[ -e $session_file ]] || warn "the session file '$session_file' is missing; the login screen will not show Cutefish"
}

upgrade_note() {
    note "Before you upgrade Fedora $release to the next release: run '$script_name uninstall'."
    note "The packages fit the libraries of Fedora $release only and block the upgrade. Afterwards, build again."
}

report_install() {
    local manager
    manager=$(display_manager)
    say "Cutefish is installed. Next steps"
    note "1. Log out."
    [[ -z $manager ]] || manager=" ('$manager')"
    note "2. At the login screen$manager, choose the session 'Cutefish (Wayland)', with the test account if you made one, and log in."
    note "   If it is not in the list, restart the computer."
    note "3. Back to your present desktop: log out, and choose its session again."
    note "To remove Cutefish: $script_name uninstall"
    printf '\n'
    upgrade_note
    note "Fedora does not update these packages: for a newer Cutefish, run a newer version of this script."
}

# ---------------------------------------------------------------------------
# uninstall and status
# ---------------------------------------------------------------------------

run_home_files_tool() { python3 -I <(write_home_files_tool) "$1"; }

# plan_removal <dnf options and packages...>: what dnf would remove, as 'name.arch' lines
plan_removal() {
    local plan problem
    plan=$(sudo env LC_ALL=C dnf remove --assumeno "$@" 2>&1) || true
    if ! read_dnf_plan "$plan" remove 2>"$scratch_file"; then
        problem=$(<"$scratch_file")
        rm -f "$scratch_file"
        printf '%s\n' "$plan" | tail -n 25 | sed 's/^/    | /' >&2
        fail "nothing was removed: dnf's answer cannot be read or does more than remove packages: $problem"
    fi
}

# lines_not_in <lines> <other lines>
lines_not_in() { grep -vxF -f <(printf '%s\n' "$2") <<< "$1" | sed '/^$/d' || true; }

on_one_line() { paste -sd' ' <<< "$1"; }

# remove_packages <name.arch ...>: the packages of Cutefish that are installed
remove_packages() {
    local installed added='' unneeded allowed others planned list package result=0 targets=()
    installed=$(printf '%s\n' "$@")
    [[ -r $(added_packages_file) ]] && added=$(<"$(added_packages_file)")
    need_sudo "'dnf remove --assumeno', which only works out what dnf would do and removes nothing"
    note "Waiting for dnf's answer, usually less than a minute."
    scratch_file=$(mktemp)
    unneeded=$(plan_removal "$@")
    # Of what nothing needs any more, only the packages that came with Cutefish
    others=$(lines_not_in "$unneeded" "$installed"$'\n'"$added")
    allowed=$(lines_not_in "$unneeded" "$others")
    mapfile -t targets <<< "$allowed"
    planned=$(plan_removal --no-autoremove "${targets[@]}")
    if [[ -n $(lines_not_in "$planned" "$allowed") ]]; then
        # One of them is needed by a package that was there before.
        allowed=$installed targets=("$@")
        planned=$(plan_removal --no-autoremove "${targets[@]}")
    fi
    rm -f "$scratch_file"
    others=$(lines_not_in "$planned" "$allowed")
    [[ -z $others ]] || fail "nothing was removed: these packages need Cutefish and would go with it: '$(on_one_line "$others")'. Remove them first if you do not need them."

    list=$(printf '%s\n' "$planned" | sed 's/\.[^.]*$//' | LC_ALL=C sort -u)
    note "dnf will remove '$(wc -l <<< "$list")' packages, Cutefish and what came along with it:"
    on_one_line "$list" | fold -s -w 90 | sed 's/^/      /'
    [[ -n $added ]] || note "There is no list of what came along with Cutefish, so only Cutefish itself is removed. 'dnf autoremove' shows what nothing needs."
    ask "Remove these packages?" false || fail "stopped; nothing was removed"
    refuse_while_cutefish_runs "Cutefish cannot be removed"
    need_sudo "'dnf remove' of the packages in this list"
    sudo dnf remove --assumeyes --no-autoremove "${targets[@]}" || result=$?
    (( result == 0 )) || fail "dnf did not remove the packages; the same command tries again"
    for package in "$@"; do
        if rpm -q "$package" >/dev/null 2>&1; then fail "'$package' is still installed; nothing else was changed"; fi
    done
    if [[ -n $added ]]; then
        others=$(LC_ALL=C comm -12 <(LC_ALL=C sort -u <<< "$added") <(installed_names))
        [[ -z $others ]] || note "These came along with Cutefish and stay, since other packages ask for them now or they were installed by name: '$(on_one_line "$others")'"
        rm -f "$(added_packages_file)"
    fi
}

# Names what is left of Cutefish and is the user's to delete.
name_leftovers() {
    local path kept=() config="$HOME/.config" data="${XDG_DATA_HOME:-$HOME/.local/share}"
    for path in "$config"/cutefish* "$data"/cutefish* "${XDG_CACHE_HOME:-$HOME/.cache}"/cutefish* "${XDG_STATE_HOME:-$HOME/.local/state}"/cutefish*; do
        [[ -e $path && $path != "$build_dir" ]] && kept+=("$path")
    done
    if (( ${#kept[@]} )); then
        note "What the sessions did with these settings: journalctl -t cutefish-local"
        note "Left, for you to keep or delete. No other desktop reads these:"
        for path in "${kept[@]}"; do note "  '$path'"; done
        for path in "${kept[@]}"; do
            [[ -d $path/copies ]] && note "'$path/copies/' has your GTK settings as they were before the last sessions in Cutefish."
        done
    fi
    path="$config/glib-2.0/settings/keyfile"
    [[ -e $path ]] && note "Left: '$path', where Cutefish keeps the look of GTK programs. Other desktops do not read it, but another program can have settings in it too."
    for path in "$config/mimeapps.list" "$config/xdg-terminals.list"; do
        grep -qi cutefish "$path" 2>/dev/null && note "Left: '$path' names programs of Cutefish that you chose as default ones. Other desktops pass over programs that are gone."
    done
    path="$config/user-dirs.dirs"
    # The usual program begins this file with a comment, and Cutefish does not.
    # shellcheck disable=SC2016  # '$HOME' stands like this in the file
    [[ $(head -n 1 "$path" 2>/dev/null) == 'XDG_DESKTOP_DIR="$HOME/Desktop"' ]] &&
        note "Left: '$path', probably written by Cutefish since there was none; it names the folders for documents, music and so on."
    for path in /Applications /Volumes; do [[ -e $path ]] && note "Left: '$path/', which has files in it"; done
    return 0
}

run_uninstall() {
    local installed=() package count
    say "Removing Cutefish"
    for package in "$desktop_package" "$apps_package"; do
        rpm -q "$package" >/dev/null 2>&1 && installed+=("$(rpm -q --qf '%{NAME}.%{ARCH}' "$package")")
    done
    refuse_while_cutefish_runs "Cutefish cannot be removed"
    if (( ${#installed[@]} )); then
        note "installed: '${installed[*]}'"
    else
        note "the packages are not installed."
    fi
    count=$(run_home_files_tool count)
    note "settings files in your home folder with Cutefish's look in them: $count"
    if $dry_run; then
        note "dry run: nothing is removed. Without it, the list of packages is shown before the question."
        return 0
    fi
    (( ${#installed[@]} == 0 )) || remove_packages "${installed[@]}"
    say "Desktop settings in your home folder"
    run_home_files_tool end || warn "not all of Cutefish's look could be taken out; the lines above say where"
    (( count )) || note "Cutefish's look is not in them."
    name_leftovers
    note "Another account that used Cutefish can run '$script_name uninstall' too, for its own settings."

    if [[ -e $build_dir/.made-by-cutefish-build ]] &&
        ask "Delete the build folder '$build_dir' ($(readable_size "$(du -sm "$build_dir" 2>/dev/null | cut -f1)")) and the build container too? A new build then starts from the beginning." false; then
        delete_build
    fi
    say "Cutefish is removed"
    note "The login screen may still list it, and can refuse to log you in until it is started again."
    note "Restart the computer, which also ends what Cutefish's packages started at boot. Or, with no"
    note "program open, since this closes every desktop session: sudo systemctl restart display-manager"
}

delete_build() {
    local name
    lock_build_folder
    if command -v podman >/dev/null 2>&1; then
        for name in "${tried_releases[@]}" "$release"; do podman_unlocked image rm "localhost/cutefish-build:$name" >/dev/null 2>&1 || true; done
    fi
    # Only what this script makes there
    for name in sources recipes newest-commits.txt newest-commits.txt.partial; do rm -rf -- "${build_dir:?}/$name"; done
    for name in "$build_dir"/fedora-[0-9]*; do [[ -d $name ]] && rm -rf -- "$name"; done
    rm -f -- "$build_dir/lock" "$build_dir/.made-by-cutefish-build"
    rmdir -- "$build_dir" 2>/dev/null || note "'$build_dir' has other files in it and stays"
    note "deleted the build folder and the build container. The plain Fedora image stays, since other"
    note "containers may use it: podman image rm registry.fedoraproject.org/fedora:$release"
}

run_status() {
    local version folder built total stamp newest_note=''
    say "Status"
    version=$(installed_version "$desktop_package") || version=''
    if [[ -n $version ]]; then
        check_line 'installed' "'$desktop_package' '$version'"
    else
        check_line 'installed' "'no'"
    fi
    [[ -s $work_dir/rpms/newest-commits.txt ]] && newest_note=' (from the newest commits at that time)'
    if packages_are_ready; then
        case $(packages_origin) in
            other) check_line 'packages' "made from other commits than the ones in this script, usually by an older version of it; '$script_name build' makes new ones" ;;
            unknown) check_line 'packages' "it isn't known from which commits, probably made by an older version of this script; '$script_name build' makes sure" ;;
            *) check_line 'packages' "ready in '$work_dir/rpms/'$newest_note" ;;
        esac
    elif [[ -d $work_dir/stamps ]]; then
        built=0 total=$(( ${#components[@]} + 1 ))
        for stamp in "$work_dir"/stamps/*; do [[ -s $stamp && $stamp != *.partial ]] && built=$((built + 1)); done
        check_line 'packages' "not made yet; $built of $total components are built"
    else
        check_line 'packages' "none for Fedora '$release'; '$script_name build' makes them"
    fi
    if image_is_ready; then
        check_line 'build container' "'$(image_name)' is there"
    else
        check_line 'build container' "'none'"
    fi
    [[ -d $build_dir ]] && check_line 'build folder' "'$build_dir', $(readable_size "$(du -sm "$build_dir" 2>/dev/null | cut -f1)")"
    local backups=0
    for folder in "$backup_dir"/*/; do
        [[ -s ${folder}home.tar.zst.sha256 ]] || continue
        backups=$((backups + 1))
        check_line 'backup' "'$folder', $(readable_size "$(du -sm "$folder" | cut -f1)")"
    done
    (( backups )) || check_line 'backup' "'none' in '$backup_dir'"
    check_line 'home settings' "'$(run_home_files_tool count)' settings files have Cutefish's look in them now"
    if [[ -n $version ]]; then
        printf '\n'
        upgrade_note
    fi
}

# ---------------------------------------------------------------------------

checks_for_build() {
    check_podman
    check_build_folder
    check_build_space
    check_network
}

dry_run_build() {
    say "Dry run: the build would do this, in '$build_dir'"
    if image_is_ready; then
        note "1. use the build container that is there"
    else
        note "1. make a build container from 'registry.fedoraproject.org/fedora:$release' with ${#build_packages[@]} packages"
    fi
    note "2. download ${#components[@]} repositories from '$repo_base_url' ($($newest && echo 'the newest commits, untried' || echo "commits of $pinned_date")),"
    note "   Skia, PDFium, Zig $zig_version and libghostty-vt $ghostty_version, and check signatures and checksums"
    note "3. build them without network access, 25 minutes to over an hour"
    note "4. pack them as '$desktop_package' and '$apps_package' and check the lock screen's PAM file"
}

dry_run_install() {
    say "Dry run: the install would do this"
    note "1. warn that browsers and apps can lose their logins in Cutefish, and ask"
    note "2. sudo dnf install --assumeno: stop if dnf would remove a package or add a password store"
    note "3. sudo dnf install '$desktop_package' '$apps_package' from '$work_dir/rpms/', with the packages they need"
}

say "Checks (nothing is changed by them)"
check_user
check_system
case $command_name in
    walkthrough)
        check_other_cutefish
        check_backup_paths
        checks_for_build
        check_space 'the install' /usr "$min_install_mib"
        if $dry_run; then
            dry_run_build
            run_backup || true
            dry_run_install
            exit 0
        fi
        if (( ${#backup_includes[@]} )); then
            note "looking whether '--include' can be used ..."
            survey_home
        fi
        say "What this script will do"
        note "1. Build Cutefish from source in a container: 25 minutes to over an hour, about 4 GB."
        note "   Your system is not changed by that. Ctrl+C stops it; the same command carries on."
        note "2. Offer a backup of the settings and logins in your home folder. Its size is shown"
        note "   before anything is copied, and then you decide. Recommended if you will log in to"
        note "   Cutefish with this account."
        note "3. Install the packages with 'sudo dnf', after one more question."
        note "Your present desktop and login screen stay. '$script_name uninstall' removes Cutefish again."
        ask "Start?" true || fail "stopped; nothing was changed"
        run_build
        run_backup || note "'$script_name backup' makes one at any time."
        run_install
        report_install ;;
    build)
        checks_for_build
        if $dry_run; then dry_run_build; exit 0; fi
        run_build
        note "Install them with: $script_name install" ;;
    install)
        check_other_cutefish
        check_space 'the install' /usr "$min_install_mib"
        if $dry_run; then
            ! packages_are_ready || refuse_packages_of_other_commits
            dry_run_install
            exit 0
        fi
        run_install
        report_install ;;
    backup) run_backup || exit 1 ;;
    restore) run_restore ;;
    uninstall) run_uninstall ;;
    status) run_status ;;
esac

# End of File #
