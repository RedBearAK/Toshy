#!/usr/bin/env bash

# Do this in ExecStartPre to help the config service script


# The session environment gate ('toshy-session-env.service') runs before this unit and should
# leave this loop nothing to wait for; when it still waits, one "Toshy start canary" line says
# so (evidence for removing the loop in a later release).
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
                "5 s); the session environment gate should have waited for this."
    fi
    sleep 0.5
done
