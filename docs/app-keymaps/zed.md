# Zed

For the Zed code editor.

| You press | It does | Without this keymap |
|---|---|---|
| Cmd+G | Finds the next match | Opens Go to Line |
| Shift+Cmd+G | Finds the previous match | Opens the Git panel |
| Control+G | Opens Go to Line | Nothing in the app; KDE Plasma 6 opens its Grid View |
| Cmd+Dot | Shows code actions | Sends Escape |
| Cmd+Option+Left / Right | Goes to the previous / next tab | Moves by part of a word |
| Cmd+Option+Up / Down | Adds a cursor above / below | Nothing in the editor |
| Control+Cmd+Right / Left | Expands / shrinks the selection | Nothing in the app; KDE Plasma switches the virtual desktop |

```python
###  Zed code editor  ###
usr_is_zed                      = matchProps(clas="^dev.zed.Zed.*$")
keymap("User app: Zed", {
    C("RC-g"):                  C("F3"),                        # Find next
    C("Shift-RC-g"):            C("Shift-F3"),                  # Find previous
    C("Super-g"):               C("C-g"),                       # Go to line
    C("RC-Dot"):                C("C-Dot"),                     # Code actions, overriding the global Escape
    C("RC-Alt-Left"):           C("C-Page_Up"),                 # Go to prior tab
    C("RC-Alt-Right"):          C("C-Page_Down"),               # Go to next tab
    C("RC-Alt-Up"):             C("Shift-Alt-Up"),              # Add cursor above
    C("RC-Alt-Down"):           C("Shift-Alt-Down"),            # Add cursor below
    C("Super-RC-Right"):        C("Shift-Alt-Right"),           # Expand selection
    C("Super-RC-Left"):         C("Shift-Alt-Left"),            # Shrink selection
}, when = lambda ctx:
    cnfg.screen_has_focus and
    ctx_ovl_macos_globals and
    usr_is_zed(ctx) )
```

The keymap also applies while Zed's terminal panel has the focus.

Tried in the app: no.  
Shortcuts taken from: Zed's default keymaps for Linux and macOS.

[How to use this](README.md#how-to-add-one)
