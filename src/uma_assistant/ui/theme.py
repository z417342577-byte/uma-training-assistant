from __future__ import annotations

import tkinter as tk
from tkinter import ttk

COLORS = {
    "background": "#FAF6F1",
    "surface": "#FFFDF9",
    "surface_alt": "#F7EFE6",
    "sidebar": "#F7EBDD",
    "sidebar_hover": "#ECDCCC",
    "sidebar_active": "#E46B4A",
    "text": "#3A302B",
    "muted": "#8A7A70",
    "accent": "#E46B4A",
    "accent_dark": "#C95738",
    "success": "#2F8F64",
    "warning": "#C88720",
    "danger": "#C53D3D",
    "border": "#E9DDD0",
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
    style.configure("TButton", padding=(12, 8), borderwidth=0, background="#F3E9DE")
    style.map("TButton", background=[("active", "#E9E0D7")])
    style.configure("Compact.TButton", padding=(8, 3), borderwidth=0, background="#F3E9DE")
    style.map("Compact.TButton", background=[("active", "#E9E0D7")])
    style.configure("Compact.Accent.TButton", padding=(8, 3), borderwidth=0, background=COLORS["accent"], foreground="white")
    style.map("Compact.Accent.TButton", background=[("active", COLORS["accent_dark"])], foreground=[("active", "white")])
    style.configure("Compact.Danger.TButton", padding=(8, 3), borderwidth=0, background="#F6DEDE", foreground=COLORS["danger"])
    style.map("Compact.Danger.TButton", background=[("active", "#EFCACA")])
    style.configure("Accent.TButton", background=COLORS["accent"], foreground="white", padding=(14, 8))
    style.map("Accent.TButton", background=[("active", COLORS["accent_dark"])], foreground=[("active", "white")])
    style.configure("Danger.TButton", background="#F6DEDE", foreground=COLORS["danger"])
    style.configure("TEntry", padding=7, fieldbackground="white")
    style.configure("TCombobox", padding=6, fieldbackground="white")
    style.configure("TCheckbutton", background=COLORS["surface"], foreground=COLORS["text"])
    style.configure("Treeview", background="white", fieldbackground="white", rowheight=32, bordercolor=COLORS["border"])
    style.configure("SupportCard.Treeview", background="white", fieldbackground="white", rowheight=52, bordercolor=COLORS["border"])
    style.configure("Treeview.Heading", background="#F0E9E1", foreground=COLORS["text"], font=("Microsoft YaHei UI", 9, "bold"))
    style.configure("SupportCard.Treeview.Heading", background="#F0E9E1", foreground=COLORS["text"], font=("Microsoft YaHei UI", 9, "bold"))
    style.configure("Selection.Treeview", background="white", fieldbackground="white", rowheight=56, bordercolor=COLORS["border"])
    style.configure("Selection.Treeview.Heading", background="#F0E9E1", foreground=COLORS["text"], font=("Microsoft YaHei UI", 9, "bold"))
    style.configure("TNotebook", background=COLORS["background"], borderwidth=0)
    style.configure("TNotebook.Tab", padding=(14, 7))
    style.map(
        "TNotebook.Tab",
        background=[("selected", COLORS["surface"]), ("active", COLORS["surface_alt"])],
        foreground=[("selected", COLORS["accent_dark"])],
    )
