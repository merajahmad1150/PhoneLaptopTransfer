"""
core/shelf_window.py
The Clip Shelf: a small always-on-top window that holds the texts (captions, hashtags, comment replies...) and files
(documents, pictures, videos, mp3, PDFs...) you use again and again.

  * Always on top, movable (drag the top strip), resizable (corner grip), see-through (opacity), hide button (collapses to
    a thin tab on the screen edge) and a global hotkey that shows/hides it from anywhere.
  * Clicking it does NOT steal keyboard focus, so a double-click copies the item AND presses Ctrl+V in the app you were using.
  * Drag items OUT of the shelf into any app (text -> text boxes, files -> Explorer/WhatsApp/Instagram web ...);
    drag text/files IN from anywhere.  Paste a Win+Shift+S screenshot with the hotkey or the + button.
  * Edit, rename, delete, move to top / middle / bottom / up / down (right-click or Alt+Up / Alt+Down).
  * Tiny: no logo, no clutter, thumbnails are never loaded; only short records are kept in memory.
"""

import os
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import clipboard_helper
import dnd
import tooltip
import ui_helpers
import win_helpers
from popup_menu import PopupMenu
from config import data_dir, shelf_dir
from logger import get_logger
from shelf_store import ShelfStore

log = get_logger()

# Colour themes (shades of one colour each). bg = list, hdr = top strip / menus, border = frame, sel = selected row.
THEMES = {
    "Ocean":    dict(bg="#0b2236", hdr="#12395c", border="#2a86c0", sel="#1f7fba", text="#eaf6ff", muted="#8fb8d6", accent="#38d6ff"),
    "Forest":   dict(bg="#0d2418", hdr="#15432b", border="#2fa268", sel="#25884f", text="#eafff2", muted="#8fc4a6", accent="#4be38a"),
    "Sunset":   dict(bg="#2a1410", hdr="#4f2418", border="#e0703a", sel="#c85a2c", text="#fff1e8", muted="#d3a38c", accent="#ffb347"),
    "Berry":    dict(bg="#25102a", hdr="#451b50", border="#c552d4", sel="#a53cb7", text="#fdeeff", muted="#c79ad0", accent="#ff7ad9"),
    "Graphite": dict(bg="#17191c", hdr="#282c31", border="#6b7480", sel="#3f6fa0", text="#eef1f4", muted="#9aa3ad", accent="#7fd1ff"),
    "Aurora":   dict(bg="#14112e", hdr="#241e55", border="#3b3480", sel="#4a3fb5", text="#f1efff", muted="#a39fd0", accent="#22d3b8"),
}
DEFAULT_THEME = "Ocean"


