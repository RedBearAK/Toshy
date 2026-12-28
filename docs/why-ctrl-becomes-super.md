# Why the Ctrl key becomes Super in GUI apps

Toshy moves the modifier keys differently in terminals and in all other apps ("GUI apps"). In a
terminal the physical left Ctrl key stays Ctrl. In a GUI app it becomes Super (also called Meta or
Win). That can look contrived, and it is fair to ask whether one set of modmaps could serve every
app. This document explains what the difference does, what the alternatives would cost, and why it
has stayed.

- [The short version](#the-short-version)
- [What is different, exactly](#what-is-different-exactly)
- [Why terminals need a real Ctrl key](#why-terminals-need-a-real-ctrl-key)
- [What Super does for GUI apps](#what-super-does-for-gui-apps)
- [The alternatives](#the-alternatives)
- [What the split costs](#what-the-split-costs)
- [Changing it for some apps](#changing-it-for-some-apps)

## The short version

The Cmd key is in the same place everywhere, so the Mac-like shortcuts don't depend on the split. The
question is only what the *Ctrl* key should be in a GUI app. Toshy makes it Super there, and the main
thing that would be lost without that is **a key that can be held down as Super**. The desktop's own
shortcuts, such as Super with an arrow key or a number, need one.

A tap on Super, which opens the launcher or overview on many desktops, is not the problem. Toshy can
already put that tap on a key next to the space bar.

The alternatives below can be made to work. Each one gives up the held Super key, and none makes the
config much simpler, so the split stays.

## What is different, exactly

This is what the keys become with the default options.

| Keyboard type | Physical key | In GUI apps | In terminals |
|---|---|---|---|
| Windows, Mac | left Ctrl | Super | Ctrl |
| Windows, Mac | right Ctrl | right Super | left Ctrl |
| IBM | Caps Lock | Super | Alt |
| IBM | left Ctrl | Alt | Ctrl |
| Chromebook | Search | Super | Alt |
| Chromebook | left Ctrl | Alt | Ctrl |

The keys next to the space bar are the same in both groups. Some options change the table:

- With the multi-language option on, the right Ctrl key is left alone in GUI apps.
- The Caps Lock modes that swap the roles of Caps Lock and Ctrl move the left Ctrl row to Caps Lock.

On IBM and Chromebook keyboards two keys trade places. A single set of modmaps would have to give up
the Option key's place in GUI apps, or the Ctrl key's place in terminals.

## Why terminals need a real Ctrl key

Programs in a terminal use Ctrl all the time: Ctrl+C interrupts, Ctrl+D ends the input, Ctrl+R
searches the history, and editors and `tmux` have many more. If the key were Super there, every one
of those would need a remap back to Ctrl.

This doesn't collide with Cmd. The Cmd key is really the *right* Ctrl key in disguise, and Toshy can
tell left from right. In the config, `RC-` is Cmd and `LC-` is the physical Ctrl key in a terminal.

## What Super does for GUI apps

**It gives you a Super key to hold.** On a Windows keyboard the key labelled Win is used as Option,
and on a Mac keyboard the Command key is used as Cmd. That leaves no other key that can be held as
Super. The options `l_cmd_is_sup_and_cmd` and `l_opt_is_sup_and_opt` bring back the tap, but when the
key is held it is still Cmd or Option.

**It keeps Ctrl shortcuts away from the app.** Many shortcuts have no remap, and the app would act on
them if the key were Ctrl. Ctrl+W would close the tab and Ctrl+Q would quit, just like Cmd+W and
Cmd+Q. On a Mac those two usually do nothing.

This is partly a coincidence, and it doesn't mean that nothing happens. The shortcut goes to the
desktop as Super+W or Super+Q, and desktops have plenty of Super shortcuts of their own. Ctrl+L
becomes Super+L, for example, which locks the screen on many desktops. The Super shortcuts are just
different ones, and less likely to act on your document.

**It keeps the letter from being typed.** Super is a modifier that apps know. An app that receives
Super+W doesn't insert a "w".

**It tells the remaps apart.** The text editing shortcuts that macOS has on Ctrl, such as Ctrl+A for
the start of the line, are in the keymap called "General GUI". Despite its name, that keymap is active
in terminals too. Its `Super-` remaps don't get in the way there, because the key isn't Super in a
terminal. Written with `LC-`, they would take over Ctrl+D, Ctrl+B and others in every terminal.

## The alternatives

### One set of modmaps, with a real Ctrl key everywhere

All the `Super-` remaps for GUI apps would become `LC-` remaps.

- For: the key means the same thing in every window. Ctrl works as the app expects in the terminal
  inside a code editor, in IDEs and in games.
- Against: no key can be held as Super. Ctrl+W and Ctrl+Q act like Cmd+W and Cmd+Q. Ctrl+click and
  Ctrl+scroll do whatever the app has on them.
- The split doesn't go away. It moves from the modmaps to the keymaps, which need a "not in
  terminals" condition for the text editing shortcuts.
- Keymaps that users wrote with `Super-` for GUI apps stop matching, without a message.

The shortcuts that act like Cmd could be blocked with remaps that do nothing. That blocks them for
the people who want a real Ctrl key as well.

### A "fake" modifier that only the keymapper knows

The keymapper reserves a few key codes for this (`V_FAKEY`, `V_PLAID` and others). They never reach
the system. The Ctrl key could become one of those in GUI apps, so that it does nothing unless there
is a remap for it. A config can define such a modifier with `add_modifier()`.

- For: Ctrl is out of the way for certain, and not by coincidence.
- Because apps don't see the modifier, Ctrl+W without a remap types a "w". A generated keymap that
  covers all the keys solves this by catching every combination that has no remap of its own.
- Mouse clicks and scrolling don't go through keymaps. With the fake modifier held, Ctrl+click is a
  plain click. (Cmd+click and Cmd+scroll are not affected, because Cmd is a real modifier.)
- Against: no key can be held as Super, and there are still two sets of modmaps.

### Side by side

| | Super (as it is) | Real Ctrl everywhere | Fake modifier |
|---|---|---|---|
| Key that can be held as Super | yes, in GUI apps | none | none |
| Ctrl+W without a remap | the desktop's Super+W | closes the tab or window | nothing, with the generated keymap |
| Ctrl+click | the desktop's Super+click | the app's Ctrl+click | a plain click |
| Sets of modmaps | two | one | two |
| Users' own `Super-` keymaps | keep working | must be rewritten | must be rewritten |

## What the split costs

- **There is no held Super key in terminals.** A desktop shortcut that uses Super needs a remap to
  work from a terminal. Toshy has them for switching workspaces on many desktops. To add another one,
  write a keymap for terminals with `LC-` on the left and `Super-` on the right.
- **A held key keeps its meaning.** What the Ctrl key becomes is decided when it is pressed. If the
  focus moves between a terminal and a GUI app while it is held, it stays what it was until it is
  released.
- **Some remaps are written twice**, once with `LC-` for terminals and once with `Super-` for GUI
  apps.

## Changing it for some apps

If an app should have a real Ctrl key for certain shortcuts, a keymap can give them back one by one.
This goes in the `user_apps` slice of the config file, which is kept when Toshy is reinstalled:

```python
keymap("User overrides: real Ctrl shortcuts", {
    C("Super-r"):               C("C-r"),
    C("Super-w"):               C("C-w"),
}, when = lambda ctx:
    cnfg.screen_has_focus and
    matchProps(clas="^my-editor$")(ctx)
)
```

Replace `my-editor` with the app's name (its "app class"). The [`app-keymaps`](app-keymaps) folder explains how
to find it, and has more examples.
