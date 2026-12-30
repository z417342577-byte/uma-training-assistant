from __future__ import annotations

import unittest
import json
import uuid
import shutil
from pathlib import Path
from unittest.mock import patch

from uma_assistant.recognition.llm import LlmError, VisionLlmClient, extract_json_object
from uma_assistant.recognition.profile import ProfileOcrReader, ProfileReadResult, VisionProfileInterpreter
from uma_assistant.recognition.windows_ocr import OcrLine, OcrResult, OcrWord


class FakeOcrEngine:
    def __init__(self, nickname: str = "") -> None:
        self.nickname = nickname

    def recognize(self, image_path, *, language="ja", crop=None, scale=1.0):
        if crop is None:
            return OcrResult(
                "ja",
                1883,
                1090,
                [
                    OcrLine("プ ロ フ ィ ー ル"),
                    OcrLine("トレ ー ナ ー ID"),
                    OcrLine("123 456 789"),
                ],
            )
        words = [OcrWord(char, index * 50, 20, 40, 40) for index, char in enumerate(self.nickname)]
        return OcrResult("ja", 585, 240, [OcrLine(" ".join(self.nickname), words)])


class FakeLlmInterpreter:
    def __init__(self, name: str) -> None:
        self.name = name

    def interpret(self, image_path):
        return ProfileReadResult("profile", "123456789", self.name, 0.96, str(image_path), [], used_llm=True, source="vision_llm")


class FakeLlmClient:
    def __init__(self, response: dict) -> None:
        self.response = response

    def complete_json(self, image_path, *, system_prompt, user_prompt):
        return self.response


