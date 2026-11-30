#!/usr/bin/env bash
#
# Prepares, builds and installs the Polo Wayland compositor (MATE on Wayland,
# https://github.com/KeremSoke/polo) on Fedora 44, so that a "MATE (Polo)"
# session can be chosen at the login screen.
#
# Run it as your normal user. It calls sudo only for the dnf step and for the
# install (or uninstall) step, and says why before each.
#
# Usage: polo_build_install_fedora.sh [--ref REF] [--source-dir DIR] [--prefix DIR] [--yes]
#        polo_build_install_fedora.sh --uninstall [--source-dir DIR] [--yes]
#        polo_build_install_fedora.sh --help

set -euo pipefail

polo_repo_url='https://github.com/KeremSoke/polo'
script_name="$(basename "$0")"

mode='install'
polo_ref=''
source_dir="${XDG_CACHE_HOME:-$HOME/.cache}/polo-build"
# Upstream's Fedora packaging (packaging/fedora/polo.spec) installs under /usr,
# and the README's LightDM note needs the session file in /usr/share/wayland-sessions.
install_prefix='/usr'
assume_yes=false
allow_container=false
display_manager=''

# Free space needed, in MiB, from a measured Fedora 44 run: the clone with the
# Weston subproject and the build folder took about 110 MiB, the
# installed files about 20 MiB and the dnf packages about 2 GiB (on a minimal system; less where MATE or the -devel packages are already present).
# The minimums below leave room on top of that.
min_source_mib=500
min_prefix_mib=3072

# Build dependencies: the Fedora 44 list from Polo's README (minus the portal and
# screenshot programs, which are listed below as run-time pieces), plus 'patch'
# and 'dconf' for the build steps this script runs.
build_packages=(
    gcc gcc-c++ git meson ninja-build python3 pkgconf-pkg-config patch
    vala valadoc
    glib2-devel gtk3-devel gtk-layer-shell-devel
    wayland-devel wayland-protocols-devel libxkbcommon-devel
    libinput-devel libevdev-devel libseat-devel systemd-devel
    libdrm-devel mesa-libgbm-devel libglvnd-devel libdisplay-info-devel
    pixman-devel cairo-devel pango-devel lcms2-devel libpng-devel
    libxcb-devel xcb-util-wm-devel xcb-util-errors-devel xcb-util-cursor-devel
    libXcursor-devel xorg-x11-server-Xwayland-devel
    libcanberra-devel pulseaudio-libs-devel libSM-devel libICE-devel
    mate-desktop-devel python3-xlib python3-pyyaml json-glib-devel
    dconf-devel
)

# Run-time pieces of a Polo session: the Requires and Recommends of upstream's
# Fedora spec, the README's portal and screenshot programs, and a few programs
# Polo calls or trusts by default (zenity dialogs, the 'swaylock -f' locker
# default, the polkit agent, notifications, a terminal, dbus-run-session).
# mate-session-manager is not started (Polo is the session manager), but it
# ships the org.mate.session schemas: without them Polo finds no required
# components and never starts the panel or Caja, and mate-screensaver aborts.
# mate-themes has the Menta window theme Polo draws title bars with, and
# mate-backgrounds the wallpaper that org.mate.background names by default.
runtime_packages=(
    xorg-x11-server-Xwayland mate-panel caja mate-settings-daemon dconf
    mate-session-manager mate-themes mate-backgrounds
    xdg-desktop-portal xdg-desktop-portal-gtk xdg-desktop-portal-wlr
    mate-screensaver mate-utils
    grim wl-clipboard slurp
    glib2 dbus-daemon zenity swaylock mate-polkit mate-notification-daemon mate-terminal
)

