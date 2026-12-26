#!/usr/bin/env bash

# Read or set the keys of a Plasma global shortcut ("action") through the shortcut
# service on the session bus (D-Bus name 'org.kde.kglobalaccel', object '/kglobalaccel',
# interface 'org.kde.KGlobalAccel'), the way System Settings does it, so the change
# takes effect at once in the running session.
#
# Usage:
#   plasma-shortcut-keys.sh get         <component> <action>
#   plasma-shortcut-keys.sh get-default <component> <action>
#   plasma-shortcut-keys.sh set         <component> <action> [<key> ...]
#
# <component> and <action> are the UNIQUE (untranslated) names, as in the group and key
# names of 'kglobalshortcutsrc': 'kwin' and 'Walk Through Windows of Current Application
# Alternative', 'plasmashell' and 'activate application launcher'. The translated
# "friendly" names that System Settings shows do not work here. A name the service does
# not know is NOT an error on its side: a set call returns success and changes nothing,
# and a read returns no keys. That is why 'set' reads the keys back and compares.
#
# A <key> is one integer (a single key combination) or up to four integers joined by
# commas (a multi-chord sequence such as 'Meta+K, Meta+L'). Each integer is a Qt modifier
# mask plus a Qt key code, for example:
#   Alt+Grave   134217824 = 0x08000000 (Qt::AltModifier) + 0x60 (Qt::Key_QuoteLeft)
#   Alt+Tilde   134217854 = 0x08000000 (Qt::AltModifier) + 0x7e (Qt::Key_AsciiTilde)
#   Alt+F1      150994992 = 0x08000000 (Qt::AltModifier) + 0x01000030 (Qt::Key_F1)
#   Meta alone   16777250 = 0x01000022 (Qt::Key_Meta, no modifier bit)
# 'set' with no <key> clears the action (sends an empty list).
#
# Output of 'get', 'get-default' and of a successful 'set' (the keys read back): one key
# per line, its four integers joined by commas ('16777250,0,0,0'); no line for no keys.
# Messages go to standard error.
#
# Exit status:
#   0  done (for 'set': the keys read back equal the keys asked for)
#   1  usage error
#   2  no tool that can make these calls was found (gdbus, busctl, or python3 with the
#      'dbus' module)
#   3  'set': the call went through but the keys read back differ, in any order (wrong
#      action name, or a key another shortcut holds, which comes back as zeros)
#   4  a tool was found but every attempt to reach the service failed (the service is
#      not on the session bus, or no session bus)
#
# Tools, in this order: 'gdbus' (GLib), 'busctl' (systemd), then python3 with the
# 'dbus' module (dbus-python). The next tool is tried when one is missing or its call
# fails. 'qdbus' (qdbus6, qdbus-qt6, qdbus-qt5) is deliberately NOT used: it cannot pass
# the argument types of these methods ('a(ai)', and 'ai' for the old 'setForeignShortcut')
# and fails with "Sorry, can't pass arg of type ..." whatever the syntax. Do not add it.
#
# Why 'setForeignShortcutKeys' and not 'setShortcutKeys': both change the service's
# registry and rewrite 'kglobalshortcutsrc', but only 'setForeignShortcutKeys' sends the
# 'yourShortcutsChanged' signal to the program that owns the action. KWin's task switcher
# keeps its own copy of its actions' keys and refreshes it only on that signal; after
# 'setShortcutKeys' the switcher holds stale keys and its window never appears (each key
# press jumps straight to the next window). See 'docs/plasma-shortcuts-dbus.md' in the repository.
#
# "Foreign" means "another program's action": this script is an outsider changing actions that
# a running KWin or plasmashell owns, and the signal is how the owner hears of it. Neither
# setter creates an action: on a name the service does not know, both change nothing (hence
# the read-back). See "Which setter is for whom" and "Creating a shortcut that does not exist
# yet" in that document.
#
# FOUR INTEGERS PER KEY, ALWAYS. A key struct with fewer than four integers, sent to
# 'setForeignShortcutKeys', aborts 'kwin_wayland' and ends the whole session on KDE
# Frameworks releases before the fix of KDE bug 524700
# (https://bugs.kde.org/show_bug.cgi?id=524700, fixed in frameworks kglobalaccel commit
# 3a8789dd on the 6.24 branch). This script pads every key to four integers and refuses
# a key with more than four.

# The per-tool functions below are called by name ("${tool}_${kind}") in run_with_tools.
# shellcheck disable=SC2329

dbus_dest='org.kde.kglobalaccel'
dbus_path='/kglobalaccel'
dbus_iface='org.kde.KGlobalAccel'
call_timeout_s=10

