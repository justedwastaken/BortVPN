"""
BortVPN: split-tunneling VPN window.

Install:  py -m pip install customtkinter psutil pillow
Run:      py bortvpn_ui.py

Use it from your code:
    from bortvpn_ui import VpnBackend, run

    class MyVpn(VpnBackend):
        def connect(self, apps): ...
        def disconnect(self): ...

    run(MyVpn())
"""

import ctypes
import json
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes as wt
from functools import lru_cache

import customtkinter as ctk
from PIL import Image, ImageColor, ImageDraw, ImageFilter

try:
    import psutil
except ImportError:
    psutil = None

BG, CARD, RAISED, LINE = "#090D1B", "#10162A", "#1A2340", "#222C4A"
BLUE, PURPLE, CYAN, GREEN = "#5B72FF", "#9A6BFF", "#3ADCF2", "#42D6A0"
TEXT, MUTED, RED = "#F3F5FF", "#8E9BBD", "#FF6F91"
APPS_HINT = "Choose which apps should use the VPN."
K = 3  # draw large, then shrink, for smooth edges
GOLD = "#F2C94C"
FAVORITES_FILE = os.path.join(
    os.environ.get("APPDATA") or os.path.expanduser("~"), "BortVPN", "favorites.json")

ctk.set_appearance_mode("dark")


def font(size, bold=False):
    return ctk.CTkFont("Segoe UI", size, "bold" if bold else "normal")


def box(*values):
    return [v * K for v in values]


def image(pil, w, h):
    small = pil.resize((w * 2, h * 2), Image.LANCZOS)
    return ctk.CTkImage(small, small, size=(w, h))


def orb_image(top, bottom, glow=0.35, angle=None):
    size = (200 * K, 200 * K)
    fade = Image.linear_gradient("L").resize(size)
    colors = Image.composite(Image.new("RGBA", size, bottom),
                             Image.new("RGBA", size, top), fade)
    ring = box(30, 30, 170, 170)

    halo = Image.new("L", size)
    ImageDraw.Draw(halo).ellipse(ring, outline=int(255 * glow), width=14 * K)
    img = colors.copy()
    img.putalpha(halo.filter(ImageFilter.GaussianBlur(11 * K)))
    draw = ImageDraw.Draw(img)
    draw.ellipse(ring, fill=CARD)

    mask = Image.new("L", size)
    m = ImageDraw.Draw(mask)
    if angle is None:
        m.ellipse(ring, outline=255, width=4 * K)
    else:
        draw.ellipse(ring, outline=LINE, width=4 * K)
        m.arc(ring, angle, angle + 100, fill=255, width=4 * K)
    m.arc(box(76, 78, 124, 126), -55, 235, fill=255, width=6 * K)  # power icon
    m.rounded_rectangle(box(97, 68, 103, 100), radius=3 * K, fill=255)
    img.paste(colors, (0, 0), mask)
    return image(img, 200, 200)


def toggle_image(t):
    img = Image.new("RGBA", (40 * K, 22 * K))
    draw = ImageDraw.Draw(img)
    off, on = ImageColor.getrgb(LINE), ImageColor.getrgb(BLUE)
    color = tuple(int(a + (b - a) * t) for a, b in zip(off, on))
    draw.rounded_rectangle(box(0, 0, 40, 22), radius=11 * K, fill=color)
    x = 3 + 18 * t
    draw.ellipse(box(x, 3, x + 16, 19), fill=TEXT)
    return image(img, 40, 22)


def flag_image():
    img = Image.new("RGBA", (34 * K, 24 * K))
    draw = ImageDraw.Draw(img)
    for i, color in enumerate(("#171717", "#D52B2B", "#F2C94C")):
        draw.rectangle(box(0, i * 8, 34, i * 8 + 8), fill=color)
    mask = Image.new("L", img.size)
    ImageDraw.Draw(mask).rounded_rectangle(box(0, 0, 34, 24), radius=5 * K, fill=255)
    img.putalpha(mask)
    return image(img, 34, 24)


