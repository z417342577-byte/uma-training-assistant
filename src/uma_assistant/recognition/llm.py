from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
from collections.abc import Callable
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from uma_assistant.runtime.resources import bundled_image_convert_script


class LlmError(RuntimeError):
    pass


def _image_data_url(image_path: str | Path) -> str:
    path = Path(image_path)
    suffix = path.suffix.lower()
    supported = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
    if suffix in supported:
        mime = supported[suffix]
        raw = path.read_bytes()
    elif suffix == ".bmp":
        script = bundled_image_convert_script()
        if script is None:
            raise LlmError("BMP 转换脚本不可用")
        temporary = Path(tempfile.gettempdir()) / f"uma-llm-{os.getpid()}-{path.stem}.png"
        completed = subprocess.run(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-InputPath", str(path.resolve()), "-OutputPath", str(temporary)],
            capture_output=True,
            timeout=30,
            check=False,
        )
        if completed.returncode != 0 or not temporary.is_file():
            raise LlmError("无法把 BMP 截图转换为 PNG")
        try:
            raw = temporary.read_bytes()
        finally:
            temporary.unlink(missing_ok=True)
        mime = "image/png"
    else:
        raise LlmError(f"不支持的大模型截图格式：{suffix}")
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


class VisionLlmClient:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key_env: str = "UMA_ASSISTANT_LLM_API_KEY",
        timeout_seconds: int = 60,
        api_key: str | None = None,
        usage_callback: Callable[[dict[str, Any]], None] | None = None,
        purpose: str = "scan",
        provider: str = "openai_compatible",
    ) -> None:
        self.base_url = base_url.strip().rstrip("/")
        self.model = model.strip()
        self.api_key_env = api_key_env.strip() or "UMA_ASSISTANT_LLM_API_KEY"
        self.timeout_seconds = max(10, int(timeout_seconds))
        self.api_key = api_key.strip() if api_key else ""
        self.usage_callback = usage_callback
        self.purpose = purpose
        self.provider = provider

    def _key(self) -> str:
        api_key = self.api_key or os.environ.get(self.api_key_env, "").strip()
        if not api_key:
            raise LlmError(f"API Key 未设置；请在设置页保存或设置环境变量 {self.api_key_env}")
        return api_key

    def _record_usage(self, usage: dict[str, Any], *, success: bool = True, error: str = "") -> None:
        if self.usage_callback is None:
            return
        try:
            prompt = int(usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0)
            completion = int(usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0)
            total = int(usage.get("total_tokens", prompt + completion) or prompt + completion)
            self.usage_callback(
                {
                    "provider": self.provider,
                    "model": self.model,
                    "purpose": self.purpose,
                    "prompt_tokens": max(0, prompt),
                    "completion_tokens": max(0, completion),
                    "total_tokens": max(0, total),
                    "success": success,
                    "error": error,
                }
            )
        except Exception:
            pass

    def test_connection(self) -> list[str]:
        api_key = self._key()
        if not self.base_url:
            raise LlmError("模型地址未配置")
        request = urllib.request.Request(
            self.base_url + "/models",
            headers={"Authorization": f"Bearer {api_key}"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                data = json.loads(response.read().decode("utf-8"))
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
            raise LlmError(f"模型连接测试失败：{exc}") from exc
        models = data.get("data", data.get("models", [])) if isinstance(data, dict) else []
        return [str(item.get("id", item)) for item in models if isinstance(item, dict) or isinstance(item, str)]

    def complete_json(
        self,
        image_path: str | Path,
        *,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        if not self.base_url or not self.model:
            raise LlmError("视觉大模型地址或模型名未配置")
        api_key = self._key()
        payload = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user_prompt},
                        {"type": "image_url", "image_url": {"url": _image_data_url(image_path)}},
                    ],
                },
            ],
        }
        if max_tokens is not None:
            payload["max_tokens"] = max(64, int(max_tokens))
        request = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                data = json.loads(response.read().decode("utf-8"))
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
            self._record_usage({}, success=False, error=str(exc))
            raise LlmError(f"视觉大模型请求失败：{exc}") from exc
        usage = data.get("usage", {}) if isinstance(data, dict) else {}
        self._record_usage(usage if isinstance(usage, dict) else {}, success=True)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LlmError("视觉大模型响应缺少 message.content") from exc
        if isinstance(content, list):
            content = "".join(str(item.get("text", "")) for item in content if isinstance(item, dict))
        if not isinstance(content, str):
            raise LlmError("视觉大模型返回内容不是文本")
        text = content.strip()
        if text.startswith("```"):
            lines = [line for line in text.splitlines() if not line.strip().startswith("```")]
            text = "\n".join(lines).strip()
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise LlmError("视觉大模型没有返回 JSON 对象")
        try:
            value = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise LlmError("视觉大模型 JSON 无法解析") from exc
        if not isinstance(value, dict):
            raise LlmError("视觉大模型 JSON 根节点必须为对象")
        return value
