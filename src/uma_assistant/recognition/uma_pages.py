from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable


def compact_ocr_text(lines: Iterable[str]) -> str:
    text = "".join(unicodedata.normalize("NFKC", str(line)) for line in lines)
    return re.sub(r"\s+", "", text)


def normalize_ocr_marks(text: str) -> str:
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))
    for dash in ("‐", "‑", "‒", "–", "—", "―", "−", "-"):
        compact = compact.replace(dash, "ー")
    return compact


def _has_support_card_mark(text: str) -> bool:
    return any(mark in text for mark in ("サポートカード", "サホートカード", "サポトカード", "サホトカード"))


def is_support_detail_text(text: str) -> bool:
    normalized = normalize_ocr_marks(text)
    if "固有" in normalized and any(mark in normalized for mark in ("ボーナス", "ホーナス", "ホーナ")):
        return True
    return "サポ" in normalized and "効果" in normalized and "閉じる" in normalized


def is_uma_detail_text(text: str) -> bool:
    normalized = normalize_ocr_marks(text)
    return "ウマ娘" in normalized and "詳細" in normalized and any(
        mark in normalized for mark in ("継承", "育成情報", "スキル", "閉じる")
    )


def classify_uma_page(raw_text: str) -> str:
    """Classify the Japanese client page from OCR text without guessing on unknown frames."""
    text = normalize_ocr_marks(raw_text)
    if not text:
        return "unknown"

    if re.search(r"(?<!\d)\d{9}(?!\d)", text) and "プロフィール" in text:
        return "profile"
    if is_uma_detail_text(text):
        return "uma_detail"
    if is_support_detail_text(text) or "解放結晶交換" in text or "解放結贔交換" in text:
        return "support_card_detail"
    if "表示設定" in text and any(mark in text for mark in ("絞り込み", "ソート", "因子")):
        return "display_settings"
    if "消費アイテム" in text and any(mark in text for mark in ("持ち物/変換", "強化アイテム", "タフネス")):
        return "items"
    has_count = "持数" in text or "所持数" in text
    has_sort = any(mark in text for mark in ("絞", "ソート", "レアリティ", "疑順", "降順"))
    if _has_support_card_mark(text) and (
        (has_count and has_sort)
        or (any(mark in text for mark in ("レアリティ", "疑順", "降順")) and ("ー覧" in text or "一覧" in text))
    ):
        return "support_card_list"
    if "育成ウマ" in text and ("一覧" in text or "ー覧" in text) and any(
        mark in text for mark in ("絞", "り込み", "入手順", "レアリティ")
    ):
        return "character_list"
    if "育成ウマ" in text and any(mark in text for mark in ("才能開花", "覚醒", "ピース保管室", "一覧・解放", "一覧・解")):
        return "training_uma_menu"
    if _has_support_card_mark(text) and any(mark in text for mark in ("継承専用", "殿堂入り", "育成ウマ娘")):
        return "training_menu"
    if "殿堂入りウマ娘" in text and ("チーム編成" in text or "特別移籍" in text):
        return "hall_menu"
    if "登録数" in text and "RANK" in text.upper():
        return "hall_list"
    if _has_support_card_mark(text) and any(mark in text for mark in ("強化編成", "保管室", "編成")):
        return "support_menu"
    if "持ち物" in text and ("プロフィール" in text or "トレーナー" in text):
        return "home_menu"
    if "メニュー" in text and ("トロフィー" in text or "クレーンゲーム" in text or "トレーニングパス" in text):
        return "home_menu"
    if "ウマ娘名鑑" in text and ("1コマ" in text or "全国興行" in text or "アイテムリクエスト" in text):
        return "home_menu"
    if "ホーム" in text and any(mark in text for mark in ("ストーリー", "レース", "ガチャ", "育成")):
        return "home"
    return "unknown"


def classify_ocr_lines(lines: Iterable[str]) -> str:
    return classify_uma_page(compact_ocr_text(lines))
