#!/usr/bin/env python3
"""Fetch Vietnamese lottery results from RSS feeds and notify via Zalo Bot API."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import email.utils
import hashlib
import html
import json
import os
from pathlib import Path
import re
import sys
import unicodedata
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
VN_TZ = timezone(timedelta(hours=7))
WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

DEFAULT_SCHEDULES: dict[str, dict[str, str]] = {
    "xsmt": {
        "mon": "Thừa Thiên Huế",
        "tue": "Đắk Lắk",
        "wed": "Đà Nẵng",
        "thu": "Bình Định",
        "fri": "Gia Lai",
        "sat": "Đà Nẵng",
        "sun": "Khánh Hòa",
    },
    "xsmb": {
        "mon": "Hà Nội",
        "tue": "Quảng Ninh",
        "wed": "Bắc Ninh",
        "thu": "Hà Nội",
        "fri": "Hải Phòng",
        "sat": "Nam Định",
        "sun": "Thái Bình",
    },
}

REGION_PROVINCE_ALIASES: dict[str, dict[str, tuple[str, ...]]] = {
    "xsmt": {
        "Bình Định": ("binh dinh", "xsbdi"),
        "Quảng Bình": ("quang binh", "xsqb"),
        "Quảng Trị": ("quang tri", "xsqt"),
        "Thừa Thiên Huế": ("thua thien hue", "tt hue", "t t hue", "hue", "xstth"),
        "Phú Yên": ("phu yen", "xspy"),
        "Đắk Lắk": ("dak lak", "dac lac", "daklak", "daclac", "xsdlk"),
        "Quảng Nam": ("quang nam", "xsqna", "xsqnm"),
        "Đà Nẵng": ("da nang", "xsdna", "xsdng"),
        "Khánh Hòa": ("khanh hoa", "xskh"),
        "Gia Lai": ("gia lai", "xsgl"),
        "Ninh Thuận": ("ninh thuan", "xsnt"),
        "Quảng Ngãi": ("quang ngai", "xsqng", "xsqni"),
        "Đắk Nông": ("dak nong", "dac nong", "daknong", "dacnong", "xsdno"),
        "Kon Tum": ("kon tum", "kontum", "xsktum"),
    },
    "xsmb": {
        "Hà Nội": ("ha noi", "xshn", "thu do", "xstd"),
        "Quảng Ninh": ("quang ninh", "xsqn"),
        "Bắc Ninh": ("bac ninh", "xsbn"),
        "Hải Phòng": ("hai phong", "xshp"),
        "Nam Định": ("nam dinh", "xsnd"),
        "Thái Bình": ("thai binh", "xstb"),
    },
}

REGIONS: dict[str, dict[str, str]] = {
    "xsmt": {
        "env_var": "RSS_URL_XSMT",
        "cache_path": "data/xsmt.json",
        "schedule_path": "config/xsmt_schedule.json",
        "schedule_env": "XSMT_SCHEDULE",
        "province_env": "XSMT_PROVINCE",
        "title": "XSMT (Miền Trung)",
    },
    "xsmb": {
        "env_var": "RSS_URL_XSMB",
        "cache_path": "data/xsmb.json",
        "schedule_path": "config/xsmb_schedule.json",
        "schedule_env": "XSMB_SCHEDULE",
        "province_env": "XSMB_PROVINCE",
        "title": "XSMB (Miền Bắc)",
    },
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Lấy kết quả xổ số Miền Trung và Miền Bắc (lọc đúng 1 đài theo thứ hôm nay) từ RSS và gửi qua Zalo Bot API."
    )
    parser.add_argument(
        "--regions",
        "--region",
        dest="regions",
        default=None,
        help="Danh sách miền cần chạy (vd: xsmt, xsmb hoặc all). Mặc định đọc từ env REGION hoặc 'all'.",
    )
    parser.add_argument(
        "--province",
        dest="province",
        default=None,
        help="Ghi đè tên tỉnh/đài cần lọc (vd: 'Bình Định' hoặc 'Hà Nội'). Mặc định tự chọn theo thứ hôm nay (giờ VN).",
    )
    return parser.parse_args()


def normalize_text(text: str) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFD", text)
    without_accents = "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    )
    normalized = without_accents.replace("đ", "d").replace("Đ", "D").lower()
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


def canonicalize_province(region: str, name: str) -> str:
    aliases_map = REGION_PROVINCE_ALIASES.get(region, {})
    norm = normalize_text(name)
    for canonical, aliases in aliases_map.items():
        if norm == normalize_text(canonical) or norm in aliases:
            return canonical
    return name.strip()


def province_belongs_to_region(region: str, name: str) -> bool:
    aliases_map = REGION_PROVINCE_ALIASES.get(region, {})
    norm = normalize_text(name)
    for canonical, aliases in aliases_map.items():
        if norm == normalize_text(canonical) or norm in aliases:
            return True
    return False


def match_province_in_text(region: str, text: str) -> str | None:
    aliases_map = REGION_PROVINCE_ALIASES.get(region, {})
    norm = normalize_text(text)
    if not norm:
        return None
    for canonical, aliases in aliases_map.items():
        for alias in aliases:
            if re.search(rf"\b{re.escape(alias)}\b", norm):
                return canonical
    return None


def match_province_header(region: str, text: str) -> str | None:
    """Match a short province header like '[Bình Định]', 'Bình Định:', or 'Xổ số Hà Nội'."""
    stripped = text.strip().strip("[]()-–—•#*:= ")
    if not stripped or len(stripped) > 80:
        return None

    norm = normalize_text(stripped)
    norm = re.sub(r"^(?:ket qua xo so|kqxs|xo so|xs|dai)\s+", "", norm).strip()
    if not norm:
        return None

    aliases_map = REGION_PROVINCE_ALIASES.get(region, {})
    for canonical, aliases in aliases_map.items():
        for alias in aliases:
            if norm == alias:
                return canonical
            if norm.startswith(alias + " "):
                rest = norm[len(alias) :].strip()
                if re.match(
                    r"^(?:ngay\b|\d{1,2}\s+\d{1,2}\b|db\b|g\s*db\b|giai\b|thu\b)", rest
                ):
                    return canonical
    return None


def load_region_schedule(region: str) -> dict[str, str]:
    schedule = dict(DEFAULT_SCHEDULES[region])
    config = REGIONS[region]

    schedule_path = REPO_ROOT / config["schedule_path"]
    if schedule_path.exists():
        with schedule_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            for key, value in data.items():
                if isinstance(key, str) and isinstance(value, str) and value.strip():
                    schedule[key.strip().lower()] = value.strip()

    env_schedule = os.environ.get(config["schedule_env"], "").strip()
    if env_schedule:
        parsed = json.loads(env_schedule)
        if isinstance(parsed, dict):
            for key, value in parsed.items():
                if isinstance(key, str) and isinstance(value, str) and value.strip():
                    schedule[key.strip().lower()] = value.strip()

    return schedule


def resolve_region_province(
    region: str,
    override_province: str | None = None,
    *,
    single_region_run: bool = True,
    now_vn: datetime | None = None,
) -> tuple[str, bool]:
    """
    Resolve target province for a region.

    Returns (canonical_province, is_manual_override).
    """
    config = REGIONS[region]

    region_env_override = os.environ.get(config["province_env"], "").strip()
    if region_env_override:
        return canonicalize_province(region, region_env_override), True

    shared_override = (
        override_province
        if override_province and override_province.strip()
        else os.environ.get("LOTTERY_PROVINCE", "").strip()
    )
    if shared_override:
        if single_region_run or province_belongs_to_region(region, shared_override):
            return canonicalize_province(region, shared_override), True

    current_vn = now_vn or datetime.now(VN_TZ)
    weekday_key = WEEKDAY_KEYS[current_vn.weekday()]
    schedule = load_region_schedule(region)
    province = schedule.get(weekday_key) or DEFAULT_SCHEDULES[region][weekday_key]
    return canonicalize_province(region, province), False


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
    # Fix common xskt.com.vn RSS formatting quirks where last two prizes merge on one line.
    normalized = re.sub(r"(?m)^(7:\s*\d{3})(8:\s*\d{2})\b", r"\1\n\2", normalized)
    normalized = re.sub(
        r"(?m)^(6:\s*\d{3}\s*-\s*\d{3}\s*-\s*\d{3})(7:\s*\d{2}\b)",
        r"\1\n\2",
        normalized,
    )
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


def parse_items(xml_bytes: bytes) -> list[dict[str, str]]:
    root = ET.fromstring(xml_bytes)
    elements = root.findall(".//item")
    if not elements:
        elements = [elem for elem in root.iter() if elem.tag.split("}", 1)[-1] == "item"]
    if not elements:
        raise ValueError("Không tìm thấy thẻ <item> nào trong RSS feed.")

    items: list[dict[str, str]] = []
    for item in elements:
        title = clean_html(_child_text(item, "title"))
        link = _child_text(item, "link")
        guid = _child_text(item, "guid")
        pub_date = _child_text(item, "pubDate")
        raw_description = _child_text(item, "description")
        content = clean_html(raw_description)
        items.append(
            {
                "title": title,
                "link": link,
                "guid": guid,
                "pub_date": pub_date,
                "content": content,
            }
        )
    return items


def parse_latest_item(xml_bytes: bytes) -> dict[str, str]:
    return parse_items(xml_bytes)[0]


def _extract_bracket_province_sections(
    region: str,
    content: str,
) -> list[tuple[str, str]]:
    matches: list[tuple[int, str]] = []
    for match in re.finditer(r"\[([^\[\]\n]{2,50})\]", content):
        province = match_province_header(region, match.group(1))
        if province is not None:
            matches.append((match.start(), province))

    if not matches:
        return []

    sections: list[tuple[str, str]] = []
    for idx, (start_pos, province) in enumerate(matches):
        end_pos = matches[idx + 1][0] if idx + 1 < len(matches) else len(content)
        block = content[start_pos:end_pos].strip()
        sections.append((province, block))
    return sections


def _extract_line_province_sections(
    region: str,
    content: str,
) -> list[tuple[str, str]]:
    lines = content.split("\n")
    headers: list[tuple[int, str]] = []
    for idx, line in enumerate(lines):
        head_part = line.split(":", 1)[0] if ":" in line else line
        province = match_province_header(region, head_part) or match_province_header(
            region, line
        )
        if province is not None:
            headers.append((idx, province))

    if not headers:
        return []

    sections: list[tuple[str, str]] = []
    for idx, (start_line, province) in enumerate(headers):
        end_line = headers[idx + 1][0] if idx + 1 < len(headers) else len(lines)
        block = "\n".join(lines[start_line:end_line]).strip()
        sections.append((province, block))
    return sections


def extract_province_section(
    region: str,
    content: str,
    target_province: str,
) -> tuple[bool, str | None]:
    """
    Extract a single province section from a multi-province RSS description.

    Returns (has_province_sections, extracted_text).
    """
    target_canonical = canonicalize_province(region, target_province)

    sections = _extract_bracket_province_sections(region, content)
    if not sections:
        sections = _extract_line_province_sections(region, content)

    if not sections:
        return False, None

    matched_blocks = [
        block for province, block in sections if province == target_canonical
    ]
    if matched_blocks:
        return True, "\n\n".join(matched_blocks).strip()
    return True, None


def _item_date_tag(item: dict[str, str]) -> str:
    match = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", item["title"])
    if match:
        day = int(match.group(1))
        month = int(match.group(2))
        return f"{day:02d}/{month:02d}"

    if item["pub_date"]:
        pub_match = re.search(
            r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", item["pub_date"]
        )
        if pub_match:
            day = int(pub_match.group(1))
            month = int(pub_match.group(2))
            return f"{day:02d}/{month:02d}"
        try:
            dt = email.utils.parsedate_to_datetime(item["pub_date"])
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(VN_TZ).strftime("%d/%m")
        except (TypeError, ValueError):
            pass

    return ""


def _latest_draw_items(
    items: list[dict[str, str]],
    max_candidates: int = 5,
) -> list[dict[str, str]]:
    if not items:
        return []
    first_tag = _item_date_tag(items[0])
    if not first_tag:
        return items[:1]

    candidates: list[dict[str, str]] = []
    for item in items[:max_candidates]:
        if _item_date_tag(item) == first_tag:
            candidates.append(item)
        else:
            break
    return candidates


def select_item_for_region(
    region: str,
    items: list[dict[str, str]],
    target_province: str,
    *,
    today_tag: str | None = None,
    require_today: bool = True,
) -> dict[str, str] | None:
    """
    Select and trim the latest draw item so only target_province's result is returned.

    When require_today is True and items carry a parseable date tag (dd/mm), only items
    matching today_tag (Vietnam time UTC+7) are accepted so yesterday's result is never sent.
    """
    target_canonical = canonicalize_province(region, target_province)
    candidates = _latest_draw_items(items)
    if not candidates:
        return None

    if require_today and today_tag:
        dated_candidates = [
            item
            for item in candidates
            if not _item_date_tag(item) or _item_date_tag(item) == today_tag
        ]
        if not dated_candidates:
            return None
        candidates = dated_candidates

    for item in candidates:
        has_sections, extracted = extract_province_section(
            region, item["content"], target_canonical
        )
        if has_sections:
            if extracted:
                filtered = dict(item)
                filtered["content"] = extracted
                return filtered
            continue

        title_province = match_province_in_text(
            region, item["title"]
        ) or match_province_in_text(region, item["link"])
        if title_province == target_canonical:
            return dict(item)

        content_province = match_province_in_text(region, item["content"])
        if title_province is None and content_province == target_canonical:
            return dict(item)

        # For XSMB, standard RSS feeds (e.g. xskt.com.vn) publish one daily result
        # for the whole Northern region without repeating the rotating province name.
        if region == "xsmb" and title_province is None and content_province is None:
            return dict(item)

    return None


def build_item_key(region: str, item: dict[str, str], province: str | None = None) -> str:
    raw_key = item["guid"] or item["link"] or (
        f"{item['title']}|{item['pub_date']}|{item['content'][:200]}"
    )
    if province:
        raw_key = f"{canonicalize_province(region, province)}|{raw_key}"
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


def format_message(
    region_title: str,
    item: dict[str, str],
    province: str | None = None,
) -> str:
    header = f"[{region_title} - {province}]" if province else f"[{region_title}]"
    parts: list[str] = [header]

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


def process_region(
    region: str,
    bot_token: str,
    chat_id: str,
    province_override: str | None = None,
    *,
    single_region_run: bool = True,
    now_vn: datetime | None = None,
) -> bool:
    config = REGIONS[region]
    env_var = config["env_var"]
    rss_url = os.environ.get(env_var, "").strip()

    if not rss_url:
        print(f"[WARN] Biến môi trường {env_var} đang trống, bỏ qua miền {region}.")
        return True

    current_vn = now_vn or datetime.now(VN_TZ)
    today_tag = current_vn.strftime("%d/%m")
    target_province, is_manual_override = resolve_region_province(
        region,
        province_override,
        single_region_run=single_region_run,
        now_vn=current_vn,
    )
    print(
        f"[INFO] Đang kiểm tra {config['title']} ({region}) - đài mục tiêu: {target_province} (ngày {today_tag})..."
    )

    cache_file = REPO_ROOT / config["cache_path"]

    try:
        xml_bytes = fetch_rss_xml(rss_url)
        items = parse_items(xml_bytes)
    except Exception as exc:
        print(
            f"[ERROR] Lỗi khi tải hoặc phân tích RSS cho {region}: {exc}",
            file=sys.stderr,
        )
        return False

    item = select_item_for_region(
        region,
        items,
        target_province,
        today_tag=today_tag,
        require_today=not is_manual_override,
    )
    if item is None:
        print(
            f"Chưa có kết quả mới ngày {today_tag} cho đài {target_province} ({region}), bỏ qua."
        )
        return True

    item_key = build_item_key(region, item, province=target_province)
    cache_data = load_cache(cache_file)

    if cache_data.get("last_key") == item_key:
        print(f"Không có kết quả mới cho {region}, bỏ qua.")
        return True

    message = format_message(config["title"], item, province=target_province)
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
        "province": target_province,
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
    single_region_run = len(regions) == 1
    for region in regions:
        ok = process_region(
            region,
            bot_token,
            chat_id,
            province_override=args.province,
            single_region_run=single_region_run,
        )
        if not ok:
            has_error = True

    return 1 if has_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
