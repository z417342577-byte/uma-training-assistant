from __future__ import annotations

import json
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from uma_assistant.recognition.inventory_scanner import SUPPORT_DETAIL_CROP, VisionInventoryScanner
from uma_assistant.recognition.image_analysis import UiTemplateMatcher
from uma_assistant.recognition.uma_pages import classify_ocr_lines, compact_ocr_text
from uma_assistant.recognition.windows_ocr import WindowsOcrEngine
from uma_assistant.runtime.screenshots import crop_rgb_png
from uma_assistant.workflows.game_navigation import GamePageNavigator


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp"}


def _natural_key(path: Path) -> list[Any]:
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", path.name)]


def _image_files(directory: str | Path) -> list[Path]:
    root = Path(directory)
    if not root.is_dir():
        raise ValueError(f"回放目录不存在：{root}")
    return sorted((item for item in root.iterdir() if item.is_file() and item.suffix.lower() in IMAGE_SUFFIXES), key=_natural_key)


def _write_report(path: str | Path | None, report: dict[str, Any]) -> None:
    if path is None:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def replay_page_classification(
    directory: str | Path,
    *,
    ocr_engine=None,
    ui_pack=None,
    template_matcher=None,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    engine = ocr_engine or WindowsOcrEngine()
    matcher = template_matcher or (UiTemplateMatcher(ui_pack) if ui_pack is not None else None)
    frames: list[dict[str, Any]] = []
    for image in _image_files(directory):
        try:
            result = engine.recognize(image, language="ja")
            text = compact_ocr_text(line.text for line in result.lines)
            ocr_page = classify_ocr_lines(line.text for line in result.lines)
            visual_page = ""
            visual_score = 0.0
            if matcher is not None:
                try:
                    visual = matcher.best_page(image)
                except Exception:
                    visual = None
                if visual is not None:
                    visual_page = visual.page
                    visual_score = float(visual.score)
            page = GamePageNavigator.combine_page_evidence(ocr_page, visual_page, visual_score)
            frames.append(
                {
                    "file": image.name,
                    "page": page,
                    "ocr_page": ocr_page,
                    "visual_page": visual_page,
                    "visual_score": round(visual_score, 4),
                    "ocr_excerpt": text[:800],
                    "error": "",
                }
            )
        except Exception as exc:
            frames.append(
                {
                    "file": image.name,
                    "page": "unknown",
                    "ocr_page": "unknown",
                    "visual_page": "",
                    "visual_score": 0.0,
                    "ocr_excerpt": "",
                    "error": str(exc),
                }
            )
    report = {
        "schema": "uma.replay.pages.v1",
        "directory": str(Path(directory).resolve()),
        "frames": frames,
        "counts": {page: sum(1 for item in frames if item["page"] == page) for page in sorted({item["page"] for item in frames})},
    }
    _write_report(output_path, report)
    return report


def _detail_candidates(directory: str | Path) -> list[Path]:
    images = _image_files(directory)
    matched = [
        item
        for item in images
        if re.fullmatch(r"scan-support-detail-\d+\.png", item.name, re.IGNORECASE)
    ]
    if matched:
        return matched
    return [item for item in images if not item.stem.endswith("-crop")]


def replay_support_detail_recognition(
    directory: str | Path,
    llm_client,
    *,
    ocr_engine=None,
    ui_pack=None,
    display_mode: str = "landscape",
    max_tokens: int = 1600,
    output_path: str | Path | None = None,
    parse_attempts: int = 3,
    max_frames: int = 300,
    sleep_fn=time.sleep,
) -> dict[str, Any]:
    root = Path(directory)
    ocr = ocr_engine or WindowsOcrEngine()
    scanner = VisionInventoryScanner(
        llm_client,
        ocr_engine=ocr,
        ui_pack=ui_pack,
        display_mode=display_mode,
        max_tokens=max_tokens,
        parse_attempts=max(1, int(parse_attempts)),
    )
    detail_crop = scanner._box("support_detail.crop", SUPPORT_DETAIL_CROP)
    system_prompt, user_prompt = scanner._support_detail_prompt()
    records: list[dict[str, Any]] = []
    warnings: list[str] = []
    frames = _detail_candidates(root)[: max(1, int(max_frames))]
    temp_dir = Path(tempfile.gettempdir()) / f"uma-replay-{uuid.uuid4().hex}"
    temp_dir.mkdir(parents=True, exist_ok=True)
    try:
        for index, frame in enumerate(frames):
            crop_path = frame
            crop_sibling = frame.with_name(f"{frame.stem}-crop{frame.suffix}")
            if crop_sibling.is_file():
                crop_path = crop_sibling
            elif frame.suffix.lower() == ".png":
                try:
                    crop_path = crop_rgb_png(frame, temp_dir / f"{index + 1:04d}-crop.png", detail_crop)
                except Exception:
                    crop_path = frame
            ocr_hint, ocr_text = scanner._detail_ocr_context(frame)
            entry = None
            last_error = ""
            for attempt in range(1, scanner.parse_attempts + 1):
                prompt = user_prompt
                if attempt > 1:
                    prompt += "\n上一次回复未通过结构校验，请重新读取当前图片并只返回规定 JSON 对象。"
                if ocr_hint:
                    prompt += f"\nWindows OCR 辅助线索（可能有误，请与图像核对）：{ocr_hint}"
                try:
                    data = llm_client.complete_json(
                        crop_path,
                        system_prompt=system_prompt,
                        user_prompt=prompt,
                        max_tokens=max_tokens,
                        attempts=1,
                    )
                except Exception as exc:
                    last_error = str(exc)
                    if attempt < scanner.parse_attempts:
                        sleep_fn(min(0.4 * attempt, 1.5))
                    continue
                raw_card = scanner._support_card_payload(data)
                if raw_card is None:
                    last_error = "响应缺少 support_card 对象"
                    if attempt < scanner.parse_attempts:
                        sleep_fn(min(0.4 * attempt, 1.5))
                    continue
                raw_card.setdefault("card_name", raw_card.get("display_name") or raw_card.get("name") or raw_card.get("title"))
                entry = scanner._normalize_entry("support_cards", raw_card)
                if entry is not None:
                    break
                last_error = "卡名缺失、过长或结构无效"
                if attempt < scanner.parse_attempts:
                    sleep_fn(min(0.4 * attempt, 1.5))
            if entry is None:
                warnings.append(f"{frame.name}：{last_error or '识别失败'}")
                continue
            entry["metadata"]["replay_file"] = frame.name
            entry["metadata"]["ocr_page"] = classify_ocr_lines(ocr_text)
            records.append(entry)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
    report = {
        "schema": "uma.replay.support_details.v1",
        "directory": str(root.resolve()),
        "frames": len(frames),
        "parsed": len(records),
        "failed": len(warnings),
        "records": records,
        "warnings": warnings,
    }
    _write_report(output_path, report)
    return report
