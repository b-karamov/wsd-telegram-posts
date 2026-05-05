#!/usr/bin/env python3
"""Собрать воспроизводимую выборку реальных данных из публичных страниц Telegram.

Скрипт читает публичные страницы `https://t.me/s/<channel>`, 
фильтрует посты по дате и языку, обезличивает
ссылки/упоминания/контакты и записывает CSV-датасет фиксированного размера.
"""

import argparse
import csv
import html
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup


URL_RE = re.compile(r"https?://\S+|www\.\S+")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE_RE = re.compile(r"(?:\+?\d[\d\s()\-]{7,}\d)")
MENTION_RE = re.compile(r"(?<!\w)@[\w\d_]{2,}")
SPACE_RE = re.compile(r"\s+")
TOKEN_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)
CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")

@dataclass(frozen=True)
class TelegramPost:
    """Хранит один пост Telegram и признаки, нужные для отбора."""

    channel: str
    message_id: str
    source_url: str
    published: date
    text: str
    token_count: int
    cyrillic_ratio: float


def anonymize(text: str) -> str:
    """Обезличить ссылки, контакты и упоминания в тексте поста."""

    text = html.unescape(text)
    text = URL_RE.sub("<URL>", text)
    text = EMAIL_RE.sub("<EMAIL>", text)
    text = PHONE_RE.sub("<PHONE>", text)
    text = MENTION_RE.sub("<USER>", text)
    return SPACE_RE.sub(" ", text).strip()


def token_count(text: str) -> int:
    """Посчитать приблизительное число токенов регулярным выражением."""

    return len(TOKEN_RE.findall(text))


def cyrillic_ratio(text: str) -> float:
    """Посчитать долю кириллических букв среди всех букв текста."""

    letters = [char for char in text if char.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for char in letters if CYRILLIC_RE.fullmatch(char)) / len(letters)


def read_candidates(path: Path) -> list[dict[str, str]]:
    """Прочитать реестр источников и привести русские заголовки к рабочим ключам."""

    with path.open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    normalized = []
    for row in rows:
        normalized.append(
            {
                "channel": row.get("channel") or row["канал"],
                "source_url": row.get("source_url") or row["адрес_источника"],
                "platform": row.get("platform") or row["платформа"],
                "content_type": row.get("content_type") or row["тип_контента"],
                "discovery_method": row.get("discovery_method") or row["метод_поиска"],
                "candidate_reason": row.get("candidate_reason") or row["причина_выбора"],
                "include": row.get("include") or row["включить"],
                "exclusion_reason": row.get("exclusion_reason") or row["причина_исключения"],
            }
        )
    return normalized


def fetch_channel(channel: str) -> list[TelegramPost]:
    """Скачать публичную страницу канала и извлечь доступные текстовые посты."""

    url = f"https://t.me/s/{channel}"
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    page = urlopen(request, timeout=30).read().decode("utf-8", "ignore")
    soup = BeautifulSoup(page, "html.parser")
    posts: list[TelegramPost] = []
    for node in soup.select(".tgme_widget_message"):
        text_node = node.select_one(".tgme_widget_message_text")
        time_node = node.select_one("time")
        if not text_node or not time_node or not time_node.get("datetime"):
            continue
        text = anonymize(text_node.get_text(" ", strip=True))
        tokens = token_count(text)
        ratio = cyrillic_ratio(text)
        dt = datetime.fromisoformat(time_node["datetime"].replace("Z", "+00:00")).date()
        raw_id = node.get("data-post", "")
        message_id = raw_id.split("/")[-1] if "/" in raw_id else raw_id
        source_url = f"https://t.me/{channel}/{message_id}" if message_id else url
        posts.append(TelegramPost(channel, message_id, source_url, dt, text, tokens, ratio))
    return posts


def passes_post_filters(post: TelegramPost, start: date, end: date, min_post_tokens: int, min_cyrillic_ratio: float) -> bool:
    """Проверить, проходит ли пост фильтры даты, длины и русского языка."""

    return (
        start <= post.published <= end
        and post.token_count >= min_post_tokens
        and post.cyrillic_ratio >= min_cyrillic_ratio
    )


