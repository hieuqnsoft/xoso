#!/usr/bin/env python3
"""Fetch Vietnamese lottery results from RSS feeds and notify via Zalo Bot API."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
USER_AGENT = "Mozilla/5.0"
REQUEST_TIMEOUT_SECONDS = 20
MAX_CONTENT_CHARS = 1800
MAX_HISTORY_ITEMS = 30
ZALO_API_BASE = "https://bot-api.zaloplatforms.com"

REGIONS: dict[str, dict[str, str]] = {
    "xsmn": {
        "env_var": "RSS_URL_XSMN",
        "cache_path": "data/xsmn.json",
        "title": "XSMN (Miền Nam)",
    },
    "xsmt": {
        "env_var": "RSS_URL_XSMT",
        "cache_path": "data/xsmt.json",
        "title": "XSMT (Miền Trung)",
    },
    "xsmb": {
        "env_var": "RSS_URL_XSMB",
        "cache_path": "data/xsmb.json",
        "title": "XSMB (Miền Bắc)",
    },
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Lấy kết quả xổ số từ RSS theo từng miền và gửi qua Zalo Bot API."
    )
    parser.add_argument(
        "--regions",
        "--region",
        dest="regions",
        default=None,
        help="Danh sách miền cần chạy (vd: xsmn,xsmt hoặc xsmb hoặc all). Mặc định đọc từ env REGION hoặc 'all'.",
    )
    return parser.parse_args()


def resolve_regions(raw_regions: str | None) -> list[str]:
    source = raw_regions
    if source is None or not source.strip():
        source = os.environ.get("REGION") or os.environ.get("REGIONS") or "all"

    tokens = [part.strip().lower() for part in source.split(",") if part.strip()]
    if not tokens:
        return list(REGIONS.keys())

    selected: list[str] = []
    for token in tokens:
        if token == "all":
            for region_key in REGIONS:
                if region_key not in selected:
                    selected.append(region_key)
        elif token in REGIONS:
            if token not in selected:
                selected.append(token)
        else:
            valid = ", ".join([*REGIONS.keys(), "all"])
            raise ValueError(
                f"Miền không hợp lệ: '{token}'. Các giá trị hợp lệ: {valid}."
            )
    return selected


def fetch_rss_xml(rss_url: str) -> bytes:
    req = urllib.request.Request(
        rss_url,
        headers={"User-Agent": USER_AGENT},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
        return resp.read()


def clean_html(raw_html: str) -> str:
    if not raw_html:
        return ""

    text = raw_html.replace("\r\n", "\n").replace("\r", "\n")
    # Convert line-breaking tags to newlines before stripping remaining HTML tags.
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</p\s*>", "\n", text)
    text = re.sub(r"(?i)</(div|li|tr)\s*>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = text.replace("\xa0", " ")

    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    normalized = "\n".join(lines)
    # Collapse consecutive blank lines into at most one empty line.
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


def _child_text(parent: ET.Element, tag_name: str) -> str:
    child = parent.find(tag_name)
    if child is None:
        # Fallback for namespaced RSS feeds.
        for elem in parent:
            local = elem.tag.split("}", 1)[-1]
            if local == tag_name:
                child = elem
                break
    if child is None or child.text is None:
        return ""
    return child.text.strip()


def parse_latest_item(xml_bytes: bytes) -> dict[str, str]:
    root = ET.fromstring(xml_bytes)
    item = root.find(".//item")
    if item is None:
        for elem in root.iter():
            if elem.tag.split("}", 1)[-1] == "item":
                item = elem
                break
    if item is None:
        raise ValueError("Không tìm thấy thẻ <item> nào trong RSS feed.")

    title = clean_html(_child_text(item, "title"))
    link = _child_text(item, "link")
    guid = _child_text(item, "guid")
    pub_date = _child_text(item, "pubDate")
    raw_description = _child_text(item, "description")
    content = clean_html(raw_description)

    return {
        "title": title,
        "link": link,
        "guid": guid,
        "pub_date": pub_date,
        "content": content,
    }


def build_item_key(item: dict[str, str]) -> str:
    raw_key = item["guid"] or item["link"] or (
        f"{item['title']}|{item['pub_date']}|{item['content'][:200]}"
    )
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def load_cache(cache_file: Path) -> dict[str, Any]:
    default_cache: dict[str, Any] = {
        "last_key": None,
        "updated_at": None,
        "latest": None,
        "history": [],
    }
    if not cache_file.exists():
        return default_cache

    with cache_file.open("r", encoding="utf-8") as fh:
        data = json.load(fh)

    if not isinstance(data, dict):
        return default_cache

    history = data.get("history")
    if not isinstance(history, list):
        history = []

    return {
        "last_key": data.get("last_key"),
        "updated_at": data.get("updated_at"),
        "latest": data.get("latest"),
        "history": history,
    }


def save_cache(cache_file: Path, cache_data: dict[str, Any]) -> None:
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    with cache_file.open("w", encoding="utf-8") as fh:
        json.dump(cache_data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def truncate_text(text: str, max_chars: int = MAX_CONTENT_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 3].rstrip() + "..."


def format_message(region_title: str, item: dict[str, str]) -> str:
    parts: list[str] = [f"[{region_title}]"]

    if item["title"]:
        parts.append(item["title"])

    if item["pub_date"]:
        parts.append(f"Ngày phát hành: {item['pub_date']}")

    if item["content"]:
        parts.append("")
        parts.append(truncate_text(item["content"], MAX_CONTENT_CHARS))

    if item["link"]:
        parts.append("")
        parts.append(f"Nguồn: {item['link']}")

    return "\n".join(parts).strip()


def send_zalo_message(bot_token: str, chat_id: str, text: str) -> None:
    url = f"{ZALO_API_BASE}/bot{bot_token}/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": text}, ensure_ascii=False).encode(
        "utf-8"
    )
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
            raw_body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"Zalo Bot API trả về HTTP {exc.code}: {err_body}"
        ) from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Không thể kết nối Zalo Bot API: {exc.reason}") from None

    try:
        parsed = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Phản hồi từ Zalo Bot API không phải JSON hợp lệ: {raw_body}"
        ) from exc

    if not isinstance(parsed, dict) or parsed.get("ok") is not True:
        raise RuntimeError(f"Zalo Bot API báo lỗi (ok != true): {parsed}")


def process_region(region: str, bot_token: str, chat_id: str) -> bool:
    config = REGIONS[region]
    env_var = config["env_var"]
    rss_url = os.environ.get(env_var, "").strip()

    if not rss_url:
        print(f"[WARN] Biến môi trường {env_var} đang trống, bỏ qua miền {region}.")
        return True

    cache_file = REPO_ROOT / config["cache_path"]
    print(f"[INFO] Đang kiểm tra {config['title']} ({region})...")

    try:
        xml_bytes = fetch_rss_xml(rss_url)
        item = parse_latest_item(xml_bytes)
    except Exception as exc:
        print(
            f"[ERROR] Lỗi khi tải hoặc phân tích RSS cho {region}: {exc}",
            file=sys.stderr,
        )
        return False

    item_key = build_item_key(item)
    cache_data = load_cache(cache_file)

    if cache_data.get("last_key") == item_key:
        print(f"Không có kết quả mới cho {region}, bỏ qua.")
        return True

    message = format_message(config["title"], item)
    try:
        send_zalo_message(bot_token, chat_id, message)
    except Exception as exc:
        print(
            f"[ERROR] Gửi thông báo Zalo thất bại cho {region}: {exc}",
            file=sys.stderr,
        )
        return False

    updated_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    latest_entry: dict[str, Any] = {
        "key": item_key,
        "title": item["title"],
        "link": item["link"],
        "guid": item["guid"],
        "pub_date": item["pub_date"],
        "content": item["content"],
        "updated_at": updated_at,
    }

    existing_history = [
        entry
        for entry in cache_data.get("history", [])
        if isinstance(entry, dict) and entry.get("key") != item_key
    ]
    new_history = [latest_entry, *existing_history][:MAX_HISTORY_ITEMS]

    new_cache: dict[str, Any] = {
        "last_key": item_key,
        "updated_at": updated_at,
        "latest": latest_entry,
        "history": new_history,
    }
    save_cache(cache_file, new_cache)
    print(
        f"[INFO] Đã gửi thông báo Zalo và cập nhật cache cho {region} ({config['cache_path']})."
    )
    return True


def main() -> int:
    args = parse_args()

    try:
        regions = resolve_regions(args.regions)
    except ValueError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    bot_token = os.environ.get("ZALO_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("ZALO_CHAT_ID", "").strip()

    missing_vars: list[str] = []
    if not bot_token:
        missing_vars.append("ZALO_BOT_TOKEN")
    if not chat_id:
        missing_vars.append("ZALO_CHAT_ID")

    if missing_vars:
        print(
            f"[ERROR] Thiếu biến môi trường bắt buộc: {', '.join(missing_vars)}.",
            file=sys.stderr,
        )
        return 1

    has_error = False
    for region in regions:
        ok = process_region(region, bot_token, chat_id)
        if not ok:
            has_error = True

    return 1 if has_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