# exe name -> friendly name, in the order popular apps are listed
POPULAR = {
    "chrome.exe": "Google Chrome", "msedge.exe": "Microsoft Edge",
    "firefox.exe": "Firefox", "brave.exe": "Brave", "opera.exe": "Opera",
    "discord.exe": "Discord", "spotify.exe": "Spotify",
    "steam.exe": "Steam", "steamwebhelper.exe": "Steam",
    "javaw.exe": "Java / Minecraft", "minecraft.windows.exe": "Minecraft",
    "robloxplayerbeta.exe": "Roblox", "epicgameslauncher.exe": "Epic Games",
    "whatsapp.exe": "WhatsApp", "whatsapp.root.exe": "WhatsApp",
    "telegram.exe": "Telegram", "ms-teams.exe": "Teams", "zoom.exe": "Zoom",
    "obs64.exe": "OBS Studio",
}
RANK = list(dict.fromkeys(POPULAR.values()))


def logo_image():
    """BortVPN mark: a gradient shield with a white B."""
    s = 4
    size = (64 * s, 64 * s)

    def curve(a, c, b):
        return [tuple(((1 - t) ** 2 * a[i] + 2 * (1 - t) * t * c[i] + t * t * b[i]) * s
                      for i in (0, 1)) for t in (n / 20 for n in range(21))]

    shield = ([(32 * s, 2 * s)] + curve((59, 12), (60, 48), (32, 62))
              + curve((32, 62), (4, 48), (5, 12)))
    fade = Image.linear_gradient("L").resize(size)
    logo = Image.composite(Image.new("RGBA", size, PURPLE),
                           Image.new("RGBA", size, BLUE), fade)
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).polygon(shield, fill=255)
    logo.putalpha(mask)

    letter = Image.new("L", size)
    draw = ImageDraw.Draw(letter)
    for x0, y0, x1, y1, r, fill in (
            (22, 16, 41, 33, 8, 255), (22, 29, 44, 47, 9, 255),
            (21, 16, 29, 47, 1, 255),
            (29, 22, 35, 27, 2.5, 0), (29, 35, 37, 41, 3, 0)):
        draw.rounded_rectangle([x0 * s, y0 * s, x1 * s, y1 * s], radius=r * s, fill=fill)
    logo.paste("white", mask=letter)
    return logo


class BitmapHeader(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("width", wt.LONG), ("height", wt.LONG),
                ("planes", wt.WORD), ("bits", wt.WORD), ("compression", wt.DWORD),
                ("image_size", wt.DWORD), ("xppm", wt.LONG), ("yppm", wt.LONG),
                ("used", wt.DWORD), ("important", wt.DWORD)]


if os.name == "nt":
    user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")

    def declare(function, result, *args):
        function.restype, function.argtypes = result, args

    declare(user32.PrivateExtractIconsW, wt.UINT, wt.LPCWSTR, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, ctypes.POINTER(wt.HICON),
            ctypes.POINTER(wt.UINT), wt.UINT, wt.UINT)
    declare(user32.DrawIconEx, wt.BOOL, wt.HDC, ctypes.c_int, ctypes.c_int, wt.HICON,
            ctypes.c_int, ctypes.c_int, wt.UINT, wt.HBRUSH, wt.UINT)
    declare(user32.DestroyIcon, wt.BOOL, wt.HICON)
    declare(gdi32.CreateCompatibleDC, wt.HDC, wt.HDC)
    declare(gdi32.CreateDIBSection, wt.HBITMAP, wt.HDC, ctypes.POINTER(BitmapHeader),
            wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD)
    declare(gdi32.SelectObject, wt.HGDIOBJ, wt.HDC, wt.HGDIOBJ)
    declare(gdi32.DeleteObject, wt.BOOL, wt.HGDIOBJ)
    declare(gdi32.DeleteDC, wt.BOOL, wt.HDC)


@lru_cache(maxsize=None)
def app_icon(path, n=64):
    """The icon built into a Windows .exe, or None."""
    if not path or os.name != "nt":
        return None
    hicon, icon_id = wt.HICON(), wt.UINT()
    found = user32.PrivateExtractIconsW(path, 0, n, n, ctypes.byref(hicon),
                                        ctypes.byref(icon_id), 1, 0)
    if found != 1 or not hicon.value:
        return None
    header = BitmapHeader(ctypes.sizeof(BitmapHeader), n, -n, 1, 32)
    pixels = ctypes.c_void_p()
    dc = gdi32.CreateCompatibleDC(None)
    bitmap = gdi32.CreateDIBSection(dc, ctypes.byref(header), 0,
                                    ctypes.byref(pixels), None, 0)
    data = None
    if bitmap:
        old = gdi32.SelectObject(dc, bitmap)
        user32.DrawIconEx(dc, 0, 0, hicon, n, n, 0, None, 3)
        gdi32.GdiFlush()
        data = ctypes.string_at(pixels, n * n * 4)
        gdi32.SelectObject(dc, old)
        gdi32.DeleteObject(bitmap)
    gdi32.DeleteDC(dc)
    user32.DestroyIcon(hicon)
    if data is None:
        return None
    icon = Image.frombuffer("RGBA", (n, n), data, "raw", "BGRA", 0, 1).copy()
    if icon.getchannel("A").getextrema()[1] == 0:  # old icon without transparency
        icon.putalpha(icon.convert("L").point(lambda v: 255 if v else 0))
    return ctk.CTkImage(icon, icon, size=(32, 32))


