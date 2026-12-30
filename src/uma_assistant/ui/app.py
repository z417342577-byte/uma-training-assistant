from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import uuid
from datetime import datetime
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from tkinter import filedialog, messagebox, simpledialog
import tkinter as tk
from tkinter import ttk

from uma_assistant.data.catalog import load_catalog_package
from uma_assistant.domain.enums import NoItemPolicy, SelectionMode, StaminaTriggerMode
from uma_assistant.domain.layout import display_mode_label, normalize_display_mode, viewport_display_mode
from uma_assistant.domain.models import (
    AssistantSettings,
    DeviceProfile,
    ExecutionTarget,
    HallOfFameEntry,
    InheritanceFormationPreset,
    MultiRoundTask,
    OwnedCharacterCard,
    OwnedSupportCard,
    RaceDefinition,
    RaceSchedulePreset,
    ScheduleEntry,
    StaminaItemRule,
    StaminaItemStock,
    StaminaRecoveryPreset,
    SupportFormationPreset,
    TrainerAbilityAutoPreset,
    TrainerAbilityRule,
)
from uma_assistant.domain.trainer_abilities import TRAINER_ABILITY_DEFINITIONS
from uma_assistant.service import AppService
from uma_assistant.ui.card_grid import CardGridView, CardViewItem, TreeThumbnailLoader
from uma_assistant.runtime.screenshots import save_bgra_bmp, save_bgra_png
from uma_assistant.runtime.control import RunStopped
from uma_assistant.ui.theme import COLORS, configure_styles
from uma_assistant.ui.support_deck import SupportCardChoice, SupportDeckPanel
from uma_assistant.version import APP_NAME, VERSION
from uma_assistant.workflows.account_identification import AccountIdentificationWorkflow, account_identification_steps


SUPPORT_TYPE_LABELS = {
    "speed": "速度",
    "stamina": "耐力",
    "power": "力量",
    "guts": "根性",
    "wisdom": "智力",
    "friend": "友人",
    "group": "团队",
}


def support_type_label(value: object) -> str:
    text = str(value or "").strip()
    return SUPPORT_TYPE_LABELS.get(text.casefold(), text)


TASK_SCENARIOS = [
    ("ura_finals", "新設！URAファイナルズ", "URA"),
    ("aoharu", "アオハル杯～輝け、チームの絆～", "アオハル杯"),
    ("climax", "Make a new track!!～クライマックス開幕～", "クライマックス"),
    ("grand_live", "つなげ、照らせ、ひかれ。私たちのグランドライブ", "グランドライブ"),
    ("grand_masters", "グランドマスターズ-継ぐ者達へ-", "グランドマスターズ"),
    ("project_l_arc", "Reach for the stars プロジェクトL'Arc", "プロジェクトL'Arc"),
    ("uaf", "U.A.F. Ready GO! ～アスリートのキラメキ～", "U.A.F."),
    ("harvest_festival", "収穫ッ！満腹ッ！大豊食祭", "大豊食祭"),
    ("mecha_uma", "走れ！メカウマ娘-夢繋ぐ発明-", "メカウマ娘"),
    ("twinkle_legends", "The Twinkle Legends", "TTL"),
    ("island", "無人島へようこそ-DESIGN YOUR ISLAND-", "無人島"),
    ("onsen", "ごくらく♪ゆこま温泉郷", "温泉郷"),
    ("beyond_dreams", "Beyond Dreams 共に前へ、共に光を", "Beyond Dreams"),
    ("tresen_ken", "らっしゃい！トレセン軒～恩返し、始めました～", "トレセン軒"),
    ("shundai_sai", "朋、史解き ―午式駿大祭―", "駿大祭"),
]


class ScrollablePageViewport(tk.Frame):
    """Host a page at its natural size and expose scrollbars only when needed."""

    def __init__(self, parent: tk.Widget) -> None:
        super().__init__(parent, bg=COLORS["background"])
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, bg=COLORS["background"], highlightthickness=0)
        self.v_scroll = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.h_scroll = ttk.Scrollbar(self, orient="horizontal", command=self.canvas.xview)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.v_scroll.grid(row=0, column=1, sticky="ns")
        self.h_scroll.grid(row=1, column=0, sticky="ew")
        self.canvas.configure(yscrollcommand=self.v_scroll.set, xscrollcommand=self.h_scroll.set)
        self.body = tk.Frame(self.canvas, bg=COLORS["background"])
        self._window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self._refresh_job: str | None = None
        self._verify_job: str | None = None
        self._last_state: tuple[int, int, int, int] | None = None
        self._laying_out = False
        self.canvas.bind("<Configure>", self._schedule_layout, add="+")
        self.body.bind("<Configure>", self._schedule_layout, add="+")

    def _schedule_layout(self, _event=None) -> None:
        if self._refresh_job is not None or self._laying_out:
            return
        try:
            self._refresh_job = self.after_idle(self._refresh_layout)
        except tk.TclError:
            self._refresh_job = None

    def on_show(self) -> None:
        self.canvas.xview_moveto(0.0)
        self.canvas.yview_moveto(0.0)
        self.invalidate_layout()

    def invalidate_layout(self) -> None:
        self._last_state = None
        self._schedule_layout()

    def _refresh_layout(self) -> None:
        self._refresh_job = None
        if self._laying_out:
            return
        self._laying_out = True
        try:
            available_w = max(1, self.winfo_width())
            available_h = max(1, self.winfo_height())
            required_w = max(1, self.body.winfo_reqwidth())
            required_h = max(1, self.body.winfo_reqheight())
            state = (available_w, available_h, required_w, required_h)
            if state == self._last_state:
                return
            self._last_state = state
            bar_w = max(12, self.v_scroll.winfo_reqwidth())
            bar_h = max(12, self.h_scroll.winfo_reqheight())
            need_v = required_h > available_h + 1
            need_h = required_w > available_w - (bar_w if need_v else 0) + 1
            if need_h and required_h > available_h - bar_h + 1:
                need_v = True
            if need_v:
                self.v_scroll.grid()
            else:
                self.v_scroll.grid_remove()
            if need_h:
                self.h_scroll.grid()
            else:
                self.h_scroll.grid_remove()
            target_w = max(required_w, available_w - (bar_w if need_v else 0))
            target_h = max(required_h, available_h - (bar_h if need_h else 0))
            self.canvas.itemconfigure(self._window, width=target_w, height=target_h)
            self.canvas.configure(scrollregion=(0, 0, target_w, target_h))
            if self._verify_job is None:
                self._verify_job = self.after_idle(self._verify_layout)
        finally:
            self._laying_out = False

    def _verify_layout(self) -> None:
        self._verify_job = None
        if self._last_state is None:
            return
        required_w = max(1, self.body.winfo_reqwidth())
        required_h = max(1, self.body.winfo_reqheight())
        if (required_w, required_h) != (self._last_state[2], self._last_state[3]):
            self._last_state = None
            self._schedule_layout()

    def scroll_wheel(self, event) -> str:
        if not self.v_scroll.winfo_ismapped():
            return ""
        steps = -1 if event.delta > 0 else 1
        self.canvas.yview_scroll(steps * 3, "units")
        return "break"

    def destroy(self) -> None:
        if self._refresh_job is not None:
            try:
                self.after_cancel(self._refresh_job)
            except tk.TclError:
                pass
            self._refresh_job = None
        if self._verify_job is not None:
            try:
                self.after_cancel(self._verify_job)
            except tk.TclError:
                pass
            self._verify_job = None
        super().destroy()