usage() {
    echo "Usage: ${0##*/} get|get-default <component> <action>" >&2
    echo "       ${0##*/} set <component> <action> [<key> ...]" >&2
    echo "A key is an integer, or up to four integers joined by commas." >&2
    exit 1
}

# Normalize one key argument to exactly four comma-joined integers.
normalize_key() {
    local key_arg="$1"
    local -a parts
    IFS=',' read -r -a parts <<< "${key_arg// /}"
    if [ "${#parts[@]}" -lt 1 ] || [ "${#parts[@]}" -gt 4 ]; then
        echo "Not a key: '${key_arg}' (one to four integers joined by commas)." >&2
        return 1
    fi
    local part
    for part in "${parts[@]}"; do
        if ! [[ "$part" =~ ^-?[0-9]+$ ]]; then
            echo "Not a key: '${key_arg}' (one to four integers joined by commas)." >&2
            return 1
        fi
    done
    while [ "${#parts[@]}" -lt 4 ]; do
        parts+=(0)
    done
    local IFS=','
    echo "${parts[*]}"
}

# ---- gdbus ---------------------------------------------------------------------------

# The keys as GVariant text: '[([a, b, c, d],), ...]', or '@a(ai) []' for no keys.
gvariant_keys() {
    if [ "$#" -eq 0 ]; then
        echo '@a(ai) []'
        return
    fi
    local text='[' key sep=''
    for key in "$@"; do
        text+="${sep}([${key//,/, }],)"
        sep=', '
    done
    echo "${text}]"
}

# A string as GVariant text: in single quotes, with backslashes and quotes escaped.
gvariant_str() {
    local text="${1//\\/\\\\}"
    text="${text//\'/\\\'}"
    printf "'%s'" "$text"
}

# Print the four-integer lists found in gdbus output, one per line, comma-joined.
gdbus_keys_out() {
    grep -o '\[ *-\{0,1\}[0-9][-0-9, ]*\]' | tr -d '[] '
}

gdbus_read() {   # gdbus_read <method> <component> <action>
    local reply
    reply=$(gdbus call --session --timeout "$call_timeout_s" --dest "$dbus_dest" \
        --object-path "$dbus_path" --method "${dbus_iface}.$1" \
        "[$(gvariant_str "$2"), $(gvariant_str "$3"), '', '']") || return 1
    printf '%s\n' "$reply" | gdbus_keys_out
    return 0
}

gdbus_set() {    # gdbus_set <component> <action> [<normalized key> ...]
    local component="$1" action="$2"
    shift 2
    gdbus call --session --timeout "$call_timeout_s" --dest "$dbus_dest" \
        --object-path "$dbus_path" --method "${dbus_iface}.setForeignShortcutKeys" \
        "[$(gvariant_str "$component"), $(gvariant_str "$action"), '', '']" \
        "$(gvariant_keys "$@")" > /dev/null
}

# ---- busctl --------------------------------------------------------------------------

# busctl prints 'a(ai) 2 4 16777250 0 0 0 4 150994992 0 0 0': the count of structs, then
# for each struct the count of its integers and the integers.
busctl_keys_out() {
    awk '{
        if ($1 != "a(ai)") { exit 1 }
        pos = 3
        for (s = 0; s < $2; s++) {
            n = $(pos); line = ""
            for (i = 1; i <= n; i++) { line = line (i > 1 ? "," : "") $(pos + i) }
            print line
            pos += n + 1
        }
    }'
}

busctl_read() {   # busctl_read <method> <component> <action>
    local reply
    reply=$(busctl --user --timeout="$call_timeout_s" call "$dbus_dest" "$dbus_path" \
        "$dbus_iface" "$1" as 4 "$2" "$3" '' '') || return 1
    printf '%s\n' "$reply" | busctl_keys_out
}

busctl_set() {    # busctl_set <component> <action> [<normalized key> ...]
    local component="$1" action="$2"
    shift 2
    local -a key_args=("$#")
    local key
    local -a ints
    for key in "$@"; do
        IFS=',' read -r -a ints <<< "$key"
        key_args+=(4 "${ints[@]}")
    done
    busctl --user --timeout="$call_timeout_s" call "$dbus_dest" "$dbus_path" "$dbus_iface" \
        setForeignShortcutKeys 'asa(ai)' 4 "$component" "$action" '' '' "${key_args[@]}" \
        > /dev/null
}

# ---- python3 with dbus-python --------------------------------------------------------

# '-I' on each 'python3 -c': with '-c' Python puts the working folder first on the module
# path, so a stray 'dbus.py' in the folder this script was started from would be imported.
# The lines need nothing from the environment; 'dbus' comes from site-packages.
python_has_dbus() {
    command -v python3 > /dev/null 2>&1 && python3 -I -c 'import dbus' > /dev/null 2>&1
}

