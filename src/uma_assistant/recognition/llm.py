from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import tempfile
import time
from collections.abc import Callable
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from uma_assistant.runtime.resources import bundled_image_convert_script


class LlmError(RuntimeError):
    pass


def extract_json_object(text: str) -> dict[str, Any] | None:
    """Extract the first valid JSON object from plain or fenced model output."""
    candidates: list[str] = []
    fence = re.search(r"`{3}(?:json)?\s*(.*?)`{3}", text, re.IGNORECASE | re.DOTALL)
    if fence:
        candidates.append(fence.group(1))
    candidates.append(text)
    decoder = json.JSONDecoder()
    for candidate in candidates:
        for index, char in enumerate(candidate):
            if char != "{":
                continue
            try:
                value, _end = decoder.raw_decode(candidate, index)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                return value
    return None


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
        trace_callback: Callable[[dict[str, Any]], None] | None = None,
        purpose: str = "scan",
        provider: str = "openai_compatible",
    ) -> None:
        self.base_url = base_url.strip().rstrip("/")
        self.model = model.strip()
        self.api_key_env = api_key_env.strip() or "UMA_ASSISTANT_LLM_API_KEY"
        self.timeout_seconds = max(10, int(timeout_seconds))
        self.api_key = api_key.strip() if api_key else ""
        self.usage_callback = usage_callback
        self.trace_callback = trace_callback
        self.purpose = purpose
        self.provider = provider

    def _key(self) -> str:
        api_key = self.api_key or os.environ.get(self.api_key_env, "").strip()
        if not api_key:
            raise LlmError(f"API Key 未设置；请在设置页保存或设置环境变量 {self.api_key_env}")
        return api_key

    def _uses_deepseek_flash_low_cost_mode(self) -> bool:
        model = self.model.strip().casefold()
        return model == "deepseek-flash" or model.startswith("deepseek-flash-")

    def _image_detail(self, *, deepseek_flash: bool) -> str | None:
        if not deepseek_flash:
            return None
        if self.purpose in {"library_scan_support_cards", "offline_support_detail_replay"}:
            return "low"
        return None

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

    def _record_trace(
        self,
        *,
        attempt: int,
        total_attempts: int,
        success: bool,
        response_snippet: str = "",
        error: str = "",
        usage: dict[str, Any] | None = None,
        finish_reason: str = "",
        reasoning_chars: int = 0,
    ) -> None:
        if self.trace_callback is None:
            return
        usage = usage or {}
        try:
            self.trace_callback(
                {
                    "provider": self.provider,
                    "model": self.model,
                    "purpose": self.purpose,
                    "attempt": attempt + 1,
                    "total_attempts": total_attempts,
                    "success": success,
                    "response_snippet": re.sub(r"\s+", " ", response_snippet)[:500],
                    "error": error[:500],
                    "prompt_tokens": int(usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0),
                    "completion_tokens": int(usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0),
                    "finish_reason": finish_reason,
                    "reasoning_chars": int(reasoning_chars),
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
        attempts: int = 1,
    ) -> dict[str, Any]:
        if not self.base_url or not self.model:
            raise LlmError("视觉大模型地址或模型名未配置")
        api_key = self._key()
        image_url = _image_data_url(image_path)
        deepseek_flash = self._uses_deepseek_flash_low_cost_mode()
        image_detail = self._image_detail(deepseek_flash=deepseek_flash)
        total_attempts = max(1, int(attempts))
        last_error = "视觉大模型未返回可解析的 JSON 对象"
        for attempt in range(total_attempts):
            payload = {
                "model": self.model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": user_prompt},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": image_url,
                                    **({"detail": image_detail} if image_detail else {}),
                                },
                            },
                        ],
                    },
                ],
            }
            if max_tokens is not None:
                payload["max_tokens"] = max(64, int(max_tokens))
            if deepseek_flash:
                payload["thinking"] = {"type": "disabled"}
            try:
                data = self._request_chat(payload, api_key)
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", "replace")[:300]
                except Exception:
                    detail = ""
                if exc.code in {400, 404, 422} and "response_format" in payload:
                    payload.pop("response_format", None)
                    try:
                        data = self._request_chat(payload, api_key)
                    except Exception as retry_exc:
                        last_error = f"视觉大模型请求失败：{retry_exc}"
                        self._record_usage({}, success=False, error=last_error)
                        self._record_trace(attempt=attempt, total_attempts=total_attempts, success=False, error=last_error)
                        if attempt + 1 < total_attempts:
                            time.sleep(0.6 * (attempt + 1))
                            continue
                        raise LlmError(last_error) from retry_exc
                else:
                    last_error = f"视觉大模型请求失败：HTTP {exc.code} {detail}".strip()
                    self._record_usage({}, success=False, error=last_error)
                    self._record_trace(
                        attempt=attempt,
                        total_attempts=total_attempts,
                        success=False,
                        response_snippet=detail,
                        error=last_error,
                    )
                    if exc.code in {408, 409, 425, 429} or exc.code >= 500:
                        if attempt + 1 < total_attempts:
                            time.sleep(0.6 * (attempt + 1))
                            continue
                    raise LlmError(last_error) from exc
            except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
                last_error = f"视觉大模型请求失败：{exc}"
                self._record_usage({}, success=False, error=last_error)
                self._record_trace(attempt=attempt, total_attempts=total_attempts, success=False, error=last_error)
                if attempt + 1 < total_attempts:
                    time.sleep(0.6 * (attempt + 1))
                    continue
                raise LlmError(last_error) from exc

            usage = data.get("usage", {}) if isinstance(data, dict) else {}
            usage = usage if isinstance(usage, dict) else {}
            try:
                choice = data["choices"][0]
                message = choice["message"]
                content = message.get("content", "")
                reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
                finish_reason = str(choice.get("finish_reason") or "")
            except (KeyError, IndexError, TypeError) as exc:
                last_error = "视觉大模型响应缺少 message.content"
                self._record_usage(usage, success=False, error=last_error)
                self._record_trace(
                    attempt=attempt,
                    total_attempts=total_attempts,
                    success=False,
                    error=last_error,
                    usage=usage,
                )
                if attempt + 1 < total_attempts:
                    time.sleep(0.6 * (attempt + 1))
                    continue
                raise LlmError(last_error) from exc
            if content is None:
                content = ""
            reasoning_chars = len(reasoning) if isinstance(reasoning, str) else len(str(reasoning))
            if isinstance(content, dict):
                value = content
                text = json.dumps(content, ensure_ascii=False)
            else:
                if isinstance(content, list):
                    content = "".join(str(item.get("text", "")) for item in content if isinstance(item, dict))
                if not isinstance(content, str):
                    last_error = "视觉大模型返回内容不是文本或 JSON 对象"
                    self._record_usage(usage, success=False, error=last_error)
                    self._record_trace(
                        attempt=attempt,
                        total_attempts=total_attempts,
                        success=False,
                        error=last_error,
                        usage=usage,
                        finish_reason=finish_reason,
                        reasoning_chars=reasoning_chars,
                    )
                    if attempt + 1 < total_attempts:
                        time.sleep(0.6 * (attempt + 1))
                        continue
                    raise LlmError(last_error)
                text = content.strip()
                value = extract_json_object(text)
            if value is not None:
                self._record_usage(usage, success=True)
                self._record_trace(
                    attempt=attempt,
                    total_attempts=total_attempts,
                    success=True,
                    response_snippet=text,
                    usage=usage,
                    finish_reason=finish_reason,
                    reasoning_chars=reasoning_chars,
                )
                return value
            snippet = re.sub(r"\s+", " ", text)[:220]
            if finish_reason == "length":
                last_error = (
                    f"视觉大模型输出达到 max_tokens={max_tokens if max_tokens is not None else '未设置'} 上限并被截断"
                    f"（finish_reason=length，reasoning_chars={reasoning_chars}）；"
                    "请提高“最大输出 tokens”或改用非推理模型"
                )
            elif not snippet and reasoning_chars:
                last_error = (
                    f"视觉大模型返回空 content（finish_reason={finish_reason or 'unknown'}，"
                    f"reasoning_chars={reasoning_chars}）；请提高“最大输出 tokens”或改用非推理模型"
                )
            else:
                last_error = f"视觉大模型没有返回 JSON 对象；原始响应片段：{snippet or '（空）'}"
            self._record_usage(usage, success=False, error=last_error)
            self._record_trace(
                attempt=attempt,
                total_attempts=total_attempts,
                success=False,
                response_snippet=text,
                error=last_error,
                usage=usage,
                finish_reason=finish_reason,
                reasoning_chars=reasoning_chars,
            )
            if attempt + 1 < total_attempts:
                time.sleep(0.6 * (attempt + 1))
        raise LlmError(last_error)

    def _request_chat(self, payload: dict[str, Any], api_key: str) -> dict[str, Any]:
        request = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
            data = json.loads(response.read().decode("utf-8"))
        if not isinstance(data, dict):
            raise json.JSONDecodeError("响应根节点不是对象", str(data), 0)
        return data
