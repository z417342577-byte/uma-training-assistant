from __future__ import annotations

import tkinter as tk
from tkinter import ttk

COLORS = {
    "background": "#F6F2EC",
    "surface": "#FFFFFF",
    "surface_alt": "#FAF7F2",
    "sidebar": "#2D2926",
    "sidebar_hover": "#403A36",
    "sidebar_active": "#E66C4A",
    "text": "#2D2926",
    "muted": "#81776F",
    "accent": "#E66C4A",
    "accent_dark": "#C95335",
    "success": "#2F8F64",
    "warning": "#C88720",
    "danger": "#C53D3D",
    "border": "#E7DED4",
}


def configure_styles(root: tk.Tk) -> None:
    root.configure(bg=COLORS["background"])
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure(".", font=("Microsoft YaHei UI", 10), background=COLORS["background"], foreground=COLORS["text"])
    style.configure("TFrame", background=COLORS["background"])
    style.configure("Card.TFrame", background=COLORS["surface"], relief="flat")
    style.configure("TLabel", background=COLORS["background"], foreground=COLORS["text"])
    style.configure("Card.TLabel", background=COLORS["surface"], foreground=COLORS["text"])
    style.configure("Muted.TLabel", background=COLORS["background"], foreground=COLORS["muted"])
    style.configure("CardMuted.TLabel", background=COLORS["surface"], foreground=COLORS["muted"])
    style.configure("Title.TLabel", background=COLORS["background"], foreground=COLORS["text"], font=("Microsoft YaHei UI", 20, "bold"))
    style.configure("Section.TLabel", background=COLORS["surface"], foreground=COLORS["text"], font=("Microsoft YaHei UI", 12, "bold"))
    style.configure("TButton", padding=(12, 7), borderwidth=0)
    style.map("TButton", background=[("active", "#E9E0D7")])
    style.configure("Accent.TButton", background=COLORS["accent"], foreground="white", padding=(14, 8))
    style.map("Accent.TButton", background=[("active", COLORS["accent_dark"])], foreground=[("active", "white")])
    style.configure("Danger.TButton", background="#F6DEDE", foreground=COLORS["danger"])
    style.configure("TEntry", padding=7, fieldbackground="white")
    style.configure("TCombobox", padding=6, fieldbackground="white")
    style.configure("TCheckbutton", background=COLORS["surface"], foreground=COLORS["text"])
    style.configure("Treeview", background="white", fieldbackground="white", rowheight=30, bordercolor=COLORS["border"])
    style.configure("Treeview.Heading", background="#F0E9E1", foreground=COLORS["text"], font=("Microsoft YaHei UI", 9, "bold"))
    style.configure("TNotebook", background=COLORS["background"], borderwidth=0)
    style.configure("TNotebook.Tab", padding=(14, 7))
