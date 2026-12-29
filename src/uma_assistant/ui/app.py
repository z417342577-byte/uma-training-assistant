from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog
import tkinter as tk
from tkinter import ttk

from uma_assistant.data.catalog import load_catalog_package
from uma_assistant.domain.enums import NoItemPolicy, SelectionMode, StaminaTriggerMode
from uma_assistant.domain.models import (
    AssistantSettings,
    DeviceProfile,
    ExecutionTarget,
    MultiRoundTask,
    StaminaItemRule,
    StaminaItemStock,
    StaminaRecoveryPreset,
)
from uma_assistant.service import AppService
from uma_assistant.ui.theme import COLORS, configure_styles
from uma_assistant.version import APP_NAME, VERSION


class DesktopApp(tk.Tk):
    def __init__(self, service: AppService | None = None) -> None:
        super().__init__()
        self.service = service or AppService()
        self.title(f"{APP_NAME} {VERSION}")
        self.geometry("1240x800")
        self.minsize(1100, 700)
        configure_styles(self)
        self._build_shell()
        self.show_page("home")

    def _build_shell(self) -> None:
        self.sidebar = tk.Frame(self, bg=COLORS["sidebar"], width=220)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        brand = tk.Frame(self.sidebar, bg=COLORS["sidebar"])
        brand.pack(fill="x", padx=22, pady=(26, 28))
        tk.Label(brand, text="赛马娘", bg=COLORS["sidebar"], fg="#FFFFFF", font=("Microsoft YaHei UI", 18, "bold")).pack(anchor="w")
        tk.Label(brand, text="育成助手", bg=COLORS["sidebar"], fg="#D7CEC5", font=("Microsoft YaHei UI", 11)).pack(anchor="w")
        self.nav_buttons: dict[str, tk.Button] = {}
        nav_items = [
            ("home", "总览"),
            ("tasks", "多轮任务"),
            ("devices", "设备连接"),
            ("stamina", "体力道具"),
            ("library", "资料库"),
            ("logs", "运行与诊断"),
            ("settings", "助手设置"),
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
                fg="#EDE6DF",
                activebackground=COLORS["sidebar_hover"],
                activeforeground="white",
                font=("Microsoft YaHei UI", 10),
                command=lambda value=key: self.show_page(value),
            )
            button.pack(fill="x", padx=10, pady=2)
            self.nav_buttons[key] = button
        footer = tk.Frame(self.sidebar, bg=COLORS["sidebar"])
        footer.pack(side="bottom", fill="x", padx=22, pady=20)
        tk.Label(footer, text=f"v{VERSION} · 本地运行", bg=COLORS["sidebar"], fg="#A99E95", font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        self.content = tk.Frame(self, bg=COLORS["background"])
        self.content.pack(side="left", fill="both", expand=True)
        self.pages: dict[str, tk.Frame] = {
            "home": HomePage(self.content, self),
            "tasks": TaskPage(self.content, self),
            "devices": DevicePage(self.content, self),
            "stamina": StaminaPage(self.content, self),
            "library": LibraryPage(self.content, self),
            "logs": LogPage(self.content, self),
            "settings": SettingsPage(self.content, self),
        }

    def show_page(self, key: str) -> None:
        for name, button in self.nav_buttons.items():
            button.configure(bg=COLORS["sidebar_active"] if name == key else COLORS["sidebar"], fg="white")
        for page in self.pages.values():
            page.pack_forget()
        page = self.pages[key]
        page.pack(fill="both", expand=True, padx=30, pady=24)
        if hasattr(page, "refresh"):
            page.refresh()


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


class TaskPage(BasePage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.current_task: MultiRoundTask | None = None
        self.account_map: dict[str, str] = {}
        self.backend_map: dict[str, str] = {}
        self.device_map: dict[str, object] = {}
        self.header("多轮任务", "保存任务版本快照，并在启动前检查账号、预设、平台和设备。")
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
        return entry

    def _combo(self, row: int, column: int, label: str, name: str, values: list[str] | None = None) -> ttk.Combobox:
        frame = tk.Frame(self.form, bg=COLORS["surface"])
        frame.grid(row=row, column=column, sticky="ew", padx=18, pady=7)
        ttk.Label(frame, text=label, style="Card.TLabel").pack(anchor="w", pady=(0, 4))
        combo = ttk.Combobox(frame, textvariable=self._var(name), values=values or [], state="readonly")
        combo.pack(fill="x")
        return combo

    def _build_form(self) -> None:
        self.form.grid_columnconfigure(0, weight=1)
        self.form.grid_columnconfigure(1, weight=1)
        row = 0
        ttk.Label(self.form, text="基础配置", style="Section.TLabel").grid(row=row, column=0, columnspan=2, sticky="w", padx=18, pady=(18, 4))
        row += 1
        self._entry(row, 0, "任务名称", "name")
        account_frame = tk.Frame(self.form, bg=COLORS["surface"])
        account_frame.grid(row=row, column=1, sticky="ew", padx=18, pady=7)
        ttk.Label(account_frame, text="账号", style="Card.TLabel").pack(anchor="w", pady=(0, 4))
        self.account_combo = ttk.Combobox(account_frame, textvariable=self._var("account"), state="readonly")
        self.account_combo.pack(side="left", fill="x", expand=True)
        ttk.Button(account_frame, text="新建账号", command=self._create_account).pack(side="left", padx=(6, 0))
        row += 1
        self.backend_combo = self._combo(row, 0, "育成平台", "backend")
        self.backend_combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh_task_devices())
        self.device_combo = self._combo(row, 1, "设备", "device")
        row += 1
        self._entry(row, 0, "育成马娘 ID", "character_id")
        self._entry(row, 1, "育成剧本 ID", "scenario_id")
        row += 1
        self._entry(row, 0, "支援卡编成 ID", "support_loadout_id")
        self._entry(row, 1, "种马继承编成 ID", "inheritance_loadout_id")
        row += 1
        ttk.Label(self.form, text="比赛与技能预设", style="Section.TLabel").grid(row=row, column=0, columnspan=2, sticky="w", padx=18, pady=(16, 4))
        row += 1
        self._entry(row, 0, "比赛日程预设 ID", "race_schedule_preset_id")
        self._entry(row, 1, "训练员能力预设 ID", "trainer_ability_preset_id")
        row += 1
        self._entry(row, 0, "闹钟技能方案 ID", "alarm_skill_preset_id")
        self._entry(row, 1, "结局技能方案 ID", "ending_skill_preset_id")
        row += 1
        self._entry(row, 0, "继承因子预设 ID", "inheritance_factor_preset_id")
        self._entry(row, 1, "单场闹钟上限", "max_alarm_per_run")
        row += 1
        ttk.Label(self.form, text="多轮与体力补充", style="Section.TLabel").grid(row=row, column=0, columnspan=2, sticky="w", padx=18, pady=(16, 4))
        row += 1
        self._entry(row, 0, "最大轮数", "max_rounds")
        self._entry(row, 1, "每轮体力道具上限", "stamina_per_round")
        row += 1
        self._entry(row, 0, "整批体力道具上限", "stamina_per_batch")
        self._entry(row, 1, "最低库存保留量", "stamina_stock_keep")
        row += 1
        self._entry(row, 0, "允许道具 ID（逗号分隔，按优先级）", "stamina_items")
        self.stamina_trigger_combo = self._combo(row, 1, "体力触发方式", "stamina_trigger", ["仅在明确不足时", "按体力阈值"])
        row += 1
        self._entry(row, 0, "体力阈值（主动模式必填）", "stamina_threshold")
        self.no_item_combo = self._combo(row, 1, "无可用道具时", "no_item_policy", ["暂停任务", "结束批次"])
        row += 1
        flags = tk.Frame(self.form, bg=COLORS["surface"])
        flags.grid(row=row, column=0, columnspan=2, sticky="w", padx=18, pady=8)
        self.vars["stamina_enabled"] = tk.BooleanVar(value=False)
        self.vars["game_inheritance"] = tk.BooleanVar(value=False)
        self.vars["game_auto"] = tk.BooleanVar(value=False)
        self.vars["stop_on_target"] = tk.BooleanVar(value=True)
        self.vars["allow_stop_auto"] = tk.BooleanVar(value=False)
        ttk.Checkbutton(flags, text="启用体力恢复", variable=self.vars["stamina_enabled"]).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(flags, text="允许临时停止 Auto", variable=self.vars["allow_stop_auto"]).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(flags, text="种马预设已完成", variable=self.vars["game_inheritance"]).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(flags, text="局内 Auto 已设置", variable=self.vars["game_auto"]).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(flags, text="达标自动停止", variable=self.vars["stop_on_target"]).pack(side="left")
        row += 1
        actions = tk.Frame(self.form, bg=COLORS["surface"])
        actions.grid(row=row, column=0, columnspan=2, sticky="ew", padx=18, pady=(14, 22))
        ttk.Button(actions, text="保存任务", style="Accent.TButton", command=self._save_task).pack(side="left")
        ttk.Button(actions, text="启动前预检", command=self._preflight).pack(side="left", padx=8)
        self.preflight_label = ttk.Label(actions, text="", style="CardMuted.TLabel")
        self.preflight_label.pack(side="left", padx=8)

    def refresh(self) -> None:
        accounts = self.service.accounts.list()
        self.account_map = {f"{item['display_name']} · {item['account_id'][-6:]}": item["account_id"] for item in accounts}
        self.account_combo.configure(values=list(self.account_map))
        if accounts and self.vars["account"].get() not in self.account_map:
            self.vars["account"].set(next(iter(self.account_map)))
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

    def _reload_tasks(self, select_id: str | None = None) -> None:
        self.tasks = self.service.tasks.list()
        self.task_map = {f"{item.name} · {item.task_id[-6:]}": item.task_id for item in self.tasks}
        self.task_list.delete(0, "end")
        selected_index = None
        for index, task in enumerate(self.tasks):
            self.task_list.insert("end", f"{task.name} · {task.task_id[-6:]}")
            if task.task_id == select_id:
                selected_index = index
        if selected_index is not None:
            self.task_list.selection_set(selected_index)

    def _create_account(self) -> None:
        name = simpledialog.askstring("新建账号", "账号显示名称：", parent=self)
        if not name:
            return
        try:
            account_id = self.service.accounts.create(name=name)
        except Exception as exc:
            messagebox.showerror("新建账号失败", str(exc), parent=self)
            return
        self.refresh()
        match = next((label for label, identifier in self.account_map.items() if identifier == account_id), None)
        if match:
            self.vars["account"].set(match)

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
        self.vars["name"].set(task.name)
        account_label = next((label for label, value in self.account_map.items() if value == task.account_id), "")
        self.vars["account"].set(account_label)
        backend_id = task.execution_target.backend_id or self.service.settings().startup_backend_id
        backend_label = next((label for label, value in self.backend_map.items() if value == backend_id), "")
        self.vars["backend"].set(backend_label)
        self._refresh_task_devices(selected_device_id=task.execution_target.device_id)
        mapping = {
            "character_id": task.character_id,
            "scenario_id": task.scenario_id,
            "support_loadout_id": task.support_loadout_id,
            "inheritance_loadout_id": task.inheritance_loadout_id,
            "race_schedule_preset_id": task.race_schedule_preset_id,
            "trainer_ability_preset_id": task.trainer_ability_preset_id,
            "alarm_skill_preset_id": task.alarm_skill_preset_id,
            "ending_skill_preset_id": task.ending_skill_preset_id,
            "inheritance_factor_preset_id": task.inheritance_factor_preset_id,
            "max_alarm_per_run": str(task.max_alarm_per_run),
            "max_rounds": str(task.max_rounds),
        }
        for key, value in mapping.items():
            self.vars[key].set(value)
        preset = task.stamina_recovery_preset
        self.vars["stamina_enabled"].set(preset.enabled)
        self.vars["allow_stop_auto"].set(preset.allow_temporarily_stop_auto)
        self.vars["stamina_per_round"].set(str(preset.per_round_limit))
        self.vars["stamina_per_batch"].set(str(preset.per_batch_limit))
        self.vars["stamina_stock_keep"].set(str(preset.minimum_stock_keep))
        self.vars["stamina_items"].set(",".join(item.item_id for item in preset.items))
        self.vars["stamina_trigger"].set("按体力阈值" if preset.trigger_mode is StaminaTriggerMode.THRESHOLD else "仅在明确不足时")
        self.vars["stamina_threshold"].set("" if preset.stamina_threshold is None else str(preset.stamina_threshold))
        self.vars["no_item_policy"].set("结束批次" if preset.no_item_policy is NoItemPolicy.STOP_BATCH else "暂停任务")
        self.vars["game_inheritance"].set(task.game_inheritance_preset_ready)
        self.vars["game_auto"].set(task.game_auto_setting_ready)
        self.vars["stop_on_target"].set(task.stop_on_target)

    def _new_task(self) -> None:
        self.current_task = None
        self.task_list.selection_clear(0, "end")
        defaults = {"name": "新的多轮任务", "character_id": "", "scenario_id": "", "support_loadout_id": "", "inheritance_loadout_id": "", "race_schedule_preset_id": "", "trainer_ability_preset_id": "", "alarm_skill_preset_id": "", "ending_skill_preset_id": "", "inheritance_factor_preset_id": "", "max_alarm_per_run": "5", "max_rounds": "1", "stamina_per_round": "1", "stamina_per_batch": "5", "stamina_stock_keep": "0", "stamina_items": "", "stamina_threshold": ""}
        for key, value in defaults.items():
            self.vars[key].set(value)
        self.vars["stamina_enabled"].set(False)
        self.vars["allow_stop_auto"].set(False)
        self.vars["game_inheritance"].set(False)
        self.vars["game_auto"].set(False)
        self.vars["stop_on_target"].set(True)
        self.vars["stamina_trigger"].set("仅在明确不足时")
        self.vars["no_item_policy"].set("暂停任务")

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
        account_id = self.account_map.get(self.vars["account"].get())
        if not account_id:
            raise ValueError("请先新建并选择账号")
        backend_label = self.vars["backend"].get()
        backend_id = self.backend_map.get(backend_label, "")
        device = self.device_map.get(self.vars["device"].get())
        if device is None:
            device_id = ""
        else:
            device_id = device.device_id
        selection_mode = SelectionMode.FIXED if backend_id or device_id else SelectionMode.FOLLOW_STARTUP
        target = ExecutionTarget(selection_mode=selection_mode, backend_id=backend_id, device_id=device_id)
        item_ids = [item.strip() for item in self.vars["stamina_items"].get().split(",") if item.strip()]
        trigger = StaminaTriggerMode.THRESHOLD if self.vars["stamina_trigger"].get() == "按体力阈值" else StaminaTriggerMode.EXPLICIT_SHORTAGE
        threshold_text = self.vars["stamina_threshold"].get().strip()
        threshold = int(threshold_text) if threshold_text else None
        preset = StaminaRecoveryPreset(
            enabled=bool(self.vars["stamina_enabled"].get()),
            trigger_mode=trigger,
            stamina_threshold=threshold,
            items=[StaminaItemRule(item_id=item_id, display_name_snapshot=item_id, priority=index + 1) for index, item_id in enumerate(item_ids)],
            per_round_limit=max(1, int(self.vars["stamina_per_round"].get() or "1")),
            per_batch_limit=max(1, int(self.vars["stamina_per_batch"].get() or "1")),
            minimum_stock_keep=max(0, int(self.vars["stamina_stock_keep"].get() or "0")),
            allow_temporarily_stop_auto=bool(self.vars["allow_stop_auto"].get()),
            no_item_policy=NoItemPolicy.STOP_BATCH if self.vars["no_item_policy"].get() == "结束批次" else NoItemPolicy.PAUSE,
        )
        if self.current_task:
            task = self.current_task
            task.task_version += 1
        else:
            task = MultiRoundTask(task_id="", name="", account_id=account_id)
        task.name = self.vars["name"].get().strip() or "未命名任务"
        task.account_id = account_id
        task.execution_target = target
        task.character_id = self.vars["character_id"].get().strip()
        task.scenario_id = self.vars["scenario_id"].get().strip()
        task.support_loadout_id = self.vars["support_loadout_id"].get().strip()
        task.inheritance_loadout_id = self.vars["inheritance_loadout_id"].get().strip()
        task.race_schedule_preset_id = self.vars["race_schedule_preset_id"].get().strip()
        task.trainer_ability_preset_id = self.vars["trainer_ability_preset_id"].get().strip()
        task.alarm_skill_preset_id = self.vars["alarm_skill_preset_id"].get().strip()
        task.ending_skill_preset_id = self.vars["ending_skill_preset_id"].get().strip()
        task.inheritance_factor_preset_id = self.vars["inheritance_factor_preset_id"].get().strip()
        task.max_alarm_per_run = max(0, int(self.vars["max_alarm_per_run"].get() or "0"))
        task.max_rounds = max(1, int(self.vars["max_rounds"].get() or "1"))
        task.stamina_recovery_preset = preset
        task.game_inheritance_preset_ready = bool(self.vars["game_inheritance"].get())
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

    def _preflight(self) -> None:
        try:
            task = self._task_from_form()
        except Exception as exc:
            messagebox.showerror("预检失败", str(exc), parent=self)
            return
        result = self.service.preflight(task)
        if result.ok:
            self.preflight_label.configure(text="预检通过", foreground=COLORS["success"])
            messagebox.showinfo("预检通过", f"平台：{result.target.backend_display_name_snapshot}\n设备：{result.target.device_display_name_snapshot}\n视口：{result.details.get('viewport', '—')}", parent=self)
        else:
            self.preflight_label.configure(text="预检未通过", foreground=COLORS["danger"])
            messagebox.showwarning("预检未通过", "\n".join(f"· {item}" for item in result.errors), parent=self)


class DevicePage(BasePage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.backend_map: dict[str, str] = {}
        self.device_list: list[object] = []
        self.header("设备连接", "育成平台通过后端注册表提供。预留接口会展示，但不会伪造可运行设备。")
        top = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        top.pack(fill="x")
        ttk.Label(top, text="平台／连接方式", style="Section.TLabel").pack(side="left", padx=(16, 10), pady=16)
        self.backend_combo = ttk.Combobox(top, state="readonly", width=34)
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
        self.tree.column("name", width=260)
        self.tree.column("id", width=230)
        self.tree.column("serial", width=150)
        self.tree.column("resolution", width=130)
        self.tree.column("connected", width=80, anchor="center")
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
            messagebox.showinfo("连接成功", f"视口：{result.details.get('viewport')}\n格式：{result.details.get('capture_format')}\nDPI 比例：{result.details.get('dpi_scale')}", parent=self)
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
        ttk.Label(form, text="账号", style="Card.TLabel").grid(row=0, column=0, sticky="w", padx=12, pady=(14, 4))
        self.account_combo = ttk.Combobox(form, textvariable=self.vars["account"], state="readonly", width=24)
        self.account_combo.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12))
        for column, (key, label, width) in enumerate([("item_id", "道具 ID", 14), ("name", "名称", 18), ("quantity", "数量", 8), ("effect", "效果", 18), ("expires", "有效期 ISO（可选）", 18)], start=1):
            ttk.Label(form, text=label, style="Card.TLabel").grid(row=0, column=column, sticky="w", padx=8, pady=(14, 4))
            ttk.Entry(form, textvariable=self.vars[key], width=width).grid(row=1, column=column, sticky="ew", padx=8, pady=(0, 12))
        ttk.Button(form, text="写入／更新库存", style="Accent.TButton", command=self._save_item).grid(row=1, column=6, padx=12, pady=(0, 12))
        self.tree = ttk.Treeview(self, columns=("id", "name", "quantity", "effect", "expires", "checked"), show="headings")
        for column, title, width in [("id", "道具 ID", 150), ("name", "名称", 200), ("quantity", "数量", 80), ("effect", "效果", 240), ("expires", "有效期", 180), ("checked", "最近核对", 190)]:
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


