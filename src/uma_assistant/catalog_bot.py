from __future__ import annotations

import hashlib
import html as html_lib
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


UTOOLS_BASE_URL = "https://xn--gck1f423k.xn--1bvt37a.tools"
UTOOLS_SKILLS_URL = f"{UTOOLS_BASE_URL}/skills"
UTOOLS_SUPPORTS_URL = f"{UTOOLS_BASE_URL}/supports/rankings/friendship"
PURE_DB_SEARCH_URL = "https://uma.pure-db.com/ja-jp/search"
SUPPORT_IMAGE_URL = "https://static.kouryaku.tools/umamusume/images/supports/{card_id}/full.png?width=420&height=400"
DEFAULT_USER_AGENT = (
    "UmaTrainingAssistantDataBot/0.1 "
    "(+https://github.com/z417342577-byte/uma-training-assistant)"
)

PURE_DB_FACTOR_HEADINGS = {
    "白因子（共通スキル）": "common_skill",
    "白因子（レース）": "race",
    "白因子（シナリオ）": "scenario",
    "その他因子": "other",
}

SUPPORT_RARITIES = {1: "R", 2: "SR", 3: "SSR"}
SUPPORT_COMMANDS = {
    0: "speed",
    1: "stamina",
    2: "power",
    3: "guts",
    4: "wisdom",
    5: "friend",
    6: "group",
}


class CatalogBotError(RuntimeError):
    pass


class CatalogParseError(CatalogBotError):
    pass


@dataclass(frozen=True, slots=True)
class FetchRecord:
    url: str
    cache_path: str
    sha256: str
    fetched_at: str
    from_cache: bool
    byte_length: int


