from __future__ import annotations

import json
import os
import queue
import shutil
import threading
import unittest
import uuid
from pathlib import Path

from uma_assistant.recognition.windows_ocr import (
    OcrError,
    PersistentOcrProcess,
    WindowsOcrEngine,
    shutdown_windows_ocr_services,
)


class FakeReader:
    def __init__(self) -> None:
        self.lines: queue.Queue[str] = queue.Queue()
        self.closed = False

    def put(self, text: str) -> None:
        if not self.closed:
            self.lines.put(text)

    def readline(self) -> str:
        return self.lines.get()

    def close(self) -> None:
        self.closed = True
        self.lines.put("")


class FakeStdin:
    def __init__(self, process: "FakeProcess") -> None:
        self.process = process
        self.closed = False

    def write(self, text: str) -> int:
        if self.closed:
            raise BrokenPipeError("closed")
        self.process.handle_request(json.loads(text))
        return len(text)

    def flush(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class FakeProcess:
    next_pid = 50000

    def __init__(self, command, kwargs, *, crash_on_request: int = 0, fail_language: bool = False) -> None:
        FakeProcess.next_pid += 1
        self.pid = FakeProcess.next_pid
        self.command = command
        self.kwargs = kwargs
        self.crash_on_request = crash_on_request
        self.fail_language = fail_language
        self.requests: list[dict] = []
        self.stdin = FakeStdin(self)
        self.stdout = FakeReader()
        self.stderr = FakeReader()
        self._alive = True

    def handle_request(self, request: dict) -> None:
        self.requests.append(request)
        if self.crash_on_request and len(self.requests) == self.crash_on_request:
            self._alive = False
            self.stdout.put("")
            return
        if self.fail_language:
            self.stdout.put(json.dumps({"id": request["id"], "ok": False, "error": "language unavailable"}) + "\n")
            return
        response = {
            "id": request["id"],
            "ok": True,
            "language": request.get("language", "ja"),
            "image_width": 640,
            "image_height": 480,
            "lines": [
                {
                    "text": "プロフィール",
                    "words": [{"text": "プロフィール", "x": 10, "y": 20, "width": 100, "height": 20}],
                }
            ],
        }
        self.stdout.put(json.dumps(response, ensure_ascii=False) + "\n")

    def poll(self):
        return None if self._alive else 1

    def terminate(self) -> None:
        self._alive = False
        self.stdout.close()
        self.stderr.close()

    def kill(self) -> None:
        self.terminate()

    def wait(self, timeout=None) -> int:
        return 1


class WindowsOcrPersistentProcessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        self.script = self.root / "windows_ocr.ps1"
        self.script.write_text("# fake server\n", encoding="utf-8")
        self.image = self.root / "screen.png"
        self.image.write_bytes(b"fake-image")

    def tearDown(self) -> None:
        shutdown_windows_ocr_services()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_reuses_one_hidden_process_for_multiple_requests(self) -> None:
        created: list[FakeProcess] = []

        def factory(command, **kwargs):
            process = FakeProcess(command, kwargs)
            created.append(process)
            return process

        manager = PersistentOcrProcess(self.script, process_factory=factory, request_timeout=2)
        engine = WindowsOcrEngine(self.script, process=manager)
        first = engine.recognize(self.image, language="ja")
        second = engine.recognize(self.image, language="ja", crop=(10, 20, 300, 100), scale=3.0)

        self.assertEqual(len(created), 1)
        self.assertEqual(len(created[0].requests), 2)
        self.assertEqual(created[0].requests[1]["crop"], [10, 20, 300, 100])
        self.assertEqual(created[0].requests[1]["scale"], 3.0)
        self.assertIn("-NonInteractive", created[0].command)
        self.assertIn("-Server", created[0].command)
        if os.name == "nt":
            self.assertTrue(created[0].kwargs["creationflags"] & PersistentOcrProcess.CREATE_NO_WINDOW)
            self.assertEqual(created[0].kwargs["startupinfo"].wShowWindow, 0)
        self.assertEqual(first.image_width, 640)
        self.assertEqual(second.lines[0].text, "プロフィール")
        manager.close()

    def test_restarts_worker_after_crash_and_retries_same_request(self) -> None:
        created: list[FakeProcess] = []

        def factory(command, **kwargs):
            process = FakeProcess(command, kwargs, crash_on_request=2 if not created else 0)
            created.append(process)
            return process

        manager = PersistentOcrProcess(self.script, process_factory=factory, request_timeout=2)
        engine = WindowsOcrEngine(self.script, process=manager)
        engine.recognize(self.image)
        result = engine.recognize(self.image, crop=(1, 2, 3, 4), scale=2.0)

        self.assertEqual(len(created), 2)
        self.assertEqual(len(created[0].requests), 2)
        self.assertEqual(len(created[1].requests), 1)
        self.assertEqual(created[1].requests[0]["crop"], [1, 2, 3, 4])
        self.assertEqual(result.lines[0].text, "プロフィール")
        self.assertEqual(manager.start_count, 2)
        manager.close()

    def test_business_error_does_not_restart_worker(self) -> None:
        created: list[FakeProcess] = []

        def factory(command, **kwargs):
            process = FakeProcess(command, kwargs, fail_language=True)
            created.append(process)
            return process

        manager = PersistentOcrProcess(self.script, process_factory=factory, request_timeout=2)
        engine = WindowsOcrEngine(self.script, process=manager)
        with self.assertRaisesRegex(OcrError, "language unavailable"):
            engine.recognize(self.image)
        self.assertEqual(len(created), 1)
        self.assertEqual(manager.start_count, 1)
        manager.close()

    def test_shared_engine_instances_reuse_same_manager(self) -> None:
        first = WindowsOcrEngine(self.script, shared=True)
        second = WindowsOcrEngine(self.script, shared=True)
        self.assertIs(first._process, second._process)


if __name__ == "__main__":
    unittest.main()