class LogPage(BasePage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("运行与诊断", "查看后端状态、数据目录和最近事件；准备截图后可在这里接入识别回放。")
        buttons = tk.Frame(self, bg=COLORS["background"])
        buttons.pack(fill="x", pady=(0, 10))
        ttk.Button(buttons, text="刷新", style="Accent.TButton", command=self.refresh).pack(side="left")
        ttk.Button(buttons, text="打开数据目录", command=self._open_data_dir).pack(side="left", padx=8)
        ttk.Button(buttons, text="恢复运行时升级", command=self._recover_runtime).pack(side="left")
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


class SettingsPage(BasePage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.header("助手设置", "启动沿用设置与每个任务自己的平台、设备快照相互独立。")
        panel = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        panel.pack(fill="x")
        self.vars = {key: tk.StringVar() for key in ("backend", "device", "interval", "wait", "shots", "logs")}
        self.auto_reconnect = tk.BooleanVar(value=True)
        self.backend_map: dict[str, str] = {}
        rows = [("default_backend", "启动沿用平台", "backend"), ("default_device", "启动沿用设备", "device"), ("interval", "重连间隔（秒）", "interval"), ("wait", "最长等待（秒）", "wait"), ("shots", "截图保留天数", "shots"), ("logs", "日志保留天数", "logs")]
        for row, (_, label, key) in enumerate(rows):
            ttk.Label(panel, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w", padx=18, pady=9)
            if key == "backend":
                self.backend_combo = ttk.Combobox(panel, textvariable=self.vars[key], state="readonly", width=46)
                self.backend_combo.grid(row=row, column=1, sticky="w", padx=18, pady=9)
                self.backend_combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh_devices())
            elif key == "device":
                self.device_combo = ttk.Combobox(panel, textvariable=self.vars[key], state="readonly", width=46)
                self.device_combo.grid(row=row, column=1, sticky="w", padx=18, pady=9)
            else:
                ttk.Entry(panel, textvariable=self.vars[key], width=48).grid(row=row, column=1, sticky="w", padx=18, pady=9)
        ttk.Checkbutton(panel, text="断线后自动重连", variable=self.auto_reconnect).grid(row=6, column=1, sticky="w", padx=18, pady=8)
        ttk.Button(panel, text="保存设置", style="Accent.TButton", command=self._save).grid(row=7, column=1, sticky="w", padx=18, pady=(8, 18))
        self.status = ttk.Label(self, text="", style="Muted.TLabel")
        self.status.pack(anchor="w", pady=14)

    def refresh(self) -> None:
        backends = self.service.list_backends()
        self.backend_lookup = {item["backend_id"]: item for item in backends}
        self.backend_map = {
            ("[可用] " if item["backend_status"] == "available" else "[接口待接入] ") + item["display_name"]: item["backend_id"]
            for item in backends
        }
        self.backend_combo.configure(values=list(self.backend_map))
        settings = self.service.settings()
        label = next((text for text, value in self.backend_map.items() if value == settings.startup_backend_id), "")
        self.vars["backend"].set(label)
        self.vars["interval"].set(str(settings.reconnect_interval_seconds))
        self.vars["wait"].set(str(settings.max_wait_seconds))
        self.vars["shots"].set(str(settings.screenshot_retention_days))
        self.vars["logs"].set(str(settings.log_retention_days))
        self.auto_reconnect.set(settings.auto_reconnect)
        self._refresh_devices(selected_id=settings.startup_device_id)

    def _refresh_devices(self, selected_id: str = "") -> None:
        backend_id = self.backend_map.get(self.vars["backend"].get(), "")
        profiles = [item for item in self.service.device_profiles.list() if item.backend_id == backend_id]
        self.profile_map = {f"{item.display_name} · {item.device_id}": item for item in profiles}
        self.device_combo.configure(values=list(self.profile_map) or ["（尚未添加设备）"])
        found = next((label for label, item in self.profile_map.items() if item.device_id == selected_id), "")
        self.vars["device"].set(found or next(iter(self.profile_map), "（尚未添加设备）"))

    def _save(self) -> None:
        backend_id = self.backend_map.get(self.vars["backend"].get(), "")
        profile = self.profile_map.get(self.vars["device"].get()) if hasattr(self, "profile_map") else None
        if profile is None and backend_id and self.backend_lookup[backend_id]["backend_status"] == "available":
            messagebox.showwarning("没有启动设备", "请先在“设备连接”页选择并保存一台启动设备。", parent=self)
            return
        settings = AssistantSettings(
            startup_backend_id=backend_id,
            startup_device_id=profile.device_id if profile else "",
            auto_reconnect=bool(self.auto_reconnect.get()),
            reconnect_interval_seconds=max(1, int(self.vars["interval"].get() or "5")),
            max_wait_seconds=max(5, int(self.vars["wait"].get() or "60")),
            screenshot_retention_days=max(1, int(self.vars["shots"].get() or "7")),
            log_retention_days=max(1, int(self.vars["logs"].get() or "7")),
        )
        try:
            self.service.save_settings(settings)
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self)
            return
        self.status.configure(text="设置已保存。")
        messagebox.showinfo("设置已保存", "助手启动沿用设置已更新。", parent=self)


def run_desktop(service: AppService | None = None) -> None:
    app = DesktopApp(service)
    app.mainloop()
