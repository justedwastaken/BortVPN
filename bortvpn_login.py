"""
BortVPN sign-in screen, shown before the main window.

Run:  py bortvpn_login.py   (keep bortvpn_ui.py in the same folder)

Use it from your code:
    from bortvpn_login import run

    def login(number):  # text, so leading zeros survive
        ...  # return a session token if correct, None if not

    run(login)          # or run(login, MyVpn())

Whatever login() returns is stored in backend.session.
"""

import ctypes
import os

import customtkinter as ctk

from bortvpn_ui import BG, BLUE, CARD, LINE, MUTED, PURPLE, RED, TEXT, BortVPN, font


def no_login(number):
    """Lets nobody in until you plug in a real check."""
    raise NotImplementedError("Login isn’t set up yet.")


class LoginScreen(ctk.CTkFrame):
    def __init__(self, app, check, on_success):
        super().__init__(app, fg_color=BG, corner_radius=0)
        self.app, self.check, self.on_success = app, check, on_success
        self.signing_in = False

        mark = ctk.CTkImage(app.logo, app.logo, size=(72, 72))
        ctk.CTkLabel(self, text="", image=mark).pack(pady=(78, 14))
        self.text("Sign in to BortVPN", TEXT, font(21, True)).pack()
        self.text("Your connection. Your world.", MUTED, font(12)).pack(pady=(0, 22))

        self.number = self.field("Login number", show="•")
        self.number.bind("<Return>", self.submit)
        for key in ("<Tab>", "<Shift-Tab>"):  # keep focus on this screen
            self.number.bind(key, lambda e: "break")

        reveal = ctk.CTkCheckBox(
            self, text="Show number", width=300, checkbox_width=18,
            checkbox_height=18, corner_radius=5, border_width=1, border_color=LINE,
            fg_color=BLUE, hover_color=PURPLE, text_color=MUTED, font=font(11),
            command=lambda: self.number.configure(show="" if reveal.get() else "•"))
        reveal.pack(pady=(0, 16))

        self.button = ctk.CTkButton(
            self, text="Sign in", command=self.submit, width=300, height=42,
            corner_radius=10, fg_color=BLUE, hover_color=PURPLE,
            text_color="white", font=font(13, True))
        self.button.pack()
        self.message = self.text("", RED, font(11), wraplength=300)
        self.message.pack(pady=(10, 0))

    def text(self, value, color, style, **kwargs):
        return ctk.CTkLabel(self, text=value, text_color=color, font=style, **kwargs)

    def field(self, name, **kwargs):
        self.text(name, MUTED, font(11), width=300, height=18, anchor="w").pack()
        entry = ctk.CTkEntry(
            self, width=300, height=40, corner_radius=10, border_width=1,
            fg_color=CARD, border_color=LINE, text_color=TEXT, font=font(12), **kwargs)
        entry.pack(pady=(3, 10))
        return entry

    def submit(self, _event=None):
        if self.signing_in:
            return
        number = self.number.get().replace(" ", "")
        if not number.isdigit():
            self.message.configure(text="Enter your login number (digits only).")
            return
        self.signing_in = True
        self.button.configure(text="Signing in…", state="disabled")
        self.message.configure(text="")
        # runs in the background so the window doesn't freeze
        self.poll(self.app.worker.submit(self.check, number))

    def poll(self, task):
        if not task.done():
            self.after(50, self.poll, task)
            return
        error = task.exception()
        if error is None and task.result():
            self.on_success(task.result())
            return
        self.signing_in = False
        self.button.configure(text="Sign in", state="normal")
        self.message.configure(
            text=(str(error) or "Sign-in failed.") if error else "Wrong login number.")


def run(check=no_login, backend=None):
    if os.name == "nt":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Bort.VPN")
    app = BortVPN(backend)
    keys = ("<space>", "<Return>")
    for key in keys:  # stop these pressing Connect behind the sign-in screen
        app.unbind(key)

    def signed_in(session):
        app.backend.session = session
        screen.destroy()
        app.focus_set()
        for key in keys:
            app.bind(key, app.key_connect)

    screen = LoginScreen(app, check, signed_in)
    screen.place(x=0, y=0, relwidth=1, relheight=1)
    app.after(300, screen.number.focus_set)
    app.mainloop()


if __name__ == "__main__":
    run()
