from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .llm import LlmError, VisionLlmClient
from .windows_ocr import OcrResult, WindowsOcrEngine


TRAINER_ID_PATTERN = re.compile(r"(?<!\d)(\d{3})\s+(\d{3})\s+(\d{3})(?!\d)")


@dataclass(slots=True)
class ProfileReadResult:
    page: str
    trainer_id: str = ""
    trainer_name: str = ""
    confidence: float = 0.0
    image_path: str = ""
    errors: list[str] = field(default_factory=list)
    raw_text: str = ""
    used_llm: bool = False
    source: str = "local_ocr"


class VisionProfileInterpreter:
    SYSTEM_PROMPT = (
        "你是《赛马娘》日语客户端的画面信息抽取器。只提取屏幕中明确可见的内容，不要猜测。"
        "只返回一个 JSON 对象，字段固定为 page、trainer_id、trainer_name、confidence。"
        "page 只能是 home_menu、profile、unknown。"
        "trainer_id 是プロフィール页面的训练员 ID，只保留 9 位数字；看不到时返回空字符串。"
        "trainer_name 只复制训练员昵称原文，不添加解释或空格；看不到时返回空字符串。"
    )

    def __init__(self, client: VisionLlmClient) -> None:
        self.client = client

    def interpret(self, image_path: str | Path) -> ProfileReadResult:
        data = self.client.complete_json(
            image_path,
            system_prompt=self.SYSTEM_PROMPT,
            user_prompt="识别当前游戏页面，并严格返回 JSON。",
        )
        page = str(data.get("page", "unknown")).strip().lower()
        page = page if page in {"home_menu", "profile", "unknown"} else "unknown"
        if page == "home_menu":
            page = "menu"
        trainer_id = "".join(char for char in str(data.get("trainer_id", "")) if char.isdigit())
        if trainer_id and not re.fullmatch(r"\d{9}", trainer_id):
            trainer_id = ""
        trainer_name = "".join(str(data.get("trainer_name", "")).strip().split())
        if len(trainer_name) > 40 or any(char in trainer_name for char in "\r\n\t{}"):
            trainer_name = ""
        try:
            confidence = min(max(float(data.get("confidence", 0.0)), 0.0), 1.0)
        except (TypeError, ValueError):
            confidence = 0.0
        errors: list[str] = []
        if page == "profile" and (not trainer_id or not trainer_name):
            errors.append("视觉模型未能同时读取训练员 ID 与昵称")
        if page == "unknown":
            errors.append("视觉模型未能确认当前页面")
        return ProfileReadResult(
            page,
            trainer_id,
            trainer_name,
            confidence,
            str(image_path),
            errors,
            used_llm=True,
            source="vision_llm",
        )


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


class ProfileOcrReader:
    def __init__(self, engine: WindowsOcrEngine | None = None, llm_interpreter: VisionProfileInterpreter | Any | None = None) -> None:
        self.engine = engine or WindowsOcrEngine()
        self.llm_interpreter = llm_interpreter

    @staticmethod
    def _extract_trainer_id(result: OcrResult, image_width: int) -> str:
        for line in result.lines:
            match = TRAINER_ID_PATTERN.search(unicodedata.normalize("NFKC", line.text))
            if not match:
                continue
            if image_width and line.words:
                center = sum(word.x for word in line.words) / len(line.words)
                if center > image_width * 0.55:
                    continue
            return "".join(match.groups())
        return ""

    @staticmethod
    def _extract_nickname(crop_result: OcrResult) -> str:
        candidates: list[str] = []
        for line in crop_result.lines:
            if line.words:
                ordered = "".join(word.text for word in sorted(line.words, key=lambda item: item.x))
            else:
                ordered = line.text
            compact = _compact(ordered)
            if compact and not compact.isdigit():
                candidates.append(compact)
        return max(candidates, key=len) if candidates else ""

    def read(self, image_path: str | Path) -> ProfileReadResult:
        path = Path(image_path)
        full = self.engine.recognize(path, language="ja")
        raw_text = "\n".join(line.text for line in full.lines)
        compact = _compact(raw_text)
        trainer_id = self._extract_trainer_id(full, full.image_width)
        if trainer_id and "プロフィール" in compact:
            nickname = ""
            if full.image_width > 0 and full.image_height > 0:
                width = full.image_width
                height = full.image_height
                crop = (
                    round(width * 0.22),
                    round(height * 0.06),
                    round(width * 0.105),
                    round(height * 0.08),
                )
                crop_result = self.engine.recognize(path, language="ja", crop=crop, scale=3.0)
                nickname = self._extract_nickname(crop_result)
            if not nickname and self.llm_interpreter is not None:
                try:
                    llm_result = self.llm_interpreter.interpret(path)
                    if llm_result.page == "profile" and llm_result.trainer_id == trainer_id and llm_result.trainer_name:
                        return ProfileReadResult(
                            "profile",
                            trainer_id,
                            llm_result.trainer_name,
                            llm_result.confidence,
                            str(path),
                            [],
                            raw_text,
                            True,
                            "local_ocr+vision_llm",
                        )
                except (LlmError, OSError, ValueError) as exc:
                    return ProfileReadResult("profile", trainer_id, nickname, 0.90, str(path), [f"昵称 OCR 缺失，视觉模型回退失败：{exc}"], raw_text)
            confidence = 0.99 if nickname else 0.90
            errors = [] if nickname else ["昵称区域未识别到可靠文字"]
            return ProfileReadResult("profile", trainer_id, nickname, confidence, str(path), errors, raw_text)
        if "トレーナー名刺" in compact or ("プロフィール" in compact and "トレーナー" in compact):
            return ProfileReadResult("menu", confidence=0.92, image_path=str(path), raw_text=raw_text)
        if self.llm_interpreter is not None:
            try:
                return self.llm_interpreter.interpret(path)
            except (LlmError, OSError, ValueError) as exc:
                return ProfileReadResult("unknown", image_path=str(path), errors=[f"页面无法确定性识别，视觉模型回退失败：{exc}"], raw_text=raw_text)
        return ProfileReadResult("unknown", image_path=str(path), errors=["当前画面不是已标定的菜单或资料页"], raw_text=raw_text)
