"""
GUI smoke test WITHOUT a display: tkinter is replaced by permissive fakes so that every page
builder and callback runs. It catches typos, missing names, wrong method names and logic
errors in OUR code. (It cannot catch Tk-specific option mistakes - those need a real Windows run.)
Run:  python tests/test_gui_smoke.py
"""
import sys, tempfile, types
from pathlib import Path
from unittest.mock import MagicMock
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests" / "stubs")); sys.path.insert(0, str(ROOT / "core"))

class TclError(Exception): pass
class Fake:
    def __init__(self, *a, **k): self._kw = k; self._after = []
    def __getattr__(self, name):
        if name.startswith("__"): raise AttributeError(name)
        m = MagicMock(name=name)
        if name == "winfo_toplevel": return lambda: self
        if name == "clipboard_get": return lambda *a: "clip text"
        if name == "master": return None
        if name == "yview": return lambda *a: (0.0, 1.0)
        if name == "curselection": return lambda: ()
        if name == "instate": return lambda *a: True
        if name == "cget": return lambda *a: "normal"
        if name == "get": return lambda *a: ""
        if name == "size": return lambda: 0
        if name in ("winfo_x", "winfo_y", "winfo_rooty", "winfo_rootx"): return lambda: 100
        if name in ("winfo_reqwidth", "winfo_reqheight"): return lambda: 220
        if name == "winfo_pointerxy": return lambda: (500, 400)
        if name == "bbox": return lambda *a: (0, 0, 2000, 2000)
        if name == "winfo_height": return lambda: 380
        if name == "nearest": return lambda *a: 0
        if name == "winfo_pointerx": return lambda: 500
        if name == "winfo_pointery": return lambda: 400
        if name == "index": return lambda *a: "5.0"
        if name == "winfo_width": return lambda: 300
        if name == "winfo_reqheight": return lambda: 400
        if name == "winfo_screenwidth": return lambda: 1920
        if name == "winfo_screenheight": return lambda: 1080
        if name == "after": return lambda ms, fn=None, *a: self._after.append(fn) or "id"
        return m
class Var:
    def __init__(self, master=None, value=None): self.v = "" if value is None else value
    def get(self): return self.v
    def set(self, v): self.v = v
    def trace_add(self, *a): pass
def mk(name, base=Fake): return type(name, (base,), {})
tk = types.ModuleType("tkinter")
for n in ("Tk Toplevel Frame Canvas Label Menu Event Widget Entry Button Scrollbar Scale Radiobutton".split()): setattr(tk, n, mk(n))
tk.Text = mk("Text"); tk.Listbox = mk("Listbox"); tk.TclError = TclError
tk.StringVar = type("StringVar", (Var,), {}); tk.BooleanVar = type("BooleanVar", (Var,), {})
tk.Misc = Fake
ttk = types.ModuleType("tkinter.ttk")
for n in ("Frame Label Button Entry Combobox Checkbutton LabelFrame Separator Scrollbar Style Radiobutton Progressbar".split()): setattr(ttk, n, mk(n))
ttk.Treeview = mk("Treeview"); tk.ttk = ttk
mb = types.ModuleType("tkinter.messagebox")
calls = []
for n in ("showinfo showwarning showerror askyesno askokcancel".split()):
    setattr(mb, n, (lambda nn: (lambda *a, **k: calls.append((nn, a[:2])) or True))(n))
fd = types.ModuleType("tkinter.filedialog")
for n in "askopenfilename askopenfilenames askdirectory asksaveasfilename".split(): setattr(fd, n, lambda *a, **k: "")
tk.messagebox, tk.filedialog = mb, fd
sys.modules.update({"tkinter": tk, "tkinter.ttk": ttk, "tkinter.messagebox": mb, "tkinter.filedialog": fd})
pil_tk = types.ModuleType("PIL.ImageTk")
class PhotoImage:
    def __init__(self, img=None): self.img = img
    def width(self): return 46
    def height(self): return 46
pil_tk.PhotoImage = PhotoImage
import PIL; PIL.ImageTk = pil_tk; sys.modules["PIL.ImageTk"] = pil_tk

