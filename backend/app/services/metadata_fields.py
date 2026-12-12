"""Normalize bibliographic fields used by EPUB and catalog lookups."""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from typing import Any


def normalize_isbn(value: str | None) -> str | None:
    if not value:
        return None
    digits = re.sub(r"[^0-9Xx]", "", value).upper()
    # EPUB identifiers are often store IDs or UUID digits; only a valid check digit makes an ISBN.
    if len(digits) == 13 and digits.startswith(("978", "979")) and digits.isdigit():
        total = sum((1 if index % 2 == 0 else 3) * int(char) for index, char in enumerate(digits))
        return digits if total % 10 == 0 else None
    if len(digits) == 10 and digits[:9].isdigit() and (digits[9].isdigit() or digits[9] == "X"):
        total = sum((10 - index) * (10 if char == "X" else int(char)) for index, char in enumerate(digits))
        return _isbn10_to_13(digits) if total % 11 == 0 else None
    return None


def first_isbn(values: list[str]) -> str | None:
    for value in values:
        isbn = normalize_isbn(value)
        if isbn:
            return isbn
    return None


def _isbn10_to_13(isbn10: str) -> str | None:
    body = "978" + isbn10[:9]
    total = sum((1 if index % 2 == 0 else 3) * int(char) for index, char in enumerate(body))
    check = (10 - (total % 10)) % 10
    return body + str(check)


def clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = re.sub(r"[\ufeff\u200b-\u200d]", "", str(value))
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def clean_author(value: Any) -> str | None:
    text = clean_text(value)
    if not text:
        return None
    # "白石定規／著 あずーる／イラスト" -> "白石定規": drop illustrators, then role suffixes.
    text = re.sub(r"\S+?\s*[／/]\s*(?:イラスト|絵|画|挿絵|キャラクター原案|カバーイラスト)", "", text)
    text = re.sub(r"\s*[／/]\s*(?:著|作|編著|編|原作|監修)(?=\s|$)", "", text)
    text = re.sub(r"\s*\d{4}\s*-\s*(?:\d{4})?\s*$", "", text)
    text = re.sub(r"\s*[（(]\s*(?:著|作|編著|編|原作|監修)\s*[）)]\s*$", "", text)
    text = re.sub(r"\s*,\s*\d{4}\s*-\s*$", "", text)
    text = re.sub(r"\s*,\s*", " ", text)
    return clean_text(text)


def normalized_key(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = re.sub(r"株式会社|有限会社|合同会社|㈱", "", text)
    return re.sub(r"[\s　:：・,，.。'\"“”‘’\-‐‑‒–—―─~〜_!?！？※（）()\[\]【】〈〉《》「」『』]+", "", text)


def normalized_title(value: Any) -> str:
    text = re.sub(r"（[^）]*(?:e-book|ebook|電子|文春e-book)[^）]*）", "", str(value or ""), flags=re.I)
    text = re.sub(r"\([^)]*(?:e-book|ebook|電子|文春e-book)[^)]*\)", "", text, flags=re.I)
    # Ruby and subtitles are bracketed differently per catalog: "冴えない彼女(ヒロイン)", "〈※…〉".
    text = re.sub(r"[(（〈<＜《【\[][^)）〉>＞》】\]]*[)）〉>＞》】\]]", "", text)
    text = re.sub(r"[\s　]*(?:第)?[0-9０-９]+(?:巻|冊|$)", "", text)
    return normalized_key(text)


def search_title_variants(title: str) -> list[str]:
    variants = [title]
    stripped = re.sub(r"（[^）]*(?:e-book|ebook|電子|文春e-book)[^）]*）", "", title, flags=re.I)
    stripped = re.sub(r"\([^)]*(?:e-book|ebook|電子|文春e-book)[^)]*\)", "", stripped, flags=re.I)
    stripped = stripped.strip()
    if stripped and stripped not in variants:
        variants.append(stripped)
    return variants


_TRAILING_TAG_PATTERN = re.compile(r"\s*[(（<＜〈《【\[][^()（）<>＜＞〈〉《》【】\[\]]*[)）>＞〉》】\]]\s*$")
_LEADING_TAG_PATTERN = re.compile(r"^\s*[【\[［][^】\]］]*[】\]］]\s*")


def _strip_title_tags(title: str) -> str:
    """Drop label/edition tags such as "(GAノベル)", "<シリーズ名>", "【電子特典付き】"."""
    text = unicodedata.normalize("NFKC", title).strip()
    text = _LEADING_TAG_PATTERN.sub("", text)
    while True:
        stripped = _TRAILING_TAG_PATTERN.sub("", text).strip()
        if stripped == text:
            return text
        text = stripped


def title_volume(title: Any) -> int | None:
    match = re.search(r"(\d+)\s*(?:巻)?$", _strip_title_tags(str(title or "")))
    return int(match.group(1)) if match else None


def base_title(title: str) -> str:
    return re.sub(r"\s*(?:第)?\d+\s*(?:巻)?$", "", _strip_title_tags(title)).strip() or title


def search_title(title: str) -> str:
    """Main title only: subtitles and edition notes ("〈…〉シリーズ", "上下合本版") differ from NDL records."""
    base = base_title(title)
    main = re.split(r"\s*[―\-〈~〜【]|\s+(?:新装版|上下合本版|改訂完全版|新装改訂版)", base)[0].strip()
    return main if len(main) >= 3 else base


def names_match(left: Any, right: Any) -> bool:
    candidate = normalized_key(left)
    seed = normalized_key(right)
    if not candidate or not seed:
        return False
    return seed in candidate or candidate in seed


def parse_date(value: Any) -> date | None:
    if not value:
        return None
    text = str(value).strip()
    compact = re.search(r"(?<!\d)(?P<year>\d{4})(?P<month>\d{2})(?P<day>\d{2})(?!\d)", text)
    if compact:
        try:
            return date(int(compact.group("year")), int(compact.group("month")), int(compact.group("day")))
        except ValueError:
            return None
    compact_month = re.search(r"(?<!\d)(?P<year>\d{4})(?P<month>\d{2})(?!\d)", text)
    if compact_month:
        try:
            return date(int(compact_month.group("year")), int(compact_month.group("month")), 1)
        except ValueError:
            return None
    patterns = (
        r"(?P<year>\d{4})[-./年](?P<month>\d{1,2})[-./月](?P<day>\d{1,2})",
        r"(?P<year>\d{4})[-./年](?P<month>\d{1,2})",
        r"(?P<year>\d{4})",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        year = int(match.group("year"))
        if year < 1500:
            return None
        month = int(match.groupdict().get("month") or 1)
        day = int(match.groupdict().get("day") or 1)
        try:
            return date(year, month, day)
        except ValueError:
            return None
    return None


def normalize_date(value: Any) -> str | None:
    parsed = parse_date(value)
    return parsed.isoformat() if parsed else None