def read_favorites():
    """Saved favorites as {app name: exe path}."""
    try:
        with open(FAVORITES_FILE, encoding="utf-8") as file:
            data = json.load(file)
        return {k: v for k, v in data.items() if isinstance(v, str)}
    except (OSError, ValueError, AttributeError):
        return {}


class Toggle(ctk.CTkLabel):
    """A switch that slides instead of snapping."""

    def __init__(self, parent, frames, on, command):
        step = len(frames) - 1 if on else 0
        super().__init__(parent, text="", image=frames[step], cursor="hand2")
        self.frames, self.step, self.on = frames, step, on
        self.command, self.job = command, None
        self.bind("<Button-1>", self.flip)

    def flip(self, _event=None):
        self.on = not self.on
        self.command(self.on)
        if self.job:
            self.after_cancel(self.job)
        self.animate()

    def animate(self):
        target = len(self.frames) - 1 if self.on else 0
        self.step += 1 if target > self.step else -1
        self.configure(image=self.frames[self.step])
        self.job = self.after(16, self.animate) if self.step != target else None

    def destroy(self):
        if self.job:
            self.after_cancel(self.job)
        super().destroy()


class VpnBackend:
    """Subclass this to plug in your VPN code.

    `apps` is {app name: [exe paths]} for the apps switched on. Calls run one at
    a time on a background thread (don't touch the UI there), so use timeouts.
    Return only once the work is really done, and raise an error if it fails.
    """

    def connect(self, apps):
        raise NotImplementedError("No VPN backend is set up yet.")

    def disconnect(self):
        """Must be safe to call when not connected."""
        raise NotImplementedError("disconnect() isn’t written yet.")

    def set_apps(self, apps):
        """Called when the selection changes while connected."""
        raise NotImplementedError("Reconnect to apply app changes.")


