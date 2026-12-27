# Pluma

For Pluma, the MATE text editor.

| You press | It does | Without this keymap |
|---|---|---|
| Cmd+Option+F | Opens Replace | Nothing |
| Control+G | Opens Go to Line | Nothing in the app; KDE Plasma 6 opens its Grid View |

```python
###  Pluma (MATE text editor)  ###
usr_is_pluma                    = matchProps(clas="^pluma$")
keymap("User app: Pluma", {
    C("RC-Alt-f"):              C("C-h"),                       # Find and replace
    C("Super-g"):               C("C-i"),                       # Go to line
}, when = lambda ctx:
    cnfg.screen_has_focus and
    ctx_ovl_macos_globals and
    usr_is_pluma(ctx) )
```

In a Wayland session, Pluma's own Go to Line box may not show up, with or without this keymap. It works when Pluma runs under X11.

Tried in the app: yes, on Fedora 45 with KDE Plasma.  
Shortcuts taken from: the source of Pluma (`pluma-ui.h`).

[How to use this](README.md#how-to-add-one)
