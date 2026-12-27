# Geany

For the Geany code editor.

| You press | It does | Without this keymap |
|---|---|---|
| Cmd+Comma | Opens the preferences | Goes to the previous marker |
| Shift+Cmd+Z | Redoes | Nothing |
| Cmd+Option+F | Opens Replace | Nothing |
| Control+G | Goes to the line number field in the toolbar | Nothing in the app; KDE Plasma 6 opens its Grid View |

```python
###  Geany  ###
usr_is_geany                    = matchProps(clas="^geany$")
keymap("User app: Geany", {
    C("RC-comma"):              C("C-Alt-p"),                   # Open preferences
    C("Shift-RC-z"):            C("C-y"),                       # Redo
    C("RC-Alt-f"):              C("C-h"),                       # Find and replace
    C("Super-g"):               C("C-l"),                       # Go to line
}, when = lambda ctx:
    cnfg.screen_has_focus and
    ctx_ovl_macos_globals and
    usr_is_geany(ctx) )
```

Tried in the app: yes, on Fedora 45 with KDE Plasma.  
Shortcuts taken from: the source of Geany (`keybindings.c`).

[How to use this](README.md#how-to-add-one)