class BortVPN(ctk.CTk):
    def __init__(self, backend=None):
        super().__init__()
        self.title("BortVPN")
        self.geometry("420x620")
        self.resizable(False, False)
        self.configure(fg_color=BG)
        self.logo = logo_image()
        if os.name == "nt":  # window and taskbar icon
            ico = os.path.join(tempfile.gettempdir(), "bortvpn.ico")
            self.logo.save(ico, sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
            self.iconbitmap(ico)

        self.vpn, self.job, self.hover = "off", None, False
        self.selected = set()
        self.backend = backend or VpnBackend()
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.error, self.exe_paths = "", {}
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.favorites = read_favorites()
        self.rows, self.rows_job = {}, None
        self.page = "Home"
        self.apps_loaded = False

        self.orbs = {
            ("off", False): orb_image(BLUE, PURPLE, .35),
            ("off", True): orb_image(BLUE, PURPLE, .65),
            ("on", False): orb_image(GREEN, CYAN, .40),
            ("on", True): orb_image(GREEN, CYAN, .70),
        }
        self.spin_frame = lru_cache(maxsize=None)(lambda a: orb_image(BLUE, PURPLE, .5, a))
        self.toggle_frames = [toggle_image(i / 7) for i in range(8)]

        self.build_header()
        area = ctk.CTkFrame(self, fg_color=BG)
        area.pack(fill="both", expand=True, padx=22, pady=(0, 16))
        self.pages = {n: ctk.CTkFrame(area, fg_color=BG) for n in ("Home", "Apps")}
        self.build_home(self.pages["Home"])
        self.build_apps(self.pages["Apps"])
        for page in self.pages.values():
            page.place(x=0, y=0, relwidth=1, relheight=1)
        self.pages["Home"].lift()

        self.bind("<space>", self.key_connect)
        self.bind("<Return>", self.key_connect)
        self.after(50, self.tint_titlebar)
        self.after(250, lambda: self.apps_loaded or self.load_apps())

    def label(self, parent, text, size=12, color=TEXT, bold=False, **kwargs):
        return ctk.CTkLabel(parent, text=text, text_color=color,
                            font=font(size, bold), **kwargs)

    def card(self, parent):
        return ctk.CTkFrame(parent, fg_color=CARD, corner_radius=14,
                            border_width=1, border_color=LINE)

    def build_header(self):
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=22, pady=(16, 14))
        mark = ctk.CTkImage(self.logo, self.logo, size=(34, 34))
        ctk.CTkLabel(bar, text="", image=mark).pack(side="left")
        self.label(bar, "BortVPN", 16, bold=True).pack(side="left", padx=10)
        self.nav = ctk.CTkSegmentedButton(
            bar, values=["Home", "Apps"], command=self.show, height=32,
            corner_radius=10, font=font(12, True), text_color=TEXT,
            fg_color=CARD, unselected_color=CARD, unselected_hover_color=LINE,
            selected_color=RAISED, selected_hover_color=RAISED)
        self.nav.set("Home")
        self.nav.pack(side="right")

    def build_home(self, page):
        self.label(page, "Your connection. Your world.", 20, bold=True).pack(pady=(30, 0))
        self.label(page, "One server, one button.", 12, MUTED).pack()

        self.orb = ctk.CTkLabel(page, text="", cursor="hand2")
        self.orb.pack(pady=(26, 6))
        self.orb.bind("<Button-1>", self.toggle_connection)
        self.orb.bind("<Enter>", lambda e: self.set_hover(True))
        self.orb.bind("<Leave>", lambda e: self.set_hover(False))
        self.status = self.label(page, "", 17, bold=True)
        self.status.pack()
        self.hint = self.label(page, "", 11, MUTED, wraplength=340)
        self.hint.pack()

        server = self.card(page)
        server.pack(side="bottom", fill="x", pady=(0, 8))
        row = ctk.CTkFrame(server, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=12)
        ctk.CTkLabel(row, text="", image=flag_image()).pack(side="left")
        text = ctk.CTkFrame(row, fg_color="transparent")
        text.pack(side="left", padx=12)
        self.label(text, "Germany", 13, bold=True, height=18).pack(anchor="w")
        self.summary = self.label(text, "No apps selected", 11, MUTED, height=18)
        self.summary.pack(anchor="w")
        self.small_button(row, "Choose apps", self.open_apps).pack(side="right")
        self.refresh_home()

    def build_apps(self, page):
        top = ctk.CTkFrame(page, fg_color="transparent")
        top.pack(fill="x", pady=(8, 10))
        self.label(top, "Apps", 20, bold=True).pack(side="left")
        self.small_button(top, "Refresh", self.load_apps).pack(side="right")
        self.apps_hint = self.label(page, APPS_HINT, 12, MUTED, height=18, wraplength=360)
        self.apps_hint.pack(anchor="w", pady=(0, 10))
        self.search = ctk.CTkEntry(
            page, placeholder_text="Search apps", height=36, corner_radius=10,
            border_width=1, fg_color=CARD, border_color=LINE, text_color=TEXT,
            placeholder_text_color=MUTED, font=font(12))
        self.search.pack(fill="x", pady=(0, 10))
        self.search.bind("<KeyRelease>", self.on_search)
        self.search.bind("<Escape>", self.clear_search)
        self.app_list = ctk.CTkScrollableFrame(
            page, fg_color=CARD, corner_radius=14, border_width=1,
            border_color=LINE, scrollbar_button_color=LINE,
            scrollbar_button_hover_color=MUTED)
        self.app_list.pack(fill="both", expand=True)
        self.app_list._parent_canvas.configure(yscrollincrement=4)  # 80 px per notch

    def small_button(self, parent, text, command):
        return ctk.CTkButton(parent, text=text, command=command, width=80, height=30,
                             corner_radius=10, fg_color=RAISED, hover_color=LINE,
                             text_color=TEXT, font=font(11, True))

    def show(self, name):
        if name == self.page:
            return
        self.page = name
        self.focus_set()  # so Space on Home doesn't type into the search box
        page = self.pages[name]
        if name == "Apps" and not self.apps_loaded:
            self.load_apps()

        page.lift()

    def open_apps(self):
        self.nav.set("Apps")
        self.show("Apps")

    def set_hover(self, hover):
        self.hover = hover
        self.refresh_home()

    def key_connect(self, _event=None):
        if self.page == "Home":
            self.toggle_connection()

    def toggle_connection(self, _event=None):
        if self.vpn == "off":
            self.start("connecting", self.backend.connect, self.selected_apps())
        elif self.vpn != "disconnecting":  # connected, stuck, or cancelling
            self.start("disconnecting", self.backend.disconnect)

    def start(self, state, call, *args):
        if self.job:
            self.after_cancel(self.job)
        self.vpn, self.error = state, ""
        self.apps_hint.configure(text=APPS_HINT, text_color=MUTED)
        self.task = self.worker.submit(call, *args)
        self.refresh_home()
        self.spin(0)

    def spin(self, step):
        if self.task.done():
            return self.finish()
        self.orb.configure(image=self.spin_frame(step * 24 % 360))
        self.job = self.after(20, self.spin, step + 1)

    def finish(self):
        self.job = None
        error = self.task.exception()
        if self.vpn == "connecting":
            self.vpn = "off" if error else "on"
        else:
            self.vpn = "stuck" if error else "off"
        self.error = (str(error) or type(error).__name__) if error else ""
        self.refresh_home()

    def refresh_home(self):
        title, hint = {
            "off": ("Couldn’t connect", self.error) if self.error
                   else ("Not connected", "Click the button to connect"),
            "connecting": ("Connecting…", "Click to cancel"),
            "on": ("Connected", "Click to disconnect"),
            "disconnecting": ("Disconnecting…", "One moment"),
            "stuck": ("Couldn’t disconnect", f"{self.error} Click to retry."),
        }[self.vpn]
        color = GREEN if self.vpn == "on" else RED if self.error else TEXT
        self.status.configure(text=title, text_color=color)
        self.hint.configure(text=hint)
        if self.vpn not in ("connecting", "disconnecting"):
            look = "on" if self.vpn == "on" else "off"
            self.orb.configure(image=self.orbs[look, self.hover])

    def message(self, text):
        self.label(self.app_list, text, 11, MUTED, wraplength=300,
                   justify="left").pack(anchor="w", padx=12, pady=16)

    def load_apps(self):
        self.apps_loaded = True
        if self.rows_job:
            self.after_cancel(self.rows_job)
            self.rows_job = None
        for child in self.app_list.winfo_children():
            child.destroy()
        self.rows = {}
        if psutil is None:
            return self.message("Install psutil to list apps:\npy -m pip install psutil")
        try:
            pids = {c.pid for c in psutil.net_connections(kind="inet") if c.pid}
        except (psutil.AccessDenied, OSError):
            return self.message("Windows blocked the process list.\nTry running as administrator.")

        apps = {}  # name -> [process count, exe path]
        for pid in pids:
            try:
                proc = psutil.Process(pid)
                exe = proc.name()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            try:
                path = proc.exe()
            except (psutil.Error, OSError):
                path = ""
            key = exe.lower()
            name = POPULAR.get(key) or (exe[:-4] if key.endswith(".exe") else exe)
            entry = apps.setdefault(name, [0, path])
            entry[0] += 1
            if path:
                self.exe_paths.setdefault(name, set()).add(path)
            if path and (not entry[1] or key != "steamwebhelper.exe"):
                entry[1] = path
        for name, path in self.favorites.items():
            apps.setdefault(name, [0, path])  # keep favorites visible when closed
            if path:
                self.exe_paths.setdefault(name, {path})
        if not apps:
            return self.message("No apps are using the network. Press Refresh to check again.")

        self.headers = {t: self.label(self.app_list, t, 11, MUTED, bold=True)
                        for t in ("Favorites", "Popular", "Other apps")}
        self.no_match = self.label(self.app_list, "", 11, MUTED, wraplength=300)
        loading = self.label(self.app_list, "Loading apps…", 11, MUTED)
        loading.pack(pady=16)
        self.build_rows(list(apps.items()), loading)

    def build_rows(self, queue, loading):
        """Create a few rows at a time so the window stays responsive."""
        for name, info in queue[:3]:
            self.rows[name] = self.add_row(name, *info)
        if queue[3:]:
            self.rows_job = self.after(5, self.build_rows, queue[3:], loading)
        else:
            self.rows_job = None
            loading.destroy()
            self.arrange()

    def arrange(self):
        """Show the rows that match the search, favorites first."""
        if not self.rows or self.rows_job:
            return
        query = self.search.get().strip()
        for child in self.app_list.winfo_children():
            child.pack_forget()
        names = [n for n in self.rows if query.lower() in n.lower()]
        favorites = sorted((n for n in names if n in self.favorites), key=str.lower)
        popular = [n for n in RANK if n in names and n not in self.favorites]
        others = sorted((n for n in names if n not in RANK and n not in self.favorites),
                        key=str.lower)
        for title, group in (("Favorites", favorites), ("Popular", popular),
                             ("Other apps", others)):
            if group:
                self.headers[title].pack(anchor="w", padx=8, pady=(6, 0))
            for name in group:
                self.rows[name].pack(fill="x", padx=4, pady=5)
        if not names:
            self.no_match.configure(text=f"No apps match “{query}”.")
            self.no_match.pack(padx=12, pady=16)

    def on_search(self, _event=None):
        self.arrange()
        self.app_list._parent_canvas.yview_moveto(0)

    def clear_search(self, _event=None):
        self.search.delete(0, "end")
        self.focus_set()
        self.on_search()

    def paint_star(self, star, name):
        saved = name in self.favorites
        star.configure(text="★" if saved else "☆", text_color=GOLD if saved else MUTED)

    def toggle_favorite(self, name, path, star):
        if name in self.favorites:
            del self.favorites[name]
        else:
            self.favorites[name] = path
        try:
            os.makedirs(os.path.dirname(FAVORITES_FILE), exist_ok=True)
            with open(FAVORITES_FILE, "w", encoding="utf-8") as file:
                json.dump(self.favorites, file)
        except OSError as error:
            print(f"Couldn't save favorites: {error}")
        self.paint_star(star, name)
        self.arrange()

    def add_row(self, name, count, path):
        row = ctk.CTkFrame(self.app_list, fg_color="transparent")
        # pack the controls first so long names can't push them off the row
        Toggle(row, self.toggle_frames, name in self.selected,
               lambda on: self.select(name, on)).pack(side="right", padx=4)
        star = ctk.CTkLabel(row, text="", width=30, cursor="hand2",
                            font=ctk.CTkFont("Segoe UI Symbol", 18))
        self.paint_star(star, name)
        star.bind("<Button-1>", lambda e: self.toggle_favorite(name, path, star))
        star.bind("<Enter>", lambda e: star.configure(text_color=GOLD))
        star.bind("<Leave>", lambda e: self.paint_star(star, name))
        star.pack(side="right")
        icon = app_icon(path)  # letter tile if the app has no readable icon
        ctk.CTkLabel(row, text="" if icon else name[:1].upper(), image=icon,
                     width=34, height=34, corner_radius=10,
                     fg_color="transparent" if icon else RAISED,
                     text_color=CYAN, font=font(13, True)).pack(side="left")
        text = ctk.CTkFrame(row, fg_color="transparent")
        text.pack(side="left", padx=10)
        self.label(text, name[:24], 12, bold=True, height=18).pack(anchor="w")
        many = "processes" if count > 1 else "process"
        status = f"{count} {many}" if count else "Not active right now"
        self.label(text, status, 10, MUTED, height=16).pack(anchor="w")
        return row

    def select(self, name, on):
        if on:
            self.selected.add(name)
        else:
            self.selected.discard(name)
        n = len(self.selected)
        self.summary.configure(
            text=f"{n} app{'s' if n != 1 else ''} selected" if n else "No apps selected")

        if self.vpn in ("connecting", "on"):
            self.check_update(self.worker.submit(self.backend.set_apps, self.selected_apps()))

    def selected_apps(self):
        return {name: sorted(self.exe_paths.get(name, ())) for name in self.selected}

    def check_update(self, task):
        if not task.done():
            self.after(100, self.check_update, task)
        elif task.exception() and self.vpn != "off":
            self.apps_hint.configure(text=str(task.exception()), text_color=RED)
        else:
            self.apps_hint.configure(text=APPS_HINT, text_color=MUTED)

    def close(self):
        self.withdraw()
        if self.vpn != "off":
            error = self.worker.submit(self.backend.disconnect).exception()  # waits
            if error:
                print(f"Couldn't disconnect: {error}")
        self.worker.shutdown()
        self.destroy()

    def tint_titlebar(self):
        # Windows 11: match the title bar to the app background (colour is BGR).
        try:
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            color = ctypes.c_int(0x001B0D09)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), 4)
        except (AttributeError, OSError):
            pass


def run(backend=None):
    if os.name == "nt":  # so the taskbar shows our logo, not Python's
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Bort.VPN")
    BortVPN(backend).mainloop()


if __name__ == "__main__":
    run()
