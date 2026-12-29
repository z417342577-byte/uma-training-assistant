from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from uma_assistant.catalog_bot import (  # noqa: E402
    DEFAULT_USER_AGENT,
    PURE_DB_SEARCH_URL,
    UTOOLS_SKILLS_URL,
    UTOOLS_SUPPORTS_URL,
    PoliteFetcher,
    build_catalog_package,
    download_support_card_assets,
    parse_pure_db_factors,
    parse_utools_skills,
    parse_utools_support_cards,
    write_catalog_package,
)
from uma_assistant.data.catalog import load_catalog_package  # noqa: E402


def _default_version() -> str:
    return datetime.now(timezone.utc).strftime("%Y.%m.%d.1")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="抓取白色因子、技能与支援卡公开目录")
    parser.add_argument("--version", default=_default_version())
    parser.add_argument("--output", default="resources/catalog/base-catalog.json")
    parser.add_argument("--raw-dir", default="data/catalog-bot/raw")
    parser.add_argument("--image-dir", default="data/catalog-assets/support-cards")
    parser.add_argument("--index-output", default="data/shared/icon-index/support-catalog.json")
    parser.add_argument("--report", default="data/catalog-bot/last-run.json")
    parser.add_argument("--user-agent", default=DEFAULT_USER_AGENT)
    parser.add_argument("--cache-hours", type=float, default=24.0)
    parser.add_argument("--request-delay", type=float, default=1.0)
    parser.add_argument("--image-delay", type=float, default=0.25)
    parser.add_argument("--image-workers", type=int, default=4)
    parser.add_argument("--refresh", action="store_true", help="忽略文本页面缓存并重新请求")
    parser.add_argument("--refresh-images", action="store_true", help="重新下载已存在的支援卡图片")
    parser.add_argument("--skip-images", action="store_true", help="只生成目录，不下载支援卡图片")
    parser.add_argument("--max-images", type=int, default=0)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    raw_dir = Path(args.raw_dir)
    fetcher = PoliteFetcher(
        raw_dir,
        user_agent=args.user_agent,
        request_delay_seconds=args.request_delay,
        cache_max_age_hours=args.cache_hours,
        force=args.refresh,
    )
    skills_html, skills_record = fetcher.fetch_text(UTOOLS_SKILLS_URL, "utools-skills.html")
    supports_html, supports_record = fetcher.fetch_text(UTOOLS_SUPPORTS_URL, "utools-supports.html")
    factors_html, factors_record = fetcher.fetch_text(PURE_DB_SEARCH_URL, "pure-db-search.html")

    skills = parse_utools_skills(skills_html)
    support_cards = parse_utools_support_cards(supports_html)
    factor_groups = parse_pure_db_factors(factors_html)
    package, counts = build_catalog_package(
        version=args.version,
        skills=skills,
        support_cards=support_cards,
        factor_groups=factor_groups,
        snapshots={
            "skills": skills_record,
            "support_cards": supports_record,
            "white_factors": factors_record,
        },
        fetched_urls={
            "skills": UTOOLS_SKILLS_URL,
            "support_cards": UTOOLS_SUPPORTS_URL,
            "white_factors": PURE_DB_SEARCH_URL,
        },
    )
    output = write_catalog_package(Path(args.output), package)
    load_catalog_package(output)

    image_report: dict = {"skipped": True}
    if not args.skip_images:
        image_fetcher = PoliteFetcher(
            raw_dir,
            user_agent=args.user_agent,
            request_delay_seconds=args.image_delay,
            cache_max_age_hours=args.cache_hours,
            force=args.refresh_images,
        )
        image_report = download_support_card_assets(
            support_cards,
            image_fetcher,
            Path(args.image_dir),
            Path(args.index_output),
            max_images=args.max_images or None,
            workers=args.image_workers,
        )

    report = {
        "schema": "uma.catalog.bot.run.v1",
        "ran_at": datetime.now(timezone.utc).isoformat(),
        "version": args.version,
        "output": str(output.resolve()),
        "counts": counts,
        "snapshots": {
            "skills": asdict(skills_record),
            "support_cards": asdict(supports_record),
            "white_factors": asdict(factors_record),
        },
        "images": image_report,
    }
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {
        "version": args.version,
        "output": str(output),
        "counts": counts,
        "images": {
            key: value
            for key, value in image_report.items()
            if key != "failed"
        },
        "image_failures": len(image_report.get("failed", [])) if isinstance(image_report, dict) else 0,
        "report": str(report_path),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if isinstance(image_report, dict) and image_report.get("failed"):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