class VisionProfileTests(unittest.TestCase):
    def test_llm_client_reports_length_truncation_with_reasoning_tokens(self) -> None:
        root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        root.mkdir(parents=True)
        image = root / "screen.png"
        image.write_bytes(b"fake-png")
        traces = []
        response = {
            "choices": [
                {
                    "finish_reason": "length",
                    "message": {"content": "", "reasoning_content": "still reasoning"},
                }
            ],
            "usage": {"prompt_tokens": 900, "completion_tokens": 700},
        }

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(response).encode("utf-8")

        try:
            client = VisionLlmClient(
                base_url="https://llm.example.invalid/v1",
                model="deepseek-flash",
                api_key="test-key",
                trace_callback=traces.append,
            )
            with patch("urllib.request.urlopen", return_value=Response()):
                with self.assertRaises(LlmError) as context:
                    client.complete_json(image, system_prompt="x", user_prompt="y", max_tokens=700)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertIn("max_tokens=700", str(context.exception))
        self.assertIn("finish_reason=length", str(context.exception))
        self.assertEqual(traces[0]["finish_reason"], "length")
        self.assertEqual(traces[0]["reasoning_chars"], len("still reasoning"))

    def test_json_extractor_handles_fences_and_trailing_text(self) -> None:
        text = 'prefix\n```json\n{"page_type":"support_card_detail","support_card":{"display_name":"[卡] チーム"}}\n```\ntrailing'
        value = extract_json_object(text)
        self.assertEqual(value["support_card"]["display_name"], "[卡] チーム")
        self.assertIsNone(extract_json_object("模型只返回了说明文字"))

    def test_llm_client_requests_json_mode_and_retries_non_json_reply(self) -> None:
        root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        root.mkdir(parents=True)
        image = root / "screen.png"
        image.write_bytes(b"fake-png")
        requests = []
        replies = [
            {"choices": [{"message": {"content": "这一帧看不清"}}], "usage": {"prompt_tokens": 100, "completion_tokens": 10}},
            {
                "choices": [
                    {
                        "message": {
                            "content": '```json\n{"page_type":"support_card_detail","support_card":{"display_name":"[卡] チーム"}}\n```'
                        }
                    }
                ],
                "usage": {"prompt_tokens": 110, "completion_tokens": 20},
            },
        ]
        callbacks = []
        traces = []

        class Response:
            def __init__(self, payload):
                self.payload = payload

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(self.payload).encode("utf-8")

        def fake_urlopen(request, timeout):
            requests.append(json.loads(request.data.decode("utf-8")))
            return Response(replies.pop(0))

        try:
            client = VisionLlmClient(
                base_url="https://llm.example.invalid/v1",
                model="vision-test",
                api_key="test-key",
                usage_callback=callbacks.append,
                trace_callback=traces.append,
            )
            with patch("urllib.request.urlopen", side_effect=fake_urlopen), patch("uma_assistant.recognition.llm.time.sleep"):
                result = client.complete_json(image, system_prompt="x", user_prompt="y", attempts=2)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertEqual(result["support_card"]["display_name"], "[卡] チーム")
        self.assertEqual(requests[0]["response_format"], {"type": "json_object"})
        self.assertNotIn("thinking", requests[0])
        self.assertNotIn("detail", requests[0]["messages"][1]["content"][1]["image_url"])
        self.assertEqual([item["success"] for item in callbacks], [False, True])
        self.assertEqual([item["success"] for item in traces], [False, True])
        self.assertIn("这一帧看不清", traces[0]["response_snippet"])
        self.assertIn("support_card_detail", traces[1]["response_snippet"])

    def test_deepseek_flash_disables_thinking_and_uses_low_image_detail(self) -> None:
        root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        root.mkdir(parents=True)
        image = root / "screen.png"
        image.write_bytes(b"fake-png")
        requests = []

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(
                    {
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {
                                            "page_type": "support_card_detail",
                                            "support_card": {"display_name": "[卡] チーム"},
                                        }
                                    )
                                }
                            }
                        ],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                    }
                ).encode("utf-8")

        def fake_urlopen(request, timeout):
            requests.append(json.loads(request.data.decode("utf-8")))
            return Response()

        try:
            client = VisionLlmClient(
                base_url="https://api.deepseek.com",
                model="deepseek-flash",
                api_key="test-key",
                provider="deepseek",
                purpose="library_scan_support_cards",
            )
            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                result = client.complete_json(image, system_prompt="x", user_prompt="y")
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertEqual(result["support_card"]["display_name"], "[卡] チーム")
        self.assertEqual(requests[0]["thinking"], {"type": "disabled"})
        image_part = requests[0]["messages"][1]["content"][1]
        self.assertEqual(image_part["image_url"]["detail"], "low")

    def test_deepseek_flash_hall_scan_disables_thinking_without_low_image_detail(self) -> None:
        root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        root.mkdir(parents=True)
        image = root / "screen.png"
        image.write_bytes(b"fake-png")
        requests = []

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(
                    {
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {
                                            "page_type": "uma_detail",
                                            "hall_of_fame": {"display_name": "テスト"},
                                        }
                                    )
                                }
                            }
                        ],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                    }
                ).encode("utf-8")

        def fake_urlopen(request, timeout):
            requests.append(json.loads(request.data.decode("utf-8")))
            return Response()

        try:
            client = VisionLlmClient(
                base_url="https://api.deepseek.com",
                model="deepseek-flash",
                api_key="test-key",
                provider="deepseek",
                purpose="library_scan_hall_of_fame",
            )
            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                result = client.complete_json(image, system_prompt="x", user_prompt="y")
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertEqual(result["hall_of_fame"]["display_name"], "テスト")
        self.assertEqual(requests[0]["thinking"], {"type": "disabled"})
        image_part = requests[0]["messages"][1]["content"][1]
        self.assertNotIn("detail", image_part["image_url"])

    def test_local_ocr_combines_id_and_cropped_nickname(self) -> None:
        reader = ProfileOcrReader(FakeOcrEngine("テストトレーナー"))
        result = reader.read("profile.bmp")
        self.assertEqual(result.page, "profile")
        self.assertEqual(result.trainer_id, "123456789")
        self.assertEqual(result.trainer_name, "テストトレーナー")
        self.assertFalse(result.used_llm)

    def test_missing_nickname_uses_configured_vision_interpreter_as_fallback(self) -> None:
        reader = ProfileOcrReader(FakeOcrEngine(""), FakeLlmInterpreter("視覚モデル名"))
        result = reader.read("profile.bmp")
        self.assertEqual(result.page, "profile")
        self.assertEqual(result.trainer_id, "123456789")
        self.assertEqual(result.trainer_name, "視覚モデル名")
        self.assertTrue(result.used_llm)
        self.assertEqual(result.source, "local_ocr+vision_llm")

    def test_vision_interpreter_validates_model_json(self) -> None:
        client = FakeLlmClient(
            {"page": "profile", "trainer_id": "123 456 789", "trainer_name": "テスト モデル", "confidence": 0.93}
        )
        interpreter = VisionProfileInterpreter(client)
        result = interpreter.interpret("profile.bmp")
        self.assertEqual(result.page, "profile")
        self.assertEqual(result.trainer_id, "123456789")
        self.assertEqual(result.trainer_name, "テストモデル")
        self.assertTrue(result.used_llm)

    def test_vision_interpreter_rejects_non_nine_digit_id(self) -> None:
        client = FakeLlmClient(
            {"page": "profile", "trainer_id": "12345", "trainer_name": "テスト", "confidence": 0.9}
        )
        result = VisionProfileInterpreter(client).interpret("profile.bmp")
        self.assertEqual(result.trainer_id, "")
        self.assertTrue(result.errors)

    def test_llm_client_without_key_fails_before_network(self) -> None:
        client = VisionLlmClient(base_url="https://example.invalid/v1", model="vision-test", api_key_env="UMA_TEST_MISSING_KEY")
        with self.assertRaisesRegex(RuntimeError, "环境变量"):
            client.complete_json("profile.bmp", system_prompt="x", user_prompt="y")

    def test_llm_usage_tokens_are_reported_to_callback(self) -> None:
        root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        root.mkdir(parents=True)
        image = root / "screen.png"
        image.write_bytes(b"not-a-real-png-but-sufficient-for-transport-test")
        callbacks = []
        response_data = {
            "choices": [{"message": {"content": json.dumps({"page": "profile", "trainer_id": "123456789", "trainer_name": "テスト", "confidence": 0.9})}}],
            "usage": {"prompt_tokens": 700, "completion_tokens": 80, "total_tokens": 780},
        }

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(response_data).encode("utf-8")

        try:
            client = VisionLlmClient(
                base_url="https://llm.example.invalid/v1",
                model="vision-test",
                api_key="test-key",
                usage_callback=callbacks.append,
                purpose="account_identify",
                provider="test-provider",
            )
            with patch("urllib.request.urlopen", return_value=Response()):
                result = client.complete_json(image, system_prompt="x", user_prompt="y")
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertEqual(result["trainer_id"], "123456789")
        self.assertEqual(callbacks[0]["total_tokens"], 780)
        self.assertEqual(callbacks[0]["purpose"], "account_identify")


if __name__ == "__main__":
    unittest.main()