say()  { printf '\n==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '\n*** WARNING: %s\n' "$*" >&2; }
fail() { printf '\n*** ERROR: %s\n' "$*" >&2; exit 1; }

show_help() {
    cat <<EOF
Usage: $script_name [options]
       $script_name --uninstall [--source-dir DIR] [--yes]

Prepares, builds and installs the Polo Wayland compositor (MATE on Wayland)
on Fedora 44, so that "MATE (Polo)" can be chosen at the login screen.

Default mode: install the build and run-time packages with dnf, clone or
update Polo's source, build it with meson, and install it with 'meson install'.
A second run updates the clone to the requested ref, rebuilds what changed
and reinstalls (the same files again when nothing changed).

Options:
  --ref REF          commit, tag or branch of Polo to build
                     (default: the default branch of '$polo_repo_url')
  --source-dir DIR   where the clone and its 'build' folder live
                     (default: '\${XDG_CACHE_HOME:-\$HOME/.cache}/polo-build')
  --prefix DIR       install prefix (default: '/usr', as upstream's Fedora package)
  --yes              answer yes to the distribution, architecture and
                     existing-Polo questions, and to dnf (not the container one)
  --allow-container  continue inside a container, toolbox or distrobox
                     (for testing; nobody can log in to a session from there)
  --uninstall       remove what 'meson install' put on the system, using the
                     install log kept in the build folder
  --help             show this text

The script runs as your user and uses sudo only for 'dnf install' and for
'meson install' (or the uninstall). It does not change the display manager
or any existing setting.
EOF
}

while (( $# > 0 )); do
    case $1 in
        --help|-h) show_help; exit 0 ;;
        --uninstall) mode='uninstall' ;;
        --yes|-y) assume_yes=true ;;
        --allow-container) allow_container=true ;;
        --ref) (( $# >= 2 )) || fail "'--ref' needs a value"; polo_ref=$2; shift ;;
        --ref=*) polo_ref=${1#--ref=} ;;
        --source-dir) (( $# >= 2 )) || fail "'--source-dir' needs a value"; source_dir=$2; shift ;;
        --source-dir=*) source_dir=${1#--source-dir=} ;;
        --prefix) (( $# >= 2 )) || fail "'--prefix' needs a value"; install_prefix=$2; shift ;;
        --prefix=*) install_prefix=${1#--prefix=} ;;
        *) fail "unknown option '$1' (see '$script_name --help')" ;;
    esac
    shift
done

[[ $source_dir == /* ]] || source_dir="$PWD/$source_dir"
[[ $install_prefix == /* ]] || fail "the prefix must be an absolute path, got '$install_prefix'"
install_prefix=${install_prefix%/}
[[ -n $install_prefix ]] || fail "the prefix '/' is not supported"
build_dir="$source_dir/build"
weston_stamp="$build_dir/polo-script-weston-tree"

# ---------------------------------------------------------------------------
# Preflight: runs before any sudo, clone or build, and changes nothing.
# ---------------------------------------------------------------------------

check_line() { printf '    check %-22s %s\n' "$1:" "$2"; }

# ask_to_continue <question> <what "yes" does> <may --yes answer it: true|false>
ask_to_continue() {
    local question=$1 yes_action=$2 yes_allowed=$3 answer=''
    if [[ $yes_allowed == true ]] && $assume_yes; then
        note "'--yes' given: continuing ($yes_action)."
        return 0
    fi
    printf '\n    %s\n' "$question"
    printf "    Waiting for an answer on standard input: 'y' or 'yes' %s;\n" "$yes_action"
    printf '    anything else, or no input (end of input), stops the script before it changes anything.\n'
    printf '    Answer [y/N]: '
    # A last line without a newline still counts as an answer.
    read -r answer || true
    printf '\n'
    [[ $answer == [yY] || $answer == [yY][eE][sS] ]] || fail "stopped: the answer was '$answer', not 'y' or 'yes'; nothing was changed"
}

check_user_and_sudo() {
    check_line 'user' "'$(id -un)' (uid '$EUID')"
    (( EUID != 0 )) || fail "run this script as your normal user, not as root; it calls sudo itself for the steps that need it"
    local sudo_path
    sudo_path=$(command -v sudo 2>/dev/null || true)
    check_line 'sudo' "'${sudo_path:-not found}'"
    [[ -n $sudo_path ]] || fail "'sudo' is not installed; it is needed for the dnf and install steps"
}

check_os_release() {
    [[ -r /etc/os-release ]] || { check_line 'os-release' "'/etc/os-release' not readable"; fail "cannot read '/etc/os-release'; this script is for Fedora 44"; }
    local os_id os_version os_name
    os_id=$(. /etc/os-release && printf '%s' "${ID:-}")
    os_version=$(. /etc/os-release && printf '%s' "${VERSION_ID:-}")
    os_name=$(. /etc/os-release && printf '%s' "${PRETTY_NAME:-${NAME:-unknown}}")
    check_line 'distribution' "'$os_name' (ID '$os_id', VERSION_ID '$os_version')"
    [[ $os_id == fedora && $os_version == 44 ]] && return 0
    if [[ $os_id == fedora ]]; then
        warn "this script was written and tested for Fedora 44, but this is Fedora '$os_version'. Package names or versions may differ."
    else
        warn "this script is for Fedora 44, but this system is '$os_name' (ID '$os_id'). It uses dnf and Fedora package names."
    fi
    ask_to_continue "Continue on '$os_name' anyway?" "continues on this distribution" true
}

check_package_system() {
    local dnf_path
    dnf_path=$(command -v dnf 2>/dev/null || true)
    check_line 'dnf' "'${dnf_path:-not found}'"
    [[ -n $dnf_path ]] || fail "'dnf' is not installed; this script installs its packages with dnf"
    local image_based=''
    [[ -e /run/ostree-booted ]] && image_based="'/run/ostree-booted' exists"
    if [[ -z $image_based ]] && command -v rpm-ostree >/dev/null 2>&1 && rpm-ostree status >/dev/null 2>&1; then
        image_based="'rpm-ostree status' reports a managed deployment"
    fi
    if [[ -z $image_based ]] && command -v bootc >/dev/null 2>&1 && bootc status >/dev/null 2>&1; then
        image_based="'bootc status' reports a managed system"
    fi
    check_line 'image-based system' "'${image_based:-no}'"
    [[ -z $image_based ]] || fail "this is an image-based system ($image_based), such as Silverblue, Kinoite or COSMIC Atomic; this script installs into '/usr' with dnf and does not support it"
}

check_container() {
    local found=''
    [[ -e /run/.containerenv ]] && found+="'/run/.containerenv' exists; "
    [[ -e /run/.toolboxenv ]] && found+="'/run/.toolboxenv' exists; "
    [[ -e /.dockerenv ]] && found+="'/.dockerenv' exists; "
    [[ -n ${container:-} ]] && found+="\$container is '$container'; "
    found=${found%; }
    check_line 'container' "${found:-'no'}"
    [[ -z $found ]] && return 0
    warn "this looks like a container, toolbox or distrobox ($found). Polo can be built there, but nobody can log in to a Polo session from inside it."
    if $allow_container; then
        note "'--allow-container' given: continuing inside the container."
        return 0
    fi
    ask_to_continue "Build and install inside this container anyway? ('--yes' does not answer this; '--allow-container' does)" "continues inside the container" false
}

check_architecture() {
    local machine_arch
    machine_arch=$(uname -m)
    check_line 'architecture' "'$machine_arch'"
    [[ $machine_arch == x86_64 || $machine_arch == aarch64 ]] && return 0
    warn "Polo is built and used on 'x86_64' and 'aarch64'; this machine is '$machine_arch'."
    ask_to_continue "Continue on '$machine_arch' anyway?" "continues on this architecture" true
}

check_network() {
    local how='' result=1 error_text=''
    if command -v git >/dev/null 2>&1 && command -v timeout >/dev/null 2>&1; then
        how='git ls-remote, time limit 30 s'
        error_text=$(GIT_TERMINAL_PROMPT=0 timeout 30 git ls-remote --heads "$polo_repo_url" 2>&1 >/dev/null) && result=0
    elif command -v timeout >/dev/null 2>&1; then
        # Before the dnf step git may be missing: test that the repository's
        # host answers on port 443 instead (bash's /dev/tcp, no TLS).
        local repo_host=${polo_repo_url#https://}
        repo_host=${repo_host%%/*}
        how="TCP connection to '$repo_host' port 443, time limit 30 s"
        # shellcheck disable=SC2016  # $1 is expanded by the inner bash, on purpose
        error_text=$(timeout 30 bash -c 'exec 3<>"/dev/tcp/$1/443"' bash "$repo_host" 2>&1) && result=0
    else
        check_line 'network' "'no git or timeout to test it'"
        fail "cannot test whether '$polo_repo_url' is reachable: 'timeout' (coreutils) is not installed"
    fi
    if (( result == 0 )); then
        check_line 'network' "'$polo_repo_url' reachable ($how)"
    else
        error_text=${error_text//$'\n'/ }
        check_line 'network' "'$polo_repo_url' NOT reachable ($how): '${error_text:-timed out or no output}'"
        fail "the Polo repository '$polo_repo_url' is not reachable; check the network connection (error: '${error_text:-timed out or no output}')"
    fi
}

# free_mib <path>: free MiB on the filesystem that holds path (or its nearest existing parent)
free_mib() {
    local probe=$1
    while [[ ! -e $probe ]]; do probe=$(dirname "$probe"); done
    df -Pm "$probe" | awk 'NR==2 {print $4}'
}

check_free_space() {
    local source_free prefix_free
    source_free=$(free_mib "$source_dir")
    prefix_free=$(free_mib "$install_prefix")
    check_line 'space for source' "'$source_free' MiB free for '$source_dir' (minimum '$min_source_mib' MiB)"
    check_line 'space for prefix' "'$prefix_free' MiB free for '$install_prefix' (minimum '$min_prefix_mib' MiB, with the dnf packages)"
    (( source_free >= min_source_mib )) || fail "only '$source_free' MiB free on the filesystem of '$source_dir'; the clone and build need at least '$min_source_mib' MiB"
    (( prefix_free >= min_prefix_mib )) || fail "only '$prefix_free' MiB free on the filesystem of '$install_prefix'; the packages and the install need at least '$min_prefix_mib' MiB"
}

check_existing_polo() {
    local candidates=() found=() item owner
    local path_polo
    path_polo=$(command -v polo 2>/dev/null || true)
    [[ -n $path_polo ]] && candidates+=("$path_polo")
    for item in /usr/bin/polo /usr/local/bin/polo "$install_prefix/bin/polo" \
                /usr/share/wayland-sessions/polo.desktop /usr/local/share/wayland-sessions/polo.desktop \
                "$install_prefix/share/wayland-sessions/polo.desktop"; do
        [[ -e $item ]] && candidates+=("$item")
    done
    local seen=' '
    for item in "${candidates[@]}"; do
        [[ $seen == *" $item "* ]] && continue
        seen+="$item "
        owner=''
        if command -v rpm >/dev/null 2>&1 && rpm -qf "$item" >/dev/null 2>&1; then
            owner=$(rpm -qf "$item" 2>/dev/null | head -1)
            found+=("'$item' (installed by the rpm package '$owner')")
        elif [[ $item != "$install_prefix/bin/polo" && $item != "$install_prefix/share/wayland-sessions/polo.desktop" ]]; then
            found+=("'$item' (not a path this script installs with prefix '$install_prefix')")
        fi
    done
    if (( ${#found[@]} == 0 )); then
        check_line 'other Polo install' "'none'"
        return 0
    fi
    check_line 'other Polo install' "${found[*]}"
    warn "a Polo from another origin is already present: ${found[*]}. Installing this build can shadow it or overwrite package-owned files."
    ask_to_continue "Install this build next to (or over) it anyway?" "continues and installs into '$install_prefix'" true
}

check_uninstall_manifest() {
    check_line 'build folder' "'$build_dir' $([[ -d $build_dir ]] && echo exists || echo missing)"
    [[ -d $build_dir ]] || fail "no build folder at '$build_dir' (looked for it under '--source-dir' '$source_dir'); nothing installed by this script is known to remove"
    local install_log="$build_dir/meson-logs/install-log.txt"
    check_line 'install manifest' "'$install_log' $([[ -f $install_log ]] && echo exists || echo missing)"
    [[ -f $install_log ]] || fail "no install manifest at '$install_log'; this build folder was never installed, so there is nothing known to remove"
    local ninja_path
    ninja_path=$(command -v ninja 2>/dev/null || true)
    check_line 'ninja' "'${ninja_path:-not found}'"
    [[ -n $ninja_path ]] || fail "'ninja' is not installed; it is needed to run the uninstall target in '$build_dir'"
}

check_session_info() {
    check_line 'XDG_SESSION_TYPE' "'${XDG_SESSION_TYPE:-unset}'"
    check_line 'XDG_CURRENT_DESKTOP' "'${XDG_CURRENT_DESKTOP:-unset}'"
    local unit state
    display_manager=''
    if command -v systemctl >/dev/null 2>&1; then
        for unit in gdm sddm lightdm cosmic-greeter greetd lxdm; do
            state=$(systemctl is-enabled "$unit.service" 2>/dev/null || true)
            if [[ $state == enabled || $state == alias || $state == static ]]; then
                display_manager=$unit
                break
            fi
        done
        check_line 'display manager' "'${display_manager:-none enabled among gdm, sddm, lightdm, cosmic-greeter, greetd, lxdm}'"
    else
        check_line 'display manager' "'unknown: systemctl not found'"
    fi
}

run_preflight() {
    say "Preflight checks (read-only; nothing is changed until they pass)"
    check_user_and_sudo
    check_os_release
    check_package_system
    check_container
    check_architecture
    check_session_info
    if [[ $mode == install ]]; then
        check_network
        check_free_space
        check_existing_polo
    else
        check_uninstall_manifest
    fi
    note "preflight passed."
}

need_sudo() {
    command -v sudo >/dev/null 2>&1 || fail "'sudo' is not installed; it is needed for: $1"
    say "The next command needs root (sudo): $1"
}

install_packages() {
    local dnf_args=(install)
    $assume_yes && dnf_args+=(--assumeyes)
    need_sudo "'dnf install' of ${#build_packages[@]} build packages and ${#runtime_packages[@]} run-time packages, because installing system packages needs root"
    note "build packages: ${build_packages[*]}"
    note "run-time packages: ${runtime_packages[*]}"
    note "running: sudo dnf ${dnf_args[*]} <the packages above>"
    sudo dnf "${dnf_args[@]}" "${build_packages[@]}" "${runtime_packages[@]}"
}

prepare_source() {
    if [[ -d $source_dir/.git ]]; then
        local origin_url
        origin_url=$(git -C "$source_dir" remote get-url origin 2>/dev/null || true)
        [[ $origin_url == "$polo_repo_url" || $origin_url == "$polo_repo_url.git" ]] ||
            fail "'$source_dir' is a git clone of '$origin_url', not of '$polo_repo_url'; pick another '--source-dir'"
        if [[ -n $(git -C "$source_dir" status --porcelain --untracked-files=no) ]]; then
            fail "the clone in '$source_dir' has local changes to tracked files; commit, stash or discard them first (see 'git -C $source_dir status')"
        fi
        say "Updating the Polo clone in '$source_dir' from '$polo_repo_url'"
        git -C "$source_dir" fetch --tags --force --prune origin
    elif [[ -e $source_dir && -n $(ls -A "$source_dir" 2>/dev/null) ]]; then
        fail "'$source_dir' exists, is not empty and is not a git clone; pick another '--source-dir'"
    else
        say "Cloning Polo from '$polo_repo_url' into '$source_dir'"
        mkdir -p "$(dirname "$source_dir")"
        git clone "$polo_repo_url" "$source_dir"
    fi

    local target_commit
    if [[ -z $polo_ref ]]; then
        git -C "$source_dir" remote set-head origin --auto >/dev/null
        polo_ref=$(git -C "$source_dir" rev-parse --abbrev-ref origin/HEAD)
        polo_ref=${polo_ref#origin/}
        note "no '--ref' given: using the default branch '$polo_ref'"
    fi
    if git -C "$source_dir" rev-parse --verify --quiet "refs/remotes/origin/$polo_ref^{commit}" >/dev/null; then
        target_commit=$(git -C "$source_dir" rev-parse "refs/remotes/origin/$polo_ref^{commit}")
    elif target_commit=$(git -C "$source_dir" rev-parse --verify --quiet "$polo_ref^{commit}"); then
        :
    else
        fail "'$polo_ref' is not a branch, tag or commit in '$polo_repo_url'"
    fi
    say "Checking out '$polo_ref' (commit '$target_commit') in '$source_dir'"
    git -C "$source_dir" -c advice.detachedHead=false checkout --detach "$target_commit"
    say "Polo commit to build:"
    git -C "$source_dir" log -1 --format='    commit:  %H%n    date:    %cI%n    subject: %s'
}

current_build_prefix() {
    meson introspect --buildoptions "$build_dir" |
        python3 -I -c 'import json,sys; print(next(o["value"] for o in json.load(sys.stdin) if o["name"]=="prefix"))'
}

configure_build() {
    # Meson applies the wrap's Weston patches only when it downloads the subproject,
    # so a changed wrap or patch set means downloading Weston again.
    local weston_tree
    weston_tree=$(git -C "$source_dir" rev-parse HEAD:subprojects)
    if [[ -d $source_dir/subprojects/weston ]]; then
        local old_tree=''
        [[ -r $weston_stamp ]] && old_tree=$(<"$weston_stamp")
        if [[ $old_tree != "$weston_tree" ]]; then
            say "The Weston wrap or its patches differ from the last build here; removing '$source_dir/subprojects/weston' so meson downloads and patches it again"
            rm -rf "$source_dir/subprojects/weston"
        fi
    fi

    if [[ -f $build_dir/meson-private/coredata.dat ]]; then
        local old_prefix
        old_prefix=$(current_build_prefix)
        if [[ $old_prefix != "$install_prefix" && -f $build_dir/meson-logs/install-log.txt ]]; then
            fail "the build in '$build_dir' was installed with prefix '$old_prefix'; run '$script_name --uninstall --source-dir $source_dir' first, then install with prefix '$install_prefix'"
        fi
        say "Reconfiguring the existing build folder '$build_dir' (prefix '$install_prefix')"
        meson setup --reconfigure "$build_dir" "$source_dir" --prefix="$install_prefix" -Dtests=false
    else
        say "Configuring a new build folder '$build_dir' (prefix '$install_prefix'); the first run downloads Weston '16.x' as a meson subproject"
        meson setup "$build_dir" "$source_dir" --prefix="$install_prefix" -Dtests=false
    fi
    printf '%s\n' "$weston_tree" > "$weston_stamp"
}

compile_build() {
    say "Compiling Polo in '$build_dir' (meson compile, which runs ninja; the first build takes several minutes)"
    local started=$SECONDS
    meson compile -C "$build_dir"
    note "compile step took $(( SECONDS - started )) s"
}

install_build() {
    need_sudo "'meson install' into '$install_prefix' and '/etc/dconf', because those are system folders"
    # No '--only-changed': with it, meson writes the preserved files into the
    # install log as comments, and 'ninja uninstall' then leaves them behind.
    note "running: sudo meson install -C '$build_dir' --no-rebuild"
    sudo meson install -C "$build_dir" --no-rebuild
}

report_display_manager() {
    case $display_manager in
        gdm|sddm|lightdm|cosmic-greeter)
            note "display manager: '$display_manager', which lists sessions from 'wayland-sessions' folders" ;;
        greetd)
            note "display manager: 'greetd'; whether Wayland sessions are listed depends on its greeter" ;;
        lxdm)
            note "display manager: 'lxdm', which lists X11 sessions only; it will not offer 'MATE (Polo)'" ;;
        *)
            note "no display manager that lists Wayland sessions was detected (none of gdm, sddm, lightdm, cosmic-greeter, greetd is enabled)"
            note "this script does not install or change one; Polo's README mentions the LightDM greeter" ;;
    esac
    if [[ $install_prefix != /usr ]]; then
        note "with prefix '$install_prefix' the session file is not in '/usr/share/wayland-sessions'; LightDM and SDDM read only that folder by default"
    fi
}

final_report() {
    local session_file="$install_prefix/share/wayland-sessions/polo.desktop"
    local polo_binary="$install_prefix/bin/polo"
    say "Result"
    git -C "$source_dir" log -1 --format='    Polo commit built: %H (%cI) %s'
    if [[ -f $session_file ]]; then
        note "session file: '$session_file'"
        local exec_name exec_path
        exec_name=$(sed -n 's/^Exec=\([^ ]*\).*/\1/p' "$session_file" | head -1)
        exec_path=$(command -v "$exec_name" 2>/dev/null || true)
        if [[ -n $exec_path && -x $exec_path ]]; then
            note "session command: '$exec_name' -> '$exec_path'"
        else
            warn "the session's command '$exec_name' is not on PATH ('$PATH'); the login screen may hide the session"
        fi
    else
        warn "no session file at '$session_file'"
    fi
    if [[ -x $polo_binary ]]; then
        note "polo binary: '$polo_binary'"
        local version_text
        if version_text=$("$polo_binary" --version 2>&1); then
            note "polo --version: '$version_text'"
        else
            note "polo --version gave no version (output: '$version_text')"
        fi
    else
        warn "no executable polo binary at '$polo_binary'"
    fi
    if gsettings list-keys org.mate.polo.session >/dev/null 2>&1; then
        note "GSettings schema 'org.mate.polo.session': visible to gsettings"
    else
        warn "GSettings schema 'org.mate.polo.session' is not visible to gsettings (schemas folder '$install_prefix/share/glib-2.0/schemas')"
    fi
    report_display_manager
    say "Next steps"
    note "1. Log out of the current session."
    note "2. At the login screen, choose the session 'MATE (Polo)' and log in."
    note "3. In the Polo session, reinstall Toshy (run its setup script again) so it picks up the Polo environment."
    note "To remove Polo again: '$script_name --uninstall --source-dir $source_dir'"
}

run_install() {
    local started=$SECONDS
    run_preflight
    install_packages
    prepare_source
    configure_build
    compile_build
    install_build
    final_report
    note "total time: $(( SECONDS - started )) s"
}

run_uninstall() {
    local install_log="$build_dir/meson-logs/install-log.txt"
    run_preflight
    local uninstall_prefix
    uninstall_prefix=$(current_build_prefix)
    say "Files to remove, from '$install_log':"
    grep -v '^#' "$install_log" | sed 's/^/    /'
    need_sudo "'ninja uninstall' in '$build_dir', because the files listed above are in system folders"
    note "running: sudo ninja -C '$build_dir' uninstall"
    sudo ninja -C "$build_dir" uninstall
    local schema_dir="$uninstall_prefix/share/glib-2.0/schemas"
    if [[ -d $schema_dir ]] && command -v glib-compile-schemas >/dev/null 2>&1; then
        need_sudo "'glib-compile-schemas' in '$schema_dir', so the removed Polo schema leaves the compiled schema cache"
        sudo glib-compile-schemas "$schema_dir"
    fi
    say "Uninstalled. The clone and build folder stay in '$source_dir'; delete that folder yourself if you no longer need it."
    note "Empty folders such as '/etc/dconf/db/polo.d' may remain; 'ninja uninstall' removes files only."
}

case $mode in
    install) run_install ;;
    uninstall) run_uninstall ;;
esac

# End of File #
