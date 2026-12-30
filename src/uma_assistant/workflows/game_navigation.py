from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from uma_assistant.devices.base import NormalizedPoint
from uma_assistant.domain.layout import display_mode_label, normalize_display_mode
from uma_assistant.recognition.image_analysis import UiTemplateMatcher
from uma_assistant.recognition.uma_pages import classify_ocr_lines, compact_ocr_text
from uma_assistant.runtime.screenshots import save_bgra_png


class NavigationError(RuntimeError):
    pass


@dataclass(slots=True)
class ObservedPage:
    page: str
    text: str
    image_path: str
    visual_page: str = ""
    visual_score: float = 0.0


@dataclass(frozen=True, slots=True)
class NavigationClick:
    action_id: str
    label: str
    point_name: str
    fallback: tuple[float, float]


HOME_PROFILE_BUTTON = (0.79, 0.145)
HOME_MENU_BUTTON = (0.955, 0.90)
HOME_BOTTOM_BUTTON = (0.287, 0.955)
HOME_FORMATION_ENTRY = (0.17, 0.955)
TRAINING_UMA_BUTTON = (0.235, 0.61)
TRAINING_SUPPORT_BUTTON = (0.38, 0.61)
TRAINING_HALL_BUTTON = (0.235, 0.83)
TRAINING_UMA_LIST_BUTTON = (0.35, 0.683)
SUPPORT_MENU_LIST_BUTTON = (0.235, 0.772)
HALL_MENU_LIST_BUTTON = (0.3, 0.635)
LIST_BACK_BUTTON = (0.12, 0.85)
SUPPORT_DETAIL_CLOSE_BUTTON = (0.276, 0.923)
UMA_DETAIL_CLOSE_BUTTON = (0.289, 0.936)


