from __future__ import annotations

import unittest

from uma_assistant.recognition.uma_pages import classify_uma_page, is_support_detail_text
from uma_assistant.workflows.game_navigation import GamePageNavigator, NavigationError, ObservedPage


class FakeNavigationExecutor:
    def __init__(self) -> None:
        self.clicks: list[tuple[str, str]] = []

    def click(self, point, *, action_id, label, expected_page):
        self.clicks.append((action_id, expected_page))


class UmaPageClassifierTests(unittest.TestCase):
    def test_classifies_real_ocr_variants(self) -> None:
        self.assertEqual(
            classify_uma_page("ウマ持数389/575絞り込み:OFFサホートカードー覧"),
            "support_card_list",
        )
        self.assertEqual(
            classify_uma_page("固有ホーナス サポト効果 解放結贔交換 閉じる"),
            "support_card_detail",
        )
        self.assertTrue(is_support_detail_text("固有ホーナス サポト効果 閉じる"))
        self.assertEqual(
            classify_uma_page("プロフィール トレーナーID 123 456 789"),
            "profile",
        )
        self.assertEqual(classify_uma_page("ウマ娘名鑑 1コマ 全国興行 強化編成"), "home_menu")
        self.assertEqual(classify_uma_page("サホートカード 継承専用ウマ娘 育成ウマ娘"), "training_menu")
        self.assertEqual(classify_uma_page("サホートカード 強編成 保管室 一覧"), "support_menu")
        self.assertEqual(classify_uma_page("表示設定 絞り込み ソート 因子"), "display_settings")
        self.assertEqual(classify_uma_page("持ち物/変換 消費アイテム タフネス30"), "items")
        self.assertEqual(
            classify_uma_page("サポートカードー覧 レアリティー 疑順"),
            "support_card_list",
        )
        self.assertEqual(
            classify_uma_page("育成ウマ娘 才能開花 覚醒 ピース保管室 一覧・解放"),
            "training_uma_menu",
        )
        self.assertEqual(
            classify_uma_page("育成ウマ娘一覧・解放 絞り込み:OFF 入手順 降順"),
            "character_list",
        )
        self.assertEqual(
            classify_uma_page("殿堂入りウマ娘 チーム編成 特別移籍"),
            "hall_menu",
        )
        self.assertEqual(
            classify_uma_page("殿堂入りウマ娘一覧 登録数 396/540 RANK"),
            "hall_list",
        )
        self.assertEqual(
            classify_uma_page("ウマ娘詳細 スキル 継承 育成情報 閉じる"),
            "uma_detail",
        )


class GamePageNavigatorTests(unittest.TestCase):
    def test_visual_template_evidence_corrects_ocr_misclassification(self) -> None:
        self.assertEqual(
            GamePageNavigator.combine_page_evidence("support_menu", "support_card_list", 0.98),
            "support_card_list",
        )
        self.assertEqual(
            GamePageNavigator.combine_page_evidence("unknown", "profile", 0.80),
            "profile",
        )
        self.assertEqual(
            GamePageNavigator.combine_page_evidence("home", "support_menu", 0.60),
            "home",
        )
        self.assertEqual(
            GamePageNavigator.combine_page_evidence("profile", "home_menu", 0.9774),
            "profile",
        )
        self.assertEqual(
            GamePageNavigator.combine_page_evidence("character_list", "home_menu", 0.98),
            "character_list",
        )

    def _navigator(self, pages: list[str], clicks: FakeNavigationExecutor):
        iterator = iter(pages)
        return GamePageNavigator(
            backend=None,
            click_executor=clicks,
            ocr_engine=None,
            screenshots_dir="unused",
            max_unknown_probes=3,
            observer=lambda: ObservedPage(next(iterator), "", ""),
            sleep=lambda _seconds: None,
        )

    def test_navigation_to_profile_closes_detail_and_menu_layers(self) -> None:
        clicks = FakeNavigationExecutor()
        navigator = self._navigator(
            ["support_card_detail", "support_card_list", "support_menu", "home", "home_menu", "profile"],
            clicks,
        )
        result = navigator.goto_profile()
        self.assertEqual(result.page, "profile")
        self.assertEqual(
            [action for action, _page in clicks.clicks],
            [
                "navigation.detail.close",
                "navigation.support_list.back",
                "navigation.support_menu.home",
                "navigation.home.open_menu",
                "navigation.menu.open_profile",
            ],
        )

    def test_navigation_to_support_list_uses_formation_route(self) -> None:
        clicks = FakeNavigationExecutor()
        navigator = self._navigator(
            ["profile", "home_menu", "training_menu", "support_menu", "support_card_list"],
            clicks,
        )
        self.assertEqual(navigator.goto_support_list().page, "support_card_list")
        self.assertEqual(
            [action for action, _page in clicks.clicks],
            [
                "navigation.profile.home",
                "navigation.home_menu.open_formation",
                "navigation.training.open_support",
                "navigation.support.open_list",
            ],
        )

    def test_navigation_to_character_list_uses_uma_list_route(self) -> None:
        clicks = FakeNavigationExecutor()
        navigator = self._navigator(
            ["profile", "home_menu", "training_menu", "training_uma_menu", "character_list"],
            clicks,
        )
        self.assertEqual(navigator.goto_character_list().page, "character_list")
        self.assertEqual(
            [action for action, _page in clicks.clicks],
            [
                "navigation.profile.home",
                "navigation.home_menu.open_formation",
                "navigation.training.open_uma",
                "navigation.training_uma.open_list",
            ],
        )

    def test_navigation_to_hall_list_uses_hall_menu_route(self) -> None:
        clicks = FakeNavigationExecutor()
        navigator = self._navigator(
            ["profile", "home_menu", "training_menu", "hall_menu", "hall_list"],
            clicks,
        )
        self.assertEqual(navigator.goto_hall_list().page, "hall_list")
        self.assertEqual(
            [action for action, _page in clicks.clicks],
            [
                "navigation.profile.home",
                "navigation.home_menu.open_formation",
                "navigation.training.open_hall",
                "navigation.hall_menu.open_list",
            ],
        )

    def test_unknown_page_is_retried_before_stopping(self) -> None:
        clicks = FakeNavigationExecutor()
        navigator = self._navigator(["unknown", "unknown", "unknown"], clicks)
        with self.assertRaisesRegex(NavigationError, "连续 3 次无法识别"):
            navigator.goto_profile()
        self.assertEqual(clicks.clicks, [])


if __name__ == "__main__":
    unittest.main()