class DesktopApp(tk.Tk):
    def __init__(self, service: AppService | None = None) -> None:
        super().__init__()
        self.service = service or AppService()
        self.title(f"{APP_NAME} {VERSION}")
        self.geometry("1240x800")
        self.minsize(1100, 700)
        configure_styles(self)
        self.current_page_id = "home"
        self.bind_all("<MouseWheel>", self._route_mousewheel, add="+")
        self._build_shell()
        self.show_page("home")

    def _build_shell(self) -> None:
        self.sidebar = tk.Frame(self, bg=COLORS["sidebar"], width=220)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        brand = tk.Frame(self.sidebar, bg=COLORS["sidebar"])
        brand.pack(fill="x", padx=22, pady=(26, 28))
        tk.Label(brand, text="赛马娘", bg=COLORS["sidebar"], fg=COLORS["text"], font=("Microsoft YaHei UI", 18, "bold")).pack(anchor="w")
        tk.Label(brand, text="育成助手", bg=COLORS["sidebar"], fg=COLORS["muted"], font=("Microsoft YaHei UI", 11)).pack(anchor="w")
        self.nav_buttons: dict[str, tk.Button] = {}
        nav_items = [
            ("home", "⌂  总览"),
            ("tasks", "▷  多轮任务"),
            ("formations", "▦  编成方案"),
            ("devices", "◉  设备连接"),
            ("stamina", "◇  体力道具"),
            ("library", "▤  资料库"),
            ("runtime", "◌  运行状态"),
            ("usage", "◔  用量"),
            ("storage", "▣  存储空间"),
            ("logs", "≡  运行与诊断"),
            ("settings", "⚙  助手设置"),
        ]
        for key, label in nav_items:
            button = tk.Button(
                self.sidebar,
                text=label,
                anchor="w",
                padx=24,
                pady=13,
                relief="flat",
                borderwidth=0,
                bg=COLORS["sidebar"],
                fg=COLORS["text"],
                activebackground=COLORS["sidebar_hover"],
                activeforeground="white",
                font=("Microsoft YaHei UI", 10),
                command=lambda value=key: self.show_page(value),
            )
            button.pack(fill="x", padx=10, pady=2)
            self.nav_buttons[key] = button
        footer = tk.Frame(self.sidebar, bg=COLORS["sidebar"])
        footer.pack(side="bottom", fill="x", padx=22, pady=20)
        tk.Label(footer, text=f"v{VERSION} · 本地运行", bg=COLORS["sidebar"], fg=COLORS["muted"], font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        self.content = tk.Frame(self, bg=COLORS["background"])
        self.content.pack(side="left", fill="both", expand=True)
        factories = [
            ("home", HomePage),
            ("tasks", TaskPage),
            ("formations", FormationPage),
            ("devices", DevicePage),
            ("stamina", StaminaPage),
            ("library", LibraryPage),
            ("runtime", RuntimePage),
            ("usage", UsagePage),
            ("storage", StoragePage),
            ("logs", LogPage),
            ("settings", SettingsPage),
        ]
        self.pages: dict[str, tk.Frame] = {}
        self.page_viewports: dict[str, ScrollablePageViewport] = {}
        for key, page_type in factories:
            viewport = ScrollablePageViewport(self.content)
            page = page_type(viewport.body, self)
            page.pack(fill="both", expand=True)
            self.page_viewports[key] = viewport
            self.pages[key] = page

    def show_page(self, key: str) -> None:
        for name, button in self.nav_buttons.items():
            button.configure(bg=COLORS["sidebar_active"] if name == key else COLORS["sidebar"], fg="white" if name == key else COLORS["text"])
        for viewport in self.page_viewports.values():
            viewport.pack_forget()
        viewport = self.page_viewports[key]
        viewport.pack(fill="both", expand=True, padx=30, pady=24)
        self.current_page_id = key
        viewport.on_show()
        page = self.pages[key]
        if hasattr(page, "refresh"):
            page.refresh()

    def _route_mousewheel(self, event):
        viewport = self.page_viewports.get(self.current_page_id)
        if viewport is None or not str(event.widget).startswith(str(viewport)):
            return None
        if event.widget.winfo_class() in {"Treeview", "TEntry", "TCombobox", "TSpinbox", "Text", "Listbox"}:
            return None
        return viewport.scroll_wheel(event)


class BasePage(tk.Frame):
    def __init__(self, parent: tk.Widget, app: DesktopApp) -> None:
        super().__init__(parent, bg=COLORS["background"])
        self.app = app
        self.service = app.service

    def header(self, title: str, subtitle: str = "") -> None:
        ttk.Label(self, text=title, style="Title.TLabel").pack(anchor="w")
        if subtitle:
            ttk.Label(self, text=subtitle, style="Muted.TLabel").pack(anchor="w", pady=(4, 18))


class HomePage(BasePage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("工作台", "账号、任务和设备在本机隔离保存；所有自动化动作均写入诊断日志。")
        cards = tk.Frame(self, bg=COLORS["background"])
        cards.pack(fill="x")
        self.card_values: dict[str, tk.Label] = {}
        for key, title in [("accounts", "账号"), ("tasks", "多轮任务"), ("pending", "待恢复运行"), ("catalog", "当前目录")]:
            card = tk.Frame(cards, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
            card.pack(side="left", fill="x", expand=True, padx=(0, 12))
            ttk.Label(card, text=title, style="CardMuted.TLabel").pack(anchor="w", padx=18, pady=(16, 4))
            value = tk.Label(card, text="—", bg=COLORS["surface"], fg=COLORS["text"], font=("Microsoft YaHei UI", 18, "bold"))
            value.pack(anchor="w", padx=18, pady=(0, 16))
            self.card_values[key] = value
        panel = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        panel.pack(fill="both", expand=True, pady=(18, 0))
        ttk.Label(panel, text="当前工程状态", style="Section.TLabel").pack(anchor="w", padx=20, pady=(18, 8))
        self.status_text = tk.Text(panel, relief="flat", bg=COLORS["surface"], fg=COLORS["text"], height=14, wrap="word", font=("Microsoft YaHei UI", 10))
        self.status_text.pack(fill="both", expand=True, padx=20, pady=(0, 18))
        self.status_text.configure(state="disabled")

    def refresh(self) -> None:
        dashboard = self.service.dashboard()
        self.card_values["accounts"].configure(text=str(dashboard["accounts"]))
        self.card_values["tasks"].configure(text=str(dashboard["tasks"]))
        self.card_values["pending"].configure(text=str(dashboard["pending_runs"]))
        self.card_values["catalog"].configure(text=dashboard["catalog_version"] or "未导入")
        lines = [
            f"数据目录：{dashboard['data_dir']}",
            f"Steam 后端：{'可用' if any(item['backend_id'] == 'steam_pc' and item['backend_status'] == 'available' for item in self.service.list_backends()) else '不可用'}",
            "DMM / MuMu：已注册为预留后端，当前不会伪造可连接设备。",
            f"目录项目数：{sum(dashboard['catalog_counts'].values()) if dashboard['catalog_counts'] else 0}",
            "",
            "第一阶段已完成：设备契约、Steam Win32 基础操作、SQLite、任务配置、体力规则、资料目录导入、运行时切换与桌面界面。",
            "页面识别器仍需在取得对应游戏截图后加入标定数据，未标定前不会执行不可逆点击。",
        ]
        self.status_text.configure(state="normal")
        self.status_text.delete("1.0", "end")
        self.status_text.insert("1.0", "\n".join(lines))
        self.status_text.configure(state="disabled")


@dataclass(slots=True)
class DropdownOption:
    value: str
    title: str
    subtitle: str = ""
    image_path: Path | None = None


class SelectionDropdown(tk.Frame):
    """Button-style dropdown with a searchable, image-capable popup list."""

    def __init__(
        self,
        parent,
        label: str,
        *,
        cache_dir: str | Path | None = None,
        show_images: bool = False,
        on_change=None,
        empty_text: str = "点击选择",
    ) -> None:
        super().__init__(parent, bg=COLORS["surface"])
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self.show_images = bool(show_images)
        self.on_change = on_change
        self.empty_text = empty_text
        self.options: list[DropdownOption] = []
        self.value = ""
        self._popup: tk.Toplevel | None = None
        self._popup_tree: ttk.Treeview | None = None
        self._popup_loader: TreeThumbnailLoader | None = None
        self._popup_close_button: ttk.Button | None = None
        self._popup_filtered: list[DropdownOption] = []
        self._popup_search_var: tk.StringVar | None = None
        self._outside_click_binding: tuple[tk.Misc, str] | None = None
        ttk.Label(self, text=label, style="Card.TLabel").pack(anchor="w", pady=(0, 4))
        self.button = tk.Button(
            self,
            text=empty_text,
            anchor="w",
            relief="flat",
            borderwidth=0,
            padx=10,
            pady=8,
            bg="#F4EAE0",
            fg=COLORS["text"],
            activebackground=COLORS["surface_alt"],
            activeforeground=COLORS["text"],
            font=("Microsoft YaHei UI", 9),
            cursor="hand2",
            command=self.open_popup,
        )
        self.button.pack(fill="x")
        self.button.bind("<Destroy>", self._on_destroy, add="+")

    def set_options(self, options: list[DropdownOption], selected_value: str | None = None) -> None:
        self.options = list(options)
        self.set_value(selected_value if selected_value is not None else self.value, notify=False)

    def set_value(self, value: str, *, notify: bool = False) -> None:
        self.value = str(value or "")
        option = next((item for item in self.options if item.value == self.value), None)
        if option is not None:
            text = f"{option.title} · {option.subtitle}" if option.subtitle else option.title
        elif self.value:
            text = f"当前值：{self.value}"
        else:
            text = self.empty_text
        self.button.configure(text=text if len(text) <= 64 else text[:63] + "…")
        if notify and self.on_change is not None:
            self.on_change(self.value)

    def open_popup(self) -> None:
        if self._popup is not None and self._popup.winfo_exists():
            self.close_popup()
            return
        popup = tk.Toplevel(self)
        popup.overrideredirect(True)
        popup.configure(bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        popup.transient(self.winfo_toplevel())
        width = 540 if self.show_images else 460
        height = 420 if self.show_images else 340
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        x = min(self.button.winfo_rootx(), max(0, screen_w - width - 12))
        y = min(self.button.winfo_rooty() + self.button.winfo_height() + 2, max(0, screen_h - height - 12))
        popup.geometry(f"{width}x{height}+{x}+{y}")

        header = tk.Frame(popup, bg=COLORS["surface"])
        header.pack(fill="x", padx=8, pady=7)
        ttk.Label(header, text="搜索", style="Card.TLabel").pack(side="left", padx=(0, 6))
        self._popup_search_var = tk.StringVar()
        self._popup_close_button = ttk.Button(
            header,
            text="关闭",
            style="Compact.TButton",
            command=self.close_popup,
        )
        self._popup_close_button.pack(side="right", padx=(6, 0))
        search_entry = ttk.Entry(header, textvariable=self._popup_search_var)
        search_entry.pack(side="left", fill="x", expand=True)
        search_entry.bind("<KeyRelease>", lambda _event: self._populate_popup())
        search_entry.bind("<Escape>", lambda _event: self.close_popup())

        body = tk.Frame(popup, bg=COLORS["surface"])
        body.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        if self.show_images:
            columns = ("name", "skin")
            tree = ttk.Treeview(
                body,
                columns=columns,
                show=("tree", "headings"),
                style="Selection.Treeview",
                selectmode="browse",
            )
            tree.heading("#0", text="头像")
            tree.heading("name", text="马娘")
            tree.heading("skin", text="皮肤")
            tree.column("#0", width=56, minwidth=56, stretch=False, anchor="center")
            tree.column("name", width=210)
            tree.column("skin", width=240)
        else:
            columns = ("name", "detail")
            tree = ttk.Treeview(body, columns=columns, show="headings", selectmode="browse")
            tree.heading("name", text="育成剧本")
            tree.heading("detail", text="简称")
            tree.column("name", width=290)
            tree.column("detail", width=130)
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        tree.bind("<<TreeviewSelect>>", self._select_popup_item)
        tree.bind("<Escape>", lambda _event: self.close_popup())
        popup.bind("<Escape>", lambda _event: self.close_popup())
        popup.bind("<FocusOut>", lambda _event: self.after(100, self._check_popup_focus))
        root = self.winfo_toplevel()
        if self._outside_click_binding is None:
            funcid = root.bind("<ButtonPress-1>", self._on_outside_click, add="+")
            self._outside_click_binding = (root, funcid)

        self._popup = popup
        self._popup_tree = tree
        if self.show_images and self.cache_dir is not None:
            self._popup_loader = TreeThumbnailLoader(
                tree,
                self.cache_dir,
                size=(42, 48),
                cache_subdir="character_avatars",
            )
        self._populate_popup()
        popup.update_idletasks()
        popup.lift()
        popup.focus_force()
        search_entry.focus_set()

    def _populate_popup(self) -> None:
        tree = self._popup_tree
        if tree is None or not tree.winfo_exists():
            return
        query = "".join(self._popup_search_var.get().casefold().split()) if self._popup_search_var is not None else ""
        filtered = [
            option
            for option in self.options
            if not query or query in "".join([option.title, option.subtitle, option.value]).casefold().replace(" ", "")
        ]
        self._popup_filtered = filtered
        tree.delete(*tree.get_children())
        if not filtered:
            tree.insert("", "end", iid="empty", values=("没有可选项", "请先扫描对应资料库"))
            if self._popup_loader is not None:
                self._popup_loader.set_items([])
            return
        for index, option in enumerate(filtered):
            tree.insert("", "end", iid=str(index), values=(option.title, option.subtitle))
        if self._popup_loader is not None:
            self._popup_loader.set_items(
                [
                    CardViewItem(
                        key=option.value,
                        title=option.title,
                        subtitle=option.subtitle,
                        image_path=option.image_path,
                    )
                    for option in filtered
                ]
            )

    def _select_popup_item(self, _event=None) -> None:
        tree = self._popup_tree
        if tree is None:
            return
        selection = tree.selection()
        if not selection or selection[0] == "empty":
            return
        try:
            option = self._popup_filtered[int(selection[0])]
        except (IndexError, ValueError):
            return
        self.set_value(option.value, notify=True)
        self.close_popup()

    def _check_popup_focus(self) -> None:
        popup = self._popup
        if popup is None or not popup.winfo_exists():
            return
        focus = popup.focus_get()
        if focus is None or not str(focus).startswith(str(popup)):
            self.close_popup()

    def _on_outside_click(self, event) -> None:
        if self._popup is None or not self._popup.winfo_exists():
            return
        if event.widget is self.button:
            return
        self.close_popup()

    def close_popup(self) -> None:
        binding = self._outside_click_binding
        self._outside_click_binding = None
        if binding is not None:
            root, funcid = binding
            try:
                root.unbind("<ButtonPress-1>", funcid)
            except tk.TclError:
                pass
        loader = self._popup_loader
        self._popup_loader = None
        if loader is not None:
            loader.destroy()
        popup = self._popup
        self._popup = None
        self._popup_tree = None
        self._popup_close_button = None
        self._popup_filtered = []
        self._popup_search_var = None
        if popup is not None:
            try:
                popup.destroy()
            except tk.TclError:
                pass

    def _on_destroy(self, event) -> None:
        if event.widget is self.button:
            self.close_popup()


class TaskPage(BasePage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.current_task: MultiRoundTask | None = None
        self.account_map: dict[str, str] = {}
        self.backend_map: dict[str, str] = {}
        self.device_map: dict[str, object] = {}
        self.header("多轮任务", "仅配置基础育成参数；任务开始时无需选择账号，运行后从游戏资料页识别绑定。")
        body = tk.Frame(self, bg=COLORS["background"])
        body.pack(fill="both", expand=True)
        left = tk.Frame(body, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1, width=275)
        left.pack(side="left", fill="y", padx=(0, 14))
        left.pack_propagate(False)
        ttk.Label(left, text="已保存任务", style="Section.TLabel").pack(anchor="w", padx=14, pady=(14, 8))
        self.task_list = tk.Listbox(left, relief="flat", bg="white", selectbackground=COLORS["accent"], selectforeground="white", borderwidth=0, highlightthickness=0, font=("Microsoft YaHei UI", 10))
        self.task_list.pack(fill="both", expand=True, padx=10)
        self.task_list.bind("<<ListboxSelect>>", self._on_task_select)
        buttons = tk.Frame(left, bg=COLORS["surface"])
        buttons.pack(fill="x", padx=10, pady=10)
        ttk.Button(buttons, text="新建", command=self._new_task).pack(side="left")
        ttk.Button(buttons, text="删除", style="Danger.TButton", command=self._delete_task).pack(side="left", padx=(6, 0))
        form_shell = tk.Frame(body, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        form_shell.pack(side="left", fill="both", expand=True)
        canvas = tk.Canvas(form_shell, bg=COLORS["surface"], highlightthickness=0)
        scrollbar = ttk.Scrollbar(form_shell, orient="vertical", command=canvas.yview)
        self.form = tk.Frame(canvas, bg=COLORS["surface"])
        self.form.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.form, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.vars: dict[str, tk.Variable] = {}
        self.entries: dict[str, ttk.Entry] = {}
        self.number_entries: dict[str, ttk.Spinbox] = {}
        self._numeric_validate_command = (self.register(self._validate_numeric_input), "%P")
        self._build_form()

    def _var(self, name: str, default: str = "") -> tk.StringVar:
        variable = tk.StringVar(value=default)
        self.vars[name] = variable
        return variable

    def _entry(self, row: int, column: int, label: str, name: str, width: int = 28) -> ttk.Entry:
        frame = tk.Frame(self.form, bg=COLORS["surface"])
        frame.grid(row=row, column=column, sticky="ew", padx=18, pady=7)
        ttk.Label(frame, text=label, style="Card.TLabel").pack(anchor="w", pady=(0, 4))
        entry = ttk.Entry(frame, textvariable=self._var(name), width=width)
        entry.pack(fill="x")
        self.entries[name] = entry
        return entry

    @staticmethod
    def _validate_numeric_input(proposed: str) -> bool:
        return proposed == "" or proposed.isdigit()

    def _number_entry(
        self,
        row: int,
        column: int,
        label: str,
        name: str,
        *,
        default: int,
        minimum: int,
        maximum: int,
        width: int = 28,
    ) -> ttk.Spinbox:
        frame = tk.Frame(self.form, bg=COLORS["surface"])
        frame.grid(row=row, column=column, sticky="ew", padx=18, pady=7)
        ttk.Label(frame, text=label, style="Card.TLabel").pack(anchor="w", pady=(0, 4))
        variable = tk.StringVar(value=str(default))
        self.vars[name] = variable
        spinbox = ttk.Spinbox(
            frame,
            from_=minimum,
            to=maximum,
            increment=1,
            textvariable=variable,
            width=width,
            state="normal",
            validate="key",
            validatecommand=self._numeric_validate_command,
        )
        spinbox.pack(fill="x")
        self.number_entries[name] = spinbox
        return spinbox

    def _combo(self, row: int, column: int, label: str, name: str, values: list[str] | None = None) -> ttk.Combobox:
        frame = tk.Frame(self.form, bg=COLORS["surface"])
        frame.grid(row=row, column=column, sticky="ew", padx=18, pady=7)
        ttk.Label(frame, text=label, style="Card.TLabel").pack(anchor="w", pady=(0, 4))
        combo = ttk.Combobox(frame, textvariable=self._var(name), values=values or [], state="readonly")
        combo.pack(fill="x")
        return combo

    def _dropdown(
        self,
        row: int,
        column: int,
        label: str,
        name: str,
        *,
        show_images: bool = False,
        empty_text: str = "点击选择",
    ) -> SelectionDropdown:
        frame = tk.Frame(self.form, bg=COLORS["surface"])
        frame.grid(row=row, column=column, sticky="ew", padx=18, pady=7)
        self._var(name)
        dropdown = SelectionDropdown(
            frame,
            label,
            cache_dir=self.service.paths.cache_dir,
            show_images=show_images,
            on_change=lambda value, key=name: self.vars[key].set(value),
            empty_text=empty_text,
        )
        dropdown.pack(fill="x")
        return dropdown

    def _build_form(self) -> None:
        self.form.grid_columnconfigure(0, weight=1)
        self.form.grid_columnconfigure(1, weight=1)
        row = 0
        ttk.Label(self.form, text="基础配置", style="Section.TLabel").grid(row=row, column=0, columnspan=2, sticky="w", padx=18, pady=(18, 4))
        row += 1
        self.backend_combo = self._combo(row, 0, "育成平台", "backend")
        self.backend_combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh_task_devices())
        self.device_combo = self._combo(row, 1, "设备", "device")
        row += 1
        self.character_dropdown = self._dropdown(
            row,
            0,
            "选择育成马娘",
            "character_id",
            show_images=True,
            empty_text="点击选择育成马娘",
        )
        self.scenario_dropdown = self._dropdown(
            row,
            1,
            "选择育成剧本",
            "scenario_id",
            empty_text="点击选择育成剧本",
        )
        row += 1
        self._entry(row, 0, "支援卡编成 ID", "support_loadout_id")
        self._entry(row, 1, "种马继承编成 ID", "inheritance_loadout_id")
        row += 1
        ttk.Label(self.form, text="多轮与安全停止", style="Section.TLabel").grid(row=row, column=0, columnspan=2, sticky="w", padx=18, pady=(16, 4))
        row += 1
        self._number_entry(
            row,
            0,
            "最大轮数",
            "max_rounds",
            default=1,
            minimum=1,
            maximum=999,
        )
        self._number_entry(
            row,
            1,
            "单场闹钟上限",
            "max_alarm_per_run",
            default=5,
            minimum=0,
            maximum=999,
        )
        row += 1
        flags = tk.Frame(self.form, bg=COLORS["surface"])
        flags.grid(row=row, column=0, columnspan=2, sticky="w", padx=18, pady=8)
        self.vars["game_inheritance"] = tk.BooleanVar(value=False)
        self.vars["game_support"] = tk.BooleanVar(value=False)
        self.vars["game_auto"] = tk.BooleanVar(value=False)
        self.vars["stop_on_target"] = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            flags,
            text="种马预设已完成",
            variable=self.vars["game_inheritance"],
        ).grid(row=0, column=0, sticky="w", padx=(0, 18), pady=3)
        ttk.Checkbutton(
            flags,
            text="支援卡编成已手动完成",
            variable=self.vars["game_support"],
        ).grid(row=0, column=1, sticky="w", pady=3)
        ttk.Checkbutton(
            flags,
            text="局内 Auto 已设置",
            variable=self.vars["game_auto"],
        ).grid(row=1, column=0, sticky="w", padx=(0, 18), pady=3)
        ttk.Checkbutton(
            flags,
            text="达标自动停止",
            variable=self.vars["stop_on_target"],
        ).grid(row=1, column=1, sticky="w", pady=3)
        row += 1
        actions = tk.Frame(self.form, bg=COLORS["surface"])
        actions.grid(row=row, column=0, columnspan=2, sticky="ew", padx=18, pady=(14, 22))
        ttk.Button(actions, text="保存任务", style="Accent.TButton", command=self._save_task).pack(side="left")
        ttk.Button(actions, text="启动前预检", command=self._preflight).pack(side="left", padx=8)
        ttk.Button(actions, text="开始执行任务", command=self._start_task).pack(side="left", padx=8)
        self.preflight_label = ttk.Label(actions, text="", style="CardMuted.TLabel")
        self.preflight_label.pack(side="left", padx=8)

    def refresh(self) -> None:
        self._refresh_scenario_dropdown()
        self._refresh_character_dropdown()
        backends = self.service.list_backends()
        self.backend_lookup = {item["backend_id"]: item for item in backends}
        self.backend_map = {
            ("[可用] " if item["backend_status"] == "available" else "[待接入] ") + item["display_name"]: item["backend_id"]
            for item in backends
        }
        self.backend_combo.configure(values=list(self.backend_map))
        if not self.vars["backend"].get():
            settings = self.service.settings()
            match = next((label for label, value in self.backend_map.items() if value == settings.startup_backend_id), next(iter(self.backend_map), ""))
            self.vars["backend"].set(match)
        self._reload_tasks(select_id=self.current_task.task_id if self.current_task else None)
        self._refresh_task_devices()

    def _refresh_scenario_dropdown(self) -> None:
        options = [
            DropdownOption(value=value, title=title, subtitle=subtitle)
            for value, title, subtitle in TASK_SCENARIOS
        ]
        self.scenario_dropdown.set_options(options, self.vars["scenario_id"].get())

    @staticmethod
    def _split_character_label(display_name: str, variant: str) -> tuple[str, str]:
        display = str(display_name or "").strip()
        skin = str(variant or "").strip()
        if skin:
            return display or "未知马娘", skin
        if display.startswith("[") and "]" in display:
            end = display.find("]")
            title = display[: end + 1].strip()
            name = display[end + 1 :].strip() or display
            return name, title
        return display or "未知马娘", "未记录皮肤名"

    def _refresh_character_dropdown(self) -> None:
        account_id = None
        current = self.service.current_account()
        if current is not None:
            account_id = current.get("account_id")
        if not account_id:
            accounts = self.service.accounts.list()
            if len(accounts) == 1:
                account_id = accounts[0].get("account_id")
        options: list[DropdownOption] = []
        if account_id:
            for card in self.service.account_library.list_characters(account_id):
                catalog_item = self.service.match_character_card_catalog(
                    card.display_name,
                    card.variant,
                    card.item_id,
                )
                if catalog_item is not None:
                    name = str(catalog_item.get("character_name") or card.display_name)
                    skin = str(catalog_item.get("title") or card.variant or "未记录皮肤名")
                    image_path = self.service.character_card_local_image(catalog_item)
                else:
                    name, skin = self._split_character_label(card.display_name, card.variant)
                    image_path = None
                options.append(
                    DropdownOption(
                        value=card.item_id,
                        title=name,
                        subtitle=skin,
                        image_path=image_path,
                    )
                )
        options.sort(key=lambda item: (item.title, item.subtitle))
        self.character_dropdown.set_options(options, self.vars["character_id"].get())

    def _reload_tasks(self, select_id: str | None = None) -> None:
        self.tasks = self.service.tasks.list()
        self.task_map = {f"任务 · {item.task_id[-6:]}": item.task_id for item in self.tasks}
        self.task_list.delete(0, "end")
        selected_index = None
        for index, task in enumerate(self.tasks):
            self.task_list.insert("end", f"任务 · {task.task_id[-6:]}")
            if task.task_id == select_id:
                selected_index = index
        if selected_index is not None:
            self.task_list.selection_set(selected_index)

    def _on_task_select(self, _event=None) -> None:
        selection = self.task_list.curselection()
        if not selection:
            return
        label = self.task_list.get(selection[0])
        task_id = self.task_map.get(label)
        task = self.service.tasks.get(task_id) if task_id else None
        if task:
            self._load_task(task)

    def _load_task(self, task: MultiRoundTask) -> None:
        self.current_task = task
        backend_id = task.execution_target.backend_id or self.service.settings().startup_backend_id
        backend_label = next((label for label, value in self.backend_map.items() if value == backend_id), "")
        self.vars["backend"].set(backend_label)
        self._refresh_task_devices(selected_device_id=task.execution_target.device_id)
        mapping = {
            "character_id": task.character_id,
            "scenario_id": task.scenario_id,
            "support_loadout_id": task.support_loadout_id,
            "inheritance_loadout_id": task.inheritance_loadout_id,
            "max_alarm_per_run": str(task.max_alarm_per_run),
            "max_rounds": str(task.max_rounds),
        }
        for key, value in mapping.items():
            self.vars[key].set(value)
        self.character_dropdown.set_value(task.character_id)
        self.scenario_dropdown.set_value(task.scenario_id)
        self.vars["game_inheritance"].set(task.game_inheritance_preset_ready)
        self.vars["game_support"].set(task.game_support_preset_ready)
        self.vars["game_auto"].set(task.game_auto_setting_ready)
        self.vars["stop_on_target"].set(task.stop_on_target)

    def _new_task(self) -> None:
        self.current_task = None
        self.task_list.selection_clear(0, "end")
        defaults = {"character_id": "", "scenario_id": "", "support_loadout_id": "", "inheritance_loadout_id": "", "max_alarm_per_run": "5", "max_rounds": "1"}
        for key, value in defaults.items():
            self.vars[key].set(value)
        self.character_dropdown.set_value("")
        self.scenario_dropdown.set_value("")
        self.vars["game_inheritance"].set(False)
        self.vars["game_support"].set(False)
        self.vars["game_auto"].set(False)
        self.vars["stop_on_target"].set(True)

    def _delete_task(self) -> None:
        if not self.current_task:
            return
        if messagebox.askyesno("删除任务", f"确定删除“{self.current_task.name}”吗？", parent=self):
            self.service.tasks.delete(self.current_task.task_id)
            self._new_task()
            self._reload_tasks()

    def _refresh_task_devices(self, selected_device_id: str | None = None) -> None:
        backend_label = self.vars["backend"].get()
        backend_id = self.backend_map.get(backend_label)
        self.device_map = {}
        if backend_id:
            try:
                devices = self.service.refresh_devices(backend_id)
            except Exception:
                devices = []
            for device in devices:
                self.device_map[f"{device.display_name} · {device.resolution or device.serial_reference or device.device_id[-8:]}"] = device
        self.device_combo.configure(values=(list(self.device_map) if self.device_map else ["（当前没有可运行设备）"]))
        if selected_device_id:
            label = next((text for text, device in self.device_map.items() if device.device_id == selected_device_id), "")
            self.vars["device"].set(label)
        elif self.device_map:
            self.vars["device"].set(next(iter(self.device_map)))
        else:
            self.vars["device"].set("（当前没有可运行设备）")

    def _task_from_form(self) -> MultiRoundTask:
        backend_label = self.vars["backend"].get()
        backend_id = self.backend_map.get(backend_label, "")
        device = self.device_map.get(self.vars["device"].get())
        if device is None:
            device_id = ""
        else:
            device_id = device.device_id
        selection_mode = SelectionMode.FIXED if backend_id or device_id else SelectionMode.FOLLOW_STARTUP
        target = ExecutionTarget(
            selection_mode=selection_mode,
            backend_id=backend_id,
            device_id=device_id,
            display_mode=self.service.settings().display_mode,
        )
        if self.current_task:
            task = self.current_task
            task.task_version += 1
        else:
            task = MultiRoundTask(task_id="", name="育成任务", account_id=None)
        task.execution_target = target
        task.character_id = self.vars["character_id"].get().strip()
        task.scenario_id = self.vars["scenario_id"].get().strip()
        task.support_loadout_id = self.vars["support_loadout_id"].get().strip()
        task.inheritance_loadout_id = self.vars["inheritance_loadout_id"].get().strip()
        task.max_alarm_per_run = max(0, int(self.vars["max_alarm_per_run"].get() or "0"))
        task.max_rounds = max(1, int(self.vars["max_rounds"].get() or "1"))
        task.game_inheritance_preset_ready = bool(self.vars["game_inheritance"].get())
        task.game_support_preset_ready = bool(self.vars["game_support"].get())
        task.game_auto_setting_ready = bool(self.vars["game_auto"].get())
        task.stop_on_target = bool(self.vars["stop_on_target"].get())
        return task

    def _save_task(self) -> None:
        try:
            task = self._task_from_form()
            self.service.save_task(task)
            self.current_task = task
        except Exception as exc:
            messagebox.showerror("保存任务失败", str(exc), parent=self)
            return
        self._reload_tasks(select_id=task.task_id)
        messagebox.showinfo("任务已保存", f"{task.name} 已保存为版本 {task.task_version}。", parent=self)

    def _start_task(self) -> None:
        try:
            task = self._task_from_form()
            self.service.save_task(task)
            self.current_task = task
            result = self.service.start_task(task.task_id)
        except Exception as exc:
            messagebox.showerror("启动失败", str(exc), parent=self)
            return
        self._reload_tasks(select_id=task.task_id)
        if not result.ok:
            self.preflight_label.configure(text="预检未通过", foreground=COLORS["danger"])
            messagebox.showwarning("启动前预检未通过", "\n".join(f"· {item}" for item in result.errors), parent=self)
            return
        self.preflight_label.configure(text="任务已启动", foreground=COLORS["success"])
        messagebox.showinfo("任务已启动", "请打开“运行状态”页面，完成游戏资料页账号识别与绑定。", parent=self)

    def _preflight(self) -> None:
        try:
            task = self._task_from_form()
        except Exception as exc:
            messagebox.showerror("预检失败", str(exc), parent=self)
            return
        result = self.service.preflight(task)
        if result.ok:
            self.preflight_label.configure(text="预检通过", foreground=COLORS["success"])
            skipped = [
                str(item.get("label") or item.get("step_id") or "")
                for item in result.details.get("preparation_plan", [])
                if item.get("action") == "skip_manual_complete"
            ]
            skipped_text = f"\n将跳过育成准备步骤：{'、'.join(skipped)}" if skipped else ""
            messagebox.showinfo("预检通过", f"平台：{result.target.backend_display_name_snapshot}\n设备：{result.target.device_display_name_snapshot}\n视口：{result.details.get('viewport', '—')}{skipped_text}", parent=self)
        else:
            self.preflight_label.configure(text="预检未通过", foreground=COLORS["danger"])
            messagebox.showwarning("预检未通过", "\n".join(f"· {item}" for item in result.errors), parent=self)


class FormDialog(simpledialog.Dialog):
    def __init__(self, parent, title: str, fields: list[tuple[str, str, str]]) -> None:
        self.fields = fields
        self.result: dict[str, str] = {}
        self.variables: dict[str, tk.StringVar] = {}
        super().__init__(parent, title)

    def body(self, master):
        for row, (key, label, default) in enumerate(self.fields):
            ttk.Label(master, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=6)
            variable = tk.StringVar(value=default)
            self.variables[key] = variable
            ttk.Entry(master, textvariable=variable, width=38).grid(row=row, column=1, sticky="ew", pady=6)
        master.grid_columnconfigure(1, weight=1)
        return None

    def validate(self) -> bool:
        self.result = {key: variable.get().strip() for key, variable in self.variables.items()}
        return True


class TrainerAbilityPresetDialog(tk.Toplevel):
    POLICY_LABELS = {
        "点数不足时暂停育成": "pause",
        "点数不足时关闭自动设定后继续": "disable_auto",
    }

    def __init__(self, parent, service: AppService, account_id: str, on_changed=None) -> None:
        super().__init__(parent)
        self.service = service
        self.account_id = account_id
        self.on_changed = on_changed
        self.title("训练员能力自动发动预设")
        self.geometry("820x650")
        self.minsize(760, 580)
        self.transient(parent)
        self.configure(bg=COLORS["background"])
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._preset_map: dict[str, str] = {}
        self._loaded_id: str | None = None
        self._ability_vars: dict[str, tk.BooleanVar] = {}

        tk.Label(
            self,
            text="训练员能力自动发动预设",
            bg=COLORS["background"],
            fg=COLORS["text"],
            font=("Microsoft YaHei UI", 15, "bold"),
        ).pack(anchor="w", padx=22, pady=(18, 4))
        tk.Label(
            self,
            text="在最终确认页核对自動設定 ON/OFF，并校验能力集合、点数、持续时间和结束时间。",
            bg=COLORS["background"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", padx=22, pady=(0, 12))

        saved_bar = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        saved_bar.pack(fill="x", padx=22, pady=(0, 10))
        ttk.Label(saved_bar, text="已保存预设", style="Card.TLabel").pack(side="left", padx=(12, 6), pady=10)
        self.preset_combo = ttk.Combobox(saved_bar, state="readonly", width=38)
        self.preset_combo.pack(side="left")
        self.preset_combo.bind("<<ComboboxSelected>>", lambda _event: self._load_selected())
        ttk.Button(saved_bar, text="新建", style="Compact.TButton", command=self._new_preset).pack(side="left", padx=(8, 2))
        ttk.Button(saved_bar, text="删除", style="Compact.Danger.TButton", command=self._delete_selected).pack(side="left", padx=2)

        detail = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        detail.pack(fill="both", expand=True, padx=22)
        name_row = tk.Frame(detail, bg=COLORS["surface"])
        name_row.pack(fill="x", padx=14, pady=(14, 8))
        ttk.Label(name_row, text="预设名称", style="Card.TLabel").pack(side="left", padx=(0, 6))
        self.name_var = tk.StringVar(value="训练员能力预设")
        ttk.Entry(name_row, textvariable=self.name_var, width=32).pack(side="left")
        self.enabled_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(name_row, text="启用自动发动预设", variable=self.enabled_var).pack(side="left", padx=(18, 0))

        tk.Label(
            detail,
            text="对象能力",
            bg=COLORS["surface"],
            fg=COLORS["text"],
            font=("Microsoft YaHei UI", 10, "bold"),
        ).pack(anchor="w", padx=14, pady=(4, 6))
        ability_frame = tk.Frame(detail, bg=COLORS["surface"])
        ability_frame.pack(fill="x", padx=14, pady=(0, 8))
        for column in range(2):
            ability_frame.grid_columnconfigure(column, weight=1)
        for index, definition in enumerate(TRAINER_ABILITY_DEFINITIONS):
            variable = tk.BooleanVar(value=False)
            variable.trace_add("write", lambda *_args: self._update_required_points())
            self._ability_vars[definition.ability_id] = variable
            checkbox = ttk.Checkbutton(
                ability_frame,
                text=f"{definition.display_name}  必要 {definition.required_points} pt · 有效 {definition.valid_minutes} 分",
                variable=variable,
            )
            checkbox.grid(row=index // 2, column=index % 2, sticky="w", padx=12, pady=7)

        settings_row = tk.Frame(detail, bg=COLORS["surface"])
        settings_row.pack(fill="x", padx=14, pady=(4, 8))
        ttk.Label(settings_row, text="自动发动窗口（分钟）", style="Card.TLabel").pack(side="left")
        self.duration_var = tk.StringVar(value="60")
        tk.Spinbox(
            settings_row,
            from_=10,
            to=240,
            increment=10,
            textvariable=self.duration_var,
            width=7,
            relief="flat",
            bg="white",
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        ).pack(side="left", padx=(6, 18))
        ttk.Label(settings_row, text="点数不足策略", style="Card.TLabel").pack(side="left")
        self.policy_var = tk.StringVar(value="点数不足时暂停育成")
        ttk.Combobox(
            settings_row,
            textvariable=self.policy_var,
            values=list(self.POLICY_LABELS),
            state="readonly",
            width=30,
        ).pack(side="left", padx=6)

        self.required_label = tk.Label(
            detail,
            text="所需能力点合计：0 pt",
            bg=COLORS["surface"],
            fg=COLORS["accent_dark"],
            font=("Microsoft YaHei UI", 10, "bold"),
        )
        self.required_label.pack(anchor="w", padx=14, pady=(2, 4))
        ttk.Label(
            detail,
            text="能力点不足时游戏会关闭自動設定。策略选择“暂停育成”时不会点击育成开始；“关闭自动设定后继续”会记录警告并按关闭状态继续。",
            style="CardMuted.TLabel",
            wraplength=740,
            justify="left",
        ).pack(anchor="w", padx=14, pady=(0, 8))

        actions = tk.Frame(self, bg=COLORS["background"])
        actions.pack(fill="x", padx=22, pady=14)
        ttk.Button(actions, text="保存预设", style="Accent.TButton", command=self._save).pack(side="left")
        self.status_label = ttk.Label(actions, text="", style="Muted.TLabel")
        self.status_label.pack(side="left", padx=10)
        ttk.Button(actions, text="关闭", command=self._close).pack(side="right")
        self._reload_presets()
        self.grab_set()

    def _reload_presets(self, select_id: str | None = None) -> None:
        presets = self.service.trainer_ability_presets.list(self.account_id)
        self._preset_map = {f"{item.name} · {item.preset_id[-6:]}": item.preset_id for item in presets}
        values = list(self._preset_map)
        self.preset_combo.configure(values=values)
        if select_id:
            label = next((label for label, value in self._preset_map.items() if value == select_id), "")
            if label:
                self.preset_combo.set(label)
                self._load_selected()
                return
        if values:
            self.preset_combo.set(values[0])
            self._load_selected()
        else:
            self.preset_combo.set("")
            self._new_preset()

    def _load_selected(self) -> None:
        preset_id = self._preset_map.get(self.preset_combo.get())
        preset = self.service.trainer_ability_presets.get(preset_id) if preset_id else None
        if preset is None:
            return
        self._loaded_id = preset.preset_id
        self.name_var.set(preset.name)
        self.enabled_var.set(bool(preset.enabled))
        self.duration_var.set(str(max(10, min(240, int(preset.duration_minutes or 60)))))
        policy_label = next((label for label, value in self.POLICY_LABELS.items() if value == preset.insufficient_points_policy), "点数不足时暂停育成")
        self.policy_var.set(policy_label)
        selected = {rule.ability_id for rule in preset.selected_abilities}
        for ability_id, variable in self._ability_vars.items():
            variable.set(ability_id in selected)
        self._update_required_points()

    def _new_preset(self) -> None:
        self._loaded_id = None
        self.name_var.set("训练员能力预设")
        self.enabled_var.set(False)
        self.duration_var.set("60")
        self.policy_var.set("点数不足时暂停育成")
        for variable in self._ability_vars.values():
            variable.set(False)
        self._update_required_points()
        self.status_label.configure(text="正在新建预设")

    def _selected_definitions(self):
        return [
            definition
            for definition in TRAINER_ABILITY_DEFINITIONS
            if self._ability_vars[definition.ability_id].get()
        ]

    def _update_required_points(self) -> None:
        total = sum(item.required_points for item in self._selected_definitions())
        self.required_label.configure(text=f"所需能力点合计：{total} pt")

    def _save(self) -> None:
        name = self.name_var.get().strip()
        if not name:
            messagebox.showwarning("名称为空", "请填写训练员能力预设名称。", parent=self)
            return
        try:
            duration = max(10, min(240, int(self.duration_var.get() or "60")))
        except ValueError:
            messagebox.showerror("持续时间无效", "持续时间必须是 10～240 的整数分钟。", parent=self)
            return
        selected = self._selected_definitions()
        if self.enabled_var.get() and not selected:
            messagebox.showwarning("未选择能力", "启用预设时至少选择一项训练员能力。", parent=self)
            return
        preset_id = self._loaded_id or f"trainer_ability_{uuid.uuid4().hex[:12]}"
        preset = TrainerAbilityAutoPreset(
            preset_id=preset_id,
            account_id=self.account_id,
            name=name,
            enabled=bool(self.enabled_var.get()),
            selected_abilities=[
                TrainerAbilityRule(
                    ability_id=item.ability_id,
                    display_name=item.display_name,
                    required_points=item.required_points,
                    valid_minutes=item.valid_minutes,
                )
                for item in selected
            ],
            duration_minutes=duration,
            required_total_points=sum(item.required_points for item in selected),
            insufficient_points_policy=self.POLICY_LABELS.get(self.policy_var.get(), "pause"),
        )
        self.service.trainer_ability_presets.save(preset)
        self._loaded_id = preset_id
        self.status_label.configure(text=f"已保存：{name}（{preset.required_total_points} pt）")
        self._reload_presets(select_id=preset_id)
        if self.on_changed is not None:
            self.on_changed()

    def _delete_selected(self) -> None:
        preset_id = self._preset_map.get(self.preset_combo.get())
        if not preset_id:
            return
        if not messagebox.askyesno("删除预设", "确定删除选中的训练员能力预设吗？", parent=self):
            return
        self.service.trainer_ability_presets.delete(preset_id)
        self._loaded_id = None
        self._reload_presets()
        if self.on_changed is not None:
            self.on_changed()

    def _close(self) -> None:
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


class FormationPage(BasePage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.scan_in_progress = False
        self.account_map: dict[str, str] = {}
        self.trees: dict[str, ttk.Treeview] = {}
        self.rows: dict[str, list] = {}
        self.support_view_mode = "grid"
        self.support_library_mode = "own"
        self.support_rarity_filter = "全部"
        self._support_owned_view_items: list[CardViewItem] = []
        self._support_catalog_items: list[CardViewItem] = []
        self._support_catalog_version = ""
        self._support_formation_map: dict[str, str] = {}
        self._support_formation_by_id: dict[str, Any] = {}
        self._loaded_support_preset_id: str | None = None
        self._last_support_account_id: str | None = None
        self._support_filter_job: str | None = None
        self._suppress_support_list_pick = False
        self._trainer_ability_preset_map: dict[str, str] = {}
        self._trainer_ability_label_by_id: dict[str, str] = {}
        self.header("编成方案", "账号库存扫描、支援卡编成、种马继承与比赛日程均在编成方案中维护。")
        bar = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        bar.pack(fill="x", pady=(0, 12))
        ttk.Label(bar, text="账号", style="Card.TLabel").pack(side="left", padx=(14, 8), pady=10)
        self.account_combo = ttk.Combobox(bar, state="readonly", width=22)
        self.account_combo.pack(side="left", padx=(0, 8))
        self.account_combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh_data())
        ttk.Button(bar, text="导入账号资料包", style="Accent.TButton", command=self._import_account_package).pack(side="left", padx=8)
        ttk.Button(bar, text="登记／切换账号", command=lambda: self.app.show_page("runtime")).pack(side="left", padx=4)
        self.scan_status_label = ttk.Label(bar, text="", style="CardMuted.TLabel")
        self.scan_status_label.pack(side="right", padx=10)
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True)
        self.tab_support = tk.Frame(self.notebook, bg=COLORS["background"])
        self.tab_inheritance = tk.Frame(self.notebook, bg=COLORS["background"])
        self.tab_characters = tk.Frame(self.notebook, bg=COLORS["background"])
        self.tab_races = tk.Frame(self.notebook, bg=COLORS["background"])
        self.tab_presets = tk.Frame(self.notebook, bg=COLORS["background"])
        self.notebook.add(self.tab_support, text="支援卡编成")
        self.notebook.add(self.tab_inheritance, text="种马编成")
        self.notebook.add(self.tab_characters, text="马娘卡")
        self.notebook.add(self.tab_races, text="比赛日程")
        self.notebook.add(self.tab_presets, text="比赛与技能预设")
        self._build_support_tab()
        self._build_inheritance_tab()
        self._build_characters_tab()
        self._build_races_tab()
        self._build_presets_tab()
        self.notebook.bind("<<NotebookTabChanged>>", self._on_formation_tab_changed)
        self.after_idle(self._sync_formation_notebook_height)

    def _on_formation_tab_changed(self, _event=None) -> None:
        self.after_idle(self._sync_formation_notebook_height)

    def _sync_formation_notebook_height(self) -> None:
        selected = self.notebook.select()
        if not selected:
            return
        try:
            tab = self.nametowidget(selected)
            height = max(420, int(tab.winfo_reqheight()))
            self.notebook.configure(height=height)
        except (KeyError, tk.TclError):
            return
        viewport = getattr(self.app, "page_viewports", {}).get("formations")
        if viewport is not None:
            viewport.invalidate_layout()

    @staticmethod
    def _toolbar(parent) -> tk.Frame:
        toolbar = tk.Frame(parent, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        toolbar.pack(fill="x")
        return toolbar

    @staticmethod
    def _tree(parent, columns: list[tuple[str, str, int]], **kwargs) -> ttk.Treeview:
        tree = ttk.Treeview(parent, columns=[item[0] for item in columns], show="headings", **kwargs)
        for key, label, width in columns:
            tree.heading(key, text=label)
            tree.column(key, width=width)
        tree.pack(fill="both", expand=True, pady=(8, 8))
        return tree

    def _build_support_tab(self) -> None:
        toolbar = self._toolbar(self.tab_support)
        row_one = tk.Frame(toolbar, bg=COLORS["surface"])
        row_one.pack(fill="x", padx=8, pady=5)
        ttk.Button(row_one, text="新增自身卡", width=8, style="Compact.TButton", command=self._add_support_card).pack(side="left", padx=(0, 2))
        ttk.Button(row_one, text="扫描支援卡", width=8, style="Compact.TButton", command=lambda: self._scan("support_cards")).pack(side="left", padx=2)
        ttk.Button(row_one, text="删除库存", width=7, style="Compact.Danger.TButton", command=self._delete_support_card).pack(side="left", padx=2)
        self.support_preset_name = tk.StringVar(value="我的支援卡编成")
        ttk.Entry(row_one, textvariable=self.support_preset_name, width=12).pack(side="left", padx=(6, 2))
        ttk.Button(row_one, text="保存方案", width=7, style="Compact.Accent.TButton", command=self._save_support_formation).pack(side="left", padx=2)
        ttk.Button(row_one, text="清空", width=4, style="Compact.TButton", command=self._clear_support_deck).pack(side="left", padx=2)
        self.support_formation_combo = ttk.Combobox(row_one, state="readonly", width=15)
        self.support_formation_combo.pack(side="left", padx=(6, 2))
        ttk.Button(row_one, text="载入", width=4, style="Compact.TButton", command=self._load_selected_support_formation).pack(side="left", padx=2)
        ttk.Button(row_one, text="删除方案", width=7, style="Compact.Danger.TButton", command=self._delete_support_formation).pack(side="left", padx=2)
        self.support_saved_status = ttk.Label(toolbar, text="", style="CardMuted.TLabel")

        self.support_deck = SupportDeckPanel(
            self.tab_support,
            self.service.paths.cache_dir,
            on_slot_clicked=self._on_support_slot_clicked,
        )
        self.support_deck.pack(fill="x", pady=(6, 0))

        picker = tk.Frame(
            self.tab_support,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        picker.pack(fill="both", expand=True, pady=(5, 0))

        tabs = tk.Frame(picker, bg=COLORS["surface"])
        tabs.pack(fill="x", padx=8, pady=(6, 2))
        tabs.grid_columnconfigure(0, weight=1)
        tabs.grid_columnconfigure(1, weight=1)
        self.support_library_buttons: dict[str, tk.Button] = {}
        for column, (key, label) in enumerate((("own", "自己的库"), ("friend", "好友借卡位"))):
            button = tk.Button(
                tabs,
                text=label,
                command=lambda value=key: self._set_support_library_mode(value),
                relief="flat",
                borderwidth=0,
                padx=12,
                pady=4,
                font=("Microsoft YaHei UI", 9, "bold"),
                cursor="hand2",
            )
            button.grid(row=0, column=column, sticky="ew", padx=2)
            self.support_library_buttons[key] = button

        filter_row = tk.Frame(picker, bg=COLORS["surface"])
        filter_row.pack(fill="x", padx=8, pady=(0, 3))
        ttk.Label(filter_row, text="稀有度", style="Card.TLabel").pack(side="left", padx=(2, 4))
        self.support_rarity_buttons: dict[str, tk.Button] = {}
        for rarity in ("全部", "SSR", "SR", "R"):
            button = tk.Button(
                filter_row,
                text=rarity,
                command=lambda value=rarity: self._set_support_rarity_filter(value),
                relief="flat",
                borderwidth=0,
                padx=8,
                pady=3,
                font=("Microsoft YaHei UI", 8, "bold"),
                cursor="hand2",
            )
            button.pack(side="left", padx=2)
            self.support_rarity_buttons[rarity] = button
        ttk.Label(filter_row, text="搜索", style="Card.TLabel").pack(side="left", padx=(10, 4))
        self.support_search_var = tk.StringVar()
        self.support_search_var.trace_add("write", self._schedule_support_picker_filter)
        ttk.Entry(filter_row, textvariable=self.support_search_var, width=18).pack(side="left")
        self.support_view_buttons: dict[str, tk.Button] = {}
        for key, label in (("list", "▤ 列表"), ("grid", "▦ 网格")):
            button = tk.Button(
                filter_row,
                text=label,
                command=lambda value=key: self._set_support_view(value),
                relief="flat",
                borderwidth=0,
                padx=8,
                pady=3,
                font=("Microsoft YaHei UI", 8),
                cursor="hand2",
            )
            button.pack(side="right", padx=2)
            self.support_view_buttons[key] = button
        self.support_picker_hint = ttk.Label(filter_row, text="", style="CardMuted.TLabel")
        self.support_picker_hint.pack(side="right", padx=(4, 4))

        self.support_view_container = tk.Frame(picker, bg=COLORS["background"])
        self.support_view_container.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        self.trees["support_cards"] = self._tree(
            self.support_view_container,
            [("id", "卡 ID", 150), ("name", "卡名", 220), ("rarity", "稀有度", 80), ("type", "类型", 90), ("level", "等级", 70), ("lb", "突破", 70)],
            selectmode="browse",
            height=10,
        )
        support_tree = self.trees["support_cards"]
        support_tree.configure(show=("tree", "headings"), style="SupportCard.Treeview")
        support_tree.heading("#0", text="卡面")
        support_tree.column("#0", width=54, minwidth=54, stretch=False, anchor="center")
        support_tree.bind("<<TreeviewSelect>>", self._on_support_list_select)
        self.support_list_images = TreeThumbnailLoader(support_tree, self.service.paths.cache_dir)
        self.support_grid = CardGridView(
            self.support_view_container,
            self.service.paths.cache_dir,
            page_size=16,
            columns=8,
            on_item_activate=self._activate_support_picker_item,
            selection_mode="single",
            card_width=86,
            card_height=96,
            image_size=(42, 54),
            cache_subdir="support_cards_picker",
            title_font_size=7,
            subtitle_font_size=6,
            title_lines=1,
            show_search=False,
            search_var=self.support_search_var,
            viewport_height=220,
        )
        self.support_grid.set_loading_enabled(False)
        self._update_support_library_buttons()
        self._update_support_rarity_buttons()
        self._set_support_view("grid")

    def _set_support_view(self, mode: str) -> None:
        self.support_view_mode = "grid" if mode == "grid" else "list"
        tree = self.trees["support_cards"]
        if self.support_view_mode == "grid":
            tree.pack_forget()
            self.support_list_images.set_enabled(False)
            self.support_grid.pack(fill="both", expand=True, pady=(4, 4))
            self.support_grid.set_loading_enabled(True)
        else:
            self.support_grid.set_loading_enabled(False)
            self.support_grid.pack_forget()
            tree.pack(fill="both", expand=True, pady=(4, 4))
            self.support_list_images.set_enabled(True)
        self._update_support_view_buttons()

    def _update_support_library_buttons(self) -> None:
        for key, button in self.support_library_buttons.items():
            active = key == self.support_library_mode
            button.configure(
                bg=COLORS["accent"] if active else COLORS["surface_alt"],
                fg="white" if active else COLORS["text"],
                activebackground=COLORS["accent_dark"] if active else COLORS["sidebar_hover"],
                activeforeground="white" if active else COLORS["text"],
            )

    def _update_support_rarity_buttons(self) -> None:
        for key, button in self.support_rarity_buttons.items():
            active = key == self.support_rarity_filter
            button.configure(
                bg=COLORS["accent"] if active else COLORS["surface_alt"],
                fg="white" if active else COLORS["text"],
                activebackground=COLORS["accent_dark"] if active else COLORS["sidebar_hover"],
                activeforeground="white" if active else COLORS["text"],
            )

    def _update_support_view_buttons(self) -> None:
        for key, button in self.support_view_buttons.items():
            active = key == self.support_view_mode
            button.configure(
                bg=COLORS["accent"] if active else COLORS["surface_alt"],
                fg="white" if active else COLORS["text"],
                activebackground=COLORS["accent_dark"] if active else COLORS["sidebar_hover"],
                activeforeground="white" if active else COLORS["text"],
            )

    def _set_support_library_mode(self, mode: str) -> None:
        self.support_library_mode = "friend" if mode == "friend" else "own"
        if self.support_library_mode == "friend":
            self.support_deck.set_active_slot(5)
        elif self.support_deck.active_slot == 5:
            next_slot = self.support_deck.first_empty_own_slot()
            self.support_deck.set_active_slot(next_slot if next_slot is not None else 0)
        self._update_support_library_buttons()
        self._apply_support_picker_filter()

    def _on_support_slot_clicked(self, index: int) -> None:
        self.support_library_mode = "friend" if index == 5 else "own"
        self._update_support_library_buttons()
        self._apply_support_picker_filter()

    def _set_support_rarity_filter(self, rarity: str) -> None:
        value = str(rarity or "全部")
        self.support_rarity_filter = value if value in {"全部", "SSR", "SR", "R"} else "全部"
        self._update_support_rarity_buttons()
        self._apply_support_picker_filter()

    def _schedule_support_picker_filter(self, *_args) -> None:
        if not hasattr(self, "support_grid"):
            return
        if self._support_filter_job is not None:
            try:
                self.after_cancel(self._support_filter_job)
            except tk.TclError:
                pass
        self._support_filter_job = self.after(180, self._run_support_picker_filter)

    def _run_support_picker_filter(self) -> None:
        self._support_filter_job = None
        self._apply_support_picker_filter()

    def _apply_support_picker_filter(self) -> None:
        if self._support_filter_job is not None:
            try:
                self.after_cancel(self._support_filter_job)
            except tk.TclError:
                pass
            self._support_filter_job = None
        source = (
            self._support_catalog_items
            if self.support_library_mode == "friend"
            else self._support_owned_view_items
        )
        query = "".join(self.support_search_var.get().casefold().split())
        filtered: list[CardViewItem] = []
        for item in source:
            rarity = str(item.badge or item.metadata.get("rarity", "")).upper()
            if self.support_rarity_filter != "全部" and rarity != self.support_rarity_filter:
                continue
            if query:
                haystack = "".join(
                    [
                        item.key,
                        item.title,
                        item.subtitle,
                        rarity,
                        str(item.metadata.get("command_label", "")),
                        str(item.metadata.get("character_name", "")),
                    ]
                ).casefold().replace(" ", "")
                if query not in haystack:
                    continue
            filtered.append(item)
        self.support_grid.set_items(filtered)
        self._populate_support_picker_list(filtered)
        self._update_support_picker_hint(len(filtered))

    def _populate_support_picker_list(self, items: list[CardViewItem]) -> None:
        tree = self.trees.get("support_cards")
        if tree is None:
            return
        self._suppress_support_list_pick = True
        try:
            tree.delete(*tree.get_children())
            self.rows["support_cards"] = list(items)
            for index, item in enumerate(items):
                metadata = item.metadata
                level = metadata.get("level")
                limit_break = metadata.get("limit_break")
                tree.insert(
                    "",
                    "end",
                    iid=str(index),
                    values=(
                        item.key,
                        item.title,
                        item.badge,
                        metadata.get("command_label", ""),
                        "" if level in (None, "") else level,
                        "" if limit_break in (None, "") else limit_break,
                    ),
                )
        finally:
            self._suppress_support_list_pick = False
        self.support_list_images.set_items(items)

    def _update_support_picker_hint(self, filtered_count: int | None = None) -> None:
        if not hasattr(self, "support_picker_hint"):
            return
        slot_index = self.support_deck.active_slot
        target = "好友位" if slot_index == 5 else f"自身{slot_index + 1}"
        library = "好友库" if self.support_library_mode == "friend" else "自己的库"
        filter_text = self.support_rarity_filter
        suffix = f"（{filtered_count}）" if filtered_count is not None else ""
        self.support_picker_hint.configure(text=f"目标：{target} · {library} · {filter_text}{suffix}")

    def _on_support_list_select(self, _event=None) -> None:
        if self._suppress_support_list_pick:
            return
        selection = self.trees["support_cards"].selection()
        if not selection:
            return
        try:
            item = self.rows["support_cards"][int(selection[0])]
        except (KeyError, IndexError, ValueError):
            return
        self._activate_support_picker_item(item)

    def _choice_from_support_view_item(self, item: CardViewItem, source: str) -> SupportCardChoice:
        metadata = dict(item.metadata)
        rarity = str(item.badge or metadata.get("rarity", "")).upper()
        card_type = support_type_label(metadata.get("command_label") or metadata.get("command") or metadata.get("card_type"))
        if source == "own" and isinstance(item.raw, OwnedSupportCard):
            card = item.raw
            return SupportCardChoice(
                card_id=card.card_id,
                display_name=item.title,
                rarity=str(card.rarity or rarity).upper(),
                card_type=support_type_label(card.card_type or card_type),
                level=card.level,
                limit_break=card.limit_break,
                image_path=item.image_path,
                source="own",
                metadata=metadata,
            )
        return SupportCardChoice(
            card_id=item.key,
            display_name=item.title,
            rarity=rarity,
            card_type=card_type,
            image_path=item.image_path,
            source="catalog",
            metadata=metadata,
        )

    def _activate_support_picker_item(self, item: CardViewItem) -> None:
        target_index = 5 if self.support_library_mode == "friend" or self.support_deck.active_slot == 5 else self.support_deck.active_slot
        source = "friend" if target_index == 5 else "own"
        choice = self._choice_from_support_view_item(item, source)
        for index, existing in enumerate(self.support_deck.slots):
            if index == target_index or existing is None:
                continue
            if existing.card_id == choice.card_id or existing.display_name.casefold() == choice.display_name.casefold():
                messagebox.showwarning("重复支援卡", "同一张支援卡不能在一个编成中重复选择。", parent=self)
                return
        self.support_deck.set_slot(target_index, choice)
        if target_index == 5:
            self.support_library_mode = "friend"
        else:
            self.support_library_mode = "own"
            next_slot = self.support_deck.first_empty_own_slot()
            if next_slot is not None:
                self.support_deck.set_active_slot(next_slot)
        self._update_support_library_buttons()
        self._update_support_picker_hint()

    def _clear_support_deck(self) -> None:
        self.support_deck.clear_all()
        self._loaded_support_preset_id = None
        self.support_preset_name.set("我的支援卡编成")
        self.support_saved_status.configure(text="编成已清空")
        self.support_library_mode = "own"
        self._update_support_library_buttons()
        self._apply_support_picker_filter()
        self.support_picker_hint.configure(text="编成已清空")

    def _build_inheritance_tab(self) -> None:
        toolbar = self._toolbar(self.tab_inheritance)
        ttk.Button(toolbar, text="新增殿堂马娘", command=self._add_hall_of_fame).pack(side="left", padx=(10, 4), pady=10)
        ttk.Button(toolbar, text="扫描殿堂马娘", command=lambda: self._scan("hall_of_fame")).pack(side="left", padx=4)
        ttk.Button(toolbar, text="删除选中殿堂", style="Danger.TButton", command=self._delete_hall).pack(side="left", padx=4)
        ttk.Label(toolbar, text="选择两匹父辈后保存到游戏 5×5 编成栏位", style="CardMuted.TLabel").pack(side="left", padx=10)
        self.trees["hall_of_fame"] = self._tree(
            self.tab_inheritance,
            [("id", "条目 ID", 170), ("name", "马娘", 210), ("rank", "评价", 90), ("rating", "评分", 90), ("scenario", "剧本", 100)],
            selectmode="extended",
            height=10,
        )
        form = tk.Frame(self.tab_inheritance, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        form.pack(fill="x")
        self.inherit_preset_name = tk.StringVar(value="我的种马编成")
        self.inherit_parent_ids = tk.StringVar()
        self.inherit_set_index = tk.StringVar(value="1")
        self.inherit_slot_index = tk.StringVar(value="1")
        form_row_one = tk.Frame(form, bg=COLORS["surface"])
        form_row_one.pack(fill="x")
        for label, variable, width in [("方案名称", self.inherit_preset_name, 18), ("父辈条目 ID（逗号分隔）", self.inherit_parent_ids, 30)]:
            ttk.Label(form_row_one, text=label, style="Card.TLabel").pack(side="left", padx=(10, 4), pady=(8, 3))
            ttk.Entry(form_row_one, textvariable=variable, width=width).pack(side="left", pady=(8, 3))
        form_row_two = tk.Frame(form, bg=COLORS["surface"])
        form_row_two.pack(fill="x")
        for label, variable, width in [("セット", self.inherit_set_index, 4), ("栏位", self.inherit_slot_index, 4)]:
            ttk.Label(form_row_two, text=label, style="Card.TLabel").pack(side="left", padx=(10, 4), pady=(3, 8))
            ttk.Entry(form_row_two, textvariable=variable, width=width).pack(side="left", pady=(3, 8))
        ttk.Button(form_row_two, text="填入选中两匹", command=self._fill_parent_ids).pack(side="left", padx=6, pady=(3, 8))
        ttk.Button(form_row_two, text="保存种马方案", style="Accent.TButton", command=self._save_inheritance_formation).pack(side="left", padx=6, pady=(3, 8))
        self.trees["inheritance_formations"] = self._tree(
            self.tab_inheritance,
            [("id", "方案 ID", 140), ("name", "名称", 180), ("parents", "两匹父辈", 280), ("binding", "游戏栏位", 100)],
            height=7,
        )
        ttk.Button(self.tab_inheritance, text="删除选中种马方案", style="Danger.TButton", command=self._delete_inheritance_formation).pack(anchor="w")

    def _build_characters_tab(self) -> None:
        toolbar = self._toolbar(self.tab_characters)
        ttk.Button(toolbar, text="新增马娘卡", command=self._add_character).pack(side="left", padx=(10, 4), pady=10)
        ttk.Button(toolbar, text="扫描马娘卡库存", command=lambda: self._scan("characters")).pack(side="left", padx=4)
        ttk.Button(toolbar, text="删除选中马娘卡", style="Danger.TButton", command=self._delete_character).pack(side="left", padx=4)
        self.clear_character_button = ttk.Button(
            toolbar,
            text="一键清理库数据",
            style="Danger.TButton",
            command=self._clear_character_library,
        )
        self.clear_character_button.pack(side="left", padx=4)
        ttk.Label(toolbar, text="仅影响当前账号马娘库", style="CardMuted.TLabel").pack(side="left", padx=10)
        self.trees["characters"] = self._tree(
            self.tab_characters,
            [("id", "马娘卡 ID", 170), ("name", "名称", 220), ("rarity", "稀有度", 80), ("variant", "服装／版本", 150), ("lb", "突破", 70)],
            height=18,
        )

    def _build_races_tab(self) -> None:
        toolbar = self._toolbar(self.tab_races)
        ttk.Button(toolbar, text="新增比赛定义", command=self._add_race_definition).pack(side="left", padx=(10, 4), pady=10)
        ttk.Button(toolbar, text="扫描游戏日程", command=lambda: self._scan("race_schedule")).pack(side="left", padx=4)
        ttk.Button(toolbar, text="删除选中比赛", style="Danger.TButton", command=self._delete_race_definition).pack(side="left", padx=4)
        ttk.Label(toolbar, text="比赛定义与三年日程预设分开保存", style="CardMuted.TLabel").pack(side="left", padx=10)
        self.trees["race_definitions"] = self._tree(
            self.tab_races,
            [("id", "比赛 ID", 150), ("name", "名称", 200), ("grade", "级别", 70), ("venue", "赛场", 90), ("surface", "场地", 80), ("distance", "距离", 70)],
            height=8,
        )
        self.trees["race_schedules"] = self._tree(
            self.tab_races,
            [("id", "日程 ID", 170), ("name", "名称", 210), ("slot", "マイロート", 100), ("entries", "场次数", 80), ("fingerprint", "指纹", 180)],
            height=7,
        )
        form = tk.Frame(self.tab_races, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        form.pack(fill="x")
        self.schedule_name = tk.StringVar(value="三年比赛日程")
        self.schedule_slot = tk.StringVar(value="")
        self.schedule_entries = tk.StringVar()
        form_row_one = tk.Frame(form, bg=COLORS["surface"])
        form_row_one.pack(fill="x")
        ttk.Label(form_row_one, text="预设名称", style="Card.TLabel").pack(side="left", padx=(10, 4), pady=(8, 3))
        ttk.Entry(form_row_one, textvariable=self.schedule_name, width=20).pack(side="left", pady=(8, 3))
        ttk.Label(form_row_one, text="マイロート 1-8", style="Card.TLabel").pack(side="left", padx=(8, 4), pady=(8, 3))
        ttk.Entry(form_row_one, textvariable=self.schedule_slot, width=4).pack(side="left", pady=(8, 3))
        form_row_two = tk.Frame(form, bg=COLORS["surface"])
        form_row_two.pack(fill="x")
        ttk.Label(form_row_two, text="条目：年,月,first/second,race_id；分号分隔", style="Card.TLabel").pack(side="left", padx=(10, 4), pady=(3, 8))
        ttk.Entry(form_row_two, textvariable=self.schedule_entries, width=20).pack(side="left", fill="x", expand=True, pady=(3, 8))
        ttk.Button(form_row_two, text="保存日程", style="Accent.TButton", command=self._save_schedule).pack(side="left", padx=6, pady=(3, 8))
        ttk.Button(self.tab_races, text="删除选中日程", style="Danger.TButton", command=self._delete_schedule).pack(anchor="w", pady=(5, 0))

    def _build_presets_tab(self) -> None:
        self.preset_vars: dict[str, tk.Variable] = {
            key: tk.StringVar()
            for key in (
                "race_schedule_preset_id",
                "trainer_ability_preset_id",
                "alarm_skill_preset_id",
                "ending_skill_preset_id",
                "inheritance_factor_preset_id",
                "max_alarm_per_run",
                "max_rounds",
                "stamina_per_round",
                "stamina_per_batch",
                "stamina_stock_keep",
                "stamina_items",
                "stamina_trigger",
                "stamina_threshold",
                "no_item_policy",
            )
        }
        self.preset_vars["stamina_enabled"] = tk.BooleanVar(value=False)
        self.preset_vars["allow_stop_auto"] = tk.BooleanVar(value=False)
        task_bar = tk.Frame(self.tab_presets, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        task_bar.pack(fill="x")
        ttk.Label(task_bar, text="目标多轮任务", style="Card.TLabel").pack(side="left", padx=(12, 6), pady=10)
        self.preset_task_combo = ttk.Combobox(task_bar, state="readonly", width=32)
        self.preset_task_combo.pack(side="left")
        self.preset_task_combo.bind("<<ComboboxSelected>>", lambda _e: self._load_advanced_preset())
        form = tk.Frame(self.tab_presets, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        form.pack(fill="both", expand=True, pady=(10, 0))
        for column in range(4):
            form.grid_columnconfigure(column, weight=1 if column % 2 else 0)

        def add_field(row: int, column: int, label: str, key: str, *, values: list[str] | None = None):
            ttk.Label(form, text=label, style="Card.TLabel").grid(row=row, column=column, sticky="w", padx=(16, 6), pady=7)
            if values is not None:
                widget = ttk.Combobox(form, textvariable=self.preset_vars[key], values=values, width=23)
                if key == "race_schedule_preset_id":
                    self.preset_schedule_combo = widget
            else:
                widget = ttk.Entry(form, textvariable=self.preset_vars[key], width=23)
            widget.grid(row=row, column=column + 1, sticky="ew", padx=(0, 14), pady=7)
            return widget

        ttk.Label(form, text="比赛与技能预设", style="Section.TLabel").grid(row=0, column=0, columnspan=4, sticky="w", padx=16, pady=(18, 4))
        add_field(1, 0, "比赛日程预设", "race_schedule_preset_id", values=[""])
        self.preset_trainer_ability_combo = add_field(
            1,
            2,
            "训练员能力预设",
            "trainer_ability_preset_id",
            values=[""],
        )
        self.preset_trainer_ability_combo.configure(state="readonly", width=20)
        add_field(2, 0, "闹钟技能方案 ID", "alarm_skill_preset_id")
        add_field(2, 2, "结局技能方案 ID", "ending_skill_preset_id")
        add_field(3, 0, "继承因子预设 ID", "inheritance_factor_preset_id")
        add_field(3, 2, "单场闹钟上限", "max_alarm_per_run")
        ttk.Label(form, text="多轮与体力补充", style="Section.TLabel").grid(row=4, column=0, columnspan=4, sticky="w", padx=16, pady=(18, 4))
        add_field(5, 0, "最大轮数", "max_rounds")
        add_field(5, 2, "每轮体力道具上限", "stamina_per_round")
        add_field(6, 0, "整批体力道具上限", "stamina_per_batch")
        add_field(6, 2, "最低库存保留量", "stamina_stock_keep")
        add_field(7, 0, "允许道具 ID（逗号分隔，按优先级）", "stamina_items")
        add_field(7, 2, "体力触发方式", "stamina_trigger", values=["仅在明确不足时", "按体力阈值"])
        add_field(8, 0, "体力阈值（主动模式必填）", "stamina_threshold")
        add_field(8, 2, "无可用道具时", "no_item_policy", values=["暂停任务", "结束批次"])
        checks = tk.Frame(form, bg=COLORS["surface"])
        checks.grid(row=9, column=0, columnspan=4, sticky="w", padx=16, pady=10)
        ttk.Checkbutton(checks, text="启用体力恢复", variable=self.preset_vars["stamina_enabled"]).pack(side="left", padx=(0, 16))
        ttk.Checkbutton(checks, text="允许临时停止 Auto", variable=self.preset_vars["allow_stop_auto"]).pack(side="left")
        self.preset_save_button = ttk.Button(
            form,
            text="保存比赛与技能预设",
            style="Accent.TButton",
            command=self._save_advanced_preset,
        )
        self.preset_save_button.grid(row=10, column=0, columnspan=2, sticky="w", padx=16, pady=(8, 12))
        self.preset_manage_button = ttk.Button(
            form,
            text="管理训练员能力预设",
            command=self._manage_trainer_ability_presets,
        )
        self.preset_manage_button.grid(row=10, column=2, columnspan=2, sticky="w", padx=16, pady=(8, 12))

    def _selected_preset_task(self) -> MultiRoundTask | None:
        task_id = getattr(self, "preset_task_map", {}).get(self.preset_task_combo.get())
        return self.service.tasks.get(task_id) if task_id else None

    def _refresh_trainer_ability_presets(self, account_id: str | None) -> None:
        presets = self.service.trainer_ability_presets.list(account_id) if account_id else []
        self._trainer_ability_preset_map = {
            f"{item.name} · {item.preset_id[-6:]}": item.preset_id
            for item in presets
        }
        self._trainer_ability_label_by_id = {
            preset_id: label for label, preset_id in self._trainer_ability_preset_map.items()
        }
        if hasattr(self, "preset_trainer_ability_combo"):
            values = ["", *self._trainer_ability_preset_map]
            self.preset_trainer_ability_combo.configure(values=values)
            current = self.preset_vars["trainer_ability_preset_id"].get().strip()
            if current in self._trainer_ability_label_by_id:
                self.preset_vars["trainer_ability_preset_id"].set(self._trainer_ability_label_by_id[current])
            elif current not in self._trainer_ability_preset_map:
                self.preset_vars["trainer_ability_preset_id"].set("")

    def _manage_trainer_ability_presets(self) -> None:
        account_id = self._account_id()
        if not account_id:
            messagebox.showwarning("没有账号", "请先选择账号，再管理训练员能力预设。", parent=self)
            return
        TrainerAbilityPresetDialog(
            self,
            self.service,
            account_id,
            on_changed=lambda: self._refresh_trainer_ability_presets(account_id),
        )

    def _load_advanced_preset(self) -> None:
        task = self._selected_preset_task()
        if task is None:
            return
        mapping = {
            "race_schedule_preset_id": task.race_schedule_preset_id,
            "trainer_ability_preset_id": self._trainer_ability_label_by_id.get(
                task.trainer_ability_preset_id, task.trainer_ability_preset_id
            ),
            "alarm_skill_preset_id": task.alarm_skill_preset_id,
            "ending_skill_preset_id": task.ending_skill_preset_id,
            "inheritance_factor_preset_id": task.inheritance_factor_preset_id,
            "max_alarm_per_run": str(task.max_alarm_per_run),
            "max_rounds": str(task.max_rounds),
        }
        for key, value in mapping.items():
            self.preset_vars[key].set(value)
        preset = task.stamina_recovery_preset
        self.preset_vars["stamina_enabled"].set(preset.enabled)
        self.preset_vars["allow_stop_auto"].set(preset.allow_temporarily_stop_auto)
        self.preset_vars["stamina_per_round"].set(str(preset.per_round_limit))
        self.preset_vars["stamina_per_batch"].set(str(preset.per_batch_limit))
        self.preset_vars["stamina_stock_keep"].set(str(preset.minimum_stock_keep))
        self.preset_vars["stamina_items"].set(",".join(item.item_id for item in preset.items))
        self.preset_vars["stamina_trigger"].set("按体力阈值" if preset.trigger_mode is StaminaTriggerMode.THRESHOLD else "仅在明确不足时")
        self.preset_vars["stamina_threshold"].set("" if preset.stamina_threshold is None else str(preset.stamina_threshold))
        self.preset_vars["no_item_policy"].set("结束批次" if preset.no_item_policy is NoItemPolicy.STOP_BATCH else "暂停任务")

    def _save_advanced_preset(self) -> None:
        task = self._selected_preset_task()
        if task is None:
            messagebox.showwarning("没有任务", "请先在多轮任务页保存基础任务。", parent=self)
            return
        try:
            item_ids = [item.strip() for item in self.preset_vars["stamina_items"].get().split(",") if item.strip()]
            trigger = StaminaTriggerMode.THRESHOLD if self.preset_vars["stamina_trigger"].get() == "按体力阈值" else StaminaTriggerMode.EXPLICIT_SHORTAGE
            threshold_text = self.preset_vars["stamina_threshold"].get().strip()
            preset = StaminaRecoveryPreset(
                enabled=bool(self.preset_vars["stamina_enabled"].get()),
                trigger_mode=trigger,
                stamina_threshold=int(threshold_text) if threshold_text else None,
                items=[StaminaItemRule(item_id=item_id, display_name_snapshot=item_id, priority=index + 1) for index, item_id in enumerate(item_ids)],
                per_round_limit=max(1, int(self.preset_vars["stamina_per_round"].get() or "1")),
                per_batch_limit=max(1, int(self.preset_vars["stamina_per_batch"].get() or "1")),
                minimum_stock_keep=max(0, int(self.preset_vars["stamina_stock_keep"].get() or "0")),
                allow_temporarily_stop_auto=bool(self.preset_vars["allow_stop_auto"].get()),
                no_item_policy=NoItemPolicy.STOP_BATCH if self.preset_vars["no_item_policy"].get() == "结束批次" else NoItemPolicy.PAUSE,
            )
            task.race_schedule_preset_id = self.preset_vars["race_schedule_preset_id"].get().strip()
            selected_trainer_ability = self.preset_vars["trainer_ability_preset_id"].get().strip()
            task.trainer_ability_preset_id = self._trainer_ability_preset_map.get(
                selected_trainer_ability, selected_trainer_ability
            )
            task.alarm_skill_preset_id = self.preset_vars["alarm_skill_preset_id"].get().strip()
            task.ending_skill_preset_id = self.preset_vars["ending_skill_preset_id"].get().strip()
            task.inheritance_factor_preset_id = self.preset_vars["inheritance_factor_preset_id"].get().strip()
            task.max_alarm_per_run = max(0, int(self.preset_vars["max_alarm_per_run"].get() or "0"))
            task.max_rounds = max(1, int(self.preset_vars["max_rounds"].get() or "1"))
            task.stamina_recovery_preset = preset
            task.task_version += 1
            self.service.save_task(task)
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self)
            return
        messagebox.showinfo("已保存", "比赛、技能、多轮与体力预设已保存到所选任务。", parent=self)
        self._refresh_data()

    def refresh(self) -> None:
        accounts = self.service.accounts.list()
        self.account_map = {f"{item['display_name']} · {item['account_id'][-6:]}": item["account_id"] for item in accounts}
        self.account_combo.configure(values=list(self.account_map))
        current = self.service.current_account()
        current_label = next((label for label, value in self.account_map.items() if current and value == current["account_id"]), "")
        if current_label:
            self.account_combo.set(current_label)
        elif self.account_map and self.account_combo.get() not in self.account_map:
            self.account_combo.set(next(iter(self.account_map)))
        self._refresh_data()

    def _account_id(self) -> str | None:
        return self.account_map.get(self.account_combo.get())

    def _clear_and_fill(self, tree_key: str, items: list, values_factory) -> None:
        tree = self.trees[tree_key]
        tree.delete(*tree.get_children())
        self.rows[tree_key] = list(items)
        for index, item in enumerate(items):
            tree.insert("", "end", iid=str(index), values=values_factory(item))

    def _support_card_view_items(self, cards: list) -> list[CardViewItem]:
        view_items: list[CardViewItem] = []
        for card in cards:
            catalog_item = self.service.match_support_card_catalog(card.display_name)
            metadata = dict(catalog_item.metadata) if catalog_item is not None else {}
            title = catalog_item.canonical_name if catalog_item is not None else card.display_name
            rarity = str(metadata.get("rarity") or card.rarity or "").upper()
            card_type = support_type_label(metadata.get("command") or card.card_type)
            subtitle = f"{rarity or '—'} · {card_type or '—'}"
            metadata.update(
                {
                    "rarity": rarity,
                    "command_label": card_type,
                    "level": card.level,
                    "limit_break": card.limit_break,
                    "library_source": "own",
                }
            )
            view_items.append(
                CardViewItem(
                    key=card.card_id,
                    title=title,
                    subtitle=subtitle,
                    badge=rarity,
                    image_path=self.service.catalog_local_image(metadata),
                    raw=card,
                    metadata=metadata,
                )
            )
        return view_items

    def _support_catalog_view_items(self) -> list[CardViewItem]:
        version = self.service.catalog.active_version() or ""
        if version == self._support_catalog_version and self._support_catalog_items:
            return self._support_catalog_items
        models = self.service.catalog.list_models("support_card")
        models.sort(key=lambda item: str(item.metadata.get("published_at", "")), reverse=True)
        view_items: list[CardViewItem] = []
        for item in models:
            metadata = dict(item.metadata)
            rarity = str(metadata.get("rarity", "")).upper()
            card_type = support_type_label(metadata.get("command", ""))
            metadata.update({"rarity": rarity, "command_label": card_type, "library_source": "catalog"})
            view_items.append(
                CardViewItem(
                    key=item.internal_id,
                    title=item.canonical_name,
                    subtitle=f"{rarity or '—'} · {card_type or '—'}",
                    badge=rarity,
                    image_path=self.service.catalog_local_image(metadata),
                    raw=item,
                    metadata=metadata,
                )
            )
        self._support_catalog_items = view_items
        self._support_catalog_version = version
        return view_items

    def _refresh_support_formations(self, account_id: str | None) -> None:
        if not account_id:
            self._support_formation_map = {}
            self._support_formation_by_id = {}
            self.support_formation_combo.configure(values=[])
            self.support_formation_combo.set("")
            return
        presets = self.service.formations.list_support(account_id)
        self._support_formation_by_id = {preset.preset_id: preset for preset in presets}
        self._support_formation_map = {
            f"{preset.name} · {preset.preset_id[-6:]}": preset.preset_id
            for preset in presets
        }
        values = list(self._support_formation_map)
        current = self.support_formation_combo.get()
        self.support_formation_combo.configure(values=values)
        if current in self._support_formation_map:
            self.support_formation_combo.set(current)
        else:
            self.support_formation_combo.set(values[0] if values else "")
        if self._loaded_support_preset_id and self._loaded_support_preset_id not in self._support_formation_by_id:
            self._loaded_support_preset_id = None

    def _refresh_data(self) -> None:
        account_id = self._account_id()
        self._refresh_trainer_ability_presets(account_id)
        if account_id != self._last_support_account_id:
            self.support_deck.clear_all()
            self._loaded_support_preset_id = None
            self.support_preset_name.set("我的支援卡编成")
            self.support_saved_status.configure(text="")
            self._last_support_account_id = account_id
        if not account_id:
            for key in ("hall_of_fame", "inheritance_formations", "characters"):
                self._clear_and_fill(key, [], lambda _item: ())
            self._support_owned_view_items = []
            self.support_grid.set_items([])
            self._populate_support_picker_list([])
            self._refresh_support_formations(None)
        else:
            support_cards = self.service.account_library.list_support_cards(account_id)
            self._support_owned_view_items = self._support_card_view_items(support_cards)
            self._refresh_support_formations(account_id)
            self._clear_and_fill("hall_of_fame", self.service.account_library.list_hall_of_fame(account_id), lambda item: (item.entry_id, item.display_name, item.rank, item.rating, item.scenario))
            self._clear_and_fill("inheritance_formations", self.service.formations.list_inheritance(account_id), lambda item: (item.preset_id, item.name, ",".join(item.parent_entry_ids), f"セット{item.game_set_index} / 第{item.slot_index}栏"))
            self._clear_and_fill("characters", self.service.account_library.list_characters(account_id), lambda item: (item.item_id, item.display_name, item.rarity, item.variant, item.limit_break))
        self._support_catalog_view_items()
        self._update_support_library_buttons()
        self._apply_support_picker_filter()
        definitions = self.service.races.list_definitions()
        self._clear_and_fill("race_definitions", definitions, lambda item: (item.race_id, item.display_name, item.grade, item.venue, item.surface, item.distance))
        schedules = self.service.races.list_schedules()
        self._clear_and_fill("race_schedules", schedules, lambda item: (item.preset_id, item.name, item.game_binding_slot or "", len(item.entries), item.fingerprint))
        self.preset_schedule_combo.configure(values=["", *[item.preset_id for item in schedules]])
        tasks = self.service.tasks.list()
        self.preset_task_map = {f"任务 · {item.task_id[-6:]}": item.task_id for item in tasks}
        current_label = self.preset_task_combo.get()
        self.preset_task_combo.configure(values=list(self.preset_task_map))
        if current_label not in self.preset_task_map:
            self.preset_task_combo.set(next(iter(self.preset_task_map), ""))
        if self.preset_task_combo.get():
            self._load_advanced_preset()

    def _form(self, title: str, fields: list[tuple[str, str, str]]) -> dict[str, str] | None:
        dialog = FormDialog(self, title, fields)
        return dialog.result or None

    def _import_account_package(self) -> None:
        account_id = self._account_id()
        if not account_id:
            messagebox.showwarning("没有账号", "请先创建账号。", parent=self)
            return
        path = filedialog.askopenfilename(title="选择账号资料包", filetypes=[("JSON", "*.json"), ("所有文件", "*.*")], parent=self)
        if not path:
            return
        try:
            preview = self.service.preview_account_library(account_id, path)
            if not messagebox.askyesno("确认导入", f"待更新数据：\n{json.dumps(preview['incoming'], ensure_ascii=False, indent=2)}", parent=self):
                return
            report = self.service.import_account_library(account_id, path, confirm=True)
        except Exception as exc:
            messagebox.showerror("导入失败", str(exc), parent=self)
            return
        self._refresh_data()
        messagebox.showinfo("导入完成", json.dumps(report, ensure_ascii=False, indent=2), parent=self)

    def _add_character(self) -> None:
        account_id = self._account_id()
        if not account_id:
            return
        values = self._form("新增马娘卡", [("item_id", "马娘卡 ID（必填）", ""), ("display_name", "名称（必填）", ""), ("rarity", "稀有度", ""), ("variant", "服装／版本", ""), ("limit_break", "突破数", "0"), ("fingerprint", "视觉指纹", "")])
        if not values:
            return
        try:
            if not values["item_id"] or not values["display_name"]:
                raise ValueError("ID 和名称不能为空")
            self.service.account_library.upsert_character(OwnedCharacterCard(account_id, values["item_id"], values["display_name"], values["rarity"], values["variant"], int(values["limit_break"] or "0"), values["fingerprint"]))
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self)
            return
        self._refresh_data()

    def _add_support_card(self) -> None:
        account_id = self._account_id()
        if not account_id:
            return
        values = self._form("新增支援卡", [("card_id", "卡 ID（必填）", ""), ("display_name", "卡名（必填）", ""), ("rarity", "稀有度", "SSR"), ("card_type", "类型", ""), ("level", "等级", "1"), ("limit_break", "突破数", "0"), ("fingerprint", "视觉指纹", "")])
        if not values:
            return
        try:
            if not values["card_id"] or not values["display_name"]:
                raise ValueError("卡 ID 和卡名不能为空")
            self.service.account_library.upsert_support_card(OwnedSupportCard(account_id, values["card_id"], values["display_name"], values["rarity"], values["card_type"], int(values["level"] or "0"), int(values["limit_break"] or "0"), values["fingerprint"]))
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self)
            return
        self._refresh_data()

    def _add_hall_of_fame(self) -> None:
        account_id = self._account_id()
        if not account_id:
            return
        values = self._form("新增殿堂马娘", [("entry_id", "条目 ID（必填）", ""), ("display_name", "马娘名称（必填）", ""), ("variant", "服装／版本", ""), ("rank", "评价等级", ""), ("rating", "评价点", "0"), ("scenario", "剧本", ""), ("parent_names", "两匹父辈（逗号分隔）", ""), ("fingerprint", "视觉指纹", "")])
        if not values:
            return
        try:
            if not values["entry_id"] or not values["display_name"]:
                raise ValueError("条目 ID 和马娘名称不能为空")
            parents = [item.strip() for item in values["parent_names"].split(",") if item.strip()]
            self.service.account_library.upsert_hall_of_fame(HallOfFameEntry(account_id, values["entry_id"], values["display_name"], values["variant"], values["rank"], int(values["rating"] or "0"), values["scenario"], parents, fingerprint=values["fingerprint"]))
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self)
            return
        self._refresh_data()

    def _add_race_definition(self) -> None:
        values = self._form("新增比赛定义", [("race_id", "比赛 ID（必填）", ""), ("display_name", "比赛名称（必填）", ""), ("grade", "GⅠ/GⅡ/GⅢ/OP", ""), ("venue", "赛场", ""), ("surface", "草地／泥地", ""), ("distance", "距离", "0"), ("direction", "方向", ""), ("fan_count", "粉丝数", "0"), ("aptitudes", "适性标签（逗号分隔）", "")])
        if not values:
            return
        try:
            if not values["race_id"] or not values["display_name"]:
                raise ValueError("比赛 ID 和名称不能为空")
            aptitudes = [item.strip() for item in values["aptitudes"].split(",") if item.strip()]
            self.service.races.upsert_definition(RaceDefinition(values["race_id"], values["display_name"], values["grade"], values["venue"], values["surface"], int(values["distance"] or "0"), values["direction"], int(values["fan_count"] or "0"), aptitudes))
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self)
            return
        self._refresh_data()

    def _fill_parent_ids(self) -> None:
        selected = self.trees["hall_of_fame"].selection()
        entries = [self.rows["hall_of_fame"][int(index)] for index in selected]
        if len(entries) != 2:
            messagebox.showwarning("需要两匹父辈", "请在殿堂列表中准确选择两匹父辈。", parent=self)
            return
        self.inherit_parent_ids.set(",".join(item.entry_id for item in entries))

    def _save_support_formation(self) -> None:
        account_id = self._account_id()
        if not account_id:
            messagebox.showwarning("没有账号", "请先登记账号，再保存支援卡编成。", parent=self)
            return
        own_choices = self.support_deck.own_choices()
        friend_choice = self.support_deck.friend_choice()
        if len(own_choices) != 5 or friend_choice is None:
            messagebox.showwarning("编成不完整", "需要五张自身支援卡和一个好友位。", parent=self)
            return
        preset_id = self._loaded_support_preset_id or f"support_{uuid.uuid4().hex[:12]}"
        name = self.support_preset_name.get().strip() or "支援卡编成"
        preset = SupportFormationPreset(
            preset_id,
            account_id,
            name,
            [choice.card_id for choice in own_choices],
            friend_choice.card_id,
        )
        preset.metadata = {
            "schema": "uma.support_formation.v2",
            "own_cards": [
                {
                    "card_id": choice.card_id,
                    "display_name": choice.display_name,
                    "rarity": choice.rarity,
                    "card_type": choice.card_type,
                    "level": choice.level,
                    "limit_break": choice.limit_break,
                }
                for choice in own_choices
            ],
            "friend_card": {
                "card_id": friend_choice.card_id,
                "display_name": friend_choice.display_name,
                "rarity": friend_choice.rarity,
                "card_type": friend_choice.card_type,
                "u_tools_id": friend_choice.metadata.get("u_tools_id"),
            },
        }
        self.service.formations.save_support(preset)
        self._loaded_support_preset_id = preset_id
        self._refresh_data()
        for label, mapped_id in self._support_formation_map.items():
            if mapped_id == preset_id:
                self.support_formation_combo.set(label)
                break
        self.support_saved_status.configure(text=f"已保存：{name}")
        self.support_picker_hint.configure(text=f"已保存方案：{name}")

    def _load_selected_support_formation(self) -> None:
        preset_id = self._support_formation_map.get(self.support_formation_combo.get())
        if not preset_id:
            messagebox.showinfo("选择方案", "请先选择一个已保存的支援卡方案。", parent=self)
            return
        preset = self._support_formation_by_id.get(preset_id)
        if preset is None:
            self._refresh_data()
            preset = self._support_formation_by_id.get(preset_id)
        if preset is None:
            messagebox.showwarning("方案不存在", "该方案已被删除。", parent=self)
            return
        owned_by_id = {item.key: item for item in self._support_owned_view_items}
        catalog_items = self._support_catalog_view_items()
        catalog_by_id = {item.key: item for item in catalog_items}
        metadata = preset.metadata if isinstance(preset.metadata, dict) else {}
        own_metadata = metadata.get("own_cards") if isinstance(metadata.get("own_cards"), list) else []
        slots: list[SupportCardChoice | None] = []
        for index, card_id in enumerate(preset.own_card_ids[:5]):
            view_item = owned_by_id.get(card_id)
            if view_item is not None:
                slots.append(self._choice_from_support_view_item(view_item, "own"))
                continue
            fallback = own_metadata[index] if index < len(own_metadata) and isinstance(own_metadata[index], dict) else {}
            slots.append(
                SupportCardChoice(
                    card_id=card_id,
                    display_name=str(fallback.get("display_name") or card_id),
                    rarity=str(fallback.get("rarity") or ""),
                    card_type=str(fallback.get("card_type") or ""),
                    level=int(fallback.get("level") or 0),
                    limit_break=int(fallback.get("limit_break") or 0),
                    source="own",
                    metadata=dict(fallback),
                )
            )
        while len(slots) < 5:
            slots.append(None)

        friend_meta = metadata.get("friend_card") if isinstance(metadata.get("friend_card"), dict) else {}
        friend_name = str(friend_meta.get("display_name") or "")
        friend_view = catalog_by_id.get(preset.friend_card_id)
        if friend_view is None and preset.friend_card_id in owned_by_id:
            matched = self.service.match_support_card_catalog(owned_by_id[preset.friend_card_id].title)
            if matched is not None:
                friend_view = catalog_by_id.get(matched.internal_id)
        if friend_view is None and friend_name:
            matched = self.service.match_support_card_catalog(friend_name)
            if matched is not None:
                friend_view = catalog_by_id.get(matched.internal_id)
        if friend_view is not None:
            slots.append(self._choice_from_support_view_item(friend_view, "friend"))
        elif preset.friend_card_id:
            slots.append(
                SupportCardChoice(
                    card_id=preset.friend_card_id,
                    display_name=friend_name or preset.friend_card_id,
                    rarity=str(friend_meta.get("rarity") or ""),
                    card_type=str(friend_meta.get("card_type") or ""),
                    source="catalog",
                    metadata=dict(friend_meta),
                )
            )
        else:
            slots.append(None)
        self.support_deck.set_slots(slots)
        self._loaded_support_preset_id = preset.preset_id
        self.support_preset_name.set(preset.name)
        self.support_library_mode = "own"
        self.support_rarity_filter = "全部"
        self.support_search_var.set("")
        next_slot = self.support_deck.first_empty_own_slot()
        self.support_deck.set_active_slot(next_slot if next_slot is not None else 0)
        self._update_support_library_buttons()
        self._update_support_rarity_buttons()
        self._apply_support_picker_filter()
        self.support_saved_status.configure(text=f"已载入：{preset.name}")
        self.support_picker_hint.configure(text=f"已载入方案：{preset.name}")

    def _save_inheritance_formation(self) -> None:
        account_id = self._account_id()
        if not account_id:
            return
        parents = [item.strip() for item in self.inherit_parent_ids.get().split(",") if item.strip()]
        if len(parents) != 2:
            messagebox.showwarning("继承不完整", "需要选择两匹父辈。", parent=self)
            return
        try:
            set_index = int(self.inherit_set_index.get())
            slot_index = int(self.inherit_slot_index.get())
            if set_index not in range(1, 6) or slot_index not in range(1, 6):
                raise ValueError("セット和栏位必须在 1-5 之间")
        except ValueError as exc:
            messagebox.showerror("栏位无效", str(exc), parent=self)
            return
        preset = InheritanceFormationPreset(f"inherit_{uuid.uuid4().hex[:12]}", account_id, self.inherit_preset_name.get().strip() or "种马编成", parents, set_index, slot_index)
        self.service.formations.save_inheritance(preset)
        self._refresh_data()

    def _save_schedule(self) -> None:
        entries: list[ScheduleEntry] = []
        try:
            for chunk in [item.strip() for item in self.schedule_entries.get().split(";") if item.strip()]:
                parts = [item.strip() for item in chunk.split(",")]
                if len(parts) != 4:
                    raise ValueError(f"条目格式错误：{chunk}")
                year, month = int(parts[0]), int(parts[1])
                half = {"first": "first", "second": "second", "前半": "first", "后半": "second"}.get(parts[2])
                if not half or year not in (1, 2, 3) or month not in range(1, 13):
                    raise ValueError(f"年月或前半／后半无效：{chunk}")
                entries.append(ScheduleEntry(year, month, half, parts[3]))
            slot_text = self.schedule_slot.get().strip()
            slot = int(slot_text) if slot_text else None
            if slot is not None and slot not in range(1, 9):
                raise ValueError("マイロート栏位必须在 1-8 之间")
        except ValueError as exc:
            messagebox.showerror("日程无效", str(exc), parent=self)
            return
        preset = RaceSchedulePreset(f"schedule_{uuid.uuid4().hex[:12]}", self.schedule_name.get().strip() or "比赛日程", entries, slot)
        self.service.races.save_schedule(preset)
        self._refresh_data()

    def _delete_selected(self, tree_key: str, delete_callback) -> None:
        selection = self.trees[tree_key].selection()
        if not selection:
            messagebox.showinfo("选择条目", "请先选择一个条目。", parent=self)
            return
        item = self.rows[tree_key][int(selection[0])]
        delete_callback(item)
        self._refresh_data()

    def _delete_support_card(self) -> None:
        account_id = self._account_id()
        if not account_id:
            return
        if self.support_library_mode == "friend":
            messagebox.showinfo("好友借卡资料库", "好友借卡位使用完整资料库，不能从这里删除库存。", parent=self)
            return
        if self.support_view_mode == "grid":
            selected = self.support_grid.selected_items()
            if not selected:
                messagebox.showinfo("选择条目", "请先点击选择一张支援卡。", parent=self)
                return
            item = selected[0]
        else:
            selection = self.trees["support_cards"].selection()
            if not selection:
                messagebox.showinfo("选择条目", "请先选择一张库存支援卡。", parent=self)
                return
            try:
                item = self.rows["support_cards"][int(selection[0])]
            except (KeyError, IndexError, ValueError):
                return
        card_id = item.key
        self.service.account_library.delete_support_card(account_id, card_id)
        for index, choice in enumerate(self.support_deck.slots):
            if choice is not None and choice.source == "own" and choice.card_id == card_id:
                self.support_deck.clear_slot(index)
        self._refresh_data()

    def _delete_hall(self) -> None:
        account_id = self._account_id()
        if account_id:
            self._delete_selected("hall_of_fame", lambda item: self.service.account_library.delete_hall_of_fame(account_id, item.entry_id))

    def _delete_character(self) -> None:
        account_id = self._account_id()
        if account_id:
            self._delete_selected("characters", lambda item: self.service.account_library.delete_character(account_id, item.item_id))

    def _clear_character_library(self) -> None:
        account_id = self._account_id()
        if not account_id:
            messagebox.showwarning("没有账号", "请先选择要清理马娘库的账号。", parent=self)
            return
        if self.scan_in_progress:
            messagebox.showinfo("扫描进行中", "请等待当前扫描结束或停止后再清理马娘库。", parent=self)
            return
        count = len(self.service.account_library.list_characters(account_id))
        if count <= 0:
            messagebox.showinfo("马娘库为空", "当前账号没有可清理的已拥有马娘记录。", parent=self)
            return
        if not messagebox.askyesno(
            "确认清理马娘库",
            f"将删除当前账号的全部 {count} 条已拥有马娘记录，用于清除误识别数据。\n\n"
            "此操作不会删除支援卡、殿堂马娘或其他账号数据，且清理后无法撤销。是否继续？",
            icon="warning",
            parent=self,
        ):
            return
        try:
            report = self.service.clear_account_characters(account_id)
        except Exception as exc:
            messagebox.showerror("清理失败", str(exc), parent=self)
            return
        self._refresh_data()
        messagebox.showinfo(
            "清理完成",
            f"已从当前账号马娘库删除 {report['deleted']} 条记录。",
            parent=self,
        )

    def _delete_support_formation(self) -> None:
        preset_id = self._support_formation_map.get(self.support_formation_combo.get())
        if not preset_id:
            messagebox.showinfo("选择方案", "请先选择要删除的支援卡方案。", parent=self)
            return
        self.service.formations.delete_support(preset_id)
        if self._loaded_support_preset_id == preset_id:
            self._loaded_support_preset_id = None
        self._refresh_data()
        self.support_picker_hint.configure(text="已删除支援卡方案")

    def _delete_inheritance_formation(self) -> None:
        self._delete_selected("inheritance_formations", lambda item: self.service.formations.delete_inheritance(item.preset_id))

    def _delete_race_definition(self) -> None:
        self._delete_selected("race_definitions", lambda item: self.service.races.delete_definition(item.race_id))

    def _delete_schedule(self) -> None:
        self._delete_selected("race_schedules", lambda item: self.service.races.delete_schedule(item.preset_id))

    def _scan(self, scan_type: str) -> None:
        account_id = self._account_id()
        if scan_type == "race_schedule":
            if not account_id:
                messagebox.showwarning("没有账号", "请先在编成方案或运行状态页确定当前账号。", parent=self)
                return
            result = self.service.scan_account_library(scan_type, account_id)
            details = "\n".join(f"· {item}" for item in result.errors)
            messagebox.showwarning("扫描暂停", result.message + (f"\n\n{details}" if details else ""), parent=self)
            return
        if self.scan_in_progress:
            messagebox.showinfo("扫描进行中", "当前已有库存扫描任务在运行，请等待完成。", parent=self)
            return
        settings = self.service.settings()
        if scan_type != "characters" and (not settings.llm_scan_enabled or not settings.llm_use_library_scan):
            messagebox.showwarning("需要视觉模型", "库存扫描按初星助手的只读列表模式运行，需要先在“助手设置 → AI 模型”启用资料库扫描。", parent=self)
            self.app.show_page("settings")
            return
        if scan_type != "characters" and (not settings.llm_base_url or not settings.llm_model):
            messagebox.showwarning("模型未配置", "请先在“助手设置 → AI 模型”填写兼容地址和视觉模型名称。", parent=self)
            self.app.show_page("settings")
            return
        try:
            self.service.begin_scan_control(scan_type)
        except Exception as exc:
            messagebox.showwarning("无法开始扫描", str(exc), parent=self)
            return
        self.scan_in_progress = True
        self.scan_status_label.configure(text="扫描中… 自动确认账号并导航")
        self.scan_queue = queue.Queue()

        def worker() -> None:
            try:
                if scan_type in {"support_cards", "characters", "hall_of_fame"}:
                    result = self.service.run_automatic_library_scan(scan_type, max_screens=600)
                else:
                    result = self.service.run_inventory_scan(scan_type, account_id, max_screens=30)
                self.scan_queue.put((result, None))
            except Exception as exc:
                self.scan_queue.put((None, exc))

        threading.Thread(target=worker, daemon=True).start()
        self.after(200, self._poll_scan_result)

    def _poll_scan_result(self) -> None:
        try:
            result, error = self.scan_queue.get_nowait()
        except queue.Empty:
            self.after(200, self._poll_scan_result)
            return
        self.scan_in_progress = False
        if isinstance(error, RunStopped):
            self.scan_status_label.configure(text="扫描已停止")
            messagebox.showinfo("扫描已停止", "已停止扫描，当前游戏画面已保留。", parent=self)
            self.app.show_page("runtime")
            return
        if error is not None:
            self.scan_status_label.configure(text="扫描失败")
            self.service.event_log.write("inventory_scan.failed", "库存扫描失败", error=str(error))
            messagebox.showerror("扫描失败", str(error), parent=self)
            return
        reused_count = len(getattr(result, "reused_existing", []))
        reused_text = f" / 复用已有卡 {reused_count} 条" if reused_count else ""
        self.scan_status_label.configure(
            text=f"扫描完成：{result.screens} 屏 / 新增 {len(result.records)} 条{reused_text}"
        )
        if not result.records:
            diagnostic = "\n".join(result.warnings[:5])
            reused_summary = f"\n命中当前账号已有指纹并跳过模型调用的卡：{reused_count} 张。" if reused_count else ""
            messagebox.showinfo("扫描完成", f"读取 {result.screens} 屏，未发现新增可导入条目。{reused_summary}\n停止原因：{result.stopped_reason}" + (f"\n\n{diagnostic}" if diagnostic else ""), parent=self)
            return
        preview = result.records[:8]
        lines = [f"· {item.get('display_name', '?')}  {item.get('rarity', '')}  {item.get('card_type', item.get('variant', ''))}" for item in preview]
        if len(result.records) > len(preview):
            lines.append(f"… 另有 {len(result.records) - len(preview)} 条")
        warning_text = ""
        if result.warnings:
            warning_text = "\n\n警告：\n" + "\n".join(f"· {item}" for item in result.warnings[:3])
        if not messagebox.askyesno(
            "确认导入扫描结果",
            f"读取 {result.screens} 屏，识别新增 {len(result.records)} 条，复用已有卡 {reused_count} 条。\n\n"
            + "\n".join(lines)
            + warning_text
            + "\n\n是否导入当前账号库存？",
            parent=self,
        ):
            return
        report = self.service.import_inventory_scan(result, confirm=True)
        self.scan_status_label.configure(text=f"已导入 {report['imported']} 条")
        self.refresh()


class DevicePage(BasePage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.backend_map: dict[str, str] = {}
        self.device_list: list[object] = []
        self.header("设备连接", "育成平台通过后端注册表提供。预留接口会展示，但不会伪造可运行设备。")
        top = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        top.pack(fill="x")
        ttk.Label(top, text="平台／连接方式", style="Section.TLabel").pack(side="left", padx=(16, 10), pady=16)
        self.backend_combo = ttk.Combobox(top, state="readonly", width=28)
        self.backend_combo.pack(side="left", padx=6)
        self.backend_combo.bind("<<ComboboxSelected>>", lambda _e: self._show_backend())
        ttk.Button(top, text="刷新设备", style="Accent.TButton", command=self._refresh_devices).pack(side="left", padx=8)
        ttk.Button(top, text="检测连接", command=self._test_device).pack(side="left")
        ttk.Button(top, text="设为启动设备", command=self._use_device).pack(side="left", padx=8)
        self.summary = ttk.Label(self, text="", style="Muted.TLabel")
        self.summary.pack(anchor="w", pady=(14, 8))
        columns = ("name", "id", "serial", "resolution", "connected")
        self.tree = ttk.Treeview(self, columns=columns, show="headings", selectmode="browse")
        self.tree.heading("name", text="设备")
        self.tree.heading("id", text="设备标识")
        self.tree.heading("serial", text="序列／进程引用")
        self.tree.heading("resolution", text="分辨率")
        self.tree.heading("connected", text="已连接")
        self.tree.column("name", width=220)
        self.tree.column("id", width=200)
        self.tree.column("serial", width=130)
        self.tree.column("resolution", width=110)
        self.tree.column("connected", width=70, anchor="center")
        self.tree.pack(fill="both", expand=True)

    def refresh(self) -> None:
        backends = self.service.list_backends()
        self.backend_lookup = {item["backend_id"]: item for item in backends}
        self.backend_map = {
            ("[可用] " if item["backend_status"] == "available" else "[接口待接入] ") + item["display_name"]: item["backend_id"]
            for item in backends
        }
        self.backend_combo.configure(values=list(self.backend_map))
        settings = self.service.settings()
        current = next((label for label, value in self.backend_map.items() if value == settings.startup_backend_id), next(iter(self.backend_map), ""))
        if self.backend_combo.get() not in self.backend_map:
            self.backend_combo.set(current)
        self._show_backend()

    def _show_backend(self) -> None:
        backend_id = self.backend_map.get(self.backend_combo.get(), "")
        descriptor = self.backend_lookup.get(backend_id)
        if not descriptor:
            return
        self.summary.configure(text=f"{descriptor['transport_summary']} · 状态：{descriptor['backend_status']} · 实现版本：{descriptor['implementation_version']}")
        self._refresh_devices(show_errors=False)

    def _refresh_devices(self, show_errors: bool = True) -> None:
        backend_id = self.backend_map.get(self.backend_combo.get(), "")
        try:
            self.device_list = self.service.refresh_devices(backend_id) if backend_id else []
        except Exception as exc:
            self.device_list = []
            if show_errors:
                messagebox.showerror("刷新设备失败", str(exc), parent=self)
        self.tree.delete(*self.tree.get_children())
        for index, device in enumerate(self.device_list):
            self.tree.insert("", "end", iid=str(index), values=(device.display_name, device.device_id, device.serial_reference, device.resolution, "是" if device.connected else "否"))
        if not self.device_list and backend_id:
            descriptor = self.backend_lookup.get(backend_id, {})
            if descriptor.get("backend_status") != "available":
                self.summary.configure(text=f"{descriptor.get('display_name')} 接口待接入，不执行设备枚举或连接。")
            elif backend_id == "steam_pc":
                self.summary.configure(text="未发现 UmamusumePrettyDerby_Jpn Steam 窗口。请先启动游戏，再点击“刷新设备”。")
        elif self.device_list:
            self.summary.configure(text=f"发现 {len(self.device_list)} 台设备。选择设备后可检测或设为启动设备。")

    def _selected(self):
        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo("选择设备", "请先选择一台设备。", parent=self)
            return None
        return self.device_list[int(selection[0])]

    def _test_device(self) -> None:
        device = self._selected()
        backend_id = self.backend_map.get(self.backend_combo.get(), "")
        if not device:
            return
        result = self.service.test_device(backend_id, device.device_id)
        if result.ok:
            warning = ("\n提示：" + "\n".join(result.warnings)) if result.warnings else ""
            messagebox.showinfo(
                "连接成功",
                f"视口：{result.details.get('viewport')}\n格式：{result.details.get('capture_format')}\nDPI 比例：{result.details.get('dpi_scale')}{warning}",
                parent=self,
            )
        else:
            messagebox.showerror("连接失败", "\n".join(result.errors), parent=self)

    def _use_device(self) -> None:
        device = self._selected()
        backend_id = self.backend_map.get(self.backend_combo.get(), "")
        if not device:
            return
        try:
            self.service.use_device(backend_id, device)
        except Exception as exc:
            messagebox.showerror("设置失败", str(exc), parent=self)
            return
        messagebox.showinfo("已保存", "该平台和设备已设为启动设置。", parent=self)


class StaminaPage(BasePage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.account_map: dict[str, str] = {}
        self.header("体力恢复道具库存", "库存归属当前账号。任务只可按方案消耗已登记道具。")
        form = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        form.pack(fill="x")
        self.vars: dict[str, tk.StringVar] = {key: tk.StringVar() for key in ("account", "item_id", "name", "quantity", "effect", "expires")}
        form_row_one = tk.Frame(form, bg=COLORS["surface"])
        form_row_one.pack(fill="x", padx=6, pady=(7, 3))
        ttk.Label(form_row_one, text="账号", style="Card.TLabel").pack(side="left", padx=(4, 4))
        self.account_combo = ttk.Combobox(form_row_one, textvariable=self.vars["account"], state="readonly", width=20)
        self.account_combo.pack(side="left", padx=(0, 10))
        for key, label, width in [("item_id", "道具 ID", 12), ("name", "名称", 16), ("quantity", "数量", 6)]:
            ttk.Label(form_row_one, text=label, style="Card.TLabel").pack(side="left", padx=(4, 4))
            ttk.Entry(form_row_one, textvariable=self.vars[key], width=width).pack(side="left", padx=(0, 8))
        form_row_two = tk.Frame(form, bg=COLORS["surface"])
        form_row_two.pack(fill="x", padx=6, pady=(3, 7))
        for key, label, width in [("effect", "效果", 22), ("expires", "有效期 ISO（可选）", 24)]:
            ttk.Label(form_row_two, text=label, style="Card.TLabel").pack(side="left", padx=(4, 4))
            ttk.Entry(form_row_two, textvariable=self.vars[key], width=width).pack(side="left", padx=(0, 8), fill="x", expand=key == "effect")
        ttk.Button(form_row_two, text="写入／更新库存", style="Accent.TButton", command=self._save_item).pack(side="left", padx=(4, 0))
        self.tree = ttk.Treeview(self, columns=("id", "name", "quantity", "effect", "expires", "checked"), show="headings")
        for column, title, width in [("id", "道具 ID", 110), ("name", "名称", 150), ("quantity", "数量", 60), ("effect", "效果", 180), ("expires", "有效期", 130), ("checked", "最近核对", 150)]:
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width)
        self.tree.pack(fill="both", expand=True, pady=(14, 0))

    def refresh(self) -> None:
        accounts = self.service.accounts.list()
        self.account_map = {item["display_name"]: item["account_id"] for item in accounts}
        self.account_combo.configure(values=list(self.account_map))
        if not self.vars["account"].get() and self.account_map:
            self.vars["account"].set(next(iter(self.account_map)))
        self._reload()

    def _save_item(self) -> None:
        account_id = self.account_map.get(self.vars["account"].get())
        if not account_id:
            messagebox.showerror("保存失败", "请先创建账号。", parent=self)
            return
        try:
            expires_text = self.vars["expires"].get().strip()
            expires = datetime.fromisoformat(expires_text) if expires_text else None
            item = StaminaItemStock(
                account_id=account_id,
                item_id=self.vars["item_id"].get().strip(),
                display_name=self.vars["name"].get().strip(),
                quantity=int(self.vars["quantity"].get() or "0"),
                effect=self.vars["effect"].get().strip(),
                expires_at=expires,
            )
            if not item.item_id or not item.display_name:
                raise ValueError("道具 ID 和名称不能为空")
            if item.quantity < 0:
                raise ValueError("数量不能为负数")
            self.service.add_stamina_item(item)
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self)
            return
        self._reload()

    def _reload(self) -> None:
        self.tree.delete(*self.tree.get_children())
        account_id = self.account_map.get(self.vars["account"].get())
        if not account_id:
            return
        for item in self.service.stamina_inventory.list(account_id):
            self.tree.insert("", "end", values=(item.item_id, item.display_name, item.quantity, item.effect, item.expires_at.isoformat() if item.expires_at else "", item.last_checked_at.isoformat(timespec="minutes")))


class LibraryPage(BasePage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.pending_package = None
        self.header("技能与白色因子资料库", "目录按版本保存，导入必须先显示差异预览再确认；不依赖大模型。")
        top = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        top.pack(fill="x")
        ttk.Button(top, text="选择 JSON 目录包并预览", style="Accent.TButton", command=self._choose_package).pack(side="left", padx=12, pady=12)
        ttk.Button(top, text="确认导入", command=self._confirm_import).pack(side="left")
        self.version_combo = ttk.Combobox(top, state="readonly", width=26)
        self.version_combo.pack(side="left", padx=(18, 6))
        ttk.Button(top, text="回滚到此版本", command=self._rollback).pack(side="left", padx=4)
        self.state_label = ttk.Label(self, text="", style="Muted.TLabel")
        self.state_label.pack(anchor="w", pady=(12, 6))
        self.text = tk.Text(self, relief="flat", bg="white", font=("Consolas", 10), wrap="none")
        self.text.pack(fill="both", expand=True)

    def refresh(self) -> None:
        self.versions = self.service.catalog.versions()
        self.version_map = {f"{item['version']}（{'当前' if item['active'] else item['source']}）": item["version"] for item in self.versions}
        self.version_combo.configure(values=list(self.version_map))
        version = self.service.catalog.active_version()
        counts = self.service.catalog.counts()
        self.state_label.configure(text=f"当前版本：{version or '未导入'} · 分类计数：{json.dumps(counts, ensure_ascii=False)}")
        self.text.delete("1.0", "end")
        if version:
            rows = self.service.catalog.list_items()
            for row in rows[:500]:
                self.text.insert("end", f"{row['category']}\t{row['internal_id']}\t{row['canonical_name']}\n")
        else:
            self.text.insert("end", "尚未导入目录。目录包 JSON 格式见 docs/catalog-package-example.json\n")

    def _choose_package(self) -> None:
        path = filedialog.askopenfilename(title="选择目录数据包", filetypes=[("JSON", "*.json"), ("所有文件", "*.*")], parent=self)
        if not path:
            return
        try:
            package = load_catalog_package(path)
            diff = self.service.catalog.preview(package)
        except Exception as exc:
            messagebox.showerror("预览失败", str(exc), parent=self)
            return
        self.pending_package = package
        self.text.delete("1.0", "end")
        self.text.insert("end", json.dumps(diff.as_dict(), ensure_ascii=False, indent=2))
        self.text.insert("end", f"\n\n包版本：{package.version}\n来源：{package.source}\n项目数：{len(package.items)}\n内容哈希：{package.content_hash}\n")

    def _confirm_import(self) -> None:
        if not self.pending_package:
            messagebox.showinfo("未选择数据包", "请先选择并预览目录包。", parent=self)
            return
        try:
            diff = self.service.catalog.import_package(self.pending_package, confirm=True)
        except Exception as exc:
            messagebox.showerror("导入失败", str(exc), parent=self)
            return
        self.pending_package = None
        messagebox.showinfo("导入成功", f"版本 {diff.version} 已激活。", parent=self)
        self.refresh()

    def _rollback(self) -> None:
        version = self.version_map.get(self.version_combo.get())
        if not version:
            return
        try:
            self.service.catalog.rollback(version)
        except Exception as exc:
            messagebox.showerror("回滚失败", str(exc), parent=self)
            return
        self.refresh()


class RuntimePage(BasePage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.preview_image = None
        self.detected_display_mode = normalize_display_mode(self.service.settings().display_mode)
        self._preview_source_path: Path | None = None
        self._preview_fit_job: str | None = None
        self.header("运行状态", "任务启动后在此显示当前任务、游戏画面、最近结果与账号识别绑定。")
        self.current_card = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        self.current_card.pack(fill="x")
        self.current_title = tk.Label(self.current_card, text="当前无运行中的任务", bg=COLORS["surface"], fg=COLORS["text"], font=("Microsoft YaHei UI", 15, "bold"))
        self.current_title.pack(anchor="w", padx=20, pady=(16, 4))
        self.current_subtitle = tk.Label(self.current_card, text="可在“多轮任务”中保存并开始执行。", bg=COLORS["surface"], fg=COLORS["muted"], font=("Microsoft YaHei UI", 10))
        self.current_subtitle.pack(anchor="w", padx=20, pady=(0, 16))
        operation_bar = tk.Frame(self.current_card, bg=COLORS["surface"])
        operation_bar.pack(fill="x", padx=20, pady=(0, 14))
        self.operation_status = ttk.Label(operation_bar, text="当前无运行中的操作", style="Card.TLabel")
        self.operation_status.pack(side="left")
        self.operation_stop_button = ttk.Button(operation_bar, text="停止", style="Danger.TButton", command=self._stop_operation)
        self.operation_stop_button.pack(side="right")
        self.operation_resume_button = ttk.Button(operation_bar, text="继续", command=self._resume_operation)
        self.operation_resume_button.pack(side="right", padx=6)
        self.operation_pause_button = ttk.Button(operation_bar, text="暂停", command=self._pause_operation)
        self.operation_pause_button.pack(side="right")
        body = tk.Frame(self, bg=COLORS["background"])
        body.pack(fill="both", expand=True, pady=(14, 0))
        left = tk.Frame(body, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1, width=340)
        left.pack(side="left", fill="y", padx=(0, 14))
        left.pack_propagate(False)
        self.preview_panel = left
        ttk.Label(left, text="游戏实时画面", style="Section.TLabel").pack(anchor="w", padx=14, pady=(14, 8))
        self.preview_label = tk.Label(left, text="尚未刷新画面", bg="#1F1D1B", fg="#D7CEC5", height=1, width=1)
        self.preview_label.pack(fill="both", expand=True, padx=14)
        self.preview_label.bind("<Configure>", self._schedule_preview_fit, add="+")
        preview_bar = tk.Frame(left, bg=COLORS["surface"])
        preview_bar.pack(fill="x", padx=14, pady=12)
        ttk.Button(preview_bar, text="刷新游戏画面", style="Accent.TButton", command=self._refresh_screen).pack(side="left")
        self.screen_status = ttk.Label(preview_bar, text="", style="CardMuted.TLabel")
        self.screen_status.pack(side="left", padx=8)
        right = tk.Frame(body, bg=COLORS["background"])
        right.pack(side="left", fill="both", expand=True)
        task_card = tk.Frame(right, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        task_card.pack(fill="x")
        ttk.Label(task_card, text="当前任务与账号", style="Section.TLabel").pack(anchor="w", padx=16, pady=(14, 6))
        self.task_summary = tk.Label(task_card, text="", bg=COLORS["surface"], fg=COLORS["text"], justify="left", anchor="w", wraplength=420, font=("Microsoft YaHei UI", 10))
        self.task_summary.pack(fill="x", padx=16, pady=(0, 12))
        flow_card = tk.Frame(right, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        flow_card.pack(fill="x", pady=(12, 0))
        ttk.Label(flow_card, text="账号识别流程", style="Section.TLabel").pack(anchor="w", padx=16, pady=(14, 6))
        steps = "\n".join(f"{index + 1}. {step.description}" for index, step in enumerate(account_identification_steps()))
        ttk.Label(flow_card, text=steps, style="CardMuted.TLabel", justify="left", wraplength=420).pack(anchor="w", padx=16)
        form = tk.Frame(flow_card, bg=COLORS["surface"])
        form.pack(fill="x", padx=16, pady=12)
        self.trainer_id_var = tk.StringVar()
        self.trainer_name_var = tk.StringVar()
        ttk.Label(form, text="训练员 ID", style="Card.TLabel").grid(row=0, column=0, sticky="w", pady=5)
        ttk.Entry(form, textvariable=self.trainer_id_var, width=14).grid(row=0, column=1, padx=(8, 12), pady=5)
        ttk.Label(form, text="昵称", style="Card.TLabel").grid(row=0, column=2, sticky="w", pady=5)
        ttk.Entry(form, textvariable=self.trainer_name_var, width=18).grid(row=0, column=3, padx=(8, 0), pady=5)
        buttons = tk.Frame(flow_card, bg=COLORS["surface"])
        buttons.pack(fill="x", padx=16, pady=(0, 14))
        ttk.Button(buttons, text="打开资料页并识别", command=self._open_profile_and_read).pack(side="left")
        ttk.Button(buttons, text="匹配并绑定账号", style="Accent.TButton", command=self._bind_account).pack(side="left", padx=8)
        ttk.Button(buttons, text="查看诊断日志", command=lambda: self.app.show_page("logs")).pack(side="right")
        recent_card = tk.Frame(right, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        recent_card.pack(fill="both", expand=True, pady=(12, 0))
        ttk.Label(recent_card, text="最近一次任务", style="Section.TLabel").pack(anchor="w", padx=16, pady=(14, 6))
        self.recent_text = tk.Text(recent_card, relief="flat", bg=COLORS["surface"], fg=COLORS["text"], height=7, width=20, wrap="word", font=("Microsoft YaHei UI", 10))
        self.recent_text.pack(fill="both", expand=True, padx=16, pady=(0, 14))
        self.recent_text.configure(state="disabled")
        self._last_operation_state = ""
        self._refresh_operation_controls()
        self.after(500, self._poll_runtime_control)

    def refresh(self) -> None:
        task = self.service.active_task()
        snapshot = self.service.current_operation_snapshot()
        active_operation = snapshot if snapshot and snapshot.get("state") not in {"stopped", "completed", "failed"} else None
        current_account = self.service.current_account()
        if active_operation and active_operation.get("kind") == "scan":
            name = active_operation.get("name", "").removeprefix("scan:")
            labels = {"support_cards": "支援卡", "characters": "马娘卡", "hall_of_fame": "殿堂马娘"}
            self.current_title.configure(text=f"扫描任务 · {labels.get(name, name)}")
            state_text = {"running": "运行中", "paused": "已暂停", "stopping": "停止中"}.get(active_operation.get("state"), "")
            self.current_subtitle.configure(text=f"扫描状态：{state_text}。可在下方统一控制暂停、继续或停止。")
            self.task_summary.configure(text=f"当前操作：扫描 · {labels.get(name, name)}\n账号：{current_account['display_name'] if current_account else '尚未确定'}")
        elif task is None:
            self.current_title.configure(text="当前无运行中的任务")
            if current_account:
                self.current_subtitle.configure(text="账号扫描可独立运行，不依赖育成任务；登记后可直接用于编成和库存扫描。")
                self.task_summary.configure(text=f"当前账号：{current_account['display_name']} · ID {current_account.get('trainer_id') or '—'}\n尚未启动育成任务。")
            else:
                self.current_subtitle.configure(text="可直接刷新画面或登记账号，不需要先启动育成任务。")
                self.task_summary.configure(text="尚未登记账号，也尚未启动任务。")
        else:
            account = next((item for item in self.service.accounts.list() if item["account_id"] == task.account_id), None)
            title = f"任务 · {task.task_id[-6:]} · " + ("已绑定账号" if account else "等待识别账号")
            self.current_title.configure(text=title)
            if active_operation and active_operation.get("kind") == "task":
                state_text = {"running": "运行中", "paused": "已暂停", "stopping": "停止中"}.get(active_operation.get("state"), "")
                self.current_subtitle.configure(text=f"育成任务状态：{state_text}。可在下方统一控制暂停、继续或停止。")
            else:
                self.current_subtitle.configure(text="任务已进入运行准备阶段；可扫描当前账号并绑定到任务。")
            shown = account or current_account
            account_line = f"账号：{shown['display_name']} · ID {shown.get('trainer_id') or '—'}" if shown else "账号：待通过训练员 ID 与昵称识别"
            if account is None and current_account:
                account_line += "（已登记为当前账号）"
            mode = display_mode_label(task.execution_target.display_mode or self.service.settings().display_mode)
            self.task_summary.configure(
                text=f"平台：{task.execution_target.backend_id or self.service.settings().startup_backend_id} · {mode}\n"
                f"{account_line}\n最大轮数：{task.max_rounds} · 单场闹钟上限：{task.max_alarm_per_run}"
            )
        latest = self.service.runs.latest()
        self.recent_text.configure(state="normal")
        self.recent_text.delete("1.0", "end")
        if latest:
            self.recent_text.insert("end", f"任务：{latest['task_id']} · 第 {latest['round_number']} 轮 · 状态：{latest['status']}\n创建：{latest['created_at']}\n")
        else:
            self.recent_text.insert("end", "暂无已完成或待恢复的运行记录。\n")
        self.recent_text.configure(state="disabled")
        self._refresh_operation_controls(snapshot)

    def _refresh_operation_controls(self, snapshot: dict | None = None) -> None:
        snapshot = snapshot if snapshot is not None else self.service.current_operation_snapshot()
        self._last_operation_state = snapshot.get("state", "") if snapshot else ""
        active = bool(snapshot and snapshot.get("state") not in {"stopped", "completed", "failed"})
        state = snapshot.get("state", "") if snapshot else ""
        kind_label = {"scan": "扫描", "task": "育成"}.get(snapshot.get("kind", ""), "操作") if snapshot else ""
        state_label = {
            "running": "运行中",
            "paused": "已暂停",
            "stopping": "停止中",
            "stopped": "已停止",
            "completed": "已完成",
            "failed": "失败",
        }.get(state, "")
        if active:
            elapsed = float(snapshot.get("elapsed_seconds", 0) or 0)
            paused = float(snapshot.get("paused_seconds", 0) or 0)
            suffix = f" · 已运行 {elapsed:.1f}s" + (f" · 暂停 {paused:.1f}s" if paused > 0 else "")
            self.operation_status.configure(text=f"当前{kind_label}：{state_label}{suffix}")
        elif snapshot:
            self.operation_status.configure(text=f"最近{kind_label}：{state_label}")
        else:
            self.operation_status.configure(text="当前无运行中的操作")
        self.operation_pause_button.configure(state="normal" if active and state == "running" else "disabled")
        self.operation_resume_button.configure(state="normal" if active and state == "paused" else "disabled")
        self.operation_stop_button.configure(state="normal" if active and state in {"running", "paused"} else "disabled")

    def _poll_runtime_control(self) -> None:
        try:
            snapshot = self.service.current_operation_snapshot()
            state_key = (
                (snapshot.get("name"), snapshot.get("state"), snapshot.get("reason"), snapshot.get("updated_at"))
                if snapshot
                else None
            )
            if state_key != getattr(self, "_last_operation_payload", ""):
                self._last_operation_payload = state_key
                self.refresh()
            else:
                self._refresh_operation_controls(snapshot)
        except Exception:
            pass
        self.after(500, self._poll_runtime_control)

    def _pause_operation(self) -> None:
        try:
            self.service.pause_current_operation()
        except Exception as exc:
            messagebox.showwarning("无法暂停", str(exc), parent=self)
        self._refresh_operation_controls()

    def _resume_operation(self) -> None:
        try:
            self.service.resume_current_operation()
        except Exception as exc:
            messagebox.showwarning("无法继续", str(exc), parent=self)
        self._refresh_operation_controls()

    def _stop_operation(self) -> None:
        try:
            self.service.stop_current_operation()
        except Exception as exc:
            messagebox.showwarning("无法停止", str(exc), parent=self)
        self._refresh_operation_controls()
        self.after(300, self.refresh)

    def _refresh_screen(self) -> None:
        try:
            backend, _device = self.service.connect_startup_backend()
            captured = backend.capture_game_viewport()
            path = self.service.paths.screenshots_dir / "runtime-latest.png"
            save_bgra_png(path, captured)
            detected_mode = viewport_display_mode(captured.width, captured.height)
            self.detected_display_mode = detected_mode
            self._preview_source_path = path
            self.preview_panel.configure(width=360 if detected_mode == "landscape" else 260)
            self.update_idletasks()
            self._render_preview_image()
            mode_text = "横屏" if detected_mode == "landscape" else "竖屏"
            self.screen_status.configure(text=f"{mode_text} · {captured.width}×{captured.height}")
            self.service.event_log.write(
                "runtime.capture",
                "已刷新游戏画面",
                width=captured.width,
                height=captured.height,
                detected_display_mode=detected_mode,
            )
        except Exception as exc:
            self.screen_status.configure(text="画面刷新失败")
            messagebox.showerror("刷新画面失败", str(exc), parent=self)

    def _schedule_preview_fit(self, _event=None) -> None:
        if self._preview_source_path is None:
            return
        if self._preview_fit_job is not None:
            try:
                self.after_cancel(self._preview_fit_job)
            except tk.TclError:
                pass
        self._preview_fit_job = self.after(120, self._run_preview_fit)

    def _run_preview_fit(self) -> None:
        self._preview_fit_job = None
        self._render_preview_image()

    def _render_preview_image(self) -> None:
        source = self._preview_source_path
        if source is None or not source.is_file():
            return
        if self._preview_fit_job is not None:
            try:
                self.after_cancel(self._preview_fit_job)
            except tk.TclError:
                pass
            self._preview_fit_job = None
        available_w = self.preview_label.winfo_width() - 4
        available_h = self.preview_label.winfo_height() - 4
        if available_w <= 4 or available_h <= 4:
            available_w = 320 if self.detected_display_mode == "landscape" else 220
            available_h = 320
        try:
            from PIL import Image

            preview_path = self.service.paths.cache_dir / "runtime-preview.png"
            with Image.open(source) as image:
                preview = image.convert("RGB")
                preview.thumbnail((available_w, available_h), Image.Resampling.LANCZOS)
                preview.save(preview_path, format="PNG", optimize=True)
            self.preview_image = tk.PhotoImage(master=self, file=str(preview_path))
            self.preview_label.configure(image=self.preview_image, text="")
        except Exception:
            return

    def _open_profile_and_read(self) -> None:
        try:
            captured = self.service.open_profile_and_read()
        except Exception as exc:
            self.service.event_log.write("account_identification.failed", "账号资料页识别失败", error=str(exc))
            messagebox.showerror("资料页识别失败", str(exc), parent=self)
            return
        read = captured.read
        self.service.event_log.write(
            "account_identification.result",
            "账号资料页 OCR 完成",
            page=read.page,
            trainer_id=read.trainer_id,
            has_nickname=bool(read.trainer_name),
            clicked_profile_button=captured.clicked_profile_button,
            used_llm=read.used_llm,
            source=read.source,
            errors=read.errors,
        )
        if read.page == "profile" and read.trainer_id:
            self.trainer_id_var.set(read.trainer_id)
            self.trainer_name_var.set(read.trainer_name)
            notes = []
            if read.trainer_name:
                notes.append(f"识别昵称：{read.trainer_name}")
            else:
                notes.append("昵称未可靠识别，请人工补充")
            if captured.clicked_profile_button:
                notes.append("已根据菜单页识别结果点击“プロフィール/トレーナー名刺”")
            messagebox.showinfo(
                "资料页识别完成",
                f"训练员 ID：{read.trainer_id}\n" + "\n".join(notes) + "\n\n请核对字段后点击“匹配并绑定账号”。",
                parent=self,
            )
            return
        detail = "\n".join(f"· {item}" for item in read.errors) or "未发现可识别的训练员 ID 与プロフィール标题。"
        if read.page == "menu":
            detail = "已识别到菜单页，但点击资料入口后未进入或未识别到プロフィール页面。\n" + detail
        elif read.page == "unknown":
            detail = "当前页面不是已标定的菜单页或资料页，程序未执行点击。请先返回首页并打开右侧メニュー。\n" + detail
        messagebox.showwarning("尚未识别资料页", detail, parent=self)

    def _bind_account(self) -> None:
        task = self.service.active_task()
        trainer_id = self.trainer_id_var.get().strip()
        trainer_name = self.trainer_name_var.get().strip()
        try:
            if task is not None:
                result, _task = self.service.identify_and_bind_task(task.task_id, trainer_id, trainer_name)
            else:
                result = self.service.identify_and_register_account(trainer_id, trainer_name)
            if result.requires_confirmation:
                if not messagebox.askyesno("昵称不一致", f"{result.message}\n是否按新的昵称继续绑定？", parent=self):
                    return
                if task is not None:
                    result, _task = self.service.identify_and_bind_task(task.task_id, trainer_id, trainer_name, confirm_mismatch=True)
                else:
                    result = self.service.identify_and_register_account(trainer_id, trainer_name, confirm_mismatch=True)
        except Exception as exc:
            messagebox.showerror("账号绑定失败", str(exc), parent=self)
            return
        if result.status in {"matched", "created"}:
            target = "已绑定当前任务" if task is not None else "已登记为当前账号，可在编成方案中扫描库存"
            messagebox.showinfo("账号已确定", f"账号：{result.display_name}\n训练员 ID：{result.trainer_id}\n结果：{result.message}\n{target}", parent=self)
            self.refresh()
        else:
            messagebox.showwarning("账号未确定", result.message, parent=self)


class UsagePage(BasePage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("用量", "统计本机视觉大模型调用的请求次数与 token 消耗。")
        toolbar = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        toolbar.pack(fill="x")
        ttk.Button(toolbar, text="刷新用量", style="Accent.TButton", command=self.refresh).pack(side="left", padx=12, pady=10)
        ttk.Label(toolbar, text="API Key 与请求内容不会显示在用量页面", style="CardMuted.TLabel").pack(side="left", padx=10)
        summary = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        summary.pack(fill="x", pady=(12, 10))
        ttk.Label(summary, text="模型用量", style="Section.TLabel").pack(anchor="w", padx=18, pady=(14, 8))
        self.today_label = ttk.Label(summary, text="", style="Card.TLabel", font=("Microsoft YaHei UI", 11))
        self.today_label.pack(anchor="w", padx=18, pady=3)
        self.month_label = ttk.Label(summary, text="", style="Card.TLabel", font=("Microsoft YaHei UI", 11))
        self.month_label.pack(anchor="w", padx=18, pady=(3, 14))
        ttk.Label(self, text="本月按模型", style="Section.TLabel").pack(anchor="w", pady=(4, 4))
        self.model_tree = self._usage_tree([("provider", "服务商", 130), ("model", "模型", 210), ("calls", "次数", 80), ("tokens", "Token", 120)], height=5)
        ttk.Label(self, text="最近调用", style="Section.TLabel").pack(anchor="w", pady=(10, 4))
        self.recent_tree = self._usage_tree(
            [("time", "时间", 160), ("purpose", "用途", 140), ("model", "模型", 180), ("prompt", "输入", 90), ("completion", "输出", 90), ("total", "合计", 100)],
            height=12,
        )

    def _usage_tree(self, columns: list[tuple[str, str, int]], height: int) -> ttk.Treeview:
        tree = ttk.Treeview(self, columns=[item[0] for item in columns], show="headings", height=height)
        for key, label, width in columns:
            tree.heading(key, text=label)
            tree.column(key, width=width)
        tree.pack(fill="x")
        return tree

    def refresh(self) -> None:
        summary = self.service.llm_usage.summary()
        today = summary["today"]
        month = summary["month"]
        self.today_label.configure(
            text="今天：" + (f"{today['calls']} 次调用 · {today['tokens']:,} token" if today["calls"] else "没有调用模型")
        )
        self.month_label.configure(
            text="本月：" + (f"{month['calls']} 次调用 · {month['tokens']:,} token" if month["calls"] else "没有调用模型")
        )
        self.model_tree.delete(*self.model_tree.get_children())
        for row in summary["by_model"]:
            self.model_tree.insert("", "end", values=(row["provider"], row["model"], row["calls"], f"{row['tokens']:,}"))
        self.recent_tree.delete(*self.recent_tree.get_children())
        for row in summary["recent"]:
            self.recent_tree.insert(
                "",
                "end",
                values=(
                    row["timestamp"].replace("T", " ")[:19],
                    row["purpose"],
                    row["model"],
                    row["prompt_tokens"],
                    row["completion_tokens"],
                    row["total_tokens"],
                ),
            )


class StoragePage(BasePage):
    COLORS = {
        "screenshots": "#E46B4A",
        "logs": "#D9A21B",
        "cache": "#3E73C9",
        "reports": "#D64B82",
        "exports": "#2D9B6D",
        "database": "#C9B8A8",
    }

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("存储空间", "查看本机数据占用并按类别安全清理；账号数据库不会在此处删除。")
        top = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        top.pack(fill="x")
        self.total_label = ttk.Label(top, text="一共占了 0 B", style="Section.TLabel")
        self.total_label.pack(anchor="w", padx=18, pady=(14, 3))
        self.path_label = ttk.Label(top, text="", style="CardMuted.TLabel")
        self.path_label.pack(anchor="w", padx=18, pady=(0, 10))
        self.bar_canvas = tk.Canvas(top, height=14, bg=COLORS["surface"], highlightthickness=0)
        self.bar_canvas.pack(fill="x", padx=18, pady=(0, 8))
        self.bar_canvas.bind("<Configure>", lambda _e: self._draw_bar())
        ttk.Button(top, text="刷新", command=self.refresh).pack(anchor="e", padx=18, pady=(0, 12))
        self.rows_frame = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        self.rows_frame.pack(fill="both", expand=True, pady=(12, 0))
        self.size_labels: dict[str, ttk.Label] = {}
        self.stats: dict[str, int] = {}
        definitions = [
            ("screenshots", "对局截图", "可清理；用于刷新画面和失败回顾"),
            ("logs", "运行日志", "可清理；包含设备、识别和任务事件"),
            ("cache", "缓存", "可清理；下次使用时自动重建"),
            ("reports", "报告", "可清理；保存每轮结果与诊断摘要"),
            ("exports", "导出", "可清理；用户主动导出的资料"),
            ("database", "资料库和设置", "不删除；包含账号、任务、库存、目录和用量"),
        ]
        for key, title, note in definitions:
            row = tk.Frame(self.rows_frame, bg=COLORS["surface"])
            row.pack(fill="x", padx=16, pady=8)
            tk.Label(row, text="●", bg=COLORS["surface"], fg=self.COLORS[key], font=("Microsoft YaHei UI", 13, "bold")).pack(side="left", padx=(0, 8))
            text_frame = tk.Frame(row, bg=COLORS["surface"])
            text_frame.pack(side="left", fill="x", expand=True)
            ttk.Label(text_frame, text=title, style="Card.TLabel", font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w")
            ttk.Label(text_frame, text=note, style="CardMuted.TLabel").pack(anchor="w")
            size_label = ttk.Label(row, text="0 B", style="Card.TLabel", width=12, anchor="e")
            size_label.pack(side="left", padx=10)
            self.size_labels[key] = size_label
            if key != "database":
                ttk.Button(row, text="清理", command=lambda value=key: self._clear_category(value)).pack(side="left")

    @staticmethod
    def _format_size(value: int) -> str:
        size = float(value)
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024 or unit == "GB":
                return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} GB"

    @staticmethod
    def _directory_size(path: Path) -> int:
        if not path.exists():
            return 0
        return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())

    def refresh(self) -> None:
        paths = self.service.paths
        database_size = sum(
            file.stat().st_size
            for file in (paths.database_file, Path(str(paths.database_file) + "-wal"), Path(str(paths.database_file) + "-shm"))
            if file.is_file()
        )
        self.stats = {
            "screenshots": self._directory_size(paths.screenshots_dir),
            "logs": self._directory_size(paths.logs_dir),
            "cache": self._directory_size(paths.cache_dir),
            "reports": self._directory_size(paths.reports_dir),
            "exports": self._directory_size(paths.exports_dir),
            "database": database_size,
        }
        total = sum(self.stats.values())
        self.total_label.configure(text=f"一共占了 {self._format_size(total)}")
        self.path_label.configure(text=f"放在 {paths.root}")
        for key, value in self.stats.items():
            self.size_labels[key].configure(text=self._format_size(value))
        self._draw_bar()

    def _draw_bar(self) -> None:
        self.bar_canvas.delete("all")
        width = max(10, self.bar_canvas.winfo_width())
        total = sum(self.stats.values())
        x = 0.0
        if total <= 0:
            self.bar_canvas.create_rectangle(0, 2, width, 12, fill="#EEE4D9", outline="")
            return
        for key, value in self.stats.items():
            if value <= 0:
                continue
            segment = max(1.0, width * value / total)
            self.bar_canvas.create_rectangle(x, 2, min(width, x + segment), 12, fill=self.COLORS[key], outline="")
            x += segment

    def _clear_category(self, key: str) -> None:
        mapping = {
            "screenshots": self.service.paths.screenshots_dir,
            "logs": self.service.paths.logs_dir,
            "cache": self.service.paths.cache_dir,
            "reports": self.service.paths.reports_dir,
            "exports": self.service.paths.exports_dir,
        }
        target = mapping[key].resolve()
        root = self.service.paths.root.resolve()
        if target == root or root not in target.parents:
            messagebox.showerror("拒绝清理", f"目标不在数据目录内：{target}", parent=self)
            return
        if not messagebox.askyesno("清理数据", f"确定清理“{key}”目录中的全部文件吗？", parent=self):
            return
        target.mkdir(parents=True, exist_ok=True)
        for child in list(target.iterdir()):
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
        self.service.event_log.write("storage.cleared", "已清理存储类别", category=key, path=str(target))
        self.refresh()


class LogPage(BasePage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("运行与诊断", "查看后端状态、数据目录和最近事件；准备截图后可在这里接入识别回放。")
        buttons = tk.Frame(self, bg=COLORS["background"])
        buttons.pack(fill="x", pady=(0, 10))
        ttk.Button(buttons, text="刷新", style="Accent.TButton", command=self.refresh).pack(side="left")
        ttk.Button(buttons, text="打开数据目录", command=self._open_data_dir).pack(side="left", padx=8)
        ttk.Button(buttons, text="恢复运行时升级", command=self._recover_runtime).pack(side="left")
        ttk.Button(buttons, text="导出诊断包", command=self._export_diagnostics).pack(side="left", padx=8)
        ttk.Button(buttons, text="离线页面回放", command=self._replay_pages).pack(side="left")
        ttk.Button(buttons, text="离线详情识别", command=self._replay_support_details).pack(side="left", padx=8)
        self.text = tk.Text(self, relief="flat", bg="white", font=("Consolas", 10), wrap="word")
        self.text.pack(fill="both", expand=True)

    def refresh(self) -> None:
        dashboard = self.service.dashboard()
        lines = ["== 总览 ==", json.dumps(dashboard, ensure_ascii=False, indent=2), "", "== 设备后端 =="]
        for item in self.service.list_backends():
            lines.append(f"{item['backend_id']:<28} {item['backend_status']:<10} {item['display_name']} · {item['transport_summary']}")
        lines.extend(["", "== 最近事件 =="])
        for event in self.service.event_log.tail(120):
            lines.append(f"{event.get('timestamp', '')} [{event.get('kind', '')}] {event.get('message', '')} {json.dumps(event.get('details', {}), ensure_ascii=False)}")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", "\n".join(lines))

    def _open_data_dir(self) -> None:
        try:
            os.startfile(self.service.paths.root)  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror("打开失败", str(exc), parent=self)

    def _recover_runtime(self) -> None:
        from uma_assistant.runtime.upgrade import RuntimeManager

        result = RuntimeManager(self.service.paths.runtime_dir).recover()
        self.service.event_log.write("runtime.recovery", "已执行运行时中断恢复", result=result)
        messagebox.showinfo("恢复完成", f"运行时状态：{result}", parent=self)
        self.refresh()

    def _export_diagnostics(self) -> None:
        try:
            path = self.service.export_diagnostic_bundle()
        except Exception as exc:
            messagebox.showerror("导出诊断包失败", str(exc), parent=self)
            return
        messagebox.showinfo("诊断包已导出", f"已生成脱敏诊断包：\n{path}", parent=self)
        self.refresh()

    def _replay_pages(self) -> None:
        directory = filedialog.askdirectory(title="选择离线回放截图目录", parent=self)
        if not directory:
            return
        try:
            report, output = self.service.replay_page_directory(directory)
        except Exception as exc:
            messagebox.showerror("离线页面回放失败", str(exc), parent=self)
            return
        counts = "，".join(f"{key} {value}" for key, value in report.get("counts", {}).items()) or "无"
        messagebox.showinfo(
            "离线页面回放完成",
            f"处理 {len(report.get('frames', []))} 张截图\n页面统计：{counts}\n报告：{output}",
            parent=self,
        )
        self.refresh()

    def _replay_support_details(self) -> None:
        directory = filedialog.askdirectory(title="选择支援卡详情截图或诊断包解压目录", parent=self)
        if not directory:
            return
        if not messagebox.askyesno(
            "离线详情识别",
            "将调用当前配置的视觉模型重新识别目录中的截图，不连接或点击游戏。是否继续？",
            parent=self,
        ):
            return
        try:
            report, output = self.service.replay_support_detail_directory(directory)
        except Exception as exc:
            messagebox.showerror("离线详情识别失败", str(exc), parent=self)
            return
        messagebox.showinfo(
            "离线详情识别完成",
            f"处理 {report.get('frames', 0)} 张截图\n成功 {report.get('parsed', 0)} 条，失败 {report.get('failed', 0)} 条\n报告：{output}",
            parent=self,
        )
        self.refresh()


class SettingsPage(BasePage):
    PROVIDERS = [
        ("DeepSeek", "deepseek", "https://api.deepseek.com"),
        ("Kimi", "kimi", "https://api.moonshot.cn/v1"),
        ("智谱 GLM", "zhipu", "https://open.bigmodel.cn/api/paas/v4"),
        ("OpenAI", "openai", "https://api.openai.com/v1"),
        ("OpenRouter", "openrouter", "https://openrouter.ai/api/v1"),
        ("自定义（OpenAI 兼容）", "openai_compatible", ""),
    ]
    DISPLAY_MODE_CHOICES = [
        (display_mode_label("landscape"), "landscape"),
        (display_mode_label("portrait"), "portrait"),
    ]

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("设置", "参考初星助手分为常规与运行、AI 模型、游戏与账号、运行环境。")
        self.vars = {
            key: tk.StringVar()
            for key in (
                "backend", "device", "interval", "wait", "shots", "logs",
                "llm_base_url", "llm_model", "llm_api_key_env", "llm_timeout", "api_key_input",
                "scan_parse_attempts", "scan_page_retries", "scan_consecutive_failures",
                "scan_navigation_probes", "scan_navigation_retries", "scan_wait_seconds",
                "scan_max_tokens", "display_mode",
            )
        }
        self.auto_reconnect = tk.BooleanVar(value=True)
        self.auto_add_completed_hall = tk.BooleanVar(value=False)
        self.llm_scan_enabled = tk.BooleanVar(value=False)
        self.llm_use_library_scan = tk.BooleanVar(value=True)
        self.llm_use_account_identify = tk.BooleanVar(value=True)
        self.llm_use_error_analysis = tk.BooleanVar(value=False)
        self.provider_id = "openai_compatible"
        self.provider_buttons: dict[str, tk.Button] = {}
        self.backend_lookup: dict[str, dict] = {}
        self.backend_map: dict[str, str] = {}
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, pady=(0, 10))
        self.tab_general = tk.Frame(self.notebook, bg=COLORS["background"])
        self.tab_ai = tk.Frame(self.notebook, bg=COLORS["background"])
        self.tab_game = tk.Frame(self.notebook, bg=COLORS["background"])
        self.tab_runtime = tk.Frame(self.notebook, bg=COLORS["background"])
        self.notebook.add(self.tab_general, text="常规与运行")
        self.notebook.add(self.tab_ai, text="AI 模型")
        self.notebook.add(self.tab_game, text="游戏与账号")
        self.notebook.add(self.tab_runtime, text="运行环境")
        self._build_general_tab()
        self._build_ai_tab()
        self._build_game_tab()
        self._build_runtime_tab()
        self.status = ttk.Label(self, text="", style="Muted.TLabel")
        self.status.pack(anchor="w")

    @staticmethod
    def _card(parent) -> tk.Frame:
        card = tk.Frame(parent, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        card.pack(fill="x")
        return card

    def _build_general_tab(self) -> None:
        card = self._card(self.tab_general)
        ttk.Label(card, text="运行与保留策略", style="Section.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", padx=18, pady=(16, 8))
        for row, (label, key) in enumerate([("重连间隔（秒）", "interval"), ("单次最长等待（秒）", "wait"), ("截图保留天数", "shots"), ("日志保留天数", "logs")], start=1):
            ttk.Label(card, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w", padx=18, pady=7)
            ttk.Entry(card, textvariable=self.vars[key], width=34).grid(row=row, column=1, sticky="w", padx=18, pady=7)
        ttk.Checkbutton(
            card,
            text="自动将育成任务完成的种马扫描后加入当前账户殿堂马娘库",
            variable=self.auto_add_completed_hall,
        ).grid(row=5, column=0, columnspan=2, sticky="w", padx=18, pady=(6, 8))
        ttk.Label(card, text="保留策略用于后续自动清理；当前可在存储空间页手动清理分类目录。", style="CardMuted.TLabel").grid(row=6, column=0, columnspan=2, sticky="w", padx=18, pady=(4, 12))
        ttk.Button(card, text="保存常规设置", style="Accent.TButton", command=lambda: self._save_settings("general")).grid(row=7, column=1, sticky="w", padx=18, pady=(0, 16))

    def _build_ai_tab(self) -> None:
        card = self._card(self.tab_ai)
        card.pack_configure(fill="both", expand=True)
        ttk.Label(card, text="AI 模型", style="Section.TLabel").pack(anchor="w", padx=18, pady=(16, 4))
        ttk.Label(card, text="用于资料库扫描和低置信度页面解析；所选模型必须支持图像输入。", style="CardMuted.TLabel").pack(anchor="w", padx=18, pady=(0, 12))
        ttk.Label(card, text="服务商", style="Card.TLabel").pack(anchor="w", padx=18, pady=(0, 5))
        provider_row = tk.Frame(card, bg=COLORS["surface"])
        provider_row.pack(fill="x", padx=18, pady=(0, 12))
        for label, provider_id, _base_url in self.PROVIDERS:
            button = tk.Button(provider_row, text=label, relief="flat", padx=12, pady=6, bg="#F4EAE0", fg=COLORS["text"], activebackground=COLORS["surface_alt"], command=lambda value=provider_id: self._select_provider(value))
            button.pack(side="left", padx=(0, 7))
            self.provider_buttons[provider_id] = button
        ttk.Label(card, text="模型", style="Card.TLabel").pack(anchor="w", padx=18, pady=(0, 5))
        model_row = tk.Frame(card, bg=COLORS["surface"])
        model_row.pack(fill="x", padx=18, pady=(0, 12))
        ttk.Entry(model_row, textvariable=self.vars["llm_model"], width=54).pack(side="left", fill="x", expand=True)
        ttk.Button(model_row, text="获取列表", command=self._fetch_model_list).pack(side="left", padx=(8, 0))
        ttk.Label(card, text="API Key", style="Card.TLabel").pack(anchor="w", padx=18, pady=(0, 5))
        key_row = tk.Frame(card, bg=COLORS["surface"])
        key_row.pack(fill="x", padx=18, pady=(0, 5))
        ttk.Entry(key_row, textvariable=self.vars["api_key_input"], show="●", width=54).pack(side="left", fill="x", expand=True)
        self.key_state_label = ttk.Label(card, text="未保存", style="CardMuted.TLabel")
        self.key_state_label.pack(anchor="w", padx=18, pady=(0, 8))
        ttk.Label(card, text="API Key 使用 Windows DPAPI 仅保存在本机，不写入日志或上传服务器；留空保存时保留原 Key。", style="CardMuted.TLabel", wraplength=850, justify="left").pack(anchor="w", padx=18, pady=(0, 10))
        base_row = tk.Frame(card, bg=COLORS["surface"])
        base_row.pack(fill="x", padx=18, pady=5)
        ttk.Label(base_row, text="兼容地址", style="Card.TLabel", width=14).pack(side="left")
        ttk.Entry(base_row, textvariable=self.vars["llm_base_url"], width=58).pack(side="left", fill="x", expand=True)
        env_row = tk.Frame(card, bg=COLORS["surface"])
        env_row.pack(fill="x", padx=18, pady=5)
        ttk.Label(env_row, text="备用环境变量", style="Card.TLabel", width=14).pack(side="left")
        ttk.Entry(env_row, textvariable=self.vars["llm_api_key_env"], width=30).pack(side="left")
        ttk.Label(env_row, text="超时秒数", style="Card.TLabel").pack(side="left", padx=(18, 8))
        ttk.Entry(env_row, textvariable=self.vars["llm_timeout"], width=8).pack(side="left")
        ttk.Label(card, text="AI 用在", style="Section.TLabel").pack(anchor="w", padx=18, pady=(14, 6))
        checks = [
            ("启用视觉大模型辅助扫描", self.llm_scan_enabled),
            ("资料库与库存扫描", self.llm_use_library_scan),
            ("账号资料页识别", self.llm_use_account_identify),
            ("出错分析附截图（预留）", self.llm_use_error_analysis),
        ]
        for text, variable in checks:
            ttk.Checkbutton(card, text=text, variable=variable).pack(anchor="w", padx=18, pady=3)
        ttk.Label(card, text="扫描稳定性", style="Section.TLabel").pack(anchor="w", padx=18, pady=(12, 4))
        stability = tk.Frame(card, bg=COLORS["surface"])
        stability.pack(fill="x", padx=18, pady=(0, 6))
        stability_fields = [
            ("单卡解析重试", "scan_parse_attempts"),
            ("页面点击重试", "scan_page_retries"),
            ("连续失败停止", "scan_consecutive_failures"),
            ("页面识别探测", "scan_navigation_probes"),
            ("导航点击重试", "scan_navigation_retries"),
            ("扫描等待秒", "scan_wait_seconds"),
            ("最大输出 tokens", "scan_max_tokens"),
        ]
        for index, (label, key) in enumerate(stability_fields):
            column = (index % 3) * 2
            row = index // 3
            ttk.Label(stability, text=label, style="Card.TLabel").grid(row=row, column=column, sticky="w", pady=4)
            ttk.Entry(stability, textvariable=self.vars[key], width=7).grid(
                row=row, column=column + 1, sticky="w", padx=(6, 18), pady=4
            )
        actions = tk.Frame(card, bg=COLORS["surface"])
        actions.pack(fill="x", padx=18, pady=(14, 18))
        ttk.Button(actions, text="保存 AI 设置", style="Accent.TButton", command=lambda: self._save_settings("ai")).pack(side="left")
        ttk.Button(actions, text="测试连接", command=self._test_llm_connection).pack(side="left", padx=8)
        ttk.Button(actions, text="清除 API Key", style="Danger.TButton", command=self._clear_api_key).pack(side="left")

    def _build_game_tab(self) -> None:
        card = self._card(self.tab_game)
        ttk.Label(card, text="启动沿用平台与设备", style="Section.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", padx=18, pady=(16, 8))
        ttk.Label(card, text="育成平台", style="Card.TLabel").grid(row=1, column=0, sticky="w", padx=18, pady=7)
        self.backend_combo = ttk.Combobox(card, textvariable=self.vars["backend"], state="readonly", width=46)
        self.backend_combo.grid(row=1, column=1, sticky="w", padx=18, pady=7)
        self.backend_combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh_devices())
        ttk.Label(card, text="启动设备", style="Card.TLabel").grid(row=2, column=0, sticky="w", padx=18, pady=7)
        self.device_combo = ttk.Combobox(card, textvariable=self.vars["device"], state="readonly", width=46)
        self.device_combo.grid(row=2, column=1, sticky="w", padx=18, pady=7)
        ttk.Label(card, text="游戏画面模式", style="Card.TLabel").grid(row=3, column=0, sticky="w", padx=18, pady=7)
        self.display_mode_combo = ttk.Combobox(card, textvariable=self.vars["display_mode"], state="readonly", width=46)
        self.display_mode_combo.configure(values=[label for label, _value in self.DISPLAY_MODE_CHOICES])
        self.display_mode_combo.grid(row=3, column=1, sticky="w", padx=18, pady=7)
        ttk.Checkbutton(card, text="断线后自动重连", variable=self.auto_reconnect).grid(row=4, column=1, sticky="w", padx=18, pady=8)
        ttk.Label(
            card,
            text="横屏使用右侧常驻菜单布局（当前已标定）；竖屏使用标准竖屏布局，必须提供独立竖屏 UI 素材包，否则自动操作会安全暂停。",
            style="CardMuted.TLabel",
            wraplength=720,
        ).grid(row=5, column=0, columnspan=2, sticky="w", padx=18, pady=(4, 10))
        actions = tk.Frame(card, bg=COLORS["surface"])
        actions.grid(row=6, column=1, sticky="w", padx=18, pady=(0, 16))
        ttk.Button(actions, text="保存游戏设置", style="Accent.TButton", command=lambda: self._save_settings("game")).pack(side="left")
        ttk.Button(actions, text="检测连接", command=self._test_game_connection).pack(side="left", padx=8)
        ttk.Button(actions, text="打开设备连接页", command=lambda: self.app.show_page("devices")).pack(side="left")

    def _build_runtime_tab(self) -> None:
        card = self._card(self.tab_runtime)
        ttk.Label(card, text="版本与更新", style="Section.TLabel").pack(anchor="w", padx=18, pady=(16, 8))
        self.runtime_lines = tk.Label(card, text="", bg=COLORS["surface"], fg=COLORS["text"], justify="left", anchor="w", font=("Microsoft YaHei UI", 10))
        self.runtime_lines.pack(fill="x", padx=18, pady=(0, 12))
        ttk.Button(card, text="刷新运行环境", command=self._refresh_runtime_info).pack(anchor="w", padx=18, pady=4)
        ttk.Button(card, text="打开数据目录", command=self._open_data_dir).pack(anchor="w", padx=18, pady=4)
        ttk.Button(card, text="恢复运行时升级", command=self._recover_runtime).pack(anchor="w", padx=18, pady=(4, 18))

    def _select_provider(self, provider_id: str) -> None:
        self.provider_id = provider_id
        for key, (label, value, base_url) in zip(self.provider_buttons, self.PROVIDERS):
            button = self.provider_buttons[key]
            selected = key == provider_id
            button.configure(bg=COLORS["accent"] if selected else "#F4EAE0", fg="white" if selected else COLORS["text"])
            if selected and base_url:
                self.vars["llm_base_url"].set(base_url)

    def refresh(self) -> None:
        backends = self.service.list_backends()
        self.backend_lookup = {item["backend_id"]: item for item in backends}
        self.backend_map = {
            ("[可用] " if item["backend_status"] == "available" else "[接口待接入] ") + item["display_name"]: item["backend_id"]
            for item in backends
        }
        self.backend_combo.configure(values=list(self.backend_map))
        settings = self.service.settings()
        self.vars["backend"].set(next((text for text, value in self.backend_map.items() if value == settings.startup_backend_id), ""))
        self.vars["interval"].set(str(settings.reconnect_interval_seconds))
        self.vars["wait"].set(str(settings.max_wait_seconds))
        self.vars["display_mode"].set(display_mode_label(settings.display_mode))
        self.vars["shots"].set(str(settings.screenshot_retention_days))
        self.vars["logs"].set(str(settings.log_retention_days))
        self.vars["llm_model"].set(settings.llm_model)
        self.vars["llm_base_url"].set(settings.llm_base_url)
        self.vars["llm_api_key_env"].set(settings.llm_api_key_env)
        self.vars["llm_timeout"].set(str(settings.llm_timeout_seconds))
        self.vars["scan_parse_attempts"].set(str(settings.scan_parse_attempts))
        self.vars["scan_page_retries"].set(str(settings.scan_page_retries))
        self.vars["scan_consecutive_failures"].set(str(settings.scan_consecutive_failures))
        self.vars["scan_navigation_probes"].set(str(settings.scan_navigation_probes))
        self.vars["scan_navigation_retries"].set(str(settings.scan_navigation_retries))
        self.vars["scan_wait_seconds"].set(str(settings.scan_wait_seconds))
        self.vars["scan_max_tokens"].set(str(settings.scan_max_tokens))
        self.vars["api_key_input"].set("")
        self.auto_reconnect.set(settings.auto_reconnect)
        self.auto_add_completed_hall.set(settings.auto_add_completed_hall)
        self.llm_scan_enabled.set(settings.llm_scan_enabled)
        self.llm_use_library_scan.set(settings.llm_use_library_scan)
        self.llm_use_account_identify.set(settings.llm_use_account_identify)
        self.llm_use_error_analysis.set(settings.llm_use_error_analysis)
        self._select_provider(settings.llm_provider or "openai_compatible")
        self.key_state_label.configure(text="已保存本机 DPAPI 凭据；输入新值可覆盖" if self.service.llm_api_key() else "未保存")
        self._refresh_devices(selected_id=settings.startup_device_id)
        self._refresh_runtime_info()

    def _refresh_devices(self, selected_id: str = "") -> None:
        backend_id = self.backend_map.get(self.vars["backend"].get(), "")
        profiles = [item for item in self.service.device_profiles.list() if item.backend_id == backend_id]
        self.profile_map = {f"{item.display_name} · {item.device_id}": item for item in profiles}
        self.device_combo.configure(values=list(self.profile_map) or ["（尚未添加设备）"])
        found = next((label for label, item in self.profile_map.items() if item.device_id == selected_id), "")
        self.vars["device"].set(found or next(iter(self.profile_map), "（尚未添加设备）"))

    def _save_settings(self, section: str, show_message: bool = True) -> None:
        settings = self.service.settings()
        try:
            if section in {"general", "ai", "game"}:
                settings.reconnect_interval_seconds = max(1, int(self.vars["interval"].get() or "5"))
                settings.max_wait_seconds = max(5, int(self.vars["wait"].get() or "60"))
                settings.screenshot_retention_days = max(1, int(self.vars["shots"].get() or "7"))
                settings.log_retention_days = max(1, int(self.vars["logs"].get() or "7"))
                settings.auto_add_completed_hall = bool(self.auto_add_completed_hall.get())
            if section in {"ai", "game"}:
                settings.llm_scan_enabled = bool(self.llm_scan_enabled.get())
                settings.llm_use_library_scan = bool(self.llm_use_library_scan.get())
                settings.llm_use_account_identify = bool(self.llm_use_account_identify.get())
                settings.llm_use_error_analysis = bool(self.llm_use_error_analysis.get())
                settings.llm_provider = self.provider_id
                settings.llm_base_url = self.vars["llm_base_url"].get().strip()
                settings.llm_model = self.vars["llm_model"].get().strip()
                settings.llm_api_key_env = self.vars["llm_api_key_env"].get().strip() or "UMA_ASSISTANT_LLM_API_KEY"
                settings.llm_timeout_seconds = max(10, int(self.vars["llm_timeout"].get() or "60"))
                settings.scan_parse_attempts = min(10, max(1, int(self.vars["scan_parse_attempts"].get() or "3")))
                settings.scan_page_retries = min(10, max(1, int(self.vars["scan_page_retries"].get() or "3")))
                settings.scan_consecutive_failures = min(
                    10, max(1, int(self.vars["scan_consecutive_failures"].get() or "3"))
                )
                settings.scan_navigation_probes = min(
                    30, max(2, int(self.vars["scan_navigation_probes"].get() or "6"))
                )
                settings.scan_navigation_retries = min(
                    10, max(1, int(self.vars["scan_navigation_retries"].get() or "3"))
                )
                settings.scan_wait_seconds = min(
                    10.0, max(0.1, float(self.vars["scan_wait_seconds"].get() or "1.2"))
                )
                settings.scan_max_tokens = min(
                    8192, max(256, int(self.vars["scan_max_tokens"].get() or "1600"))
                )
            if section in {"game", "ai"}:
                backend_id = self.backend_map.get(self.vars["backend"].get(), "")
                profile = self.profile_map.get(self.vars["device"].get()) if hasattr(self, "profile_map") else None
                if profile is None and backend_id and self.backend_lookup[backend_id]["backend_status"] == "available" and section == "game":
                    raise ValueError("请先在设备连接页选择并保存一台启动设备")
                settings.startup_backend_id = backend_id
                settings.startup_device_id = profile.device_id if profile else ""
                settings.auto_reconnect = bool(self.auto_reconnect.get())
                if section == "game":
                    mode_by_label = {label: value for label, value in self.DISPLAY_MODE_CHOICES}
                    settings.display_mode = normalize_display_mode(
                        mode_by_label.get(self.vars["display_mode"].get(), settings.display_mode)
                    )
            self.service.save_settings(settings)
            new_key = self.vars["api_key_input"].get().strip()
            if section in {"ai", "game"} and new_key:
                self.service.save_llm_api_key(new_key)
                self.vars["api_key_input"].set("")
                self.key_state_label.configure(text="已保存本机 DPAPI 凭据；输入新值可覆盖")
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self)
            return
        self.status.configure(text="设置已保存。")
        if show_message:
            messagebox.showinfo("设置已保存", "当前页签设置已保存。", parent=self)

    def _clear_api_key(self) -> None:
        self.service.save_llm_api_key("")
        self.vars["api_key_input"].set("")
        self.key_state_label.configure(text="未保存")
        messagebox.showinfo("已清除", "本机保存的 API Key 已清除。", parent=self)

    def _test_llm_connection(self) -> None:
        self._save_settings("ai", show_message=False)
        try:
            models = self.service.test_llm_connection()
        except Exception as exc:
            messagebox.showerror("连接失败", str(exc), parent=self)
            return
        preview = "\n".join(models[:20]) if models else "连接成功，但接口未返回模型列表。"
        messagebox.showinfo("连接成功", preview, parent=self)

    def _fetch_model_list(self) -> None:
        self._test_llm_connection()

    def _test_game_connection(self) -> None:
        self._save_settings("game", show_message=False)
        backend_id = self.backend_map.get(self.vars["backend"].get(), "")
        profile = self.profile_map.get(self.vars["device"].get()) if hasattr(self, "profile_map") else None
        if not backend_id or profile is None:
            messagebox.showwarning("没有设备", "请选择已保存的启动设备。", parent=self)
            return
        result = self.service.test_device(backend_id, profile.device_id)
        if result.ok:
            if result.device is not None:
                self._refresh_devices(selected_id=result.device.device_id)
            warning = ("\n提示：" + "\n".join(result.warnings)) if result.warnings else ""
            messagebox.showinfo(
                "连接成功",
                f"视口：{result.details.get('viewport')}\n格式：{result.details.get('capture_format')}{warning}",
                parent=self,
            )
        else:
            messagebox.showerror("连接失败", "\n".join(result.errors), parent=self)

    def _refresh_runtime_info(self) -> None:
        from uma_assistant.recognition.windows_ocr import WindowsOcrEngine

        settings = self.service.settings()
        dashboard = self.service.dashboard()
        lines = [
            f"应用版本：{VERSION} · Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            f"数据目录：{self.service.paths.root}",
            f"游戏画面模式：{display_mode_label(settings.display_mode)}",
            f"Windows 日文 OCR：{'可用' if WindowsOcrEngine().available() else '不可用'}",
            f"当前目录版本：{dashboard['catalog_version'] or '未导入'}",
            f"设备后端：{settings.startup_backend_id or '未配置'} / {settings.startup_device_id or '未选择设备'}",
            "应用更新：当前为本地源码/便携构建，正式发布后从 GitHub Releases 检查。",
        ]
        self.runtime_lines.configure(text="\n".join(lines))

    def _open_data_dir(self) -> None:
        try:
            os.startfile(self.service.paths.root)
        except Exception as exc:
            messagebox.showerror("打开失败", str(exc), parent=self)

    def _recover_runtime(self) -> None:
        from uma_assistant.runtime.upgrade import RuntimeManager

        result = RuntimeManager(self.service.paths.runtime_dir).recover()
        self.service.event_log.write("runtime.recovery", "已执行运行时中断恢复", result=result)
        messagebox.showinfo("恢复完成", f"运行时状态：{result}", parent=self)
        self._refresh_runtime_info()


def run_desktop(service: AppService | None = None) -> None:
    app = DesktopApp(service)
    app.mainloop()