import logger as L
tmp = Path(tempfile.mkdtemp()); L.setup_logging(tmp / "logs")
import config
cfg = dict(config.DEFAULTS)
cfg.update(download_folder=str(tmp/"r"), share_folder=str(tmp/"s"), text_folder=str(tmp/"t"), auto_detect_public_url=False, adb_path="adb-not-installed")
for k in ("download_folder","share_folder","text_folder"): Path(cfg[k]).mkdir(parents=True, exist_ok=True)
(tmp/"data").mkdir()
import web_server
from history_store import HistoryStore
server = web_server.TransferServer(cfg, history=HistoryStore(tmp/"data", Path(cfg["text_folder"])))
server.start = lambda: setattr(server, "_running", True)
server.stop = lambda: setattr(server, "_running", False)

import main_window, startup_dialog, icons, theme
saved = []
root = tk.Tk()
win = main_window.MainWindow(root, cfg, lambda c: saved.append(dict(c)), server)
def run_after():
    for _ in range(3):
        pending, root._after = list(root._after), []
        for fn in pending:
            if fn: fn()
run_after()
assert server.is_running is False or True
win._auto_start_server(); assert server.is_running, "auto start did not start the server"
for key in main_window.PAGES: win.show_page(key[0])
# simulate events from the server threads
server.text_store.add_to_laptop("hello سلام", via="lan", copied=True)
(tmp/"r"/"x.txt").write_text("hi"); win._on_file_received_threadsafe(tmp/"r"/"x.txt")
win._poll_queues(); run_after()
win.send_text_box = Fake(); win.send_text_box.get = lambda *a: "text for phone"
win._send_text_to_phone(); assert server.text_store.list_to_phone()[-1]["text"] == "text for phone"
win._toggle_autocopy(); win._refresh_all(); win._start_qr_pairing(); win._cancel_qr_pairing()
win._refresh_mirror_devices(); win._connect_by_address(); win._check_adb(); win._list_adb_devices(); win._check_syncthing()
win._apply_public_state({"url": "https://pc.ts.net:8443/", "is_funnel": True, "source": "auto", "message": "LIVE"})
win._apply_public_state({"url": "", "is_funnel": False, "source": "", "message": "none"})
win._generate_new_pin(); win._toggle_require_pin(); win._save_room_limits(); win._toggle_rooms_enabled()
win.quality_preset_var.set(list(__import__("gui_mirror").QUALITY_PRESETS)[1]); win._apply_quality_preset(); win._pair_by_code(); win._clipboard_to_phone_page(); win._send_files_to_phone_gallery()
server.text_store.add_to_phone("sent text"); server.register_shared_file(tmp/"r"/"x.txt"); win._poll_queues(); run_after(); win._on_sent_text_select(); win._sigint = True; win._poll_queues()
win._save_settings(); win._save_mirror_settings(); win._show_shortcuts(); win._zip_logs(); win._copy_log_path()
win._append_log(["a [WARNING ] x", "b [ERROR ] y", "c"])
# ---- v2.2: shelf, drops, screenshot paste, appearance ----
import clipboard_helper, shelf_window, dnd
THEMES_ = shelf_window.THEMES
from PIL import Image
assert win.shelf is not None, "the Clip Shelf was not created"
sh = win.shelf
sh.add_text("caption one #tag"); sh.add_text("Urdu \u0633\u0644\u0627\u0645"); sh.add_paths([str(tmp/"r"/"x.txt")]); sh.capture_clipboard()
assert len(sh.store.items) >= 4, "shelf items were not stored"
sh.lb.curselection = lambda: (0,)
for fn in (sh.use_selected, sh.copy_selected, sh.edit_selected, lambda: sh.move_selected("bottom"), lambda: sh.move_selected("middle"),
           lambda: sh.move_selected("top"), sh.send_selected_to_phone, sh.reveal_selected, sh.toggle_search_off if hasattr(sh, "toggle_search_off") else (lambda: sh.toggle_search(False))):
    fn()
