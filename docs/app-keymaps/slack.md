# Slack

For the Slack desktop app.

| You press | It does | Without this keymap |
|---|---|---|
| Cmd+Left Bracket | Goes back in history | Nothing |
| Cmd+Right Bracket | Goes forward in history | Nothing |

```python
###  Slack  ###
usr_is_slack                    = matchProps(clas="^(com.slack.)?slack$")
keymap("User app: Slack", {
    C("RC-Left_Brace"):         C("Alt-Left"),                  # Go back in history
    C("RC-Right_Brace"):        C("Alt-Right"),                 # Go forward in history
}, when = lambda ctx:
    cnfg.screen_has_focus and
    ctx_ovl_macos_globals and
    usr_is_slack(ctx) )
```

Tried in the app: no.  
Shortcuts taken from: Slack's help page on keyboard shortcuts.

[How to use this](README.md#how-to-add-one)
