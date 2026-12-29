from __future__ import annotations

from dataclasses import dataclass

from uma_assistant.devices.base import NormalizedPoint


@dataclass(frozen=True, slots=True)
class AccountIdentificationStep:
    step_id: str
    description: str
    target: NormalizedPoint | None = None
    expected_page: str = ""


PROFILE_MENU_BUTTON = NormalizedPoint(0.79, 0.18)


def account_identification_steps() -> list[AccountIdentificationStep]:
    """Reference flow derived from the Japanese client home/profile screenshots.

    The coordinates are normalized against the game client viewport and are only
    executed after the matching page recognizers pass their confidence checks.
    """
    return [
        AccountIdentificationStep("return_home", "返回游戏首页", expected_page="home"),
        AccountIdentificationStep("open_side_menu", "打开右侧メニュー", expected_page="home_menu"),
        AccountIdentificationStep(
            "open_profile",
            "点击“プロフィール/トレーナー名刺”",
            target=PROFILE_MENU_BUTTON,
            expected_page="home_menu",
        ),
        AccountIdentificationStep(
            "read_profile",
            "在プロフィール页面读取トレーナーID和昵称",
            expected_page="profile",
        ),
        AccountIdentificationStep("bind_account", "按训练员 ID 与昵称匹配或创建账号并绑定任务", expected_page="profile"),
    ]
