#!/usr/bin/env bash

# Do this in ExecStartPre to help the config service script


# The session environment gate ('toshy-session-env.service') runs before this unit and mostly
# leaves this loop nothing to wait for, but it lets the services through on purpose on a soft
# ready (XDG_SESSION_TYPE may still be empty); when the loop still waits, one "Toshy start
# canary" line says so (evidence for removing the loop in a later release).
canary_said=''
# shellcheck disable=SC2034
for _ in {1..10}; do
    if systemctl --user --quiet is-active graphical-session.target; then
        break
    elif [ -f "${XDG_RUNTIME_DIR}/toshy-service-config.start" ]; then
        break
    elif [ -n "$XDG_SESSION_TYPE" ]; then
        break
    fi
    if [ -z "$canary_said" ]; then
        canary_said='yes'
        echo "Toshy start canary: the config service's start check waits (XDG_SESSION_TYPE" \
                "empty, no first-start marker, 'graphical-session.target' not active; up to" \
                "5 s) after the session environment gate let the services through."
    fi
    sleep 0.5
done