def collect(
    candidates_path: Path,
    start: date,
    end: date,
    max_items: int,
    min_tokens: int,
    min_post_tokens: int,
    min_cyrillic_ratio: float,
    base_source_quota: int,
) -> tuple[list[TelegramPost], dict]:
    """Собрать сбалансированную выборку постов и журнал решений отбора."""

    candidates = read_candidates(candidates_path)
    accepted = [row for row in candidates if row["include"].lower() == "true"]
    minimum_items = base_source_quota * len(accepted)
    if minimum_items > max_items:
        raise RuntimeError("Базовая квота на источник больше общего размера корпуса.")

    selected: list[TelegramPost] = []
    selected_keys: set[tuple[str, str]] = set()
    reserve: list[TelegramPost] = []
    log = {
        "selection_protocol": str(candidates_path),
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "max_items": max_items,
        "min_total_tokens": min_tokens,
        "base_source_quota": base_source_quota,
        "reserve_rule": "после базовой квоты оставшиеся места заполняются самыми длинными подходящими постами из принятых источников",
        "post_filters": {
            "min_post_tokens": min_post_tokens,
            "min_cyrillic_ratio": min_cyrillic_ratio,
            "topic_control": "тематика контролируется на уровне источников через source_candidates.csv",
        },
        "sources": [],
    }

    for source in accepted:
        channel = source["channel"]
        fetched = fetch_channel(channel)
        eligible = [
            post
            for post in fetched
            if passes_post_filters(post, start, end, min_post_tokens, min_cyrillic_ratio)
        ]
        ranked = sorted(eligible, key=lambda post: (-post.token_count, post.published.isoformat(), post.message_id))
        picked = sorted(ranked[:base_source_quota], key=lambda post: (post.published.isoformat(), post.message_id))
        if len(picked) < base_source_quota:
            raise RuntimeError(f"{channel}: найдено только {len(picked)} подходящих постов; нужно {base_source_quota}.")
        selected.extend(picked)
        selected_keys.update((post.channel, post.message_id) for post in picked)
        reserve.extend(ranked[base_source_quota:])
        log["sources"].append(
            {
                "channel": channel,
                "fetched_posts": len(fetched),
                "eligible_posts": len(eligible),
                "selected_posts": len(picked),
                "selected_tokens": sum(post.token_count for post in picked),
                "candidate_reason": source["candidate_reason"],
            }
        )

    remaining = max_items - len(selected)
    reserve_ranked = sorted(reserve, key=lambda post: (-post.token_count, post.published.isoformat(), post.channel, post.message_id))
    extra = []
    for post in reserve_ranked:
        key = (post.channel, post.message_id)
        if key in selected_keys:
            continue
        extra.append(post)
        selected_keys.add(key)
        if len(extra) == remaining:
            break
    if len(extra) < remaining:
        raise RuntimeError(f"Для добора найдено только {len(extra)} постов; нужно {remaining}.")
    selected.extend(extra)
    extra_counts: dict[str, int] = {}
    for post in extra:
        extra_counts[post.channel] = extra_counts.get(post.channel, 0) + 1
    log["reserve_selected_by_source"] = extra_counts

    selected = sorted(selected, key=lambda post: (post.published.isoformat(), post.channel, post.message_id))
    total = sum(post.token_count for post in selected)
    if total < min_tokens:
        raise RuntimeError(f"В выбранных постах {total} токенов; нужно не меньше {min_tokens}.")
    log["selected_documents"] = len(selected)
    log["selected_raw_tokens"] = total
    return selected, log


def write_items(posts: list[TelegramPost], output: Path) -> None:
    """Записать выбранные посты и метаданные источников в CSV."""

    output.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "doc_id",
        "platform",
        "content_type",
        "date",
        "topic",
        "text_raw",
        "is_complex_added",
        "source_note",
        "source_url",
        "source_channel",
        "message_id",
        "raw_token_count",
        "cyrillic_ratio",
    ]
    with output.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for i, post in enumerate(posts, start=1):
            writer.writerow(
                {
                    "doc_id": f"d{i:03d}",
                    "platform": "Telegram",
                    "content_type": "post",
                    "date": post.published.isoformat(),
                    "topic": "технологии, ИИ, интернет и общественные обсуждения",
                    "text_raw": post.text,
                    "is_complex_added": "false",
                    "source_note": "публичный_telegram_канал; сбор_через:t.me/s; сбалансированная_квота; обезличены_ссылки_упоминания_контакты",
                    "source_url": post.source_url,
                    "source_channel": post.channel,
                    "message_id": post.message_id,
                    "raw_token_count": str(post.token_count),
                    "cyrillic_ratio": f"{post.cyrillic_ratio:.3f}",
                }
            )


def main() -> None:
    """Разобрать аргументы командной строки и запустить сбор корпуса."""

    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("data/raw/items.csv"))
    parser.add_argument("--candidates", type=Path, default=Path("data/raw/source_candidates.csv"))
    parser.add_argument("--log", type=Path, default=Path("data/processed/collection_log.json"))
    parser.add_argument("--start", type=date.fromisoformat, default=date(2026, 3, 1))
    parser.add_argument("--end", type=date.fromisoformat, default=date(2026, 5, 5))
    parser.add_argument("--max-items", type=int, default=60)
    parser.add_argument("--min-tokens", type=int, default=5000)
    parser.add_argument("--min-post-tokens", type=int, default=25)
    parser.add_argument("--min-cyrillic-ratio", type=float, default=0.45)
    parser.add_argument("--base-source-quota", type=int, default=10)
    args = parser.parse_args()
    posts, log = collect(
        args.candidates,
        args.start,
        args.end,
        args.max_items,
        args.min_tokens,
        args.min_post_tokens,
        args.min_cyrillic_ratio,
        args.base_source_quota,
    )
    write_items(posts, args.output)
    args.log.parent.mkdir(parents=True, exist_ok=True)
    args.log.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"documents={len(posts)} raw_tokens={sum(post.token_count for post in posts)} output={args.output} log={args.log}")


if __name__ == "__main__":
    main()