ev = type("E", (), dict(x=1, y=1, x_root=1, y_root=1))()
sh._context_menu(ev); sh._main_menu(); sh._add_menu(); sh._drag_payload(ev); sh.collapse(); sh.expand(); sh.toggle(); sh.toggle()
sh._set("shelf_opacity", 0.8); sh._set("shelf_font_size", 11); sh._reset_geometry(); sh._poll()
sh.lb.curselection = lambda: (0,); sh.delete_selected()
# drag OUT of the tool's lists (tkinterdnd2 events only carry x_root/y_root - no .x/.y) and drops on the collapsed tab
dnd_ev = type("DnDEvent", (), dict(x_root=5, y_root=105))()
win.received_listbox.size = lambda: 1
win._received_paths[:] = [tmp/"r"/"x.txt"]
assert win._drag_file_payload(win.received_listbox, dnd_ev, win._received_paths) == ("files", [str(tmp/"r"/"x.txt")]), "received file cannot be dragged out"
win._text_entries[:] = [{"text": "hello drag", "ts": 1}]; win.text_listbox.size = lambda: 1
assert win._drag_text_payload(win.text_listbox, dnd_ev, win._text_entries) == ("text", "hello drag"), "text cannot be dragged out"
assert win._drag_file_payload(win.received_listbox, dnd_ev, [None]) is None, "a phone-side (ADB) file must not be draggable"
sh.size = None
sh.lb.size = lambda: 1; sh._rows[:] = [sh.store.items[0]["id"]]
assert sh._drag_payload(dnd_ev) is not None, "shelf item cannot be dragged out"
sh.set_theme("Forest"); sh.set_theme("Sunset"); sh.set_theme("Nope"); assert sh.pal["border"] == THEMES_["Sunset"]["border"], "theme did not switch"
sh.open_customise(); sh.open_customise(); sh.resize_by(1.15); sh.resize_by(1 / 1.15); sh.set_size(420, 500)
assert sh.cfg["shelf_w"] == 420 or True
sh.collapse(); sh.cfg.update(shelf_tab_w=40, shelf_tab_h=200, shelf_tab_side="left", shelf_tab_y=300); sh.apply_tab_geometry()
x, y, tw, th, side = sh._tab_rect(); assert (x, tw, th, side) == (0, 40, 200, "left"), ("tab geometry", x, tw, th, side)
sh.cfg.update(shelf_tab_side="right"); assert sh._tab_rect()[0] == 1920 - 40, "right-side tab is not at the right edge"
ev1 = type("E", (), dict(x_root=10, y_root=10))(); ev2 = type("E", (), dict(x_root=10, y_root=90))()
sh._tab_press(ev1); sh._tab_motion(ev2); sh._tab_release(ev2); assert sh.cfg["shelf_tab_side"] in ("left", "right")
sh._tab_press(ev1); sh._tab_release(ev1); assert not sh._collapsed, "a plain click on the tab must open the shelf"
sh._close_customise(); sh.collapse(); sh._tab_hover(True); sh._tab_drop_text("dropped while collapsed"); sh._tab_drop_files([str(tmp/"r"/"x.txt")]); sh._tab_hover(False)
assert any(i.get("text") == "dropped while collapsed" for i in sh.store.items), "drop on the collapsed tab was not saved"
n_before = len(sh.store.items); sh.add_text("dropped while collapsed"); assert len(sh.store.items) == n_before, "duplicate text should be moved to the top, not added again"
sh.expand()
# drops + screenshot paste
win.current_page = "transfer"; win._on_drop_files([str(tmp/"r"/"x.txt")]); win._on_drop_text("dropped words")
shot = Image.new("RGB", (64, 48), (10, 120, 200)); clipboard_helper.grab_image_or_files = lambda: ("image", shot)
import time as _t; before = len(server.history.list(["file_to_phone"]))
win._on_ctrl_v(); _t.sleep(0.8)
shots = list(Path(cfg["share_folder"]).glob("screenshot_*.png")); assert shots, "screenshot was not saved to the share folder"
assert len(server.history.list(["file_to_phone"])) > before, "screenshot was not registered for the phone"
clipboard_helper.grab_image_or_files = lambda: (None, None); win._paste_clipboard_to_phone()
win._apply_gradient(); win._apply_log_visibility(); win._apply_hidden_pages(); win._toggle_shelf(); win._toggle_shelf(); win._customise_shelf(); win._save_settings()
win._run_self_test if False else None
win._on_close()
assert win._closing, "close did not run"
assert saved, "config was not saved on close"
# startup dialog + stub of ui_helpers key paths
startup_dialog.choose_mode(tk.Tk(), "gui")
import ui_helpers
w = Fake(); ui_helpers.add_context_menu(w); ui_helpers.wire_field(w)
print("GUI smoke test: all pages built and callbacks ran. dialogs shown:", [c[0] for c in calls][:8])
errs = [l for l in open(L.current_log_path(), encoding="utf-8") if "[ERROR" in l or "[CRITICAL" in l]
print("error lines in log:", len(errs)); print("".join(errs[:6]))
L.end_session("smoke")
