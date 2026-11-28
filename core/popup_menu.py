"""
core/popup_menu.py
A small themed pop-up menu for the Clip Shelf.

Why not tkinter's own Menu? A native Windows menu opened from an always-on-top window could appear BEHIND the shelf
(reported: "the options get hidden behind the shelf"). This menu is a normal always-on-top window created after the
shelf, so it is always above it, uses the shelf's colours, opens away from the screen edge, and has in-place sub-menus
("Back" instead of fly-out windows). It closes when you pick something, press Esc, or move the mouse away.

Entries (tuples):
    ("cmd",   label, function)
    ("check", label, get_function, set_function)       tick box
    ("radio", label, is_selected_function, function)   one-of-many
    ("sub",   label, function_returning_entries)       opens a sub-list
    ("head",  label)                                   small caption
    ("sep",)
"""

import tkinter as tk


class PopupMenu:
    def __init__(self, root, get_palette, get_font_size):
        self.root = root
        self.get_palette = get_palette
        self.get_font_size = get_font_size
        self.top = None
        self.inner = None
        self._stack = []
        self._pos = (0, 0)
        self._outside = 0

    @property
    def is_open(self) -> bool:
        return self.top is not None

    # ------------------------------------------------------------------ #
    def show(self, entries, x: int, y: int) -> None:
        self.close()
        pal = self.get_palette()
        t = self.top = tk.Toplevel(self.root)
        t.withdraw()
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.configure(bg=pal["border"])
        self.inner = tk.Frame(t, bg=pal["hdr"])
        self.inner.pack(padx=1, pady=1)
        t.bind("<Escape>", lambda e: self.close())
        self._pos, self._stack, self._outside = (x, y), [], 0
        self._render(entries)
        self._place()
        t.deiconify()
        t.lift()
        t.after(150, self._watch)

    def close(self) -> None:
        t, self.top = self.top, None
        if t is not None:
            try:
                t.destroy()
            except tk.TclError:
                pass

    # ------------------------------------------------------------------ #
    def _render(self, entries) -> None:
        pal, fs = self.get_palette(), int(self.get_font_size())
        for w in list(self.inner.winfo_children()):
            w.destroy()
        if self._stack:
            self._row("\u2039  Back", self._back, pal, fs, bold=True)
        for e in entries:
            kind = e[0]
            if kind == "sep":
                tk.Frame(self.inner, height=1, bg=pal["border"]).pack(fill="x", padx=6, pady=3)
            elif kind == "head":
                tk.Label(self.inner, text=e[1], bg=pal["hdr"], fg=pal["muted"], font=("Segoe UI", max(fs - 2, 7)),
                         anchor="w").pack(fill="x", padx=10, pady=(4, 0))
            elif kind == "cmd":
                self._row(e[1], lambda f=e[2]: self._choose(f), pal, fs)
            elif kind == "check":
                on = bool(e[2]())
                self._row(("\u2713  " if on else "     ") + e[1], lambda g=e[2], s=e[3]: self._choose(lambda: s(not g())), pal, fs)
            elif kind == "radio":
                on = bool(e[2]())
                self._row(("\u25cf  " if on else "\u25cb  ") + e[1], lambda f=e[3]: self._choose(f), pal, fs)
            elif kind == "sub":
                self._row(e[1] + "   \u203a", lambda f=e[2], entries_now=entries: self._enter(f, entries_now), pal, fs)

    def _row(self, text, command, pal, fs, bold=False):
        lbl = tk.Label(self.inner, text=text, bg=pal["hdr"], fg=pal["text"], anchor="w", padx=12, pady=3,
                       font=("Segoe UI", fs, "bold" if bold else "normal"), cursor="hand2")
        lbl.pack(fill="x")
        lbl.bind("<Enter>", lambda e: lbl.configure(bg=self.get_palette()["sel"]))
        lbl.bind("<Leave>", lambda e: lbl.configure(bg=self.get_palette()["hdr"]))
        lbl.bind("<Button-1>", lambda e: command())
        return lbl

    def _enter(self, entries_fn, current_entries) -> None:
        self._stack.append(current_entries)
        self._render(entries_fn())
        self._place()

    def _back(self) -> None:
        self._render(self._stack.pop())
        self._place()

    def _choose(self, fn) -> None:
        self.close()
        self.root.after(20, fn)           # run after the menu is gone so dialogs/focus behave

    def _place(self) -> None:
        t = self.top
        t.update_idletasks()
        w, h = t.winfo_reqwidth(), t.winfo_reqheight()
        sw, sh = t.winfo_screenwidth(), t.winfo_screenheight()
        x, y = self._pos
        if x + w > sw - 4:                          # open to the LEFT of the pointer near the right edge
            x = max(4, self._pos[0] - w)
        if y + h > sh - 4:
            y = max(4, sh - h - 4)
        t.geometry(f"+{x}+{y}")

    def _watch(self) -> None:
        """Close when the mouse has been away from the menu for about a second (no focus/grab needed)."""
        t = self.top
        if t is None:
            return
        try:
            px, py = t.winfo_pointerxy()
            x0, y0, w, h = t.winfo_rootx(), t.winfo_rooty(), t.winfo_width(), t.winfo_height()
            inside = (x0 - 20 <= px <= x0 + w + 20) and (y0 - 20 <= py <= y0 + h + 20)
            self._outside = 0 if inside else self._outside + 1
            if self._outside >= 7:
                self.close()
                return
            t.after(150, self._watch)
        except tk.TclError:
            self.top = None