# shellcheck disable=SC2016
python_code='
import sys
try:
    import dbus
    mode, method, component, action = sys.argv[1:5]
    proxy = dbus.SessionBus().get_object(sys.argv[5], sys.argv[6])
    iface = dbus.Interface(proxy, sys.argv[7])
    action_id = dbus.Array([component, action, "", ""], signature="s")
    timeout_s = float(sys.argv[8])
    if mode == "read":
        # Each key is a struct holding one array of four integers.
        for key_struct in getattr(iface, method)(action_id, timeout=timeout_s):
            print(",".join(str(int(value)) for value in key_struct[0]))
    else:
        keys = dbus.Array([dbus.Struct([dbus.Array([int(value) for value in key.split(",")],
                            signature="i")]) for key in sys.argv[9:]], signature="(ai)")
        iface.setForeignShortcutKeys(action_id, keys, timeout=timeout_s)
except Exception as call_err:
    sys.stderr.write("python3 dbus call failed: %s\n" % call_err)
    sys.exit(1)'

python_read() {   # python_read <method> <component> <action>
    python3 -I -c "$python_code" read "$1" "$2" "$3" \
        "$dbus_dest" "$dbus_path" "$dbus_iface" "$call_timeout_s"
}

python_set() {    # python_set <component> <action> [<normalized key> ...]
    local component="$1" action="$2"
    shift 2
    python3 -I -c "$python_code" set setForeignShortcutKeys "$component" "$action" \
        "$dbus_dest" "$dbus_path" "$dbus_iface" "$call_timeout_s" "$@" > /dev/null
}

# ---- tool choice ---------------------------------------------------------------------

tool_present() {
    case "$1" in
        python) python_has_dbus ;;
        *) command -v "$1" > /dev/null 2>&1 ;;
    esac
}

tools_lst=(gdbus busctl python)

# run_with_tools <read|set> <args...>: the first present tool whose call succeeds.
# Prints the call's output; returns 2 when no tool is present, 4 when every one failed.
run_with_tools() {
    local kind="$1"
    shift
    local tool found=false output
    for tool in "${tools_lst[@]}"; do
        tool_present "$tool" || continue
        found=true
        if output=$("${tool}_${kind}" "$@"); then
            [ -n "$output" ] && printf '%s\n' "$output"
            return 0
        fi
        echo "The shortcut service call through '${tool}' failed; trying the next tool." >&2
    done
    if ! $found; then
        echo "No tool to call the shortcut service: need 'gdbus', 'busctl'," \
            "or 'python3' with the 'dbus' module." >&2
        return 2
    fi
    echo "Could not reach the shortcut service '${dbus_dest}' on the session bus." >&2
    return 4
}

# ---- main ----------------------------------------------------------------------------

[ "$#" -ge 3 ] || usage
mode="$1" component="$2" action="$3"
shift 3
if [ -z "$component" ] || [ -z "$action" ]; then
    usage
fi

case "$mode" in
    get)
        [ "$#" -eq 0 ] || usage
        run_with_tools read shortcutKeys "$component" "$action"
        exit $?
        ;;
    get-default)
        [ "$#" -eq 0 ] || usage
        run_with_tools read defaultShortcutKeys "$component" "$action"
        exit $?
        ;;
    set)
        wanted_keys_lst=()
        for key_arg in "$@"; do
            key_norm=$(normalize_key "$key_arg") || exit 1
            wanted_keys_lst+=("$key_norm")
        done
        run_with_tools set "$component" "$action" "${wanted_keys_lst[@]}" || exit $?
        read_back=$(run_with_tools read shortcutKeys "$component" "$action") || exit $?
        wanted_text=""
        if [ "${#wanted_keys_lst[@]}" -gt 0 ]; then
            wanted_text=$(printf '%s\n' "${wanted_keys_lst[@]}")
        fi
        [ -n "$read_back" ] && printf '%s\n' "$read_back"
        # Compared without regard to order: the service keeps a key the action already had
        # in its place and adds new ones after it (asked for Meta, Alt+F1 while the action
        # held Alt+F1, it reports Alt+F1, Meta), and the order changes nothing in use.
        if [ "$(printf '%s\n' "$read_back" | sort)" != "$(printf '%s\n' "$wanted_text" | sort)" ]
        then
            echo "Shortcut '${component}' '${action}' did not take the keys:" \
                "asked for '${wanted_text//$'\n'/ }', the service reports" \
                "'${read_back//$'\n'/ }'. A wrong action name changes nothing, and a key" \
                "that another shortcut holds comes back as zeros." >&2
            exit 3
        fi
        exit 0
        ;;
    *)
        usage
        ;;
esac

# End of file #
