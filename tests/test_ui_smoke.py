from __future__ import annotations

import os
import shutil
import time
import unittest
import uuid
from pathlib import Path

from uma_assistant.runtime.paths import AppPaths
from uma_assistant.service import AppService


@unittest.skipUnless(os.name == "nt", "desktop smoke test targets Windows")
class DesktopSmokeTests(unittest.TestCase):
    def test_all_pages_instantiate_and_refresh(self) -> None:
        temp_path = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        temp_path.mkdir(parents=True)
        try:
            from uma_assistant.ui import DesktopApp

            app = DesktopApp(AppService(AppPaths(temp_path)))
            app.withdraw()
            try:
                app.update_idletasks()
                expected = {"home", "tasks", "formations", "devices", "stamina", "library", "runtime", "usage", "storage", "logs", "settings"}
                self.assertEqual(set(app.pages), expected)
                for page_id in expected:
                    app.show_page(page_id)
                    app.update_idletasks()
            finally:
                app.destroy()
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def test_all_pages_remain_accessible_at_minimum_window_size(self) -> None:
        from uma_assistant.ui import DesktopApp

        temp_path = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        temp_path.mkdir(parents=True)
        try:
            app = DesktopApp(AppService(AppPaths(temp_path)))
            app.attributes("-alpha", 0.0)
            app.geometry("1100x700+0+0")
            try:
                app.update()
                for page_id, page in app.pages.items():
                    app.show_page(page_id)
                    app.update()
                    viewport = app.page_viewports[page_id]
                    self.assertFalse(
                        viewport.h_scroll.winfo_ismapped(),
                        f"{page_id} 在最小窗口下仍需要横向滚动",
                    )
                    self.assertLessEqual(page.winfo_reqwidth(), viewport.canvas.winfo_width() + 1)
                    if page.winfo_reqheight() > viewport.canvas.winfo_height() + 1:
                        self.assertTrue(
                            viewport.v_scroll.winfo_ismapped(),
                            f"{page_id} 内容超出窗口但纵向滚动条未显示",
                        )
                app.show_page("settings")
                app.update()
                viewport = app.page_viewports["settings"]
                viewport.canvas.yview_moveto(1.0)
                app.update()
                self.assertGreaterEqual(viewport.canvas.yview()[1], 0.99)
            finally:
                app.destroy()
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def test_support_card_grid_paginates_filters_and_caches_thumbnail(self) -> None:
        import tkinter as tk

        from PIL import Image

        from uma_assistant.ui.card_grid import CardGridView, CardViewItem

        temp_path = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        temp_path.mkdir(parents=True)
        try:
            source = temp_path / "card.png"
            Image.new("RGBA", (300, 400), (120, 60, 20, 255)).save(source)
            root = tk.Tk()
            root.withdraw()
            try:
                grid = CardGridView(root, temp_path / "cache", page_size=2, columns=2)
                grid.set_items(
                    [
                        CardViewItem("a", "[卡一] 速度", "SSR · 速度", "SSR", source, metadata={"rarity": "SSR", "command": "速度"}),
                        CardViewItem("b", "[卡二] 耐力", "SR · 耐力", "SR", source, metadata={"rarity": "SR", "command": "耐力"}),
                        CardViewItem("c", "[卡三] 力量", "R · 力量", "R", source, metadata={"rarity": "R", "command": "力量"}),
                    ]
                )
                grid.update_idletasks()
                self.assertEqual(len(grid._cards), 2)
                self.assertEqual(grid.page_label.cget("text"), "1 / 2")
                grid._change_page(1)
                self.assertEqual(list(grid._cards), ["c"])
                grid.search_var.set("速度")
                grid._apply_filter()
                self.assertEqual([item.key for item in grid._filtered], ["a"])
                grid.clear_selection()
                grid._toggle("a")
                self.assertEqual([item.key for item in grid.selected_items()], ["a"])
                deadline = time.time() + 5
                while time.time() < deadline and not (temp_path / "cache" / "support_cards" / "a.png").is_file():
                    root.update()
                    time.sleep(0.05)
                self.assertTrue((temp_path / "cache" / "support_cards" / "a.png").is_file())
            finally:
                root.destroy()
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def test_support_card_list_attaches_visible_row_thumbnails_lazily(self) -> None:
        import tkinter as tk
        from tkinter import ttk

        from PIL import Image

        from uma_assistant.ui.card_grid import CardViewItem, TreeThumbnailLoader
        from uma_assistant.ui.theme import configure_styles

        temp_path = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        temp_path.mkdir(parents=True)
        try:
            source = temp_path / "card.png"
            Image.new("RGBA", (300, 400), (120, 60, 20, 255)).save(source)
            root = tk.Tk()
            root.withdraw()
            configure_styles(root)
            try:
                tree = ttk.Treeview(
                    root,
                    columns=("name",),
                    show=("tree", "headings"),
                    height=6,
                    style="SupportCard.Treeview",
                )
                tree.heading("#0", text="卡面")
                tree.heading("name", text="卡名")
                tree.pack()
                tree.insert("", "end", iid="0", values=("[卡一] 速度",))
                tree.insert("", "end", iid="1", values=("[卡二] 耐力",))
                loader = TreeThumbnailLoader(tree, temp_path / "cache")
                loader.set_items(
                    [
                        CardViewItem("a", "[卡一] 速度", "SSR · 速度", "SSR", source),
                        CardViewItem("b", "[卡二] 耐力", "SR · 耐力", "SR", source),
                    ]
                )
                deadline = time.time() + 5
                while time.time() < deadline:
                    root.update()
                    if loader._images.get("0") is not None and loader._images.get("1") is not None:
                        break
                    time.sleep(0.05)
                self.assertTrue((temp_path / "cache" / "support_cards_list" / "a.png").is_file())
                self.assertTrue((temp_path / "cache" / "support_cards_list" / "b.png").is_file())
                self.assertTrue(tree.item("0", "image"))
                self.assertTrue(tree.item("1", "image"))
                loader.destroy()
            finally:
                root.destroy()
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def test_support_deck_editor_friend_catalog_filter_and_round_trip(self) -> None:
        from uma_assistant.domain.models import OwnedSupportCard
        from uma_assistant.ui import DesktopApp

        temp_path = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        temp_path.mkdir(parents=True)
        try:
            service = AppService(AppPaths(temp_path))
            account_id = service.accounts.create("编成测试")
            catalog_models = service.catalog.list_models("support_card")[:8]
            for index, model in enumerate(catalog_models[:6]):
                service.account_library.upsert_support_card(
                    OwnedSupportCard(
                        account_id=account_id,
                        card_id=f"own_{index}",
                        display_name=model.canonical_name,
                        rarity=str(model.metadata.get("rarity", "")),
                        card_type=str(model.metadata.get("command", "")),
                        level=50,
                        limit_break=4,
                    )
                )
            app = DesktopApp(service)
            app.withdraw()
            try:
                app.show_page("formations")
                app.update_idletasks()
                page = app.pages["formations"]
                self.assertEqual(len(page.support_deck._frames), 6)
                self.assertEqual(len(page._support_owned_view_items), 6)
                for index in range(5):
                    page._activate_support_picker_item(page.support_grid._items[index])
                self.assertEqual(len(page.support_deck.own_choices()), 5)

                page._set_support_library_mode("friend")
                self.assertEqual(len(page.support_grid._items), 427)
                rarity_counts: dict[str, int] = {}
                for rarity in ("SSR", "SR", "R"):
                    page._set_support_rarity_filter(rarity)
                    rarity_counts[rarity] = len(page.support_grid._items)
                    self.assertTrue(all(item.badge == rarity for item in page.support_grid._items))
                self.assertEqual(sum(rarity_counts.values()), 427)
                page._set_support_rarity_filter("全部")
                own_names = {choice.display_name for choice in page.support_deck.own_choices()}
                friend_item = next(item for item in page.support_grid._items if item.title not in own_names)
                page._activate_support_picker_item(friend_item)
                self.assertIsNotNone(page.support_deck.friend_choice())

                page._save_support_formation()
                presets = service.formations.list_support(account_id)
                self.assertEqual(len(presets), 1)
                self.assertEqual(presets[0].metadata.get("schema"), "uma.support_formation.v2")
                self.assertEqual(len(presets[0].own_card_ids), 5)

                page._clear_support_deck()
                page.support_formation_combo.set(next(iter(page._support_formation_map)))
                page._load_selected_support_formation()
                self.assertEqual(len(page.support_deck.own_choices()), 5)
                self.assertIsNotNone(page.support_deck.friend_choice())
            finally:
                app.destroy()
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def test_runtime_preview_follows_detected_landscape_and_portrait_orientation(self) -> None:
        from uma_assistant.devices.base import CapturedViewport
        from uma_assistant.ui import DesktopApp

        class FakeBackend:
            def __init__(self, width: int, height: int) -> None:
                self.width = width
                self.height = height

            def capture_game_viewport(self):
                return CapturedViewport(
                    self.width,
                    self.height,
                    self.width * 4,
                    "bgra",
                    bytes([255, 0, 0, 255]) * (self.width * self.height),
                )

        temp_path = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        temp_path.mkdir(parents=True)
        try:
            service = AppService(AppPaths(temp_path))
            app = DesktopApp(service)
            app.attributes("-alpha", 0.0)
            app.geometry("1240x800+0+0")
            try:
                app.show_page("runtime")
                app.update()
                page = app.pages["runtime"]

                service.connect_startup_backend = lambda: (FakeBackend(640, 360), None)
                page._refresh_screen()
                app.update()
                self.assertEqual(page.detected_display_mode, "landscape")
                self.assertEqual(int(page.preview_panel.cget("width")), 360)
                self.assertIn("横屏", page.screen_status.cget("text"))
                self.assertGreater(page.preview_image.width(), page.preview_image.height())
                self.assertLessEqual(page.preview_image.width(), page.preview_label.winfo_width())

                service.connect_startup_backend = lambda: (FakeBackend(360, 640), None)
                page._refresh_screen()
                app.update()
                self.assertEqual(page.detected_display_mode, "portrait")
                self.assertEqual(int(page.preview_panel.cget("width")), 260)
                self.assertIn("竖屏", page.screen_status.cget("text"))
                self.assertGreater(page.preview_image.height(), page.preview_image.width())
                self.assertLessEqual(page.preview_image.height(), page.preview_label.winfo_height())
            finally:
                app.destroy()
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def test_task_page_dropdowns_select_character_skin_and_scenario(self) -> None:
        from PIL import Image

        from uma_assistant.domain.models import OwnedCharacterCard
        from uma_assistant.ui import DesktopApp

        temp_path = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        temp_path.mkdir(parents=True)
        try:
            service = AppService(AppPaths(temp_path))
            account_id = service.accounts.create("任务选择测试")
            service.set_current_account(account_id)
            service.account_library.upsert_character(
                OwnedCharacterCard(
                    account_id=account_id,
                    item_id="char_special",
                    display_name="スペシャルウィーク",
                    rarity="3",
                    variant="[スペシャルドリーマー]",
                )
            )
            service.account_library.upsert_character(
                OwnedCharacterCard(
                    account_id=account_id,
                    item_id="char_verxina",
                    display_name="[青藍なるアネモネ] ヴィルシーナ",
                    rarity="3",
                    variant="",
                )
            )
            avatar_dir = temp_path / "catalog-assets" / "character-cards"
            avatar_dir.mkdir(parents=True, exist_ok=True)
            Image.new("RGBA", (128, 160), (180, 90, 120, 255)).save(avatar_dir / "100101.png")
            Image.new("RGBA", (128, 160), (90, 130, 180, 255)).save(avatar_dir / "109010.png")

            app = DesktopApp(service)
            app.attributes("-alpha", 0.0)
            app.geometry("1240x800+0+0")
            try:
                app.show_page("tasks")
                app.update()
                page = app.pages["tasks"]
                self.assertEqual(len(page.character_dropdown.options), 2)
                self.assertEqual(len(page.scenario_dropdown.options), 15)

                page.scenario_dropdown.open_popup()
                app.update()
                tree = page.scenario_dropdown._popup_tree
                self.assertIsNotNone(tree)
                index = next(
                    index
                    for index, option in enumerate(page.scenario_dropdown._popup_filtered)
                    if option.value == "grand_masters"
                )
                tree.selection_set(str(index))
                app.update()
                self.assertEqual(page.vars["scenario_id"].get(), "grand_masters")
                self.assertIn("グランドマスターズ", page.scenario_dropdown.button.cget("text"))

                page.character_dropdown.open_popup()
                app.update()
                tree = page.character_dropdown._popup_tree
                self.assertIsNotNone(tree)
                deadline = time.time() + 4
                while time.time() < deadline:
                    app.update()
                    if page.character_dropdown._popup_loader is None or len(page.character_dropdown._popup_loader._images) >= 2:
                        break
                    time.sleep(0.05)
                self.assertEqual(len(page.character_dropdown._popup_filtered), 2)
                self.assertEqual(len(page.character_dropdown._popup_loader._images), 2)
                index = next(
                    index
                    for index, option in enumerate(page.character_dropdown._popup_filtered)
                    if option.value == "char_special"
                )
                tree.selection_set(str(index))
                app.update()
                self.assertEqual(page.vars["character_id"].get(), "char_special")
                self.assertIn("スペシャルウィーク", page.character_dropdown.button.cget("text"))
                self.assertIn("スペシャルドリーマー", page.character_dropdown.button.cget("text"))

                page.scenario_dropdown.open_popup()
                app.update()
                self.assertIsNotNone(page.scenario_dropdown._popup_close_button)
                page.scenario_dropdown._popup_close_button.invoke()
                app.update()
                self.assertIsNone(page.scenario_dropdown._popup)

                page.character_dropdown.open_popup()
                app.update()
                self.assertIsNotNone(page.character_dropdown._popup)
                app.event_generate("<ButtonPress-1>", x=5, y=5)
                app.update()
                self.assertIsNone(page.character_dropdown._popup)
            finally:
                app.destroy()
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def test_task_page_manual_game_setup_flags_persist(self) -> None:
        from tkinter import ttk

        from uma_assistant.ui import DesktopApp

        temp_path = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        temp_path.mkdir(parents=True)
        try:
            service = AppService(AppPaths(temp_path))
            app = DesktopApp(service)
            app.attributes("-alpha", 0.0)
            app.geometry("1240x800+0+0")
            try:
                app.show_page("tasks")
                app.update()
                page = app.pages["tasks"]
                self.assertIn("game_support", page.vars)
                self.assertEqual(page.vars["max_rounds"].get(), "1")
                self.assertEqual(page.vars["max_alarm_per_run"].get(), "5")
                self.assertIsInstance(page.number_entries["max_rounds"], ttk.Spinbox)
                self.assertIsInstance(page.number_entries["max_alarm_per_run"], ttk.Spinbox)
                self.assertEqual(str(page.number_entries["max_rounds"].cget("state")), "normal")
                self.assertEqual(str(page.number_entries["max_alarm_per_run"].cget("state")), "normal")
                page.number_entries["max_rounds"].delete(0, "end")
                page.number_entries["max_rounds"].insert(0, "3")
                page.number_entries["max_alarm_per_run"].delete(0, "end")
                page.number_entries["max_alarm_per_run"].insert(0, "2")
                app.update()
                self.assertEqual(page.vars["max_rounds"].get(), "3")
                self.assertEqual(page.vars["max_alarm_per_run"].get(), "2")
                page.vars["game_inheritance"].set(True)
                page.vars["game_support"].set(True)
                task = page._task_from_form()
                service.save_task(task)
                loaded = service.tasks.get(task.task_id)
                self.assertTrue(loaded.game_inheritance_preset_ready)
                self.assertTrue(loaded.game_support_preset_ready)
                self.assertEqual(loaded.max_rounds, 3)
                self.assertEqual(loaded.max_alarm_per_run, 2)

                page._new_task()
                self.assertFalse(page.vars["game_inheritance"].get())
                self.assertFalse(page.vars["game_support"].get())
                self.assertEqual(page.vars["max_rounds"].get(), "1")
                self.assertEqual(page.vars["max_alarm_per_run"].get(), "5")
                page._load_task(loaded)
                self.assertTrue(page.vars["game_inheritance"].get())
                self.assertTrue(page.vars["game_support"].get())
                self.assertEqual(page.vars["max_rounds"].get(), "3")
                self.assertEqual(page.vars["max_alarm_per_run"].get(), "2")
            finally:
                app.destroy()
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def test_formation_presets_tab_fits_window_and_scrolls_actions_at_minimum_size(self) -> None:
        from uma_assistant.ui import DesktopApp

        temp_path = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        temp_path.mkdir(parents=True)
        try:
            app = DesktopApp(AppService(AppPaths(temp_path)))
            app.attributes("-alpha", 0.0)
            try:
                app.geometry("1243x831+0+0")
                app.show_page("formations")
                app.update()
                page = app.pages["formations"]
                page.notebook.select(page.tab_presets)
                for _ in range(6):
                    app.update_idletasks()
                    app.update()
                viewport = app.page_viewports["formations"]
                self.assertFalse(viewport.h_scroll.winfo_ismapped())
                self.assertFalse(viewport.v_scroll.winfo_ismapped())

                app.geometry("1100x700+0+0")
                for _ in range(6):
                    app.update_idletasks()
                    app.update()
                self.assertFalse(viewport.h_scroll.winfo_ismapped())
                self.assertTrue(viewport.v_scroll.winfo_ismapped())
                region = [float(value) for value in str(viewport.canvas.cget("scrollregion")).split()]
                self.assertGreaterEqual(region[3], page.winfo_reqheight() - 1)

                viewport.canvas.yview_moveto(1.0)
                app.update()
                canvas_bottom = viewport.canvas.winfo_rooty() + viewport.canvas.winfo_height()
                for button in (page.preset_save_button, page.preset_manage_button):
                    button_bottom = button.winfo_rooty() + button.winfo_height()
                    self.assertGreaterEqual(button.winfo_rooty(), viewport.canvas.winfo_rooty())
                    self.assertLessEqual(button_bottom, canvas_bottom + 2)
            finally:
                app.destroy()
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def test_character_library_one_click_clear_only_removes_current_account(self) -> None:
        from unittest.mock import patch

        from uma_assistant.domain.models import OwnedCharacterCard
        from uma_assistant.ui import DesktopApp

        temp_path = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        temp_path.mkdir(parents=True)
        try:
            service = AppService(AppPaths(temp_path))
            account_id = service.accounts.create("待清理账号")
            other_account = service.accounts.create("其他账号")
            service.set_current_account(account_id)
            for item_id, display_name in (("wrong_1", "误识别一"), ("wrong_2", "误识别二")):
                service.account_library.upsert_character(
                    OwnedCharacterCard(account_id, item_id, display_name, "SSR", "[测试]", 0, "")
                )
            service.account_library.upsert_character(
                OwnedCharacterCard(other_account, "other", "其他账号马娘", "SSR", "", 0, "")
            )
            app = DesktopApp(service)
            app.attributes("-alpha", 0.0)
            app.geometry("1240x800+0+0")
            try:
                app.show_page("formations")
                app.update()
                page = app.pages["formations"]
                page.notebook.select(page.tab_characters)
                app.update()
                self.assertEqual(str(page.clear_character_button.cget("text")), "一键清理库数据")
                self.assertEqual(len(page.trees["characters"].get_children()), 2)

                with patch("uma_assistant.ui.app.messagebox.askyesno", return_value=True) as confirm, patch(
                    "uma_assistant.ui.app.messagebox.showinfo"
                ):
                    page._clear_character_library()
                    app.update()
                confirm.assert_called_once()
                self.assertEqual(service.account_library.list_characters(account_id), [])
                self.assertEqual(len(service.account_library.list_characters(other_account)), 1)
                self.assertEqual(page.trees["characters"].get_children(), ())
            finally:
                app.destroy()
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def test_general_settings_auto_completed_hall_toggle_persists(self) -> None:
        from uma_assistant.ui import DesktopApp

        temp_path = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        temp_path.mkdir(parents=True)
        try:
            service = AppService(AppPaths(temp_path))
            app = DesktopApp(service)
            app.withdraw()
            try:
                app.show_page("settings")
                app.update_idletasks()
                page = app.pages["settings"]
                self.assertFalse(page.auto_add_completed_hall.get())
                page.auto_add_completed_hall.set(True)
                page._save_settings("general", show_message=False)
                self.assertTrue(service.settings().auto_add_completed_hall)
                page.auto_add_completed_hall.set(False)
                page._save_settings("general", show_message=False)
                self.assertFalse(service.settings().auto_add_completed_hall)
            finally:
                app.destroy()
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def test_trainer_ability_dialog_saves_and_formation_combo_lists_preset(self) -> None:
        from uma_assistant.ui import DesktopApp
        from uma_assistant.ui.app import TrainerAbilityPresetDialog

        temp_path = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        temp_path.mkdir(parents=True)
        try:
            service = AppService(AppPaths(temp_path))
            account_id = service.accounts.create("能力预设账号")
            service.set_current_account(account_id)
            app = DesktopApp(service)
            app.attributes("-alpha", 0.0)
            app.geometry("1240x800+0+0")
            try:
                app.update()
                changed: list[str] = []
                dialog = TrainerAbilityPresetDialog(app, service, account_id, on_changed=lambda: changed.append("changed"))
                try:
                    dialog.name_var.set("自动能力组合")
                    dialog.enabled_var.set(True)
                    dialog.duration_var.set("90")
                    for ability_id in (
                        "compatibility_bonus",
                        "general_factor_lottery",
                        "acquired_factor_boost",
                        "race_retry_increase",
                    ):
                        dialog._ability_vars[ability_id].set(True)
                    dialog._save()
                finally:
                    dialog._close()
                presets = service.trainer_ability_presets.list(account_id)
                self.assertEqual(len(presets), 1)
                self.assertEqual(presets[0].name, "自动能力组合")
                self.assertEqual(presets[0].required_total_points, 11)
                self.assertEqual(presets[0].duration_minutes, 90)
                self.assertEqual(changed, ["changed"])

                app.show_page("formations")
                app.update()
                page = app.pages["formations"]
                page._refresh_data()
                self.assertIn(presets[0].preset_id, page._trainer_ability_preset_map.values())
                self.assertTrue(page.preset_trainer_ability_combo.cget("values"))
            finally:
                app.destroy()
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def test_global_checkbutton_theme_uses_checkmark_icons(self) -> None:
        import tkinter as tk
        from tkinter import ttk

        from PIL import ImageTk

        from uma_assistant.ui.theme import configure_styles

        root = tk.Tk()
        root.withdraw()
        try:
            configure_styles(root)
            style = ttk.Style(root)
            layout = str(style.layout("TCheckbutton"))
            self.assertIn("Warm.Checkbutton.indicator", layout)
            self.assertEqual(len(root._uma_checkbox_icons), 4)
            unchecked = ImageTk.getimage(root._uma_checkbox_icons[0]).convert("RGBA")
            checked = ImageTk.getimage(root._uma_checkbox_icons[1]).convert("RGBA")
            self.assertNotEqual(unchecked.tobytes(), checked.tobytes())
            # Selected indicator is accent-colored with a light check mark.
            colors = {color for _count, color in checked.getcolors(maxcolors=100000) or []}
            self.assertTrue(any(red > 180 and green < 140 and blue < 120 and alpha > 200 for red, green, blue, alpha in colors))
            self.assertTrue(any(red > 220 and green > 220 and blue > 220 and alpha > 200 for red, green, blue, alpha in colors))
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