class ClipShelf:
    def __init__(self, root, cfg: dict, save_cfg, send_text=None, send_file=None, standalone: bool = False):
        self.root, self.cfg, self.save_cfg = root, cfg, save_cfg
        self.send_text, self.send_file, self.standalone = send_text, send_file, standalone
        self.store = ShelfStore(data_dir() / "shelf.json", shelf_dir())
        self.pal = dict(THEMES.get(cfg.get("shelf_theme", DEFAULT_THEME), THEMES[DEFAULT_THEME]))
        self._rows = []              # item ids shown, top to bottom
        self._collapsed = False
        self._saved_geo = None
        self._drag = None
        self._tab_drag = None
        self._dlg = None
        self._flash_after = None
        self._search_visible = False
        self._hbtns = []
        self.hotkeys = win_helpers.Hotkeys()
        self._build()
        self.menu = PopupMenu(self.root, lambda: self.pal, lambda: 10)
        self._start_hotkeys()
        self.refresh()
        root.after(150, self._poll)
        root.after(4000, self._stay_on_top)
        if cfg.get("shelf_collapsed"):
            root.after(300, self.collapse)
        log.info("Clip Shelf ready (%d item(s), theme %s); drag-and-drop %s", len(self.store.items),
                 cfg.get("shelf_theme", DEFAULT_THEME), "enabled" if dnd.is_ready(self.win) else "unavailable")

    # ------------------------------------------------------------------ #
    # window
    # ------------------------------------------------------------------ #
    def _build(self):
        c, p = self.cfg, self.pal
        w = self.win = tk.Toplevel(self.root)
        w.withdraw()
        w.overrideredirect(True)
        w.configure(bg=p["border"])
        w.attributes("-topmost", bool(c.get("shelf_topmost", True)))
        w.attributes("-alpha", float(c.get("shelf_opacity", 0.96)))
        self.body = tk.Frame(w, bg=p["bg"])
        self.body.pack(fill="both", expand=True, padx=1, pady=1)

        # ---- top strip: [+] [=]  .......drag.......  [-] [x]
        self.hdr = tk.Frame(self.body, bg=p["hdr"], height=22)
        self.hdr.pack(fill="x")
        self.hdr.pack_propagate(False)
        self._hbtn(self.hdr, "+", self._add_menu, "Add: paste what is on the clipboard (text, picture or files), choose files, or write a new text.", "left")
        self._hbtn(self.hdr, "\u2261", self._main_menu, "Shelf menu: theme, opacity, size, always on top, focus behaviour, search, customise.", "left")
        self._hbtn(self.hdr, "\u00d7", self._close, "Close the shelf" + (" (exits)" if self.standalone else " (bring it back with the hotkey or the button in the main window)"), "right")
        self._hbtn(self.hdr, "\u2013", self.collapse, "Hide: shrink to a thin tab on the screen edge. Click the tab (or press the hotkey) to bring it back.", "right")
        self.hdr.bind("<ButtonPress-1>", self._move_start)
        self.hdr.bind("<B1-Motion>", self._move_do)
        self.hdr.bind("<ButtonRelease-1>", self._move_end)
        self.hdr.bind("<Double-Button-1>", lambda e: self.collapse())

        # ---- search (hidden until used)
        self.search_var = tk.StringVar()
        self.search_entry = tk.Entry(self.body, textvariable=self.search_var, bg=p["bg"], fg=p["text"], insertbackground=p["text"],
                                     relief="flat", font=("Segoe UI", 9), highlightthickness=1, highlightbackground=p["border"])
        self.search_var.trace_add("write", lambda *a: self.refresh())
        self.search_entry.bind("<Escape>", lambda e: self.toggle_search(False))
        ui_helpers.wire_field(self.search_entry, enter_to_next=False)

        # ---- list
        self.mid = tk.Frame(self.body, bg=p["bg"])
        self.mid.pack(fill="both", expand=True)
        self.lb = tk.Listbox(self.mid, bg=p["bg"], fg=p["text"], selectbackground=p["sel"], selectforeground="#ffffff", bd=0,
                             highlightthickness=0, activestyle="none", exportselection=False,
                             font=("Segoe UI", int(c.get("shelf_font_size", 10))))
        self.sb = tk.Scrollbar(self.mid, orient="vertical", command=self.lb.yview, width=8, bd=0, troughcolor=p["bg"], bg=p["hdr"])
        self.lb.configure(yscrollcommand=self.sb.set)
        self.sb.pack(side="right", fill="y")
        self.lb.pack(side="left", fill="both", expand=True)
        self.lb.bind("<Double-Button-1>", lambda e: self.use_selected())
        self.lb.bind("<Return>", lambda e: self.use_selected())
        self.lb.bind("<Delete>", lambda e: self.delete_selected())
        self.lb.bind("<F2>", lambda e: self.edit_selected())
        self.lb.bind("<Alt-Up>", lambda e: self.move_selected("up"))
        self.lb.bind("<Alt-Down>", lambda e: self.move_selected("down"))
        self.lb.bind("<Control-v>", lambda e: self.capture_clipboard())
        self.lb.bind("/", lambda e: self.toggle_search(True))
        self.lb.bind("<Button-3>", self._context_menu)
        self.lb.bind("<Button-1>", self._select_under_pointer, add="+")

        # ---- bottom: tiny status + resize grip
        self.bot = tk.Frame(self.body, bg=p["bg"], height=14)
        self.bot.pack(fill="x")
        self.bot.pack_propagate(False)
        self.status = tk.Label(self.bot, text="", bg=p["bg"], fg=p["muted"], font=("Segoe UI", 8), anchor="w")
        self.status.pack(side="left", fill="x", expand=True, padx=4)
        self.grip = tk.Label(self.bot, text="\u25e2", bg=p["bg"], fg=p["muted"], cursor="size_nw_se", font=("Segoe UI", 8))
        self.grip.pack(side="right")
        self.grip.bind("<ButtonPress-1>", self._resize_start)
        self.grip.bind("<B1-Motion>", self._resize_do)
        self.grip.bind("<ButtonRelease-1>", self._move_end)
        tooltip.add_tooltip(self.grip, "Drag to resize the shelf (exact sizes: menu > Customise).")

        # ---- collapsed tab: click = open, drag = move it (snaps to the nearest screen edge)
        self._tab_char = "\u2039"
        self.tab = tk.Label(w, text=self._tab_char, bg=p["hdr"], fg=p["text"], cursor="hand2", font=("Segoe UI", 12, "bold"))
        self.tab.bind("<ButtonPress-1>", self._tab_press)
        self.tab.bind("<B1-Motion>", self._tab_motion)
        self.tab.bind("<ButtonRelease-1>", self._tab_release)
        tooltip.add_tooltip(self.tab, "Clip Shelf - click to open, drag to move this tab, or DROP text/files onto it to save them. "
                                      "Thickness, length and position: menu > Customise.")

        # ---- drag and drop
        for target in (self.lb, self.hdr, self.body):
            dnd.drop_target(target, files_cb=self.add_paths, text_cb=self.add_text)
        # the collapsed tab accepts drops too, so anything can be dragged in without opening the shelf
        dnd.drop_target(self.tab, files_cb=self._tab_drop_files, text_cb=self._tab_drop_text, hover_cb=self._tab_hover)
        dnd.drag_source(self.lb, self._drag_payload, end_cb=self._drag_end)
        if not dnd.is_ready(self.win):                    # no drop engine: allow reordering by dragging inside the list
            self.lb.bind("<B1-Motion>", self._reorder_motion)

        self._place_initial()
        w.deiconify()
        if c.get("shelf_noactivate", True):
            win_helpers.set_noactivate(w, True)

    def _hbtn(self, parent, text, command, tip, side):
        b = tk.Label(parent, text=text, bg=self.pal["hdr"], fg=self.pal["text"], width=2, cursor="hand2", font=("Segoe UI", 10, "bold"))
        b.pack(side=side, fill="y")
        b.bind("<Button-1>", lambda e: command())
        b.bind("<Enter>", lambda e: b.configure(bg=self.pal["sel"]), add="+")
        b.bind("<Leave>", lambda e: b.configure(bg=self.pal["hdr"]), add="+")
        tooltip.add_tooltip(b, tip)
        self._hbtns.append(b)
        return b

    # ------------------------------------------------------------------ #
    # colours
    # ------------------------------------------------------------------ #
    def set_theme(self, name: str):
        if name not in THEMES:
            return
        self.cfg["shelf_theme"] = name
        self.pal.clear()
        self.pal.update(THEMES[name])
        self._restyle()
        self.save_cfg(self.cfg)
        log.info("Shelf theme: %s", name)

    def _restyle(self):
        p = self.pal
        self.win.configure(bg=p["border"])
        for wdg in (self.body, self.mid, self.bot):
            wdg.configure(bg=p["bg"])
        self.hdr.configure(bg=p["hdr"])
        for b in self._hbtns:
            b.configure(bg=p["hdr"], fg=p["text"])
        self.search_entry.configure(bg=p["bg"], fg=p["text"], insertbackground=p["text"], highlightbackground=p["border"])
        self.lb.configure(bg=p["bg"], fg=p["text"], selectbackground=p["sel"])
        self.sb.configure(troughcolor=p["bg"], bg=p["hdr"])
        self.status.configure(bg=p["bg"], fg=p["muted"])
        self.grip.configure(bg=p["bg"], fg=p["muted"])
        self.tab.configure(bg=p["hdr"], fg=p["text"])
        self.refresh()

    # ---- collapsed tab as a drop target ----
    def _tab_hover(self, on: bool):
        if self._collapsed:
            self.tab.configure(text="+" if on else self._tab_char, bg="#22d3b8" if on else self.pal["hdr"],
                               fg="#06231f" if on else self.pal["text"])

    def _tab_done(self, ok: bool):
        if not self._collapsed:
            return
        self.tab.configure(text="\u2713" if ok else "!", bg="#34d67a" if ok else "#ff6b6b", fg="#06231f")
        self.win.after(900, lambda: self.tab.configure(text=self._tab_char, bg=self.pal["hdr"], fg=self.pal["text"]))

    def _tab_drop_files(self, paths):
        before = len(self.store.items)
        self.add_paths(paths)
        self._tab_done(len(self.store.items) > before)

    def _tab_drop_text(self, text):
        self._tab_done(bool(self.add_text(text)))

    # ------------------------------------------------------------------ #
    # position / size
    # ------------------------------------------------------------------ #
    def _screen(self):
        return self.win.winfo_screenwidth(), self.win.winfo_screenheight()

    def _clamp(self, x, y, w, h):
        sw, sh = self._screen()
        return max(0, min(x, sw - 40)), max(0, min(y, sh - 40)), max(w, 160), max(h, 120)

    def _place_initial(self):
        c = self.cfg
        sw, sh = self._screen()
        w, h = int(c.get("shelf_w", 300)), int(c.get("shelf_h", 380))
        x = int(c.get("shelf_x", -1))
        y = int(c.get("shelf_y", -1))
        if x < 0 or y < 0:
            x, y = sw - w - 18, max(80, (sh - h) // 3)
        x, y, w, h = self._clamp(x, y, w, h)
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self._saved_geo = (x, y, w, h)

    def _remember_geometry(self):
        if self._collapsed:
            return
        w = self.win
        self._saved_geo = (w.winfo_x(), w.winfo_y(), w.winfo_width(), w.winfo_height())
        self.cfg.update(shelf_x=self._saved_geo[0], shelf_y=self._saved_geo[1], shelf_w=self._saved_geo[2], shelf_h=self._saved_geo[3])
        self.save_cfg(self.cfg)

    def set_size(self, width: int, height: int, save: bool = True):
        """Exact size from the Customise window (works while the shelf is hidden too)."""
        width, height = max(160, int(width)), max(120, int(height))
        if self._collapsed:
            x, y, _, _ = self._saved_geo
            self._saved_geo = (x, y, width, height)
            self.cfg.update(shelf_w=width, shelf_h=height)
        else:
            self.win.geometry(f"{width}x{height}")
            if save:
                self._remember_geometry()

    def resize_by(self, factor: float):
        _, _, w, h = self._saved_geo if self._collapsed else (0, 0, self.win.winfo_width(), self.win.winfo_height())
        self.set_size(w * factor, h * factor)

    def _move_start(self, e):
        self._drag = (e.x_root - self.win.winfo_x(), e.y_root - self.win.winfo_y())

    def _move_do(self, e):
        if self._drag:
            self.win.geometry(f"+{e.x_root - self._drag[0]}+{e.y_root - self._drag[1]}")

    def _move_end(self, e):
        self._drag = None
        self._remember_geometry()

    def _resize_start(self, e):
        self._drag = (e.x_root, e.y_root, self.win.winfo_width(), self.win.winfo_height())

    def _resize_do(self, e):
        if self._drag and len(self._drag) == 4:
            w = max(160, self._drag[2] + e.x_root - self._drag[0])
            h = max(120, self._drag[3] + e.y_root - self._drag[1])
            self.win.geometry(f"{w}x{h}")

    def _stay_on_top(self):
        """Some windows grab 'top' for themselves; re-assert it now and then (cheap). Paused while a menu is open,
        otherwise the shelf would be raised OVER its own pop-up menu."""
        try:
            if self.cfg.get("shelf_topmost", True) and self.win.winfo_viewable() and not self.menu.is_open and not self._dlg:
                self.win.attributes("-topmost", True)
            self.root.after(4000, self._stay_on_top)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ #
    # show / hide (the thin tab)
    # ------------------------------------------------------------------ #
    def _tab_rect(self):
        """Where the collapsed tab goes: (x, y, width, height, side) from the Customise settings."""
        sw, sh = self._screen()
        c = self.cfg
        tw = max(8, min(int(c.get("shelf_tab_w", 24)), 80))
        th = max(40, min(int(c.get("shelf_tab_h", 110)), 500))
        x0, y0, w0, _ = self._saved_geo
        side = c.get("shelf_tab_side", "auto")
        if side not in ("left", "right"):
            side = "right" if x0 + w0 / 2 > sw / 2 else "left"
        y = int(c.get("shelf_tab_y", -1))
        if y < 0:
            y = y0
        y = max(0, min(y, sh - th))
        return (sw - tw if side == "right" else 0), y, tw, th, side

    def apply_tab_geometry(self):
        """Re-apply the tab's size/side/position (live from the Customise window)."""
        if not self._collapsed:
            return
        x, y, tw, th, side = self._tab_rect()
        self._tab_char = "\u2039" if side == "right" else "\u203a"
        self.tab.configure(text=self._tab_char, font=("Segoe UI", max(8, min(20, tw // 2 + 2)), "bold"))
        self.win.geometry(f"{tw}x{th}+{x}+{y}")

    def collapse(self):
        if self._collapsed:
            return
        self._remember_geometry()
        self.body.pack_forget()
        self.tab.pack(fill="both", expand=True)
        self._collapsed = True
        self.apply_tab_geometry()
        self.cfg["shelf_collapsed"] = True
        self.save_cfg(self.cfg)

    def expand(self):
        if not self._collapsed:
            return
        self.tab.pack_forget()
        self.body.pack(fill="both", expand=True, padx=1, pady=1)
        x, y, w, h = self._clamp(*self._saved_geo)
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self._collapsed = False
        self.cfg["shelf_collapsed"] = False
        self.save_cfg(self.cfg)

    # ---- the tab: click opens it, dragging moves it ----
    def _tab_press(self, e):
        self._tab_drag = {"x": e.x_root, "y": e.y_root, "wx": self.win.winfo_x(), "wy": self.win.winfo_y(), "moved": False}

    def _tab_motion(self, e):
        d = self._tab_drag
        if not d:
            return
        dx, dy = e.x_root - d["x"], e.y_root - d["y"]
        if abs(dx) > 4 or abs(dy) > 4:
            d["moved"] = True
        if d["moved"]:
            self.win.geometry(f"+{d['wx'] + dx}+{d['wy'] + dy}")

    def _tab_release(self, e):
        d, self._tab_drag = self._tab_drag, None
        if not d:
            return
        if not d["moved"]:
            self.expand()
            return
        sw, sh = self._screen()
        cx = self.win.winfo_x() + self.win.winfo_width() / 2
        self.cfg["shelf_tab_side"] = "right" if cx > sw / 2 else "left"      # snap to the nearest screen edge
        self.cfg["shelf_tab_y"] = max(0, min(self.win.winfo_y(), sh - 40))
        self.apply_tab_geometry()
        self.save_cfg(self.cfg)
        log.info("Shelf tab moved to the %s edge (y=%s)", self.cfg["shelf_tab_side"], self.cfg["shelf_tab_y"])

    def show(self):
        self.win.deiconify()
        self.win.attributes("-topmost", bool(self.cfg.get("shelf_topmost", True)))
        self.expand()
        self.win.lift()

    def hide(self):
        self.win.withdraw()

    def toggle(self):
        """Hotkey: hidden -> shown; shown -> collapsed to the edge tab."""
        if not self.win.winfo_viewable():
            self.show()
        elif self._collapsed:
            self.expand()
        else:
            self.collapse()

    def _close(self):
        if self.standalone:
            self.destroy()
            self.root.destroy()
        else:
            self.hide()

    def destroy(self):
        try:
            self.hotkeys.stop()
            self.menu.close()
            if self._dlg:
                self._dlg.destroy()
            self.store.save(now=True)
            self.win.destroy()
        except tk.TclError:
            pass


    # ------------------------------------------------------------------ #
    # list
    # ------------------------------------------------------------------ #
    def refresh(self, keep_id: int = None):
        sel_id = keep_id if keep_id is not None else self._selected_id()
        items = self.store.view(self.search_var.get())
        self._rows = [i["id"] for i in items]
        self.lb.delete(0, "end")
        for n, it in enumerate(items):
            self.lb.insert("end", " " + ShelfStore.display(it))
            self.lb.itemconfig(n, fg=ShelfStore.color(it))
        if sel_id in self._rows:
            idx = self._rows.index(sel_id)
            self.lb.selection_set(idx)
            self.lb.see(idx)

    def _selected_id(self):
        sel = self.lb.curselection()
        return self._rows[sel[0]] if sel and sel[0] < len(self._rows) else None

    def _select_under_pointer(self, e):
        idx = self.lb.nearest(e.y)
        if 0 <= idx < len(self._rows):
            self.lb.selection_clear(0, "end")
            self.lb.selection_set(idx)

    def _flash(self, text: str, ms: int = 1400):
        self.status.configure(text=text)
        if self._flash_after:
            try:
                self.win.after_cancel(self._flash_after)
            except tk.TclError:
                pass
        self._flash_after = self.win.after(ms, lambda: self.status.configure(text=""))

    # ------------------------------------------------------------------ #
    # adding
    # ------------------------------------------------------------------ #
    def add_text(self, text: str):
        text = (text or "").rstrip()
        if not text.strip():
            return None
        same = next((i for i in self.store.items if i["kind"] == "text" and i["text"].strip() == text.strip()), None)
        if same:                                   # the log showed the same caption saved again and again
            self.store.move(same["id"], "top")
            self.refresh(same["id"])
            self._flash("Already saved - moved to top")
            return same
        item = self.store.add_text(text)
        if item:
            self.refresh(item["id"])
            self._flash("Saved")
        return item

    def add_paths(self, paths):
        n = 0
        for p in paths:
            if self.store.add_file(p, copy=bool(self.cfg.get("shelf_copy_files", False))):
                n += 1
        if n:
            self.refresh(self.store.items[0]["id"])
            self._flash(f"{n} added")

    def capture_clipboard(self):
        """Save whatever is on the clipboard: a picture (screenshot), copied files, or text."""
        kind, payload = clipboard_helper.grab_image_or_files()
        if kind == "image":
            item = self.store.add_image(payload)
            self.refresh(item["id"])
            self._flash("Picture saved")
            return
        if kind == "files":
            self.add_paths(payload)
            return
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            text = ""
        if text.strip():
            self.add_text(text)
        else:
            self._flash("Clipboard is empty")

    def _add_files_dialog(self):
        self._focusable(True)
        files = filedialog.askopenfilenames(title="Add files to the shelf")
        self._focusable(False)
        if files:
            self.add_paths(files)

    def _new_text_dialog(self):
        text = self._ask_text("New text", "", multiline=True)
        if text:
            self.add_text(text)

    # ------------------------------------------------------------------ #
    # using items
    # ------------------------------------------------------------------ #
    def use_selected(self):
        iid = self._selected_id()
        if iid is None:
            return
        it = self.store.get(iid)
        if not it:
            return
        ok = False
        if it["kind"] == "text":
            ok = clipboard_helper.copy_text(it["text"])
        else:
            p = it.get("path", "")
            if not os.path.exists(p):
                self._flash("File not found")
                log.warning("Shelf: '%s' no longer exists at %s", it.get("label"), p)
                return
            ok = self._copy_file_item(p)
        if not ok:
            self._flash("Could not copy")
            return
        if self.cfg.get("shelf_dblclick", "paste") == "paste":
            self.win.after(150, win_helpers.send_ctrl_v)
            self._flash("Pasted")
        else:
            self._flash("Copied")

    def _copy_file_item(self, path: str) -> bool:
        if path.lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp")):
            try:
                from PIL import Image
                with Image.open(path) as im:
                    im.load()
                    return clipboard_helper.copy_image(im)
            except Exception:
                log.debug("Shelf: could not load '%s' as a picture, copying it as a file", path, exc_info=True)
        return clipboard_helper.copy_files([path])

    def copy_selected(self, as_file: bool = False):
        iid = self._selected_id()
        it = self.store.get(iid) if iid is not None else None
        if not it:
            return
        if it["kind"] == "text":
            ok = clipboard_helper.copy_text(it["text"])
        else:
            ok = clipboard_helper.copy_files([it["path"]]) if as_file or not self._is_image(it["path"]) else self._copy_file_item(it["path"])
        self._flash("Copied" if ok else "Could not copy")

    @staticmethod
    def _is_image(p):
        return p.lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"))

    # ------------------------------------------------------------------ #
    # editing
    # ------------------------------------------------------------------ #
    def edit_selected(self):
        iid = self._selected_id()
        it = self.store.get(iid) if iid is not None else None
        if not it:
            return
        if it["kind"] == "text":
            new = self._ask_text("Edit text", it["text"], multiline=True)
            if new is not None and self.store.update_text(iid, new):
                self.refresh(iid)
        else:
            new = self._ask_text("Rename (only the name shown in the shelf)", it.get("label", ""), multiline=False)
            if new is not None and self.store.rename(iid, new):
                self.refresh(iid)

    def replace_selected_file(self):
        iid = self._selected_id()
        it = self.store.get(iid) if iid is not None else None
        if not it or it["kind"] != "file":
            return
        self._focusable(True)
        p = filedialog.askopenfilename(title="Choose the new file")
        self._focusable(False)
        if p and self.store.replace_file(iid, p):
            self.refresh(iid)

    def delete_selected(self):
        iid = self._selected_id()
        if iid is None:
            return
        pos = self._rows.index(iid)
        self.store.delete(iid)
        self.refresh()
        if self._rows:
            self.lb.selection_set(min(pos, len(self._rows) - 1))

    def move_selected(self, where: str):
        iid = self._selected_id()
        if iid is not None and self.store.move(iid, where):
            self.refresh(iid)

    def _reorder_motion(self, e):
        """Fallback (no drop engine): drag an item up/down inside the list to reorder."""
        iid = self._selected_id()
        if iid is None or self.search_var.get():
            return
        idx = max(0, min(self.lb.nearest(e.y), len(self._rows) - 1))
        if self._rows[idx] != iid:
            self.store.move_to_index(iid, idx)
            self.refresh(iid)

    def send_selected_to_phone(self):
        iid = self._selected_id()
        it = self.store.get(iid) if iid is not None else None
        if not it:
            return
        if it["kind"] == "text" and self.send_text:
            self.send_text(it["text"])
            self._flash("Sent to phone")
        elif it["kind"] == "file" and self.send_file and os.path.exists(it["path"]):
            self.send_file(it["path"])
            self._flash("Sending to phone")

    def reveal_selected(self):
        iid = self._selected_id()
        it = self.store.get(iid) if iid is not None else None
        if it and it["kind"] == "file" and os.path.exists(it["path"]):
            subprocess.Popen(["explorer", f"/select,{it['path']}"])

    # ------------------------------------------------------------------ #
    # drag OUT
    # ------------------------------------------------------------------ #
    def _drag_payload(self, event):
        # tkinterdnd2's event has NO .y (the log showed AttributeError and every drag-out failed); use screen coordinates.
        idx = dnd.row_at_pointer(self.lb, event)
        if idx is None or idx >= len(self._rows):
            return None
        it = self.store.get(self._rows[idx])
        if not it:
            return None
        if it["kind"] == "text":
            if self.cfg.get("shelf_drag_copies", True):
                # Some web editors (Google Keep) ignore dropped text. With the text also on the clipboard, Ctrl+V still works.
                clipboard_helper.copy_text(it["text"])
            return ("text", it["text"])
        return ("files", [it["path"]]) if os.path.exists(it["path"]) else None

    def _drag_end(self, action):
        accepted = action not in (None, "", "refuse_drop", "none")
        log.info("Shelf drag finished: the target %s the drop (action=%s)", "accepted" if accepted else "REFUSED", action)
        self._flash("Dropped" if accepted else "Refused - press Ctrl+V (text is on the clipboard)")

    # ------------------------------------------------------------------ #
    # menus (our own pop-up, always above the shelf)
    # ------------------------------------------------------------------ #
    def _popup(self, entries, x=None, y=None):
        self.menu.show(entries, self.win.winfo_pointerx() if x is None else x, self.win.winfo_pointery() if y is None else y)

    def _add_menu(self):
        self._popup([("cmd", "Paste from clipboard (text / picture / files)", self.capture_clipboard),
                     ("cmd", "Add files...", self._add_files_dialog),
                     ("cmd", "New text...", self._new_text_dialog)])

    def _context_menu(self, e):
        self._select_under_pointer(e)
        iid = self._selected_id()
        it = self.store.get(iid) if iid is not None else None
        entries = []
        if it:
            entries += [("cmd", "Use (paste into the active app)", self.use_selected),
                        ("cmd", "Copy", lambda: self.copy_selected())]
            if it["kind"] == "file":
                entries.append(("cmd", "Copy as file", lambda: self.copy_selected(as_file=True)))
            entries.append(("cmd", "Edit..." if it["kind"] == "text" else "Rename...", self.edit_selected))
            if it["kind"] == "file":
                entries += [("cmd", "Replace file...", self.replace_selected_file), ("cmd", "Show in Explorer", self.reveal_selected)]
            if (it["kind"] == "text" and self.send_text) or (it["kind"] == "file" and self.send_file):
                entries.append(("cmd", "Send to phone", self.send_selected_to_phone))
            entries.append(("sep",))
            entries.append(("sub", "Move", lambda: [("cmd", label, lambda w=where: self.move_selected(w)) for label, where in (
                ("To top", "top"), ("To middle", "middle"), ("To bottom", "bottom"), ("Up   (Alt+Up)", "up"), ("Down   (Alt+Down)", "down"))]))
            entries.append(("cmd", "Delete   (Del)", self.delete_selected))
            entries.append(("sep",))
        entries.append(("cmd", "Paste clipboard into the shelf", self.capture_clipboard))
        self._popup(entries, e.x_root, e.y_root)

    def _toggle_setting(self, key, default=False):
        return (lambda: bool(self.cfg.get(key, default)), lambda v: self._set(key, bool(v)))

    def _main_menu(self):
        c = self.cfg
        top_g, top_s = self._toggle_setting("shelf_topmost", True)
        na_g, na_s = self._toggle_setting("shelf_noactivate", True)
        cp_g, cp_s = self._toggle_setting("shelf_copy_files", False)
        dr_g, dr_s = self._toggle_setting("shelf_drag_copies", True)
        entries = [
            ("sub", "Theme (colours)", lambda: [("radio", n, lambda n=n: c.get("shelf_theme", DEFAULT_THEME) == n,
                                                 lambda n=n: self.set_theme(n)) for n in THEMES]),
            ("sub", "Opacity", lambda: [("radio", f"{pct}%", lambda p=pct: abs(float(c.get("shelf_opacity", 0.96)) - p / 100) < 0.025,
                                         lambda p=pct: self._set("shelf_opacity", p / 100)) for pct in (100, 90, 80, 70, 60, 50, 40, 30, 20)]
                                        + [("sep",), ("cmd", "Any value...", self.open_customise)]),
            ("sub", "Size", lambda: [("cmd", "Bigger  (+15%)", lambda: self.resize_by(1.15)), ("cmd", "Smaller  (-15%)", lambda: self.resize_by(1 / 1.15)),
                                     ("cmd", "Exact size...", self.open_customise), ("cmd", "Reset size and position", self._reset_geometry)]),
            ("sub", "Text size", lambda: [("radio", f"{s} pt", lambda s=s: int(c.get("shelf_font_size", 10)) == s,
                                           lambda s=s: self._set("shelf_font_size", s)) for s in (8, 9, 10, 11, 13, 15, 18)]),
            ("sep",),
            ("check", "Always on top", top_g, top_s),
            ("check", "Don't take focus when clicked", na_g, na_s),
            ("check", "Keep a private copy of dropped files", cp_g, cp_s),
            ("check", "Also copy dragged text to the clipboard", dr_g, dr_s),
            ("sub", "Double-click does", lambda: [
                ("radio", "Copy + paste into the active app", lambda: c.get("shelf_dblclick", "paste") == "paste", lambda: self._set("shelf_dblclick", "paste")),
                ("radio", "Copy only", lambda: c.get("shelf_dblclick", "paste") == "copy", lambda: self._set("shelf_dblclick", "copy"))]),
            ("sep",),
            ("cmd", "Customise... (opacity, size, colours, the hidden tab)", self.open_customise),
            ("cmd", "Search  (/)", lambda: self.toggle_search(True)),
            ("cmd", "Open the shelf data folder", lambda: os.startfile(str(shelf_dir())) if os.name == "nt" else None),
            ("cmd", "Hotkeys...", lambda: messagebox.showinfo(
                "Clip Shelf hotkeys",
                f"{c.get('shelf_hotkey_toggle')}  show / hide the shelf from anywhere\n"
                f"{c.get('shelf_hotkey_add')}  save the clipboard (text, screenshot or files) into the shelf\n\n"
                "In the list: Enter = use, Delete = remove, F2 = edit, Alt+Up / Alt+Down = reorder, / = search.\n"
                "Change the hotkeys in the main tool's Settings.")),
        ]
        self._popup(entries)

    def _set(self, key, value, quiet: bool = False):
        self.cfg[key] = value
        self.save_cfg(self.cfg)
        if key == "shelf_topmost":
            self.win.attributes("-topmost", bool(value))
        elif key == "shelf_opacity":
            self.win.attributes("-alpha", float(value))
        elif key == "shelf_font_size":
            self.lb.configure(font=("Segoe UI", int(value)))
        elif key == "shelf_noactivate":
            win_helpers.set_noactivate(self.win, bool(value))
        if not quiet:
            log.info("Shelf setting %s = %s", key, value)

    def _reset_geometry(self):
        self.cfg.update(shelf_x=-1, shelf_y=-1, shelf_w=300, shelf_h=380)
        self._place_initial()
        self._remember_geometry()

    # ------------------------------------------------------------------ #
    # Customise window (opacity, size, text size, colours, the hidden tab)
    # ------------------------------------------------------------------ #
    def open_customise(self):
        if self._dlg is not None:
            try:
                self._dlg.lift()
                return
            except tk.TclError:
                self._dlg = None
        p, c = self.pal, self.cfg
        d = self._dlg = tk.Toplevel(self.root)
        d.title("Clip Shelf - customise")
        d.configure(bg=p["bg"])
        d.attributes("-topmost", True)
        d.resizable(False, False)
        sw, sh = self._screen()
        _, _, cur_w, cur_h = self._saved_geo if self._collapsed else (0, 0, self.win.winfo_width(), self.win.winfo_height())
        x0, y0, tw0, th0, side0 = self._tab_rect()

        def heading(text):
            tk.Label(d, text=text, bg=p["bg"], fg=p["accent"], font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x", padx=12, pady=(10, 0))

        def slider(label, lo, hi, value, on_change, on_release=None, unit=""):
            row = tk.Frame(d, bg=p["bg"])
            row.pack(fill="x", padx=12, pady=1)
            tk.Label(row, text=label, bg=p["bg"], fg=p["text"], width=22, anchor="w", font=("Segoe UI", 9)).pack(side="left")
            sc = tk.Scale(row, from_=lo, to=hi, orient="horizontal", length=230, showvalue=True, bg=p["bg"], fg=p["text"],
                          troughcolor=p["hdr"], highlightthickness=0, bd=0, activebackground=p["sel"], command=lambda v: on_change(float(v)))
            sc.set(value)
            sc.pack(side="left")
            if unit:
                tk.Label(row, text=unit, bg=p["bg"], fg=p["muted"], font=("Segoe UI", 9)).pack(side="left", padx=3)
            if on_release:
                sc.bind("<ButtonRelease-1>", lambda e: on_release())
            return sc

        heading("Colours")
        sw_row = tk.Frame(d, bg=p["bg"])
        sw_row.pack(fill="x", padx=12, pady=3)
        for name, pal in THEMES.items():
            b = tk.Label(sw_row, text=name, bg=pal["hdr"], fg=pal["text"], padx=8, pady=4, cursor="hand2", font=("Segoe UI", 9),
                         highlightthickness=2, highlightbackground=pal["border"])
            b.pack(side="left", padx=2)
            b.bind("<Button-1>", lambda e, n=name: (self.set_theme(n), self._close_customise(), self.open_customise()))

        heading("Window")
        slider("Opacity", 20, 100, int(float(c.get("shelf_opacity", 0.96)) * 100), lambda v: self._set("shelf_opacity", v / 100, quiet=True),
               lambda: log.info("Shelf opacity = %s", c.get("shelf_opacity")), "%")
        slider("Width", 160, min(sw, 1000), cur_w, lambda v: self.set_size(v, self._saved_geo[3] if self._collapsed else self.win.winfo_height(), save=False),
               self._remember_geometry, "px")
        slider("Height", 120, min(sh, 1000), cur_h, lambda v: self.set_size(self._saved_geo[2] if self._collapsed else self.win.winfo_width(), v, save=False),
               self._remember_geometry, "px")
        slider("Text size", 8, 20, int(c.get("shelf_font_size", 10)), lambda v: self._set("shelf_font_size", int(v), quiet=True),
               lambda: log.info("Shelf text size = %s", c.get("shelf_font_size")), "pt")

        heading("The thin tab (when the shelf is hidden)")
        slider("Thickness", 8, 80, tw0, lambda v: (c.update(shelf_tab_w=int(v)), self.apply_tab_geometry()),
               lambda: (self.save_cfg(c), log.info("Shelf tab thickness = %s", c["shelf_tab_w"])), "px")
        slider("Length", 40, 500, th0, lambda v: (c.update(shelf_tab_h=int(v)), self.apply_tab_geometry()),
               lambda: (self.save_cfg(c), log.info("Shelf tab length = %s", c["shelf_tab_h"])), "px")
        slider("Position from the top", 0, 100, int(100 * y0 / max(sh - th0, 1)),
               lambda v: (c.update(shelf_tab_y=int(v / 100 * max(sh - int(c.get("shelf_tab_h", 110)), 1))), self.apply_tab_geometry()),
               lambda: (self.save_cfg(c), log.info("Shelf tab position y = %s", c["shelf_tab_y"])), "%")
        side_row = tk.Frame(d, bg=p["bg"])
        side_row.pack(fill="x", padx=12, pady=3)
        tk.Label(side_row, text="Side of the screen", bg=p["bg"], fg=p["text"], width=22, anchor="w", font=("Segoe UI", 9)).pack(side="left")
        self._v_side = tk.StringVar(value=c.get("shelf_tab_side", "auto"))
        for value, text in (("auto", "Automatic"), ("left", "Left"), ("right", "Right")):
            tk.Radiobutton(side_row, text=text, variable=self._v_side, value=value, bg=p["bg"], fg=p["text"], selectcolor=p["hdr"],
                           activebackground=p["bg"], activeforeground=p["text"], font=("Segoe UI", 9),
                           command=lambda: (c.update(shelf_tab_side=self._v_side.get()), self.save_cfg(c), self.apply_tab_geometry())).pack(side="left", padx=4)
        tk.Label(d, text="Tip: you can also drag the thin tab itself to move it; it snaps to the nearest screen edge.",
                 bg=p["bg"], fg=p["muted"], font=("Segoe UI", 8), anchor="w").pack(fill="x", padx=12, pady=(2, 0))

        btns = tk.Frame(d, bg=p["bg"])
        btns.pack(fill="x", padx=12, pady=10)
        for text, fn in (("Preview the tab", self.collapse), ("Open the shelf", self.expand), ("Close", self._close_customise)):
            tk.Button(btns, text=text, command=fn, bg=p["hdr"], fg=p["text"], activebackground=p["sel"], activeforeground=p["text"],
                      relief="flat", padx=10, pady=3).pack(side="left", padx=3)
        d.protocol("WM_DELETE_WINDOW", self._close_customise)
        d.update_idletasks()
        d.geometry(f"+{max(sw // 2 - d.winfo_reqwidth() // 2, 0)}+{max(sh // 4, 0)}")

    def _close_customise(self):
        d, self._dlg = self._dlg, None
        if d is not None:
            try:
                d.destroy()
            except tk.TclError:
                pass
        self.save_cfg(self.cfg)

    # ------------------------------------------------------------------ #
    # search + keyboard focus
    # ------------------------------------------------------------------ #
    def _focusable(self, yes: bool):
        """Let the shelf take keyboard focus temporarily (search / dialogs), then go back to no-activate."""
        if self.cfg.get("shelf_noactivate", True):
            win_helpers.set_noactivate(self.win, not yes)

    def toggle_search(self, show: bool):
        if show and not self._search_visible:
            self._focusable(True)
            self.search_entry.pack(fill="x", padx=2, pady=2, before=self.mid)
            self.search_entry.focus_force()
            self._search_visible = True
        elif not show and self._search_visible:
            self.search_var.set("")
            self.search_entry.pack_forget()
            self._search_visible = False
            self._focusable(False)

    def _ask_text(self, title: str, initial: str, multiline: bool):
        """Small editor window (normal window, can take focus). Returns the new text or None."""
        self._focusable(True)
        p = self.pal
        dlg = tk.Toplevel(self.root)
        dlg.title(title)
        dlg.configure(bg=p["bg"])
        dlg.attributes("-topmost", True)
        result = {"v": None}
        if multiline:
            box = tk.Text(dlg, width=60, height=12, wrap="word", bg=p["hdr"], fg=p["text"], insertbackground=p["text"],
                          font=("Segoe UI", 10), relief="flat")
            box.insert("1.0", initial)
            box.pack(fill="both", expand=True, padx=8, pady=8)
            getter = lambda: box.get("1.0", "end-1c")
        else:
            box = tk.Entry(dlg, width=52, bg=p["hdr"], fg=p["text"], insertbackground=p["text"], font=("Segoe UI", 10), relief="flat")
            box.insert(0, initial)
            box.pack(fill="x", padx=8, pady=8)
            getter = lambda: box.get()
        ui_helpers.wire_field(box, enter_to_next=False)
        box.focus_force()

        def done(save):
            result["v"] = getter() if save else None
            dlg.destroy()
        row = tk.Frame(dlg, bg=p["bg"])
        row.pack(fill="x", padx=8, pady=(0, 8))
        tk.Button(row, text="Save  (Ctrl+Enter)", command=lambda: done(True), bg=p["accent"], fg="#06231f", relief="flat", padx=10).pack(side="left")
        tk.Button(row, text="Cancel  (Esc)", command=lambda: done(False), bg=p["hdr"], fg=p["text"], relief="flat", padx=10).pack(side="left", padx=6)
        dlg.bind("<Control-Return>", lambda e: done(True))
        dlg.bind("<Escape>", lambda e: done(False))
        if not multiline:
            box.bind("<Return>", lambda e: done(True))
        dlg.protocol("WM_DELETE_WINDOW", lambda: done(False))
        dlg.grab_set()
        self.root.wait_window(dlg)
        self._focusable(False)
        return result["v"]

    # ------------------------------------------------------------------ #
    # hotkeys
    # ------------------------------------------------------------------ #
    def _start_hotkeys(self):
        bindings = {}
        if self.cfg.get("shelf_hotkey_toggle"):
            bindings[self.cfg["shelf_hotkey_toggle"]] = "toggle"
        if self.cfg.get("shelf_hotkey_add"):
            bindings[self.cfg["shelf_hotkey_add"]] = "add"
        self.hotkeys.start(bindings)

    def _poll(self):
        try:
            action = self.hotkeys.poll()
            while action:
                if action == "toggle":
                    self.toggle()
                elif action == "add":
                    self.capture_clipboard()
                    if self.win.winfo_viewable() and self._collapsed:
                        self.expand()
                action = self.hotkeys.poll()
            self.root.after(150, self._poll)
        except tk.TclError:
            pass
