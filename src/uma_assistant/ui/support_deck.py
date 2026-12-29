from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import tkinter as tk
from typing import Any, Callable

from PIL import Image, ImageOps

from uma_assistant.ui.theme import COLORS


RARITY_COLORS = {
    "SSR": "#D9A441",
    "SR": "#C876B8",
    "R": "#7F9CB8",
}


@dataclass(slots=True)
class SupportCardChoice:
    card_id: str
    display_name: str
    rarity: str = ""
    card_type: str = ""
    level: int = 0
    limit_break: int = 0
    image_path: Path | None = None
    source: str = "own"
    metadata: dict[str, Any] = field(default_factory=dict)


class SupportDeckPanel(tk.Frame):
    """Six-card support deck strip styled after the in-game formation screen."""

    def __init__(
        self,
        parent,
        cache_dir: str | Path,
        *,
        on_slot_clicked: Callable[[int], None] | None = None,
        image_size: tuple[int, int] = (48, 64),
    ) -> None:
        super().__init__(
            parent,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        self.cache_dir = Path(cache_dir) / "support_deck"
        self.image_size = (max(32, int(image_size[0])), max(32, int(image_size[1])))
        self.on_slot_clicked = on_slot_clicked
        self.slots: list[SupportCardChoice | None] = [None] * 6
        self.active_slot = 0
        self._images: dict[int, tk.PhotoImage] = {}
        self._frames: list[tk.Frame] = []
        self._image_labels: list[tk.Label] = []
        self._name_labels: list[tk.Label] = []
        self._meta_labels: list[tk.Label] = []
        self._badge_labels: list[tk.Label] = []
        self._remove_labels: list[tk.Label] = []

        self.summary_label = tk.Label(
            self,
            text="自身 0 / 5 · 好友未选择",
            bg=COLORS["surface"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 8),
        )

        slots_row = tk.Frame(self, bg=COLORS["surface"])
        slots_row.pack(fill="x", padx=6, pady=3)
        for index in range(6):
            slots_row.grid_columnconfigure(index, weight=1, uniform="support_slot")
            frame = tk.Frame(
                slots_row,
                bg=COLORS["surface_alt"],
                width=116,
                height=128,
                highlightbackground=COLORS["border"],
                highlightthickness=2,
                cursor="hand2",
            )
            frame.grid(row=0, column=index, sticky="nsew", padx=3, pady=1)
            frame.grid_propagate(False)
            frame.grid_rowconfigure(1, weight=1)
            frame.grid_columnconfigure(0, weight=1)

            slot_header = tk.Frame(frame, bg=COLORS["surface_alt"])
            slot_header.grid(row=0, column=0, sticky="ew", padx=3, pady=(1, 0))
            slot_label = tk.Label(
                slot_header,
                text="好友借卡" if index == 5 else f"自身 {index + 1}",
                bg=COLORS["surface_alt"],
                fg="#C88720" if index == 5 else COLORS["muted"],
                font=("Microsoft YaHei UI", 7, "bold" if index == 5 else "normal"),
                cursor="hand2",
            )
            slot_label.pack(side="left")
            remove_label = tk.Label(
                slot_header,
                text="",
                bg=COLORS["surface_alt"],
                fg=COLORS["danger"],
                font=("Microsoft YaHei UI", 9, "bold"),
                cursor="hand2",
            )
            remove_label.pack(side="right")
            remove_label.bind("<Button-1>", lambda _event, value=index: self._clear_from_button(value))

            image_area = tk.Frame(frame, bg="#F3E8DB", height=self.image_size[1] + 4)
            image_area.grid(row=1, column=0, sticky="nsew", padx=4, pady=(1, 0))
            image_area.grid_propagate(False)
            image_label = tk.Label(
                image_area,
                text="＋",
                bg="#F3E8DB",
                fg=COLORS["muted"],
                font=("Microsoft YaHei UI", 18, "bold"),
                cursor="hand2",
            )
            image_label.place(relx=0.5, rely=0.5, anchor="center")
            badge_label = tk.Label(
                image_area,
                text="",
                bg=COLORS["accent"],
                fg="white",
                font=("Microsoft YaHei UI", 6, "bold"),
                padx=3,
                pady=0,
            )
            badge_label.place(x=2, y=2)

            name_label = tk.Label(
                frame,
                text="点击选择",
                bg=COLORS["surface_alt"],
                fg=COLORS["text"],
                font=("Microsoft YaHei UI", 7, "bold"),
                justify="center",
                wraplength=106,
                height=2,
                cursor="hand2",
            )
            name_label.grid(row=2, column=0, sticky="ew", padx=3, pady=(1, 0))
            meta_label = tk.Label(
                frame,
                text="",
                bg=COLORS["surface_alt"],
                fg=COLORS["muted"],
                font=("Microsoft YaHei UI", 6),
                cursor="hand2",
            )
            meta_label.grid(row=3, column=0, sticky="ew", padx=3, pady=(0, 1))

            for widget in (frame, slot_header, slot_label, image_area, image_label, name_label, meta_label):
                widget.bind("<Button-1>", lambda _event, value=index: self._click_slot(value))
            self._frames.append(frame)
            self._image_labels.append(image_label)
            self._name_labels.append(name_label)
            self._meta_labels.append(meta_label)
            self._badge_labels.append(badge_label)
            self._remove_labels.append(remove_label)
        self.set_active_slot(0)

    def _click_slot(self, index: int) -> None:
        self.set_active_slot(index)
        if self.on_slot_clicked is not None:
            self.on_slot_clicked(index)

    def _clear_from_button(self, index: int) -> None:
        self.clear_slot(index)
        if self.on_slot_clicked is not None:
            self.on_slot_clicked(index)

    def set_active_slot(self, index: int) -> None:
        self.active_slot = max(0, min(5, int(index)))
        for slot_index, frame in enumerate(self._frames):
            active = slot_index == self.active_slot
            friend = slot_index == 5
            frame.configure(
                highlightbackground=COLORS["accent"] if active else ("#D9A441" if friend else COLORS["border"]),
                highlightthickness=3 if active else 2,
            )

    def set_slot(self, index: int, choice: SupportCardChoice | None) -> None:
        if not 0 <= index < len(self.slots):
            return
        self.slots[index] = choice
        self._render_slot(index)
        self._refresh_summary()

    def set_slots(self, choices: list[SupportCardChoice | None]) -> None:
        self.slots = [*choices[:6], *([None] * max(0, 6 - len(choices)))]
        for index in range(6):
            self._render_slot(index)
        self._refresh_summary()

    def clear_slot(self, index: int) -> None:
        self.set_slot(index, None)

    def clear_all(self) -> None:
        self.set_slots([None] * 6)
        self.set_active_slot(0)

    def slot(self, index: int) -> SupportCardChoice | None:
        return self.slots[index] if 0 <= index < len(self.slots) else None

    def own_choices(self) -> list[SupportCardChoice]:
        return [choice for choice in self.slots[:5] if choice is not None]

    def friend_choice(self) -> SupportCardChoice | None:
        return self.slots[5]

    def first_empty_own_slot(self) -> int | None:
        for index, choice in enumerate(self.slots[:5]):
            if choice is None:
                return index
        return None

    def _thumbnail_path(self, key: str) -> Path:
        safe_key = "".join(char if char.isalnum() or char in "-_" else "_" for char in key)[:80]
        return self.cache_dir / f"{safe_key or 'card'}.png"

    def _load_image(self, slot_index: int, choice: SupportCardChoice) -> tk.PhotoImage | None:
        source = choice.image_path
        if source is None or not source.is_file():
            return None
        target = self._thumbnail_path(choice.card_id)
        try:
            if not target.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name(f".{target.stem}.tmp.png")
                with Image.open(source) as image:
                    thumbnail = ImageOps.fit(image.convert("RGB"), self.image_size, method=Image.Resampling.LANCZOS)
                    thumbnail.save(temporary, format="PNG", optimize=True)
                temporary.replace(target)
            return tk.PhotoImage(master=self, file=str(target))
        except Exception:
            return None

    def _render_slot(self, index: int) -> None:
        choice = self.slots[index]
        image_label = self._image_labels[index]
        name_label = self._name_labels[index]
        meta_label = self._meta_labels[index]
        badge_label = self._badge_labels[index]
        remove_label = self._remove_labels[index]
        if choice is None:
            self._images.pop(index, None)
            image_label.configure(image="", text="＋", fg=COLORS["muted"])
            name_label.configure(text="选择好友卡" if index == 5 else "点击选择", fg=COLORS["muted"])
            meta_label.configure(text="完整资料库" if index == 5 else "")
            badge_label.place_forget()
            remove_label.configure(text="")
            return
        photo = self._load_image(index, choice)
        if photo is not None:
            self._images[index] = photo
            image_label.configure(image=photo, text="")
        else:
            self._images.pop(index, None)
            rarity = choice.rarity or "?"
            image_label.configure(image="", text=rarity, fg="white", bg=RARITY_COLORS.get(rarity, COLORS["muted"]))
        rarity = choice.rarity.upper()
        if rarity:
            badge_label.configure(text=rarity, bg=RARITY_COLORS.get(rarity, COLORS["muted"]))
            badge_label.place(x=2, y=2)
        else:
            badge_label.place_forget()
        name_label.configure(text=choice.display_name, fg=COLORS["text"])
        meta_bits = [bit for bit in (choice.card_type, f"Lv{choice.level}" if choice.level else "", f"{choice.limit_break}凸" if choice.limit_break else "") if bit]
        meta_label.configure(text=" · ".join(meta_bits) or ("好友借卡" if index == 5 else ""))
        remove_label.configure(text="×")

    def _refresh_summary(self) -> None:
        own_count = sum(choice is not None for choice in self.slots[:5])
        friend_text = "好友已选择" if self.slots[5] is not None else "好友未选择"
        self.summary_label.configure(text=f"自身 {own_count} / 5 · {friend_text}")