class GamePageNavigator:
    def __init__(
        self,
        backend,
        click_executor,
        ocr_engine,
        screenshots_dir: str | Path,
        *,
        ui_pack=None,
        display_mode: str = "landscape",
        template_matcher: UiTemplateMatcher | None = None,
        use_visual_templates: bool = True,
        event_log=None,
        settle_seconds: float = 0.9,
        observe_interval_seconds: float = 0.45,
        max_unknown_probes: int = 6,
        max_action_attempts: int = 3,
        max_steps: int = 30,
        observer: Callable[[], ObservedPage] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        control=None,
    ) -> None:
        self.backend = backend
        self.click_executor = click_executor
        self.ocr_engine = ocr_engine
        self.screenshots_dir = Path(screenshots_dir)
        self.ui_pack = ui_pack
        self.display_mode = normalize_display_mode(display_mode)
        if self.display_mode == "portrait" and self.ui_pack is None and observer is None:
            raise NavigationError(
                f"缺少已标定的{display_mode_label(self.display_mode)} UI 素材包，已取消自动导航"
            )
        self.template_matcher = template_matcher
        if self.template_matcher is None and ui_pack is not None and use_visual_templates:
            self.template_matcher = UiTemplateMatcher(ui_pack)
        self.event_log = event_log
        self.settle_seconds = max(0.0, float(settle_seconds))
        self.observe_interval_seconds = max(0.0, float(observe_interval_seconds))
        self.max_unknown_probes = max(1, int(max_unknown_probes))
        self.max_action_attempts = max(1, int(max_action_attempts))
        self.max_steps = max(1, int(max_steps))
        self.observer = observer
        self.sleep = sleep
        self.control = control
        self._capture_index = 0

    @staticmethod
    def combine_page_evidence(ocr_page: str, visual_page: str, visual_score: float) -> str:
        if ocr_page == "profile":
            return "profile"
        if visual_page == "home_menu" and ocr_page not in {"", "unknown", "home", "home_menu"}:
            return ocr_page
        if visual_page and visual_score >= 0.92:
            return visual_page
        if ocr_page != "unknown":
            return ocr_page
        return visual_page or "unknown"

    def observe(self) -> ObservedPage:
        if self.control is not None:
            self.control.checkpoint("navigation:observe")
        if self.observer is not None:
            return self.observer()
        self._capture_index += 1
        captured = self.backend.capture_game_viewport()
        path = save_bgra_png(self.screenshots_dir / f"navigation-{self._capture_index:03d}.png", captured)
        try:
            result = self.ocr_engine.recognize(path, language="ja")
            lines = [line.text for line in result.lines]
        except Exception:
            ocr_page = "unknown"
            text = ""
        else:
            ocr_page = classify_ocr_lines(lines)
            text = compact_ocr_text(lines)
        visual_page = ""
        visual_score = 0.0
        if self.template_matcher is not None:
            try:
                visual = self.template_matcher.best_page(path)
            except Exception:
                visual = None
            if visual is not None:
                visual_page = visual.page
                visual_score = float(visual.score)
        observed = ObservedPage(
            self.combine_page_evidence(ocr_page, visual_page, visual_score),
            text,
            str(path),
            visual_page,
            visual_score,
        )
        if self.event_log is not None:
            self.event_log.write(
                "navigation.observed",
                "页面导航观察",
                capture_index=self._capture_index,
                display_mode=self.display_mode,
                page=observed.page,
                ocr_page=ocr_page,
                visual_page=visual_page,
                visual_score=round(visual_score, 4),
                image_path=observed.image_path,
                ocr_excerpt=observed.text[:500],
            )
        return observed

    def _point(self, action: NavigationClick) -> NormalizedPoint:
        if self.ui_pack is not None:
            if action.point_name in self.ui_pack.points:
                x, y = self.ui_pack.points[action.point_name]
            elif self.display_mode == "portrait":
                raise NavigationError(
                    f"{display_mode_label(self.display_mode)}素材包缺少点位：{action.point_name}"
                )
            else:
                x, y = action.fallback
            return NormalizedPoint(x, y)
        if self.display_mode == "portrait":
            raise NavigationError(f"缺少{display_mode_label(self.display_mode)} UI 素材包点位")
        return NormalizedPoint(*action.fallback)

    def _click(self, action: NavigationClick, current_page: str) -> None:
        if self.control is not None:
            self.control.checkpoint(f"navigation:click:{action.action_id}")
        self.click_executor.click(
            self._point(action),
            action_id=action.action_id,
            label=action.label,
            expected_page=current_page,
        )
        if self.settle_seconds > 0:
            self.sleep(self.settle_seconds)
        if self.control is not None:
            self.control.checkpoint(f"navigation:after:{action.action_id}")

    def _run(self, target_page: str, planner: Callable[[str], NavigationClick | None]) -> ObservedPage:
        attempts: dict[tuple[str, str], int] = defaultdict(int)
        unknown_probes = 0
        last_page = "unknown"
        for _step in range(self.max_steps):
            observed = self.observe()
            last_page = observed.page
            if observed.page == target_page:
                return observed
            if observed.page == "unknown":
                unknown_probes += 1
                if unknown_probes >= self.max_unknown_probes:
                    raise NavigationError(
                        f"连续 {self.max_unknown_probes} 次无法识别当前游戏页面；最后截图：{observed.image_path}"
                    )
                self.sleep(self.observe_interval_seconds)
                if self.control is not None:
                    self.control.checkpoint("navigation:retry_observe")
                continue
            unknown_probes = 0
            action = planner(observed.page)
            if action is None:
                raise NavigationError(f"当前页面 {observed.page} 没有可用的安全导航步骤")
            key = (observed.page, action.action_id)
            attempts[key] += 1
            if attempts[key] > self.max_action_attempts:
                raise NavigationError(
                    f"页面 {observed.page} 执行“{action.label}”{attempts[key] - 1} 次后仍未到达目标页 {target_page}"
                )
            self._click(action, observed.page)
        raise NavigationError(f"导航超过 {self.max_steps} 步仍未到达目标页 {target_page}，最后页面：{last_page}")

    @staticmethod
    def _profile_plan(page: str) -> NavigationClick | None:
        return {
            "home": NavigationClick("navigation.home.open_menu", "打开首页右侧菜单", "home.menu_button", HOME_MENU_BUTTON),
            "home_menu": NavigationClick("navigation.menu.open_profile", "打开个人资料页", "home.profile_button", HOME_PROFILE_BUTTON),
            "support_card_detail": NavigationClick(
                "navigation.detail.close", "关闭支援卡详情页", "support_detail.close", SUPPORT_DETAIL_CLOSE_BUTTON
            ),
            "uma_detail": NavigationClick(
                "navigation.uma_detail.close", "关闭马娘详情页", "uma_detail.close", UMA_DETAIL_CLOSE_BUTTON
            ),
            "support_card_list": NavigationClick(
                "navigation.support_list.back", "从支援卡列表返回上级", "support_list.back", LIST_BACK_BUTTON
            ),
            "support_menu": NavigationClick(
                "navigation.support_menu.home", "返回游戏首页", "home.bottom_button", HOME_BOTTOM_BUTTON
            ),
            "training_menu": NavigationClick(
                "navigation.training_menu.home", "返回游戏首页", "home.bottom_button", HOME_BOTTOM_BUTTON
            ),
            "training_uma_menu": NavigationClick(
                "navigation.training_uma_menu.home", "返回游戏首页", "home.bottom_button", HOME_BOTTOM_BUTTON
            ),
            "character_list": NavigationClick(
                "navigation.character_list.back", "从育成马娘一览返回", "support_list.back", LIST_BACK_BUTTON
            ),
            "hall_list": NavigationClick(
                "navigation.hall_list.back", "从殿堂一览返回", "support_list.back", LIST_BACK_BUTTON
            ),
            "hall_menu": NavigationClick(
                "navigation.hall_menu.home", "返回游戏首页", "home.bottom_button", HOME_BOTTOM_BUTTON
            ),
        }.get(page)

    @staticmethod
    def _support_list_plan(page: str) -> NavigationClick | None:
        return {
            "profile": NavigationClick(
                "navigation.profile.home", "确认账号后返回游戏首页", "home.bottom_button", HOME_BOTTOM_BUTTON
            ),
            "home_menu": NavigationClick(
                "navigation.home_menu.open_formation", "从首页进入强化编成", "home.formation_entry", HOME_FORMATION_ENTRY
            ),
            "home": NavigationClick(
                "navigation.home.open_formation", "打开强化编成", "home.formation_entry", HOME_FORMATION_ENTRY
            ),
            "training_menu": NavigationClick(
                "navigation.training.open_support",
                "打开支援卡菜单",
                "training.support_button",
                TRAINING_SUPPORT_BUTTON,
            ),
            "training_uma_menu": NavigationClick(
                "navigation.training_uma_menu.home", "返回游戏首页", "home.bottom_button", HOME_BOTTOM_BUTTON
            ),
            "support_menu": NavigationClick(
                "navigation.support.open_list",
                "打开支援卡一览",
                "support_menu.list_button",
                SUPPORT_MENU_LIST_BUTTON,
            ),
            "support_card_detail": NavigationClick(
                "navigation.detail.close", "关闭支援卡详情页", "support_detail.close", SUPPORT_DETAIL_CLOSE_BUTTON
            ),
            "uma_detail": NavigationClick(
                "navigation.uma_detail.close", "关闭马娘详情页", "uma_detail.close", UMA_DETAIL_CLOSE_BUTTON
            ),
        }.get(page)

    def goto_profile(self) -> ObservedPage:
        return self._run("profile", self._profile_plan)

    def goto_support_list(self) -> ObservedPage:
        return self._run("support_card_list", self._support_list_plan)

    @staticmethod
    def _character_list_plan(page: str) -> NavigationClick | None:
        return {
            "profile": NavigationClick(
                "navigation.profile.home", "确认账号后返回游戏首页", "home.bottom_button", HOME_BOTTOM_BUTTON
            ),
            "home_menu": NavigationClick(
                "navigation.home_menu.open_formation", "从首页进入强化编成", "home.formation_entry", HOME_FORMATION_ENTRY
            ),
            "home": NavigationClick(
                "navigation.home.open_formation", "打开强化编成", "home.formation_entry", HOME_FORMATION_ENTRY
            ),
            "training_menu": NavigationClick(
                "navigation.training.open_uma",
                "打开育成马娘菜单",
                "training.uma_button",
                TRAINING_UMA_BUTTON,
            ),
            "training_uma_menu": NavigationClick(
                "navigation.training_uma.open_list",
                "打开育成马娘一览",
                "training_uma_menu.list_button",
                TRAINING_UMA_LIST_BUTTON,
            ),
            "support_card_detail": NavigationClick(
                "navigation.detail.close", "关闭支援卡详情页", "support_detail.close", SUPPORT_DETAIL_CLOSE_BUTTON
            ),
            "uma_detail": NavigationClick(
                "navigation.uma_detail.close", "关闭马娘详情页", "uma_detail.close", UMA_DETAIL_CLOSE_BUTTON
            ),
            "support_card_list": NavigationClick(
                "navigation.support_list.back", "从支援卡列表返回上级", "support_list.back", LIST_BACK_BUTTON
            ),
            "support_menu": NavigationClick(
                "navigation.support_menu.home", "返回游戏首页", "home.bottom_button", HOME_BOTTOM_BUTTON
            ),
            "hall_list": NavigationClick(
                "navigation.hall_list.back", "从殿堂一览返回", "support_list.back", LIST_BACK_BUTTON
            ),
            "hall_menu": NavigationClick(
                "navigation.hall_menu.home", "返回游戏首页", "home.bottom_button", HOME_BOTTOM_BUTTON
            ),
        }.get(page)

    @staticmethod
    def _hall_list_plan(page: str) -> NavigationClick | None:
        return {
            "profile": NavigationClick(
                "navigation.profile.home", "确认账号后返回游戏首页", "home.bottom_button", HOME_BOTTOM_BUTTON
            ),
            "home_menu": NavigationClick(
                "navigation.home_menu.open_formation", "从首页进入强化编成", "home.formation_entry", HOME_FORMATION_ENTRY
            ),
            "home": NavigationClick(
                "navigation.home.open_formation", "打开强化编成", "home.formation_entry", HOME_FORMATION_ENTRY
            ),
            "training_menu": NavigationClick(
                "navigation.training.open_hall",
                "打开殿堂入马娘菜单",
                "training.hall_button",
                TRAINING_HALL_BUTTON,
            ),
            "hall_menu": NavigationClick(
                "navigation.hall_menu.open_list",
                "打开殿堂入马娘一览",
                "hall_menu.list_button",
                HALL_MENU_LIST_BUTTON,
            ),
            "character_list": NavigationClick(
                "navigation.character_list.back", "从育成马娘一览返回", "support_list.back", LIST_BACK_BUTTON
            ),
            "training_uma_menu": NavigationClick(
                "navigation.training_uma.home", "返回游戏首页", "home.bottom_button", HOME_BOTTOM_BUTTON
            ),
            "support_card_detail": NavigationClick(
                "navigation.detail.close", "关闭支援卡详情页", "support_detail.close", SUPPORT_DETAIL_CLOSE_BUTTON
            ),
            "support_card_list": NavigationClick(
                "navigation.support_list.back", "从支援卡列表返回上级", "support_list.back", LIST_BACK_BUTTON
            ),
            "support_menu": NavigationClick(
                "navigation.support_menu.home", "返回游戏首页", "home.bottom_button", HOME_BOTTOM_BUTTON
            ),
        }.get(page)

    def goto_character_list(self) -> ObservedPage:
        return self._run("character_list", self._character_list_plan)

    def goto_hall_list(self) -> ObservedPage:
        return self._run("hall_list", self._hall_list_plan)
