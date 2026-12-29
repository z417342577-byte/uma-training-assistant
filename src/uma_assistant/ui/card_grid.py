from __future__ import annotations

import tkinter as tk
import queue
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import ttk
from typing import Any, Callable

from PIL import Image, ImageOps

from uma_assistant.ui.theme import COLORS


def _thumbnail_source_rgb(image: Image.Image) -> Image.Image:
    if "A" in image.getbands() or "transparency" in image.info:
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (243, 232, 219))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")


@dataclass(slots=True)
class CardViewItem:
    key: str
    title: str
    subtitle: str
    badge: str = ""
    image_path: Path | None = None
    raw: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)


class CardGridView(tk.Frame):
    """Paginated card grid with one background thumbnail worker and disk cache."""

    RARITY_COLORS = {
        "SSR": "#D9A441",
        "SR": "#C876B8",
        "R": "#7F9CB8",
    }

    def __init__(
        self,
        parent,
        cache_dir: str | Path,
        *,
        page_size: int = 12,
        columns: int = 6,
        on_selection_change: Callable[[], None] | None = None,
        on_item_activate: Callable[[CardViewItem], None] | None = None,
        selection_mode: str = "multiple",
        card_width: int = 132,
        card_height: int = 184,
        image_size: tuple[int, int] = (84, 112),
        cache_subdir: str = "support_cards",
        title_font_size: int = 8,
        subtitle_font_size: int = 7,
        title_lines: int = 2,
        show_search: bool = True,
        search_var: tk.StringVar | None = None,
        viewport_height: int = 140,
    ) -> None:
        super().__init__(parent, bg=COLORS["background"])
        self.cache_dir = Path(cache_dir)
        self.page_size = max(1, int(page_size))
        self.columns = max(1, int(columns))
        self.on_selection_change = on_selection_change
        self.on_item_activate = on_item_activate
        self.selection_mode = "single" if selection_mode == "single" else "multiple"
        self.card_width = max(64, int(card_width))
        self.card_height = max(96, int(card_height))
        self.image_size = (max(24, int(image_size[0])), max(24, int(image_size[1])))
        self.cache_subdir = str(cache_subdir or "support_cards")
        self.title_font_size = max(6, int(title_font_size))
        self.subtitle_font_size = max(6, int(subtitle_font_size))
        self.title_lines = max(1, int(title_lines))
        self._items: list[CardViewItem] = []
        self._filtered: list[CardViewItem] = []
        self._page = 0
        self._selected: set[str] = set()
        self._cards: dict[str, tuple[tk.Frame, tk.Label, tk.Label]] = {}
        self._images: dict[str, tk.PhotoImage] = {}
        self._generation = 0
        self._debounce_id: str | None = None
        self._thumbnail_queue: queue.Queue[tuple[int, str, Path]] = queue.Queue()
        self._in_flight = 0
        self._polling = False
        self._loading_enabled = True
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="uma-thumbnail")

        controls = tk.Frame(self, bg=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        controls.pack(fill="x", pady=(0, 4))
        self.search_var = search_var if search_var is not None else tk.StringVar()
        self.search_entry: ttk.Entry | None = None
        if show_search:
            ttk.Label(controls, text="搜索", style="Card.TLabel").pack(side="left", padx=(10, 5), pady=4)
            self.search_entry = ttk.Entry(controls, textvariable=self.search_var, width=28)
            self.search_entry.pack(side="left", padx=(0, 10))
            self.search_var.trace_add("write", lambda *_args: self._schedule_filter())
        self.page_label = ttk.Label(controls, text="0 / 0", style="CardMuted.TLabel")
        self.page_label.pack(side="left", padx=10, pady=4)
        self.next_button = ttk.Button(controls, text="下一页", style="Compact.TButton", command=lambda: self._change_page(1))
        self.next_button.pack(side="right", padx=(4, 10))
        self.prev_button = ttk.Button(controls, text="上一页", style="Compact.TButton", command=lambda: self._change_page(-1))
        self.prev_button.pack(side="right", padx=4)
        self.selection_label = ttk.Label(controls, text="已选 0 张", style="CardMuted.TLabel")
        self.selection_label.pack(side="right", padx=10, pady=4)

        self.viewport = tk.Frame(self, bg=COLORS["background"])
        self.viewport.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(
            self.viewport,
            bg=COLORS["background"],
            highlightthickness=0,
            height=max(80, int(viewport_height)),
        )
        self.scrollbar = ttk.Scrollbar(self.viewport, orient="vertical", command=self.canvas.yview)
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.body = tk.Frame(self.canvas, bg=COLORS["background"])
        self._body_window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<MouseWheel>", self._scroll_mousewheel)
        self.body.bind("<MouseWheel>", self._scroll_mousewheel)

    def set_items(self, items: list[CardViewItem]) -> None:
        self._items = list(items)
        valid = {item.key for item in self._items}
        self._selected.intersection_update(valid)
        self._page = 0
        self._apply_filter()
        self._refresh_selection_styles()

    def set_loading_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self._loading_enabled == enabled:
            return
        self._loading_enabled = enabled
        self._render()

    def selected_items(self) -> list[CardViewItem]:
        return [item for item in self._items if item.key in self._selected]

    def clear_selection(self) -> None:
        self._selected.clear()
        self._refresh_selection_styles()

    def _schedule_filter(self) -> None:
        if self._debounce_id is not None:
            try:
                self.after_cancel(self._debounce_id)
            except tk.TclError:
                pass
        self._debounce_id = self.after(250, self._apply_filter)

    def _apply_filter(self) -> None:
        self._debounce_id = None
        query = "".join(self.search_var.get().casefold().split())
        if not query:
            self._filtered = list(self._items)
        else:
            self._filtered = [
                item
                for item in self._items
                if query
                in "".join(
                    [
                        item.key,
                        item.title,
                        item.subtitle,
                        item.badge,
                    ]
                )
                .casefold()
                .replace(" ", "")
            ]
        self._page = min(self._page, max(0, self._page_count() - 1))
        self._render()

    def _page_count(self) -> int:
        return max(1, (len(self._filtered) + self.page_size - 1) // self.page_size)

    def _change_page(self, delta: int) -> None:
        count = self._page_count()
        new_page = max(0, min(count - 1, self._page + delta))
        if new_page != self._page:
            self._page = new_page
            self._render()

    def _thumbnail_target(self, item: CardViewItem) -> tuple[Path | None, Path]:
        safe_key = "".join(char if char.isalnum() or char in "-_" else "_" for char in item.key)[:80]
        target = self.cache_dir / self.cache_subdir / f"{safe_key}.png"
        source = item.image_path if item.image_path and item.image_path.is_file() else None
        return source, target

    def _render(self) -> None:
        self._generation += 1
        generation = self._generation
        self._cards.clear()
        self._images.clear()
        for child in self.body.winfo_children():
            child.destroy()
        for column in range(self.columns):
            self.body.grid_columnconfigure(column, weight=1)
        count = self._page_count()
        self.page_label.configure(text=f"{self._page + 1 if self._filtered else 0} / {count if self._filtered else 0}")
        self.prev_button.configure(state="normal" if self._page > 0 else "disabled")
        self.next_button.configure(state="normal" if self._page + 1 < count else "disabled")
        start = self._page * self.page_size
        page_items = self._filtered[start : start + self.page_size]
        pending: list[tuple[str, Path, Path]] = []
        for index, item in enumerate(page_items):
            row, column = divmod(index, self.columns)
            rarity = str(item.badge or item.metadata.get("rarity", "")).upper()
            accent = self.RARITY_COLORS.get(rarity, "#8A7F73")
            selected = item.key in self._selected
            frame = tk.Frame(
                self.body,
                bg=COLORS["surface"],
                width=self.card_width,
                height=self.card_height,
                highlightbackground=COLORS["accent"] if selected else COLORS["border"],
                highlightcolor=COLORS["accent"],
                highlightthickness=3 if selected else 1,
                cursor="hand2",
            )
            frame.grid(row=row, column=column, padx=5, pady=5, sticky="nsew")
            frame.grid_propagate(False)
            image_label = tk.Label(
                frame,
                text=f"{rarity or '?'}\n{item.metadata.get('command', '')}",
                bg=accent,
                fg="white",
                font=("Microsoft YaHei UI", 10, "bold"),
                width=self.image_size[0],
                height=self.image_size[1],
                cursor="hand2",
            )
            image_label.pack(padx=5, pady=(5, 2))
            max_title_chars = max(10, int(self.card_width / 4.8))
            name_label = tk.Label(
                frame,
                text=item.title if len(item.title) <= max_title_chars else item.title[: max_title_chars - 1] + "…",
                bg=COLORS["surface"],
                fg=COLORS["text"],
                font=("Microsoft YaHei UI", self.title_font_size, "bold"),
                wraplength=max(40, self.card_width - 12),
                justify="center",
                height=self.title_lines,
                anchor="n",
                cursor="hand2",
            )
            name_label.pack(fill="x", padx=3)
            subtitle_label = tk.Label(
                frame,
                text=item.subtitle,
                bg=COLORS["surface"],
                fg=COLORS["muted"],
                font=("Microsoft YaHei UI", self.subtitle_font_size),
                height=1,
                cursor="hand2",
            )
            subtitle_label.pack(pady=(1, 2))
            for widget in (frame, image_label, name_label, subtitle_label):
                widget.bind("<Button-1>", lambda _event, key=item.key: self._toggle(key))
                widget.bind("<MouseWheel>", self._scroll_mousewheel)
            self._cards[item.key] = (frame, image_label, name_label)
            source, target = self._thumbnail_target(item)
            if self._loading_enabled and target.is_file():
                try:
                    photo = tk.PhotoImage(file=str(target))
                except tk.TclError:
                    photo = None
                if photo is not None:
                    self._images[f"{generation}:{item.key}"] = photo
                    image_label.configure(image=photo, text="", bg=COLORS["surface"])
                    continue
            if self._loading_enabled and source is not None:
                pending.append((item.key, source, target))
        for key, source, target in pending:
            self._in_flight += 1
            self._executor.submit(self._load_thumbnail_for, key, source, target, generation)
        if self._in_flight and not self._polling:
            self._polling = True
            self.after(50, self._poll_thumbnails)
        self.body.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self.canvas.yview_moveto(0.0)

    def _on_body_configure(self, _event=None) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event) -> None:
        self.canvas.itemconfigure(self._body_window, width=event.width)

    def _scroll_mousewheel(self, event):
        self.canvas.yview_scroll(int(-event.delta / 120), "units")
        return "break"

    def _load_thumbnail_for(self, key: str, source: Path, target: Path, generation: int) -> None:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_suffix(f".{target.stem}.tmp.png")
            with Image.open(source) as image:
                thumbnail = ImageOps.fit(_thumbnail_source_rgb(image), self.image_size, method=Image.Resampling.LANCZOS)
                thumbnail.save(temporary, format="PNG", optimize=True)
            temporary.replace(target)

            self._thumbnail_queue.put((generation, key, target))
        except Exception:
            self._thumbnail_queue.put((generation, key, Path()))

    def _poll_thumbnails(self) -> None:
        while True:
            try:
                generation, key, target = self._thumbnail_queue.get_nowait()
            except queue.Empty:
                break
            self._in_flight = max(0, self._in_flight - 1)
            if generation != self._generation or not target.is_file():
                continue
            card = self._cards.get(key)
            if card is None:
                continue
            try:
                photo = tk.PhotoImage(file=str(target))
            except tk.TclError:
                continue
            self._images[f"{generation}:{key}"] = photo
            _frame, image_label, _name_label = card
            image_label.configure(image=photo, text="", bg=COLORS["surface"])
        if self._in_flight > 0:
            self.after(50, self._poll_thumbnails)
        else:
            self._polling = False

    def _toggle(self, key: str) -> None:
        item = next((candidate for candidate in self._items if candidate.key == key), None)
        if self.selection_mode == "single":
            self._selected = {key}
        elif key in self._selected:
            self._selected.remove(key)
        else:
            self._selected.add(key)
        self._refresh_selection_styles()
        if item is not None and self.on_item_activate is not None:
            self.on_item_activate(item)
        if self.on_selection_change is not None:
            self.on_selection_change()

    def _refresh_selection_styles(self) -> None:
        for key, (frame, _image_label, _name_label) in self._cards.items():
            selected = key in self._selected
            frame.configure(
                highlightbackground=COLORS["accent"] if selected else COLORS["border"],
                highlightthickness=3 if selected else 1,
            )
        self.selection_label.configure(text=f"已选 {len(self._selected)} 张")

    def destroy(self) -> None:
        self._generation += 1
        try:
            self._executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        super().destroy()


class TreeThumbnailLoader:
    """Attach thumbnails to visible ``ttk.Treeview`` rows with one worker.

    Treeview keeps every image it is given, so eagerly attaching hundreds of
    ``PhotoImage`` objects makes scrolling expensive.  This helper decodes only
    the rows around the current viewport, stores the result in a disk cache, and
    releases UI image objects again after they leave the viewport.
    """

    def __init__(
        self,
        tree: ttk.Treeview,
        cache_dir: str | Path,
        *,
        size: tuple[int, int] = (36, 48),
        cache_subdir: str = "support_cards_list",
    ) -> None:
        self.tree = tree
        self.cache_dir = Path(cache_dir) / cache_subdir
        self.size = (max(1, int(size[0])), max(1, int(size[1])))
        self._items: dict[str, CardViewItem] = {}
        self._visible: set[str] = set()
        self._images: dict[str, tk.PhotoImage] = {}
        self._queued: set[tuple[int, str]] = set()
        self._queue: queue.Queue[tuple[int, str, str, Path]] = queue.Queue()
        self._generation = 0
        self._in_flight = 0
        self._polling = False
        self._refresh_id: str | None = None
        self._closed = False
        self._enabled = True
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="uma-list-thumbnail")
        for event_name in (
            "<MouseWheel>",
            "<Button-4>",
            "<Button-5>",
            "<ButtonRelease-1>",
            "<KeyRelease>",
            "<Configure>",
        ):
            self.tree.bind(event_name, self._schedule_refresh, add="+")
        self.tree.bind("<Destroy>", self._on_destroy, add="+")

    def set_items(self, items: list[CardViewItem]) -> None:
        self._generation += 1
        self._items = {str(index): item for index, item in enumerate(items)}
        self._visible.clear()
        self._clear_attached_images()
        self._schedule_refresh()

    def refresh(self) -> None:
        self._schedule_refresh()

    def set_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self._enabled == enabled:
            return
        self._enabled = enabled
        if not enabled:
            self._visible.clear()
            self._clear_attached_images()
            return
        self._schedule_refresh()

    def _thumbnail_path(self, key: str) -> Path:
        safe_key = "".join(char if char.isalnum() or char in "-_" else "_" for char in key)[:80]
        return self.cache_dir / f"{safe_key or 'card'}.png"

    def _schedule_refresh(self, _event=None) -> None:
        if self._closed or not self._enabled or self._refresh_id is not None:
            return
        try:
            self._refresh_id = self.tree.after(35, self._refresh_visible)
        except tk.TclError:
            self._closed = True

    def _visible_row_range(self) -> tuple[int, int]:
        count = len(self._items)
        if count == 0:
            return 0, 0
        try:
            top_fraction = float(self.tree.yview()[0])
            configured_rows = max(1, int(self.tree.cget("height")))
            style_name = str(self.tree.cget("style") or "Treeview")
            row_height = max(1, int(ttk.Style(self.tree).lookup(style_name, "rowheight") or 32))
            pixel_rows = max(1, (max(0, self.tree.winfo_height()) - 32) // row_height + 2)
        except (tk.TclError, TypeError, ValueError):
            top_fraction, configured_rows, pixel_rows = 0.0, 10, 10
        rows = max(configured_rows, pixel_rows)
        start = max(0, min(count - 1, int(top_fraction * count) - 1))
        return start, min(count, start + rows + 4)

    def _refresh_visible(self) -> None:
        self._refresh_id = None
        if self._closed or not self._enabled:
            return
        start, end = self._visible_row_range()
        self._visible = {str(index) for index in range(start, end)}
        for iid in list(self._images):
            if iid not in self._visible:
                self._remove_image(iid)
        for iid in sorted(self._visible, key=int):
            if iid in self._images:
                continue
            item = self._items.get(iid)
            if item is None:
                continue
            target = self._thumbnail_path(item.key)
            if target.is_file() and self._attach_image(iid, target):
                continue
            source = item.image_path
            if source is None or not source.is_file():
                continue
            queued_key = (self._generation, item.key)
            if queued_key in self._queued:
                continue
            self._queued.add(queued_key)
            self._in_flight += 1
            self._executor.submit(
                self._load_thumbnail,
                self._generation,
                iid,
                item.key,
                source,
                target,
            )
        if self._in_flight and not self._polling:
            self._polling = True
            try:
                self.tree.after(50, self._poll_results)
            except tk.TclError:
                self._closed = True

    def _load_thumbnail(self, generation: int, iid: str, key: str, source: Path, target: Path) -> None:
        try:
            if not target.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name(f".{target.stem}.{target.suffix[1:] or 'png'}.tmp.png")
                with Image.open(source) as image:
                    thumbnail = ImageOps.fit(
                        _thumbnail_source_rgb(image),
                        self.size,
                        method=Image.Resampling.LANCZOS,
                    )
                    thumbnail.save(temporary, format="PNG", optimize=True)
                temporary.replace(target)
            self._queue.put((generation, iid, key, target))
        except Exception:
            self._queue.put((generation, iid, key, Path()))

    def _poll_results(self) -> None:
        while True:
            try:
                generation, iid, key, target = self._queue.get_nowait()
            except queue.Empty:
                break
            self._in_flight = max(0, self._in_flight - 1)
            self._queued.discard((generation, key))
            if generation != self._generation or not target.is_file():
                continue
            if iid in self._visible and iid in self._items:
                self._attach_image(iid, target)
        if self._in_flight > 0 and not self._closed:
            try:
                self.tree.after(50, self._poll_results)
            except tk.TclError:
                self._closed = True
        else:
            self._polling = False

    def _attach_image(self, iid: str, target: Path) -> bool:
        try:
            photo = tk.PhotoImage(master=self.tree, file=str(target))
            self.tree.item(iid, image=photo)
        except tk.TclError:
            return False
        self._images[iid] = photo
        return True

    def _remove_image(self, iid: str) -> None:
        try:
            self.tree.item(iid, image="")
        except tk.TclError:
            pass
        self._images.pop(iid, None)

    def _clear_attached_images(self) -> None:
        for iid in list(self._images):
            self._remove_image(iid)

    def _on_destroy(self, event) -> None:
        if event.widget is self.tree:
            self.destroy()

    def destroy(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._generation += 1
        if self._refresh_id is not None:
            try:
                self.tree.after_cancel(self._refresh_id)
            except tk.TclError:
                pass
            self._refresh_id = None
        self._images.clear()
        try:
            self._executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
