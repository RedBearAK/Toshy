# Mousepad

For Mousepad, the Xfce text editor.

| You press | It does | Without this keymap |
|---|---|---|
| Shift+Cmd+Z | Redoes | Nothing |
| Cmd+Option+F | Opens Find and Replace | Nothing |
| Control+G | Opens Go To | Nothing in the app; KDE Plasma 6 opens its Grid View |
| Cmd+T | Opens a new document | Swaps the letters next to the cursor |

```python
###  Mousepad (Xfce text editor)  ###
usr_is_mousepad                 = matchProps(clas="^(org.xfce.)?mousepad$")
keymap("User app: Mousepad", {
    C("Shift-RC-z"):            C("C-y"),                       # Redo
    C("RC-Alt-f"):              C("C-r"),                       # Find and replace
    C("Super-g"):               C("C-l"),                       # Go to line
    C("RC-t"):                  C("C-n"),                       # New document
}, when = lambda ctx:
    cnfg.screen_has_focus and
    ctx_ovl_macos_globals and
    usr_is_mousepad(ctx) )
```

Tried in the app: yes, on Fedora 45 with KDE Plasma.  
Shortcuts taken from: the source of Mousepad (`mousepad-application.c`).

[How to use this](README.md#how-to-add-one)
