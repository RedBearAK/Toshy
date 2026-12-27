# VLC

For the VLC media player.

| You press | It does | Without this keymap |
|---|---|---|
| Cmd+Comma | Opens the preferences | Nothing |

```python
###  VLC media player  ###
usr_is_vlc                      = matchProps(clas="^(org.videolan.)?vlc$")
keymap("User app: VLC", {
    C("RC-comma"):              C("C-p"),                       # Open preferences
}, when = lambda ctx:
    cnfg.screen_has_focus and
    ctx_ovl_macos_globals and
    usr_is_vlc(ctx) )
```

Tried in the app: yes, on Fedora 45 with KDE Plasma.  
Shortcuts taken from: the source of VLC 3.0 (`menus.cpp`).

[How to use this](README.md#how-to-add-one)
