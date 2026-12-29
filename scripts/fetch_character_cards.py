from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from uma_assistant.catalog_bot import DEFAULT_USER_AGENT, PoliteFetcher, extract_embedded_array  # noqa: E402


CARDS_URL = "https://xn--gck1f423k.xn--1bvt37a.tools/cards"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="抓取 U-tools 育成马娘目录和头像")
    parser.add_argument("--output", default="resources/catalog/character-cards.json")
    parser.add_argument("--raw-dir", default="data/catalog-bot/raw")
    parser.add_argument("--image-dir", default="data/catalog-assets/character-cards")
    parser.add_argument("--user-agent", default=DEFAULT_USER_AGENT)
    parser.add_argument("--cache-hours", type=float, default=24.0)
    parser.add_argument("--request-delay", type=float, default=1.0)
    parser.add_argument("--image-delay", type=float, default=0.05)
    parser.add_argument("--image-workers", type=int, default=4)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--refresh-images", action="store_true")
    parser.add_argument("--skip-images", action="store_true")
    return parser


def build_package(rows: list[dict], record) -> dict:
    items = []
    for row in rows:
        card_id = str(row.get("id") or "").strip()
        dress_id = str(row.get("dressId") or "").strip()
        character = row.get("character") if isinstance(row.get("character"), dict) else {}
        character_name = str(character.get("name") or "").strip()
        title = str(row.get("title") or "").strip()
        if not card_id or not dress_id or not character_name:
            continue
        published_at = str(row.get("publishedAt") or "")
        if published_at.startswith("$D"):
            published_at = published_at[2:]
        items.append(
            {
                "card_id": card_id,
                "dress_id": dress_id,
                "character_id": row.get("characterId"),
                "character_name": character_name,
                "title": title,
                "canonical_name": f"{title} {character_name}".strip(),
                "common_name": str(row.get("commonName") or "").strip(),
                "published_at": published_at,
                "image_url": f"https://static.kouryaku.tools/umamusume/images/cards/{dress_id}/chara_stand.png?width=128&height=160",
                "local_image": f"catalog-assets/character-cards/{dress_id}.png",
            }
        )
    items.sort(key=lambda item: item["card_id"])
    return {
        "schema": "uma.character_card_catalog.v1",
        "version": datetime.now(timezone.utc).strftime("%Y.%m.%d.1"),
        "source_url": record.url,
        "fetched_at": record.fetched_at,
        "source_sha256": record.sha256,
        "counts": {"character_card": len(items)},
        "items": items,
    }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    fetcher = PoliteFetcher(
        args.raw_dir,
        user_agent=args.user_agent,
        request_delay_seconds=args.request_delay,
        cache_max_age_hours=args.cache_hours,
        force=args.refresh,
    )
    page_html, record = fetcher.fetch_text(CARDS_URL, "utools-cards.html")
    package = build_package(extract_embedded_array(page_html, "cards"), record)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    failed: list[dict[str, str]] = []
    downloaded = 0
    if not args.skip_images:
        image_fetcher = PoliteFetcher(
            args.raw_dir,
            user_agent=args.user_agent,
            request_delay_seconds=args.image_delay,
            cache_max_age_hours=args.cache_hours,
            force=args.refresh_images,
        )
        image_dir = Path(args.image_dir)

        def fetch_one(item: dict) -> tuple[dict, bool, str]:
            attempted, error = image_fetcher.fetch_binary(item["image_url"], image_dir / f"{item['dress_id']}.png")
            return item, attempted, error

        with ThreadPoolExecutor(max_workers=max(1, args.image_workers)) as executor:
            futures = [executor.submit(fetch_one, item) for item in package["items"]]
            for future in as_completed(futures):
                item, attempted, error = future.result()
                if error:
                    failed.append({"dress_id": item["dress_id"], "error": error})
                elif attempted:
                    downloaded += 1

    print(
        json.dumps(
            {
                "output": str(output.resolve()),
                "count": package["counts"]["character_card"],
                "downloaded": downloaded,
                "failed": len(failed),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 2 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
