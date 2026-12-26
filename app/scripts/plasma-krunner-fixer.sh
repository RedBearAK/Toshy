#!/usr/bin/env bash

# Script to make 'krunner' in KDE Plasma have the settings I want

KDE_ver="$KDE_SESSION_VERSION"

# Check if we're actually in KDE
if [ -z "$KDE_ver" ]; then
    echo "KDE_SESSION_VERSION is not set or is empty. Not in KDE? Exiting."
    exit 1
else
    # Single quotes inside double quotes do not block variable expansion
    echo "Detected KDE_SESSION_VERSION: '${KDE_ver}'"
    kwriteconfig_cmd="kwriteconfig${KDE_ver}"
fi

# See if the relevant 'kwriteconfig' command variation is available
if ! command -v "$kwriteconfig_cmd" > /dev/null 2>&1; then
    echo "The necessary '$kwriteconfig_cmd' is missing."
    exit 1
fi

# KRunner stays running in the background ('krunner --daemon') and reads 'krunnerrc' again only
# on a KConfig change signal, the one System Settings sends on Apply. This sends it, and prints
# nothing. Returns 1 when no tool could send it.
#
# The option '--notify' of 'kwriteconfig6' sends the same signal, but it is missing on Plasma 5
# and early Plasma 6, and it sends nothing for a value that is already in the file, so running
# this script again would not reach a KRunner that missed the change.
#
# The signal maps each group to the names of its changed keys, as arrays of bytes. Only the name
# below is looked at (by plasmashell, before Plasma 6.7). The nested group is written with KConfig's
# separator, the character 0x1d. Given a text it cannot parse, 'gdbus' sends that text as a plain
# string, which nobody reads, and still reports success: check any edit with 'dbus-monitor'.
notify_krunner() {
    # 'ActivateWhenTypingOnDesktop', one number for each byte
    local -a key_bytes=(65 99 116 105 118 97 116 101 87 104 101 110 84 121 112
        105 110 103 79 110 68 101 115 107 116 111 112)
    local byte_list
    byte_list="$(IFS=','; echo "${key_bytes[*]}")"

    if command -v gdbus > /dev/null 2>&1; then
        gdbus emit --session --object-path /krunnerrc \
            --signal org.kde.kconfig.notify.ConfigChanged \
            "@a{saay} {'General': [[${byte_list}]], 'Plugins': [], 'Plugins\\u001dFavorites': []}" \
            > /dev/null 2>&1 && return 0
    fi
    if command -v busctl > /dev/null 2>&1; then
        busctl --user emit /krunnerrc org.kde.kconfig.notify ConfigChanged 'a{saay}' 3 \
            General 1 "${#key_bytes[@]}" "${key_bytes[@]}" Plugins 0 $'Plugins\x1dFavorites' 0 \
            > /dev/null 2>&1 && return 0
    fi
    return 1
}

# Only try to do this in KDE 5 or 6
if [ "$KDE_ver" = "5" ] || [ "$KDE_ver" = "6" ]; then

    echo "Setting up 'krunner' the way I like it..."

    # Any command below that fails is noted, and the others still run
    write_failed=''
    trap 'write_failed=yes' ERR

    # Plasma 5 has other names for the history setting and for three of the search plugins
    if [ "$KDE_ver" = "5" ]; then
        history_key='HistoryEnabled'
        history_off='false'
        bookmarks_id='bookmarks'
        documents_id='recentdocuments'
        webshortcuts_id='webshortcuts'
    else
        history_key='historyBehavior'
        history_off='Disabled'
        bookmarks_id='krunner_bookmarksrunner'
        documents_id='krunner_recentdocuments'
        webshortcuts_id='krunner_webshortcuts'
    fi

    # [General]
    # ActivateWhenTypingOnDesktop=false     (no longer read by Plasma 6.7 and later)
    # font=Noto Sans,20,-1,5,60,0,0,0,0,0
    # historyBehavior=Disabled              (Plasma 5: HistoryEnabled=false)
    # migrated=false

    "$kwriteconfig_cmd" --file krunnerrc --group "General" --key "ActivateWhenTypingOnDesktop" 'false'
    "$kwriteconfig_cmd" --file krunnerrc --group "General" --key "$history_key" "$history_off"

    # [Plugins]
    # browserhistoryEnabled=false
    # browsertabsEnabled=false
    # krunner_bookmarksrunnerEnabled=false
    # krunner_recentdocumentsEnabled=false
    # krunner_webshortcutsEnabled=false
    # org.kde.activities2Enabled=false

    "$kwriteconfig_cmd" --file krunnerrc --group "Plugins" --key "browserhistoryEnabled" 'false'
    "$kwriteconfig_cmd" --file krunnerrc --group "Plugins" --key "browsertabsEnabled" 'false'
    "$kwriteconfig_cmd" --file krunnerrc --group "Plugins" --key "${bookmarks_id}Enabled" 'false'
    "$kwriteconfig_cmd" --file krunnerrc --group "Plugins" --key "${documents_id}Enabled" 'false'
    "$kwriteconfig_cmd" --file krunnerrc --group "Plugins" --key "${webshortcuts_id}Enabled" 'false'
    "$kwriteconfig_cmd" --file krunnerrc --group "Plugins" --key "org.kde.activities2Enabled" 'false'

    # [Plugins][Favorites]                  (not known to Plasma 5)
    # plugins=krunner_sessions,krunner_services,krunner_systemsettings

    "$kwriteconfig_cmd" --file krunnerrc --group "Plugins" --group "Favorites" \
        --key "plugins" 'krunner_sessions,krunner_services,krunner_systemsettings'

    if notify_krunner; then
        echo "Told KRunner to read its settings again: they apply now."
    else
        echo "Could not reach KRunner over D-Bus: the settings apply at the next login."
    fi

    if [ -n "$write_failed" ]; then
        echo "Finished, but some settings could not be written."
        exit 1
    fi

    echo "Finished."

fi


