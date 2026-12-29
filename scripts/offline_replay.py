from __future__ import annotations

import argparse
import json
from pathlib import Path

from uma_assistant.replay import replay_page_classification, replay_support_detail_recognition
from uma_assistant.runtime.paths import AppPaths
from uma_assistant.service import AppService


def main() -> int:
    parser = argparse.ArgumentParser(description="Replay saved Uma screenshots without touching the game")
    parser.add_argument("mode", choices=("pages", "support-details"))
    parser.add_argument("directory")
    parser.add_argument("--out", default="")
    parser.add_argument("--parse-attempts", type=int, default=3)
    args = parser.parse_args()
    output = Path(args.out) if args.out else None
    if args.mode == "pages":
        report = replay_page_classification(args.directory, output_path=output)
    else:
        service = AppService(AppPaths.discover())
        settings = service.settings()
        if not settings.llm_base_url or not settings.llm_model:
            raise SystemExit("当前助手设置中尚未配置视觉模型地址和模型名称")
        report = replay_support_detail_recognition(
            args.directory,
            service.create_llm_client(purpose="offline_support_detail_replay"),
            output_path=output,
            parse_attempts=args.parse_attempts,
        )
    if output is None:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"replay report: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
