"""
Building blocks of the Tk preferences app: headings, '?' buttons, the help window, and a page
that scrolls when the screen is too short for it.

toshy_gui/gui_tk/tk_widgets.py
"""

__version__ = '20261226'

import tkinter as tk

from tkinter import ttk

HELP_WRAP       = '330p'
HELP_ALLOWANCE  = 80        # pixels of the screen's height left free by a help window


def add_help_button(row, title: 'str', text: 'str'):
    """A '?' button at the right end of 'row' that shows the help text of an item."""
    button = ttk.Button(row, text='?', width=2,
                        command=lambda: show_help(row.winfo_toplevel(), title, text))
    button.pack(side=tk.RIGHT, padx=('8p', 0))
    return button


def add_heading(parent, text: 'str', help_title: 'str' = '', help_text: 'str' = ''):
    """A group heading, with a '?' button if there is a help text."""
    row = ttk.Frame(parent)
    row.pack(fill=tk.X, pady=('5p', '2p'))
    ttk.Label(row, text=text, style='Heading.TLabel').pack(side=tk.LEFT)
    if help_text:
        add_help_button(row, help_title, help_text)
    return row


class Columns(ttk.Frame):
    """Two columns of the same width: 'left' and 'right'."""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.left, self.right = ttk.Frame(self), ttk.Frame(self)
        self.left.grid(row=0, column=0, sticky='new')
        self.right.grid(row=0, column=1, sticky='new', padx=('12p', 0))
        self.columnconfigure(0, weight=1, uniform='columns')
        self.columnconfigure(1, weight=1, uniform='columns')
        app.wide_parts.append(self)

    def stack(self):
        """For a screen that is too narrow: the right column goes below the left one."""
        self.right.grid(row=1, column=0, padx=0)
        self.columnconfigure(1, weight=0, uniform='')


def show_help(parent, title: 'str', text: 'str'):
    """The help window. Escape, Return, Ctrl+W and the OK button close it. The text scrolls when
    the screen is too short for it."""
    dialog = tk.Toplevel(parent)
    dialog.withdraw()
    dialog.title('Toshy Preferences Help')
    dialog.transient(parent)
    dialog.resizable(False, False)
    frame = ttk.Frame(dialog, padding='15p')
    frame.pack(fill=tk.BOTH, expand=True)
    ttk.Label(frame, text=title, style='Heading.TLabel').pack(pady=(0, '9p'))
    ok_button = ttk.Button(frame, text='OK', width=10, style='Accent.TButton',
                            command=dialog.destroy)
    ok_button.pack(side=tk.BOTTOM, pady=('9p', 0))      # before the text, to keep its room
    page = ScrolledPage(frame)
    page.pack(fill=tk.BOTH, expand=True)
    ttk.Label(page.body, text=text, wraplength=HELP_WRAP, justify=tk.LEFT).pack(anchor=tk.W)
    for key in ('<Escape>', '<Return>', '<KP_Enter>', '<Control-w>'):
        dialog.bind(key, close_on_key)
    dialog.update_idletasks()
    width, height = dialog.winfo_reqwidth(), dialog.winfo_reqheight()
    most    = dialog.winfo_screenheight() - HELP_ALLOWANCE
    if height > most:
        width, height = width + page.scrollbar.winfo_reqwidth(), most
    left    = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
    top     = parent.winfo_rooty() + (parent.winfo_height() - height) // 3
    top     = min(top, dialog.winfo_screenheight() - height - HELP_ALLOWANCE // 2)
    dialog.geometry(f'{width}x{height}+{max(0, left)}+{max(0, top)}')
    dialog.deiconify()
    ok_button.focus_set()
    try:
        dialog.wait_visibility()
        dialog.grab_set()
    except tk.TclError:
        pass        # closed already, or another program holds the pointer: not modal then
    return dialog


def close_on_key(event):
    """Close the window of the event. "break" keeps the key from the bindings after this one."""
    event.widget.winfo_toplevel().destroy()
    return 'break'


class ScrolledPage(ttk.Frame):
    """A tab's page. Its content goes into 'body'. It asks for the size of the content, and shows
    a scrollbar when it gets less height than that."""

    def __init__(self, parent):
        super().__init__(parent)
        self.canvas     = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        self.scrollbar  = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.body       = ttk.Frame(self.canvas, padding='8p')
        self.body_item  = self.canvas.create_window(0, 0, window=self.body, anchor=tk.NW)
        self.body.bind('<Configure>', self._on_content_size)
        self.canvas.bind('<Configure>', self._on_page_size)
        # Buttons 4 and 5 are the wheel on X11 up to Tk 8.6, and MouseWheel is from 8.7 on
        toplevel = self.winfo_toplevel()
        for event, steps in (('<Button-4>', -3), ('<Button-5>', 3), ('<Prior>', -10), ('<Next>', 10)):
            toplevel.bind(event, lambda _event, steps=steps: self.scroll(steps), add=True)
        toplevel.bind('<MouseWheel>',
                        lambda event: self.scroll(-3 if event.delta > 0 else 3), add=True)

    def overflows(self) -> 'bool':
        return self.canvas.winfo_height() < self.body.winfo_reqheight()

    def _on_content_size(self, _event):
        self.canvas.configure(width=self.body.winfo_reqwidth(), height=self.body.winfo_reqheight(),
                                scrollregion=(0, 0, self.body.winfo_reqwidth(),
                                                self.body.winfo_reqheight()))

    def _on_page_size(self, event):
        self.canvas.itemconfigure(self.body_item, width=event.width)
        if self.overflows() and not self.scrollbar.winfo_manager():
            self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y, before=self.canvas)
        elif not self.overflows() and self.scrollbar.winfo_manager():
            self.scrollbar.pack_forget()
            self.canvas.yview_moveto(0)

    def scroll(self, steps: 'int'):
        """For the mouse wheel and the keyboard."""
        if self.canvas.winfo_viewable() and self.overflows():
            self.canvas.yview_scroll(steps, 'units')

# End of file #
