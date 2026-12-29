from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from uma_assistant.devices.base import NormalizedPoint
from uma_assistant.recognition.profile import ProfileOcrReader, ProfileReadResult
from uma_assistant.runtime.screenshots import save_bgra_bmp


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


@dataclass(slots=True)
class AccountProfileCaptureResult:
    read: ProfileReadResult
    clicked_profile_button: bool = False
    image_paths: list[str] | None = None


class AccountIdentificationWorkflow:
    def __init__(
        self,
        reader: ProfileOcrReader | None = None,
        click_executor=None,
        profile_button: NormalizedPoint | None = None,
    ) -> None:
        self.reader = reader or ProfileOcrReader()
        self.click_executor = click_executor
        self.profile_button = profile_button or PROFILE_MENU_BUTTON

    def _click_profile_button(self, backend) -> None:
        if self.click_executor is not None:
            self.click_executor.click(
                self.profile_button,
                action_id="account.open_profile",
                label="点击“プロフィール/トレーナー名刺”打开资料页",
                expected_page="home_menu",
            )
        else:
            backend.tap(self.profile_button)

    def read_current_or_open_profile(self, backend, screenshots_dir: str | Path) -> AccountProfileCaptureResult:
        directory = Path(screenshots_dir)
        first_capture = backend.capture_game_viewport()
        first_path = save_bgra_bmp(directory / "account-identification-current.bmp", first_capture)
        first_read = self.reader.read(first_path)
        images = [str(first_path)]
        if first_read.page == "profile":
            return AccountProfileCaptureResult(first_read, False, images)
        if first_read.page != "menu":
            return AccountProfileCaptureResult(first_read, False, images)

        self._click_profile_button(backend)
        time.sleep(1.2)
        second_capture = backend.capture_game_viewport()
        second_path = save_bgra_bmp(directory / "account-identification-profile.bmp", second_capture)
        images.append(str(second_path))
        second_read = self.reader.read(second_path)
        return AccountProfileCaptureResult(second_read, True, images)
