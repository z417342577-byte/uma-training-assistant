from __future__ import annotations

import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from uma_assistant.domain.serialization import to_primitive
from uma_assistant.runtime.event_log import EventLog
from uma_assistant.runtime.paths import AppPaths
from uma_assistant.version import VERSION


_SENSITIVE_KEY = re.compile(
    r"(api[_-]?key|authorization|password|secret|cookie|credential|access[_-]?token|refresh[_-]?token|id[_-]?token)",
    re.IGNORECASE,
)
_SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~-]{8,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
)


def redact_text(value: str) -> str:
    text = str(value)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text


def sanitize_diagnostic_value(value: Any) -> Any:
    value = to_primitive(value)
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if _SENSITIVE_KEY.search(str(key)):
                result[str(key)] = "[REDACTED]"
            else:
                result[str(key)] = sanitize_diagnostic_value(item)
        return result
    if isinstance(value, list):
        return [sanitize_diagnostic_value(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


class DiagnosticPackageBuilder:
    def __init__(self, paths: AppPaths, event_log: EventLog) -> None:
        self.paths = paths
        self.event_log = event_log

    def build(
        self,
        *,
        settings: Any,
        dashboard: dict[str, Any],
        usage_summary: dict[str, Any] | None = None,
        output_path: str | Path | None = None,
        max_events: int = 3000,
        max_screenshots: int = 40,
    ) -> Path:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        target = Path(output_path) if output_path else self.paths.exports_dir / f"uma-diagnostics-{timestamp}.zip"
        target.parent.mkdir(parents=True, exist_ok=True)
        events = [sanitize_diagnostic_value(item) for item in self.event_log.tail(max(1, int(max_events)))]
        screenshots = sorted(
            (
                item
                for item in self.paths.screenshots_dir.iterdir()
                if item.is_file() and item.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp"}
            ),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )[: max(0, int(max_screenshots))]
        screenshots.reverse()
        manifest = {
            "schema": "uma.diagnostics.bundle.v1",
            "app_version": VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "data_root": str(self.paths.root),
            "events": len(events),
            "screenshots": [item.name for item in screenshots],
            "redaction": "API keys, authorization values, cookies, passwords and secret-like strings are redacted.",
        }
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            archive.writestr(
                "settings.json",
                json.dumps(sanitize_diagnostic_value(settings), ensure_ascii=False, indent=2),
            )
            archive.writestr(
                "dashboard.json",
                json.dumps(sanitize_diagnostic_value(dashboard), ensure_ascii=False, indent=2),
            )
            if usage_summary is not None:
                archive.writestr(
                    "llm-usage.json",
                    json.dumps(sanitize_diagnostic_value(usage_summary), ensure_ascii=False, indent=2),
                )
            archive.writestr(
                "events.jsonl",
                "\n".join(json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in events) + "\n",
            )
            archive.writestr(
                "README.txt",
                "Uma Training Assistant diagnostic bundle\n\n"
                "events.jsonl contains automatic action traces, OCR excerpts, click coordinates, page classification, "
                "LLM response snippets and retry results. Screenshots are included for offline replay.\n"
                "API keys and credential-like values are redacted before archiving.\n",
            )
            for screenshot in screenshots:
                archive.write(screenshot, f"screenshots/{screenshot.name}")
        return target

    def build_for(self, *, settings: Any, dashboard: dict[str, Any], usage_summary: dict[str, Any] | None) -> Path:
        return self.build(settings=settings, dashboard=dashboard, usage_summary=usage_summary)
