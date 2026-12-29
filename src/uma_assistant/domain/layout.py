from __future__ import annotations

from .enums import GameDisplayMode


DISPLAY_MODE_LABELS = {
    GameDisplayMode.LANDSCAPE.value: "横屏（右侧常驻菜单布局）",
    GameDisplayMode.PORTRAIT.value: "竖屏（标准竖屏布局）",
}


def normalize_display_mode(value: str | GameDisplayMode | None) -> str:
    if isinstance(value, GameDisplayMode):
        return value.value
    candidate = str(value or "").strip().casefold()
    if candidate == GameDisplayMode.PORTRAIT.value:
        return GameDisplayMode.PORTRAIT.value
    return GameDisplayMode.LANDSCAPE.value


def display_mode_label(value: str | GameDisplayMode | None) -> str:
    return DISPLAY_MODE_LABELS[normalize_display_mode(value)]


def viewport_display_mode(width: int, height: int) -> str:
    return GameDisplayMode.PORTRAIT.value if height > width else GameDisplayMode.LANDSCAPE.value


def viewport_mode_mismatch(expected: str | GameDisplayMode | None, width: int, height: int) -> str:
    expected_mode = normalize_display_mode(expected)
    actual_mode = viewport_display_mode(width, height)
    if expected_mode == actual_mode:
        return ""
    return (
        f"游戏视口 {width}×{height} 实际为{display_mode_label(actual_mode)}，"
        f"但助手设置为{display_mode_label(expected_mode)}；请在助手设置中切换模式或调整游戏画面方向"
    )
