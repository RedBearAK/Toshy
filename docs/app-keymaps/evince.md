# Evince

For Evince, the older GNOME document viewer.

| You press | It does | Without this keymap |
|---|---|---|
| Cmd+I | Shows the document's properties | Inverts the colors |
| Cmd+Left Bracket | Goes back in history | Nothing |
| Cmd+Right Bracket | Goes forward in history | Nothing |

```python
###  Evince (GNOME Document Viewer)  ###
usr_is_evince                   = matchProps(clas="^(org.gnome.)?evince$")
keymap("User app: Evince", {
    C("RC-i"):                  C("Alt-Enter"),                 # Document properties
    C("RC-Left_Brace"):         C("Alt-p"),                     # Go back in history
    C("RC-Right_Brace"):        C("Alt-n"),                     # Go forward in history
}, when = lambda ctx:
    cnfg.screen_has_focus and
    ctx_ovl_macos_globals and
    usr_is_evince(ctx) )
```

Tried in the app: yes, on Fedora 45 with KDE Plasma.  
Shortcuts taken from: the source of Evince (`ev-application.c`).

[How to use this](README.md#how-to-add-one)