class PoliteFetcher:
    def __init__(
        self,
        raw_dir: str | Path,
        *,
        user_agent: str = DEFAULT_USER_AGENT,
        timeout_seconds: float = 30.0,
        request_delay_seconds: float = 1.0,
        cache_max_age_hours: float = 24.0,
        force: bool = False,
        opener=urllib.request.urlopen,
    ) -> None:
        self.raw_dir = Path(raw_dir)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.user_agent = user_agent
        self.timeout_seconds = max(1.0, float(timeout_seconds))
        self.request_delay_seconds = max(0.0, float(request_delay_seconds))
        self.cache_max_age_seconds = max(0.0, float(cache_max_age_hours)) * 3600.0
        self.force = bool(force)
        self._opener = opener
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._last_request_at = 0.0
        self._lock = threading.RLock()

    def _wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            remaining = self.request_delay_seconds - (now - self._last_request_at)
            if remaining > 0:
                time.sleep(remaining)
                now = time.monotonic()
            self._last_request_at = now

    def _request(self, url: str, *, headers: dict[str, str] | None = None, method: str = "GET"):
        self._wait()
        request_headers = {"User-Agent": self.user_agent, "Accept": "*/*"}
        request_headers.update(headers or {})
        request = urllib.request.Request(url, headers=request_headers, method=method)
        return self._opener(request, timeout=self.timeout_seconds)

    def _robots_for(self, url: str) -> urllib.robotparser.RobotFileParser | None:
        parsed = urllib.parse.urlsplit(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        with self._lock:
            if origin in self._robots:
                return self._robots[origin]
            robots_url = f"{origin}/robots.txt"
            try:
                with self._request(robots_url) as response:
                    text = response.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as exc:
                if exc.code in {401, 403}:
                    self._robots[origin] = None
                    return None
                if exc.code != 404:
                    raise CatalogBotError(f"读取 robots.txt 失败：{robots_url} HTTP {exc.code}") from exc
                text = ""
            except (OSError, urllib.error.URLError) as exc:
                raise CatalogBotError(f"读取 robots.txt 失败：{robots_url} {exc}") from exc
            parser = urllib.robotparser.RobotFileParser()
            parser.parse(text.splitlines())
            self._robots[origin] = parser
            return parser

    def ensure_allowed(self, url: str) -> None:
        parser = self._robots_for(url)
        if parser is None:
            if "static.kouryaku.tools" not in url:
                raise CatalogBotError(f"站点 robots.txt 禁止自动访问：{url}")
            return
        if not parser.can_fetch(self.user_agent, url):
            raise CatalogBotError(f"robots.txt 不允许当前爬虫访问：{url}")

    @staticmethod
    def _sha256(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    def fetch_text(self, url: str, cache_name: str) -> tuple[str, FetchRecord]:
        self.ensure_allowed(url)
        target = self.raw_dir / cache_name
        meta_path = self.raw_dir / f"{cache_name}.meta.json"
        meta: dict[str, Any] = {}
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                meta = {}
        if target.is_file() and not self.force:
            age = time.time() - target.stat().st_mtime
            if age <= self.cache_max_age_seconds:
                raw = target.read_bytes()
                return raw.decode("utf-8-sig"), FetchRecord(
                    url,
                    str(target),
                    self._sha256(raw),
                    str(meta.get("fetched_at") or datetime.fromtimestamp(target.stat().st_mtime, timezone.utc).isoformat()),
                    True,
                    len(raw),
                )
        headers: dict[str, str] = {}
        if target.is_file():
            if meta.get("etag"):
                headers["If-None-Match"] = str(meta["etag"])
            if meta.get("last_modified"):
                headers["If-Modified-Since"] = str(meta["last_modified"])
        try:
            with self._request(url, headers=headers) as response:
                raw = response.read()
                etag = response.headers.get("ETag", "")
                last_modified = response.headers.get("Last-Modified", "")
        except urllib.error.HTTPError as exc:
            if exc.code == 304 and target.is_file():
                raw = target.read_bytes()
                fetched_at = datetime.now(timezone.utc).isoformat()
                meta["fetched_at"] = fetched_at
                meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
                return raw.decode("utf-8-sig"), FetchRecord(url, str(target), self._sha256(raw), fetched_at, True, len(raw))
            raise CatalogBotError(f"下载失败：{url} HTTP {exc.code}") from exc
        except (OSError, urllib.error.URLError) as exc:
            raise CatalogBotError(f"下载失败：{url} {exc}") from exc
        fetched_at = datetime.now(timezone.utc).isoformat()
        digest = self._sha256(raw)
        temporary = target.with_suffix(target.suffix + ".part")
        temporary.write_bytes(raw)
        temporary.replace(target)
        meta = {
            "url": url,
            "sha256": digest,
            "fetched_at": fetched_at,
            "byte_length": len(raw),
            "etag": etag,
            "last_modified": last_modified,
            "user_agent": self.user_agent,
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return raw.decode("utf-8-sig"), FetchRecord(url, str(target), digest, fetched_at, False, len(raw))

    def fetch_binary(self, url: str, target: str | Path) -> tuple[bool, str]:
        self.ensure_allowed(url)
        destination = Path(target)
        if destination.is_file() and destination.stat().st_size > 0 and not self.force:
            return False, ""
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self._request(url) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            return True, f"HTTP {exc.code}"
        except (OSError, urllib.error.URLError) as exc:
            return True, str(exc)
        if not raw:
            return True, "响应为空"
        temporary = destination.with_suffix(destination.suffix + ".part")
        temporary.write_bytes(raw)
        temporary.replace(destination)
        return True, ""


def _decode_next_flight(page_html: str) -> str:
    marker = re.compile(r"self\.__next_f\.push\(\[1,")
    decoder = json.JSONDecoder()
    chunks: list[str] = []
    for match in marker.finditer(page_html):
        try:
            value, _end = decoder.raw_decode(page_html[match.end():])
        except json.JSONDecodeError:
            continue
        if isinstance(value, str):
            chunks.append(value)
    if not chunks:
        raise CatalogParseError("页面中未找到 Next.js 数据流")
    return "".join(chunks)


def extract_embedded_array(page_html: str, key: str) -> list[dict[str, Any]]:
    stream = _decode_next_flight(page_html)
    marker = f'"{key}":['
    index = stream.find(marker)
    if index < 0:
        raise CatalogParseError(f"Next.js 数据中缺少数组：{key}")
    value, _end = json.JSONDecoder().raw_decode(stream, index + len(f'"{key}":'))
    if not isinstance(value, list):
        raise CatalogParseError(f"字段 {key} 不是数组")
    return [item for item in value if isinstance(item, dict)]


def parse_utools_skills(page_html: str) -> list[dict[str, Any]]:
    rows = extract_embedded_array(page_html, "skills")
    valid = [row for row in rows if row.get("id") is not None and str(row.get("skillName", "")).strip()]
    if not valid:
        raise CatalogParseError("U-tools 技能数组为空")
    return valid


def parse_utools_support_cards(page_html: str) -> list[dict[str, Any]]:
    rows = extract_embedded_array(page_html, "supportCards")
    valid = [row for row in rows if row.get("id") is not None and str(row.get("title", "")).strip()]
    if not valid:
        raise CatalogParseError("U-tools 支援卡数组为空")
    return valid


def _extract_hidden_labels(page_html: str, heading: str) -> list[str]:
    heading_index = page_html.find(heading)
    if heading_index < 0:
        raise CatalogParseError(f"pure-db 页面缺少分组：{heading}")
    hidden_index = page_html.find('<div class="hidden">', heading_index)
    if hidden_index < 0 or hidden_index - heading_index > 2000:
        raise CatalogParseError(
            f"pure-db 页面未返回 {heading} 的公开候选；请确认使用已标识的爬虫 User-Agent"
        )
    start = hidden_index + len('<div class="hidden">')
    fragment = page_html[start:]
    end_candidates = [
        position
        for position in (
            fragment.find("<button"),
            fragment.find('<div class="flex flex-col gap-y-0.5">'),
            fragment.find('<div class="flex flex-col gap-2">'),
        )
        if position >= 0
    ]
    segment = fragment[: min(end_candidates)] if end_candidates else fragment[:30000]
    labels: list[str] = []
    seen: set[str] = set()
    for raw in re.findall(r"<div>(.*?)</div>", segment, re.DOTALL):
        text = html_lib.unescape(re.sub(r"<[^>]+>", "", raw)).strip()
        if text and text not in seen:
            seen.add(text)
            labels.append(text)
    if not labels:
        raise CatalogParseError(f"pure-db 分组没有解析到因子：{heading}")
    return labels


def parse_pure_db_factors(page_html: str) -> dict[str, list[str]]:
    return {
        factor_type: _extract_hidden_labels(page_html, heading)
        for heading, factor_type in PURE_DB_FACTOR_HEADINGS.items()
    }


def _stable_factor_id(factor_type: str, name: str) -> str:
    digest = hashlib.sha1(f"{factor_type}|{name}".encode("utf-8")).hexdigest()[:16]
    return f"white_factor_{factor_type}_{digest}"


def _provenance(url: str, record: FetchRecord) -> dict[str, Any]:
    return {
        "source_url": url,
        "fetched_at": record.fetched_at,
        "content_sha256": record.sha256,
        "user_agent": DEFAULT_USER_AGENT,
    }


def build_catalog_package(
    *,
    version: str,
    skills: list[dict[str, Any]],
    support_cards: list[dict[str, Any]],
    factor_groups: dict[str, list[str]],
    snapshots: dict[str, FetchRecord],
    fetched_urls: dict[str, str],
) -> tuple[dict[str, Any], dict[str, int]]:
    skills_provenance = _provenance(fetched_urls["skills"], snapshots["skills"])
    supports_provenance = _provenance(fetched_urls["support_cards"], snapshots["support_cards"])
    factors_provenance = _provenance(fetched_urls["white_factors"], snapshots["white_factors"])
    items: list[dict[str, Any]] = []
    skill_by_name: dict[str, str] = {}

    for row in skills:
        name = str(row.get("skillName", "")).strip()
        skill_id = str(row.get("id"))
        internal_id = f"skill_{skill_id}"
        skill_by_name[name] = internal_id
        aliases = []
        kana = str(row.get("skillNameKana") or "").strip()
        if kana and kana != name:
            aliases.append(kana)
        metadata = {
            "source": "utools",
            "u_tools_id": row.get("id"),
            "rarity_id": row.get("rarity"),
            "group_id": row.get("groupId"),
            "group_rate": row.get("groupRate"),
            "grade_value": row.get("gradeValue"),
            "skill_category_id": row.get("skillCategory"),
            "tag_ids": [part for part in str(row.get("tagId") or "").split("/") if part],
            "activate_lot": row.get("activateLot"),
            "icon_id": row.get("iconId"),
            "image_url": (
                f"https://static.kouryaku.tools/umamusume/images/skills/{row.get('iconId')}.webp?width=96"
                if row.get("iconId") is not None
                else ""
            ),
            "need_skill_point": row.get("needSkillPoint"),
            "description": row.get("skillDesc"),
            "effect_patterns": row.get("effectPatterns") or [],
            "character_card_id": row.get("characterCardId"),
            "card_ids": row.get("cardIds"),
            "support_card_ids": row.get("supportCardIds"),
            "skill_name_kana": kana or None,
            "popularity_params": row.get("popularityParams") or [],
        }
        items.append(
            {
                "internal_id": internal_id,
                "canonical_japanese_name": name,
                "category": "skill",
                "aliases": aliases,
                "provenance": [skills_provenance],
                "enabled": True,
                "metadata": metadata,
            }
        )

    for row in support_cards:
        card_id = str(row.get("id"))
        character_name = str(row.get("name", "")).strip()
        title = str(row.get("title", "")).strip()
        canonical_name = f"{title} {character_name}".strip()
        aliases = [value for value in (character_name, title.strip("[]"), f"{title}{character_name}") if value and value != canonical_name]
        rarity_id = int(row.get("rarity") or 0)
        command_id = int(row.get("command") or 0)
        published_at = str(row.get("publishedAt") or "")
        if published_at.startswith("$D"):
            published_at = published_at[2:]
        metadata = {
            "source": "utools",
            "u_tools_id": row.get("id"),
            "character_name": character_name,
            "title": title,
            "rarity_id": rarity_id,
            "rarity": SUPPORT_RARITIES.get(rarity_id, ""),
            "command_id": command_id,
            "command": SUPPORT_COMMANDS.get(command_id, ""),
            "published_at": published_at,
            "is_event": bool(row.get("ev")),
            "image_url": SUPPORT_IMAGE_URL.format(card_id=card_id),
            "local_image": f"catalog-assets/support-cards/{card_id}.png",
            "tables": row.get("tables") or [],
            "characters": row.get("characters") or [],
            "unique_effect": row.get("uniqueEffect"),
        }
        items.append(
            {
                "internal_id": f"support_card_{card_id}",
                "canonical_japanese_name": canonical_name,
                "category": "support_card",
                "aliases": list(dict.fromkeys(aliases)),
                "provenance": [supports_provenance],
                "enabled": True,
                "metadata": metadata,
            }
        )

    for factor_type in ("common_skill", "race", "scenario", "other"):
        for name in factor_groups.get(factor_type, []):
            related_skill_id = skill_by_name.get(name, "") if factor_type == "common_skill" else ""
            provenance = [factors_provenance]
            if related_skill_id:
                provenance.append(skills_provenance)
            items.append(
                {
                    "internal_id": _stable_factor_id(factor_type, name),
                    "canonical_japanese_name": name,
                    "category": "white_factor",
                    "aliases": [],
                    "provenance": provenance,
                    "enabled": True,
                    "metadata": {
                        "source": "pure_db",
                        "factor_type": factor_type,
                        "related_skill_internal_id": related_skill_id or None,
                    },
                }
            )

    items.sort(key=lambda item: (item["category"], item["internal_id"]))
    counts = {
        "skill": len(skills),
        "support_card": len(support_cards),
        "white_factor": sum(len(values) for values in factor_groups.values()),
        "white_factor_common_skill": len(factor_groups.get("common_skill", [])),
        "white_factor_race": len(factor_groups.get("race", [])),
        "white_factor_scenario": len(factor_groups.get("scenario", [])),
        "white_factor_other": len(factor_groups.get("other", [])),
    }
    package = {
        "schema": "uma.catalog.package.v1",
        "version": version,
        "source": "utools+pure_db",
        "notes": (
            "由公开页面抓取：U-tools 技能与支援卡，pure-db 白因子候选。"
            "支援卡图片不属于此 JSON，由抓取器单独下载到本地 data 目录。"
        ),
        "sources": {
            "skills": skills_provenance,
            "support_cards": supports_provenance,
            "white_factors": factors_provenance,
        },
        "counts": counts,
        "items": items,
    }
    return package, counts


def write_catalog_package(path: str | Path, package: dict[str, Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".part")
    temporary.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(target)
    return target


def download_support_card_assets(
    cards: list[dict[str, Any]],
    fetcher: PoliteFetcher,
    image_dir: str | Path,
    index_path: str | Path,
    *,
    max_images: int | None = None,
    workers: int = 4,
) -> dict[str, Any]:
    from uma_assistant.recognition.image_analysis import VisualFingerprintIndex, difference_hash

    directory = Path(image_dir)
    directory.mkdir(parents=True, exist_ok=True)
    index_target = Path(index_path)
    index = VisualFingerprintIndex.load(index_target) if index_target.is_file() else VisualFingerprintIndex()
    selected = cards[: max_images] if max_images and max_images > 0 else cards
    downloaded = 0
    skipped = 0
    failed: list[dict[str, Any]] = []
    def fetch_one(row: dict[str, Any]) -> tuple[dict[str, Any], Path, bool, str]:
        card_id = str(row.get("id"))
        url = SUPPORT_IMAGE_URL.format(card_id=card_id)
        target = directory / f"{card_id}.png"
        attempted, error = fetcher.fetch_binary(url, target)
        return row, target, attempted, error

    fetched_rows: list[tuple[dict[str, Any], Path, bool, str]] = []
    with ThreadPoolExecutor(max_workers=max(1, int(workers)), thread_name_prefix="uma-card-download") as executor:
        futures = [executor.submit(fetch_one, row) for row in selected]
        for future in as_completed(futures):
            try:
                fetched_rows.append(future.result())
            except Exception as exc:
                fetched_rows.append(({}, Path(), True, str(exc)))

    for row, target, attempted, error in fetched_rows:
        if not row:
            failed.append({"id": "", "url": "", "error": error})
            continue
        card_id = str(row.get("id"))
        name = str(row.get("name", "")).strip()
        title = str(row.get("title", "")).strip()
        canonical_name = f"{title} {name}".strip()
        if error:
            failed.append({"id": card_id, "url": SUPPORT_IMAGE_URL.format(card_id=card_id), "error": error})
            continue
        if attempted:
            downloaded += 1
        else:
            skipped += 1
        try:
            fingerprint = difference_hash(target)
        except Exception as exc:
            failed.append({"id": card_id, "url": str(target), "error": f"指纹生成失败：{exc}"})
            continue
        metadata = {
            "kind": "support_card_catalog",
            "card_id": row.get("id"),
            "display_name": canonical_name,
            "character_name": name,
            "title": title,
            "rarity": SUPPORT_RARITIES.get(int(row.get("rarity") or 0), ""),
            "card_type": SUPPORT_COMMANDS.get(int(row.get("command") or 0), ""),
            "image_file": str(target),
        }
        index.add_fingerprint(
            f"support_catalog:{card_id}:full",
            fingerprint,
            label=canonical_name,
            metadata=metadata,
        )
    saved = index.save(index_target)
    return {
        "total": len(selected),
        "downloaded": downloaded,
        "skipped": skipped,
        "failed": failed,
        "workers": max(1, int(workers)),
        "index_path": str(saved),
        "index_entries": len(index.entries),
    }
