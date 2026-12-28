# The built-in terminal in VSCode

In a terminal app, Toshy leaves the physical Ctrl key as it is, so that Ctrl+C, Ctrl+R and the other
shell shortcuts work. In all other apps it becomes Super. VSCode has a terminal inside its window, and
from the outside it looks like the rest of the editor, so Ctrl+R in it does nothing.

VSCode can show in its window title which part of the window has the focus. With one setting, Toshy can
tell the built-in terminal from the rest and treat it like a terminal app.

- [Turning it on](#turning-it-on)
- [If you used the older fixes](#if-you-used-the-older-fixes)
- [What changes in the terminal](#what-changes-in-the-terminal)
- [What stays different](#what-stays-different)
- [If it does not work](#if-it-does-not-work)
- [Turning it off](#turning-it-off)

## Turning it on

1. In VSCode, press Shift+Cmd+P, type `Open User Settings (JSON)` and press Return.
2. Add this line inside the outer braces. The line above it needs a comma at its end.

   ```json
   "window.title": "${dirty}${activeEditorShort}${separator}${rootName}${separator}${profileName}${separator}${appName}${separator}[focus:${focusedView}]",
   ```

   This is the usual title of VSCode 1.143 with `[focus:...]` added. If you already have a `window.title`
   setting, add `${separator}[focus:${focusedView}]` at the end of yours instead. It must be the last part.
3. Save the file. It works right away, in all windows.

Click in the terminal and look at the title of the window. It should now end in `[focus:Terminal]`. In
the text it ends in `[focus:Text Editor]`.

## If you used the older fixes

The Toshy Wiki has [an article](https://github.com/RedBearAK/toshy/wiki/Embedded-terminal-in-VSCode-and-variants)
with shortcuts for the terminal that you add to VSCode's `keybindings.json`. They were made for a Toshy that
can't recognize the terminal, and they get in the way of this setting. Remove them before you turn it on:

1. In VSCode, press Shift+Cmd+P, type `Open Keyboard Shortcuts (JSON)` and press Return. Delete the entries
   from the article, or put `//` in front of their lines, and save the file.
2. If you added the `terminal.integrated.commandsToSkipShell` lines from the article to your user settings,
   delete them if you want Ctrl+B to reach the shell. With them, Ctrl+B and Cmd+B both show or hide the sidebar.
3. If you added the article's keymap "User overrides: VSCodes overrides for not Chromebook/IBM" to your Toshy
   config, delete it and restart Toshy.

These are the entries that do harm:

| Entry | What goes wrong with the setting |
|---|---|
| `ctrl+c` | Ctrl+C and Cmd+Dot copy and don't interrupt the program |
| `ctrl+backspace` | Option+Delete deletes to the start of the line, not one word |
| `ctrl+v` | Ctrl+V pastes and doesn't reach the shell |
| `ctrl+l` | Ctrl+L clears VSCode's terminal and doesn't reach the program |

The others are no longer needed.

## What changes in the terminal

Key names are those of an Apple keyboard. On a PC keyboard, use the keys in the same places.

| You press | With the setting | Without it |
|---|---|---|
| Ctrl+R, Ctrl+L, Ctrl+Z, Ctrl+D and most others | The shell or program gets them | Nothing, a desktop shortcut, or a cursor or delete key |
| Ctrl+C | Interrupts the program | The same |
| Ctrl+E, Ctrl+F, Ctrl+P | End, Right and Up, as in the shell | The same |
| Cmd+C | Copies the selected text | The same |
| Cmd+V | Pastes | Goes to the shell as Ctrl+V |
| Cmd+Dot | Interrupts the program | Goes to VSCode as Ctrl+Dot |
| Cmd+Delete (Backspace) | Deletes to the start of the line | Deletes one character |
| Option+Delete (Backspace) | Deletes the word to the left | The same |

Nothing changes in the text, the file tree and the other parts of the window.

## What stays different

- **Ctrl+E, Ctrl+F and Ctrl+P** open things in VSCode even when the terminal has the focus, so programs in
  the terminal never see them. Toshy sends End, Right and Up instead. That is right in a shell, but not in
  `vim` or `less`.
- **Ctrl+G, Ctrl+J, Ctrl+K, Ctrl+M and Ctrl+Grave** are VSCode's own as well, and so is Ctrl+I where
  VSCode's chat is in use. Toshy doesn't change that.
- **Cmd+Forward Delete** deletes one character and not the rest of the line, because VSCode keeps Ctrl+K.
  Option+Forward Delete deletes the word to the right, as in a terminal app.
- **Cmd shortcuts reach the terminal as Ctrl** when VSCode doesn't take them. Cmd+B moves the cursor
  instead of hiding the sidebar, and Cmd+W deletes a word instead of closing the terminal. This is the same
  without the setting.
- **Shift+Ctrl shortcuts** are now VSCode's own. Shift+Ctrl+W closes the window, for example.
- **The terminal's find box** has the same window title as the terminal. Cmd+Delete does nothing in it,
  Ctrl+A selects everything, and Ctrl+W closes the open file.
- **Characters typed with Option** (Toshy's special characters, and those of your keyboard layout on the left
  Option key) are off in a recognized terminal, as in other terminals.
- **A terminal in the editor area** (a tab next to your files) has no name in the title, so Toshy doesn't
  recognize it.
- **A Ctrl key that is held** while the focus moves keeps its meaning until you release it.

## If it does not work

- The title must end in `[focus:` and the name of the terminal in VSCode's language. Toshy knows the names
  from VSCode's own language packs. For another language, add the name to `vscode_terminal_names` in the
  Toshy config.
- The "VSCode shortcuts" preference in Toshy must be on. It is on by default.

VSCodium, Cursor, Windsurf, Kiro and other editors made from VSCode should have the same setting. This was
tried in VSCodium 1.143.

## Turning it off

Delete the line from the settings, or take the `[focus:...]` part out of it. Then everything is as before.
