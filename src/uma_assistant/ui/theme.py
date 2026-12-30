from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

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


def _checkbox_icon(root: tk.Misc, *, checked: bool, enabled: bool) -> ImageTk.PhotoImage:
    scale = 4
    image = Image.new("RGBA", (18 * scale, 18 * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    if checked and enabled:
        background = COLORS["accent"]
        outline = COLORS["accent_dark"]
        mark = "white"
    elif checked:
        background = "#D7CBC0"
        outline = "#BFB1A5"
        mark = "#F8F4EF"
    elif enabled:
        background = "white"
        outline = "#B9A99D"
        mark = ""
    else:
        background = "#F1ECE6"
        outline = "#D9CFC5"
        mark = ""
    draw.rounded_rectangle(
        (8, 8, 63, 63),
        radius=9,
        fill=background,
        outline=outline,
        width=4,
    )
    if mark:
        draw.line(((19, 37), (31, 49), (54, 23)), fill=mark, width=8, joint="curve")
    image = image.resize((18, 18), Image.Resampling.LANCZOS)
    return ImageTk.PhotoImage(image, master=root)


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
    style.configure("TSpinbox", padding=7, fieldbackground="white", arrowsize=14)
    style.configure("TCombobox", padding=6, fieldbackground="white")
    checkbox_icons = (
        _checkbox_icon(root, checked=False, enabled=True),
        _checkbox_icon(root, checked=True, enabled=True),
        _checkbox_icon(root, checked=False, enabled=False),
        _checkbox_icon(root, checked=True, enabled=False),
    )
    root._uma_checkbox_icons = checkbox_icons
    if "Warm.Checkbutton.indicator" not in style.element_names():
        style.element_create(
            "Warm.Checkbutton.indicator",
            "image",
            checkbox_icons[0],
            ("selected", checkbox_icons[1]),
            ("disabled", checkbox_icons[2]),
            ("selected", "disabled", checkbox_icons[3]),
            border=0,
            sticky="w",
        )
    style.layout(
        "TCheckbutton",
        [
            (
                "Checkbutton.padding",
                {
                    "sticky": "nswe",
                    "children": [
                        ("Warm.Checkbutton.indicator", {"side": "left", "sticky": ""}),
                        (
                            "Checkbutton.focus",
                            {
                                "side": "left",
                                "sticky": "w",
                                "children": [("Checkbutton.label", {"sticky": "nswe"})],
                            },
                        ),
                    ],
                },
            )
        ],
    )
    style.configure("TCheckbutton", background=COLORS["surface"], foreground=COLORS["text"], padding=(0, 3))
    style.map(
        "TCheckbutton",
        background=[("active", COLORS["surface"])],
        foreground=[("disabled", COLORS["muted"])],
    )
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
