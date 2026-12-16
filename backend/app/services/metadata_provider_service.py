from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from fastapi import HTTPException

from ..ui_error import UiError
from . import metadata_fields as fields
from . import project_service
from .metadata_fields import normalize_isbn
from .reader_document_service import invalidate_reader_document_cache

logger = logging.getLogger(__name__)

USER_AGENT = "ReadioStudio/0.1 metadata provider"
# NDL search regularly takes 10-25 s; lookups run in the background, so wait for it.
REQUEST_TIMEOUT_SECONDS = 40
# NDL answers bursts with HTTP 429; space requests out and wait before retrying.
NDL_MIN_INTERVAL_SECONDS = 3.0
NDL_RATE_LIMIT_RETRIES = 2
NDL_RATE_LIMIT_WAIT_SECONDS = 60.0
_ndl_lock = threading.Lock()
_ndl_last_request_at = 0.0

DC_NS = {"dc": "http://purl.org/dc/elements/1.1/"}

COMIC_MARKERS = (
    "コミックス",
    "comics",
    "漫画",
    "マンガ",
    "young animal comics",
    "ヤングジャンプコミックス",
    "講談社コミックス",
)


@dataclass
class MetadataSeed:
    title: str | None = None
    author: str | None = None
    publisher: str | None = None
    language: str | None = None
    published: str | None = None
    modified: str | None = None
    isbn: str | None = None
    external_ids: dict[str, str] | None = None


def regenerate_book_metadata(book_id: str, *, lookup: bool = True) -> dict[str, Any]:
    """Apply EPUB (OPF) metadata; with ``lookup`` also query NDL/openBD for ISBN, label and volume."""
    book = project_service.load_book(book_id)
    paths = project_service.get_book_paths(book["id"])
    if not paths.epub.exists():
        raise UiError(404, f"EPUB not found for book: {book_id}", "errors.originalMissing", book_id)

    seed = _read_seed(paths.epub, fallback_title=book.get("title"))
    result = _lookup_metadata(seed) if lookup else _offline_lookup(seed)
    selected = result["selected"]
    if lookup and result["errors"] and (not selected or selected.get("provider") == "opf"):
        # An ISBN-only OPF result is not a successful catalog lookup.
        # A catalog outage must not overwrite metadata an earlier lookup found.
        raise HTTPException(status_code=503, detail=f"Metadata lookup failed for {book_id}: {result['errors']}")
    metadata = _metadata_payload(seed, result)
    updated = project_service.update_book_metadata(book["id"], metadata, replace_keys=LOOKUP_METADATA_KEYS)
    invalidate_reader_document_cache(book["id"])
    return {
        "status": "ok",
        "book": updated,
        "metadata": updated.get("metadata") or {},
        "lookup": result,
    }


# One worker: imports return after the offline pass, and NDL rate-limits parallel searches.
_LOOKUP_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="metadata-lookup")


def schedule_metadata_lookup(book_id: str) -> None:
    _LOOKUP_EXECUTOR.submit(_run_scheduled_lookup, book_id)


def _run_scheduled_lookup(book_id: str) -> None:
    try:
        regenerate_book_metadata(book_id)
    except Exception:
        # Thread boundary: nobody awaits this future, so log instead of losing the error.
        logger.exception("metadata lookup failed book_id=%s", book_id)


def regenerate_all_book_metadata() -> dict[str, Any]:
    items = project_service.list_books()
    results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for item in items:
        book_id = str(item.get("id") or "")
        if not book_id:
            continue
        try:
            results.append(regenerate_book_metadata(book_id))
        except Exception as exc:
            errors.append({"book_id": book_id, "detail": str(exc)})
    return {
        "status": "ok" if not errors else "partial",
        "book_count": len(results),
        "error_count": len(errors),
        "results": results,
        "errors": errors,
    }


def infer_metadata_from_filename(path: Path) -> dict[str, str | None]:
    stem = fields.clean_text(path.stem)
    if not stem:
        return {"title": None, "author": None}
    author = None
    title = stem
    match = re.match(r"^(?P<title>.+?)\s*[（(]\s*(?P<author>[^（）()]+?)\s*[）)]\s*$", stem)
    if match:
        title = match.group("title")
        author = match.group("author")
    return {
        "title": fields.clean_text(title),
        "author": fields.clean_author(author),
    }


def choose_metadata_title(package_title: str | None, fallback_title: str | None) -> str | None:
    package_title = fields.clean_text(package_title)
    fallback_title = fields.clean_text(fallback_title)
    if not package_title:
        return fallback_title
    if not fallback_title:
        return package_title
    if fields.normalized_title(package_title) == fields.normalized_title(fallback_title):
        return package_title
    if _looks_low_quality_package_title(package_title, fallback_title):
        return fallback_title
    return package_title


def _looks_low_quality_package_title(package_title: str, fallback_title: str | None) -> bool:
    if not fallback_title:
        return False
    title = unicodedata.normalize("NFKC", package_title).strip()
    fallback = unicodedata.normalize("NFKC", fallback_title).strip()
    if re.search(r"^\[[^\]]+\]\s*.+", title):
        return True
    if re.search(r"(?:シリーズ|series)\s*\d+(?:[-_]\d+)?$", title, re.I) and not re.search(
        r"(?:シリーズ|series)\s*\d+(?:[-_]\d+)?$",
        fallback,
        re.I,
    ):
        return True
    return False


def _read_seed(epub_path: Path, *, fallback_title: str | None) -> MetadataSeed:
    with zipfile.ZipFile(epub_path) as zf:
        opf_root = _load_opf_root(zf)
        metadata_node = opf_root.find(".//{*}metadata")
        if metadata_node is None:
            return MetadataSeed(title=fallback_title)

        identifiers: dict[str, str] = {}
        external_ids: dict[str, str] = {}
        for node in metadata_node.findall("{*}identifier"):
            value = (node.text or "").strip()
            if not value:
                continue
            scheme = (
                node.attrib.get("{http://www.idpf.org/2007/opf}scheme")
                or node.attrib.get("scheme")
                or node.attrib.get("id")
                or "identifier"
            )
            normalized_scheme = scheme.strip().lower()
            identifiers[normalized_scheme] = value
            normalized_value = value.strip()
            if normalized_scheme in {"asin", "amazon"} or normalized_value.upper().startswith("B0"):
                external_ids["asin"] = normalized_value
            if "kadokawa" in normalized_scheme or "e-code" in normalized_scheme:
                external_ids["kadokawa_e_code"] = normalized_value
            if "jdcn" in normalized_scheme:
                external_ids["jdcn"] = normalized_value

        def find_text(xpath: str) -> str | None:
            node = metadata_node.find(xpath, DC_NS)
            if node is None or not node.text:
                return None
            return fields.clean_text(node.text)

        def meta_text(prop: str) -> str | None:
            for node in metadata_node.findall("{*}meta"):
                if node.attrib.get("property") == prop and node.text:
                    return fields.clean_text(node.text)
            return None

        package_title = find_text("dc:title")
        return MetadataSeed(
            title=choose_metadata_title(package_title, fallback_title),
            author=find_text("dc:creator"),
            publisher=find_text("dc:publisher"),
            language=find_text("dc:language"),
            published=fields.normalize_date(find_text("dc:date")),
            modified=fields.normalize_date(meta_text("dcterms:modified")),
            isbn=_opf_isbn(list(identifiers.values()), language=find_text("dc:language"), title=package_title),
            external_ids=external_ids,
        )


def _opf_isbn(identifiers: list[str], *, language: str | None, title: str | None) -> str | None:
    isbn = fields.first_isbn(identifiers)
    # Some Japanese store EPUBs carry random 978-3/978-1 numbers; Japanese ISBNs use the 4 group.
    japanese = (language or "").lower().startswith("ja") or _contains_cjk(title or "")
    if isbn and japanese and not isbn.startswith("9784"):
        return None
    return isbn


def _load_opf_root(zip_file: zipfile.ZipFile) -> ET.Element:
    container_root = ET.fromstring(zip_file.read("META-INF/container.xml"))
    rootfile = container_root.find(".//{*}rootfile")
    if rootfile is None:
        raise HTTPException(status_code=500, detail="EPUB container.xml missing rootfile")
    return ET.fromstring(zip_file.read(rootfile.attrib["full-path"]))


def _offline_lookup(seed: MetadataSeed) -> dict[str, Any]:
    return {
        "provider": "opf",
        "auto_applied": False,
        "confidence": "pending_lookup",
        "score": 0,
        "seed": _seed_payload(seed),
        "selected": None,
        "candidates": [],
        "rejected": [],
        "errors": [],
    }


def _lookup_metadata(seed: MetadataSeed) -> dict[str, Any]:
    errors: list[str] = []
    if seed.isbn:
        hydrated = _hydrate_isbn(seed.isbn, seed, errors)
        if hydrated:
            return {
                "provider": hydrated.get("provider"),
                "auto_applied": True,
                "confidence": "trusted_isbn",
                "score": 120,
                "seed": _seed_payload(seed),
                "selected": hydrated,
                "candidates": [hydrated],
                "rejected": [],
                "errors": errors,
            }
        return {
            "provider": "opf",
            "auto_applied": True,
            "confidence": "trusted_isbn",
            "score": 100,
            "seed": _seed_payload(seed),
            "selected": {"isbn": seed.isbn, "title": seed.title, "author": seed.author, "provider": "opf"},
            "candidates": [],
            "rejected": [],
            "errors": errors,
        }

    candidates: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    if _looks_japanese(seed):
        candidates.extend(_search_ndl(seed, errors))
    else:
        candidates.extend(_search_openlibrary(seed, errors))
        candidates.extend(_search_ndl(seed, errors, language_hint="eng"))

    scored: list[dict[str, Any]] = []
    for candidate in candidates:
        reason = _reject_reason(candidate, seed)
        if reason:
            rejected.append(_candidate_summary(candidate, reason=reason))
            continue
        scored.append({**candidate, "score": _score_candidate(candidate, seed)})

    # Among equal scores prefer the edition dated closest to the EPUB (bunko vs. hardcover).
    scored.sort(key=lambda item: (item.get("score", 0), -_date_distance_days(item, seed)), reverse=True)
    selected = scored[0] if scored else None
    # Other editions of the same work do not make the match ambiguous; only a different work does.
    rivals = [item for item in scored[1:] if selected and not _same_work(item, selected)]
    runner_up_score = rivals[0].get("score", 0) if rivals else None
    if selected and selected.get("isbn"):
        hydrated = _hydrate_isbn(str(selected["isbn"]), seed, errors)
        if hydrated:
            selected = _merge_hydrated_metadata(selected, hydrated, seed)
            selected["score"] = max(int(selected.get("score") or 0), _score_candidate(selected, seed))
    auto_applied = bool(
        selected
        and selected.get("isbn")
        and (
            selected.get("score", 0) >= 100
            or (selected.get("score", 0) >= 82 and (runner_up_score is None or selected.get("score", 0) - runner_up_score >= 8))
            or (
                selected.get("score", 0) >= 80
                and fields.normalized_title(selected.get("title")) == fields.normalized_title(seed.title)
                and fields.names_match(selected.get("author"), seed.author)
                and (runner_up_score is None or selected.get("score", 0) - runner_up_score >= 8)
            )
        )
    )

    return {
        "provider": selected.get("provider") if selected else None,
        "auto_applied": auto_applied,
        "confidence": "matched" if auto_applied else "candidate",
        "score": selected.get("score") if selected else 0,
        "seed": _seed_payload(seed),
        "selected": selected,
        "candidates": [_candidate_summary(item) for item in scored[:5]],
        "rejected": rejected[:8],
        "errors": errors,
    }


def _hydrate_isbn(isbn: str, seed: MetadataSeed, errors: list[str]) -> dict[str, Any] | None:
    if _looks_japanese(seed):
        openbd = _openbd_isbn(isbn, errors)
        if openbd:
            return openbd
    openlibrary = _openlibrary_isbn(isbn, errors)
    if openlibrary:
        return openlibrary
    return _openbd_isbn(isbn, errors)


def _search_ndl(seed: MetadataSeed, errors: list[str], *, language_hint: str | None = None) -> list[dict[str, Any]]:
    if not seed.title:
        return []
    # NDL stores the series title and the volume separately, so search without label or volume.
    title = fields.search_title(seed.title)
    count = "100" if fields.title_volume(seed.title) else "30"
    search_params = [{"title": title, "cnt": count}]
    if seed.author:
        search_params.insert(0, {"title": title, "creator": seed.author, "cnt": count})
    items: list[dict[str, Any]] = []
    for params in search_params:
        url = "https://ndlsearch.ndl.go.jp/api/opensearch?" + urllib.parse.urlencode(params)
        try:
            raw = _ndl_get(url)
            root = ET.fromstring(raw)
        except ET.ParseError as exc:
            errors.append(f"ndl xml: {exc}")
            continue
        except Exception as exc:
            errors.append(f"ndl: {exc}")
            continue

        for item in root.findall(".//item"):
            title = _find_child_text(item, "title")
            author = _find_child_text(item, "{http://purl.org/dc/elements/1.1/}creator")
            publisher = _find_child_text(item, "{http://purl.org/dc/elements/1.1/}publisher")
            issued = _find_child_text(item, "{http://purl.org/dc/terms/}issued") or _find_child_text(
                item, "{http://purl.org/dc/elements/1.1/}date"
            )
            volume = _find_child_text(item, "{http://ndl.go.jp/dcndl/terms/}volume")
            label = _find_child_text(item, "{http://ndl.go.jp/dcndl/terms/}seriesTitle")
            identifiers = [node.text or "" for node in item.findall("{http://purl.org/dc/elements/1.1/}identifier")]
            subjects = [node.text or "" for node in item.findall("{http://purl.org/dc/elements/1.1/}subject")]
            isbn = fields.first_isbn(identifiers)
            if not isbn:
                continue
            if language_hint == "eng" and _contains_cjk(title or ""):
                continue
            candidate = {
                "provider": "ndl",
                "isbn": isbn,
                "title": fields.clean_text(title),
                "author": fields.clean_author(author),
                "publisher": fields.clean_text(publisher),
                "published": fields.normalize_date(issued),
                "issued": issued,
                "volume": fields.clean_text(volume),
                "label": fields.clean_text(label),
                "subjects": [fields.clean_text(value) for value in subjects if value],
            }
            # The creator field of light novels is often the illustrator, whose hits are comics;
            # dropping them here lets the title-only query run.
            if not _is_comic(candidate):
                items.append(candidate)
        if items:
            break
    return _dedupe_candidates(items)


def _search_openlibrary(seed: MetadataSeed, errors: list[str]) -> list[dict[str, Any]]:
    if not seed.title:
        return []
    params = {"title": fields.search_title_variants(seed.title)[0], "limit": "20", "fields": "title,author_name,publisher,first_publish_year,isbn,language"}
    if seed.author:
        params["author"] = seed.author
    url = "https://openlibrary.org/search.json?" + urllib.parse.urlencode(params)
    try:
        payload = json.loads(_http_get(url))
    except Exception as exc:
        errors.append(f"openlibrary search: {exc}")
        return []
    docs = payload.get("docs", []) if isinstance(payload, dict) else []
    candidates: list[dict[str, Any]] = []
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        isbns = [normalize_isbn(str(value)) for value in doc.get("isbn", []) if normalize_isbn(str(value))]
        isbn = _prefer_isbn(isbns, seed)
        if not isbn:
            continue
        candidates.append(
            {
                "provider": "openlibrary",
                "isbn": isbn,
                "title": fields.clean_text(doc.get("title")),
                "author": fields.clean_author(", ".join(doc.get("author_name", [])[:2])),
                "publisher": fields.clean_text(", ".join(doc.get("publisher", [])[:3])),
                "published": str(doc.get("first_publish_year")) if doc.get("first_publish_year") else None,
            }
        )
    return _dedupe_candidates(candidates)


def _openlibrary_isbn(isbn: str, errors: list[str]) -> dict[str, Any] | None:
    normalized = normalize_isbn(isbn)
    if not normalized:
        return None
    try:
        payload = json.loads(_http_get(f"https://openlibrary.org/isbn/{normalized}.json"))
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            errors.append(f"openlibrary isbn {normalized}: {exc}")
        return None
    except Exception as exc:
        errors.append(f"openlibrary isbn {normalized}: {exc}")
        return None
    publishers = payload.get("publishers", []) if isinstance(payload, dict) else []
    return {
        "provider": "openlibrary",
        "isbn": normalized,
        "title": fields.clean_text(payload.get("title")),
        "publisher": fields.clean_text(", ".join(publishers[:2])),
        "published": fields.normalize_date(payload.get("publish_date")),
        "extent": payload.get("number_of_pages"),
    }


def _openbd_isbn(isbn: str, errors: list[str]) -> dict[str, Any] | None:
    normalized = normalize_isbn(isbn)
    if not normalized:
        return None
    try:
        payload = json.loads(_http_get("https://api.openbd.jp/v1/get?" + urllib.parse.urlencode({"isbn": normalized})))
    except Exception as exc:
        errors.append(f"openbd {normalized}: {exc}")
        return None
    if not isinstance(payload, list) or not payload or not isinstance(payload[0], dict):
        return None
    item = payload[0]
    summary = item.get("summary", {}) if isinstance(item.get("summary"), dict) else {}
    onix = item.get("onix", {}) if isinstance(item.get("onix"), dict) else {}
    descriptive = onix.get("DescriptiveDetail", {}) if isinstance(onix.get("DescriptiveDetail"), dict) else {}
    collateral = onix.get("CollateralDetail", {}) if isinstance(onix.get("CollateralDetail"), dict) else {}
    series = _extract_openbd_series(descriptive)
    text_content = collateral.get("TextContent", [])
    description = None
    if isinstance(text_content, list):
        for entry in text_content:
            if isinstance(entry, dict) and entry.get("Text"):
                description = fields.clean_text(entry.get("Text"))
                break
    return {
        "provider": "openbd",
        "isbn": normalized,
        "title": fields.clean_text(summary.get("title")),
        "author": fields.clean_author(summary.get("author")),
        "publisher": fields.clean_text(summary.get("publisher")),
        "published": fields.normalize_date(summary.get("pubdate")),
        "series": series.get("series"),
        "label": series.get("label"),
        "volume": series.get("volume"),
        "description": description,
    }


def _extract_openbd_series(descriptive: dict[str, Any]) -> dict[str, str | None]:
    collection = descriptive.get("Collection")
    if not isinstance(collection, list):
        collection = [collection] if isinstance(collection, dict) else []
    result = {"series": None, "label": None, "volume": None}
    for item in collection:
        if not isinstance(item, dict):
            continue
        title_details = item.get("TitleDetail", [])
        if not isinstance(title_details, list):
            title_details = [title_details] if isinstance(title_details, dict) else []
        for title_detail in title_details:
            if not isinstance(title_detail, dict):
                continue
            title_elements = title_detail.get("TitleElement", [])
            if not isinstance(title_elements, list):
                title_elements = [title_elements] if isinstance(title_elements, dict) else []
            for element in title_elements:
                if not isinstance(element, dict):
                    continue
                text = fields.clean_text(element.get("TitleText", {}).get("content") if isinstance(element.get("TitleText"), dict) else element.get("TitleText"))
                if text and not result["series"]:
                    result["series"] = text
                part = element.get("PartNumber")
                if part and not result["volume"]:
                    result["volume"] = str(part)
    return result


# Every key _metadata_payload can write; a new lookup replaces all of them, so stale values do not linger.
LOOKUP_METADATA_KEYS = frozenset({
    "title", "author", "language", "published", "publisher", "isbn", "external_ids",
    "metadata_source", "metadata_lookup", "original_title", "volume",
    "series", "label", "description", "extent", "price", "title_transcription", "author_transcription",
})


def _metadata_payload(seed: MetadataSeed, lookup: dict[str, Any]) -> dict[str, Any]:
    selected = lookup.get("selected") or {}
    auto_applied = bool(lookup.get("auto_applied"))
    applied = selected if auto_applied else {}
    applied_title = fields.clean_text(applied.get("title"))
    seed_title = fields.clean_text(seed.title)
    # The EPUB title is what the reader sees on the book; catalog titles drop volumes and
    # re-punctuate subtitles ("魔女の旅々" for volume 12, "―…―" as " : …").
    title = seed_title or applied_title
    applied_author = fields.clean_author(applied.get("author"))
    seed_author = fields.clean_author(seed.author)
    author = applied_author or seed_author
    if applied_author and seed_author and not fields.names_match(applied_author, seed_author):
        author = seed_author
    source = {
        "provider": lookup.get("provider"),
        "confidence": lookup.get("confidence"),
        "score": lookup.get("score"),
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "auto_applied": auto_applied,
    }
    payload: dict[str, Any] = {
        "title": title,
        "author": author,
        "language": seed.language,
        "published": applied.get("published") or seed.published,
        "publisher": applied.get("publisher") or seed.publisher,
        "isbn": applied.get("isbn") or seed.isbn,
        "external_ids": seed.external_ids or {},
        "metadata_source": source,
        "metadata_lookup": {
            "seed": lookup.get("seed"),
            "selected": _candidate_summary(selected) if selected else None,
            "candidate_count": len(lookup.get("candidates") or []),
            "rejected_count": len(lookup.get("rejected") or []),
            "errors": lookup.get("errors") or [],
        },
    }
    if payload.get("title") and seed.title and fields.clean_text(payload.get("title")) != fields.clean_text(seed.title):
        payload["original_title"] = seed.title
    seed_volume = fields.title_volume(seed.title)
    if seed_volume:
        payload["volume"] = str(seed_volume)
    if auto_applied:
        # Catalog "volume" fields usually hold label numbers; the EPUB title's volume is set above.
        for key in ("series", "label", "description", "extent", "price", "title_transcription", "author_transcription"):
            value = selected.get(key)
            if value not in (None, "", []):
                payload[key] = value
    return {key: value for key, value in payload.items() if value not in (None, "", [])}


def _merge_hydrated_metadata(candidate: dict[str, Any], hydrated: dict[str, Any], seed: MetadataSeed) -> dict[str, Any]:
    merged = dict(candidate)
    for key, value in hydrated.items():
        if value in (None, "", []):
            continue
        if key == "title":
            candidate_title = fields.clean_text(candidate.get("title"))
            seed_title = fields.clean_text(seed.title)
            if candidate_title and seed_title and fields.normalized_title(value) != fields.normalized_title(seed_title):
                continue
        if key == "author":
            candidate_author = fields.clean_author(candidate.get("author"))
            seed_author = fields.clean_author(seed.author)
            if candidate_author and seed_author and not fields.names_match(value, seed_author):
                continue
        merged[key] = value
    return merged


def _reject_reason(candidate: dict[str, Any], seed: MetadataSeed) -> str | None:
    if _is_comic(candidate):
        return "comic"
    seed_volume = fields.title_volume(seed.title) or 1
    candidate_volume = _candidate_volume(candidate)
    if candidate_volume is None and seed_volume > 1:
        return "volume_unknown"
    if candidate_volume is not None and candidate_volume != seed_volume:
        return "volume_mismatch"
    candidate_date = fields.parse_date(candidate.get("published") or candidate.get("issued"))
    if candidate_date and candidate_date > date.today():
        return "future"
    seed_published = fields.parse_date(seed.published)
    seed_modified = fields.parse_date(seed.modified)
    if candidate_date and seed_published and (candidate_date - seed_published).days > 180:
        return "too_new_for_epub"
    if candidate_date and not seed_published and seed_modified and (candidate_date - seed_modified).days > 90:
        return "too_new_for_epub"
    return None


def _score_candidate(candidate: dict[str, Any], seed: MetadataSeed) -> int:
    score = 0
    candidate_title = fields.normalized_title(candidate.get("title"))
    seed_title = fields.normalized_title(seed.title)
    if candidate_title == seed_title:
        score += 45
    elif seed_title and (seed_title in candidate_title or candidate_title in seed_title):
        score += 30
    if fields.names_match(candidate.get("author"), seed.author):
        score += 25
    if fields.names_match(candidate.get("publisher"), seed.publisher):
        score += 15
    if _same_month(candidate.get("published") or candidate.get("issued"), seed.published):
        score += 20
    elif _same_year(candidate.get("published") or candidate.get("issued"), seed.published):
        score += 12
    if candidate.get("isbn"):
        score += 10
    if _publisher_family_bonus(candidate.get("publisher"), seed.publisher):
        score += 12
    return score


def _prefer_isbn(isbns: list[str], seed: MetadataSeed) -> str | None:
    if not isbns:
        return None
    unique = list(dict.fromkeys(isbns))
    if seed.publisher and re.search(r"random\s*house|ballantine", seed.publisher, re.I):
        for isbn in unique:
            if isbn in {"9780593135204", "9780593135228"}:
                return isbn
    return unique[0]


def _ndl_get(url: str) -> str:
    global _ndl_last_request_at
    with _ndl_lock:
        for attempt in range(NDL_RATE_LIMIT_RETRIES + 1):
            time.sleep(max(0.0, _ndl_last_request_at + NDL_MIN_INTERVAL_SECONDS - time.monotonic()))
            try:
                return _http_get(url)
            except urllib.error.HTTPError as exc:
                if exc.code != 429 or attempt == NDL_RATE_LIMIT_RETRIES:
                    raise
                retry_after = exc.headers.get("Retry-After", "")
                time.sleep(float(retry_after) if retry_after.isdigit() else NDL_RATE_LIMIT_WAIT_SECONDS)
            finally:
                _ndl_last_request_at = time.monotonic()
    raise AssertionError("unreachable")


def _http_get(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json, application/xml"})
    try:
        response = urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise
    with response:
        return response.read().decode("utf-8", errors="replace")


def _find_child_text(node: ET.Element, name: str) -> str | None:
    child = node.find(name)
    if child is None or not child.text:
        return None
    return child.text.strip()


def _same_work(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return fields.normalized_title(left.get("title")) == fields.normalized_title(right.get("title")) and fields.names_match(
        left.get("author"), right.get("author")
    )


def _date_distance_days(candidate: dict[str, Any], seed: MetadataSeed) -> int:
    candidate_date = fields.parse_date(candidate.get("published") or candidate.get("issued"))
    seed_date = fields.parse_date(seed.published) or fields.parse_date(seed.modified)
    if not candidate_date or not seed_date:
        return 1_000_000
    return abs((candidate_date - seed_date).days)


def _candidate_volume(candidate: dict[str, Any]) -> int | None:
    volume = unicodedata.normalize("NFKC", str(candidate.get("volume") or ""))
    # NDL volume strings: "12", "第3巻", "BOOK2". Label numbers ("さ-08-10", "16890") and "上巻" are not volumes.
    match = re.fullmatch(r"\s*(?:第|book\s*|vol\.?\s*)?(\d{1,3})\s*(?:巻)?\s*", volume, re.I)
    if match:
        return int(match.group(1))
    return fields.title_volume(candidate.get("title"))


def _contains_cjk(value: str) -> bool:
    return bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff]", value))


def _looks_japanese(seed: MetadataSeed) -> bool:
    language = (seed.language or "").lower()
    return language.startswith("ja") or _contains_cjk(seed.title or "") or _contains_cjk(seed.author or "")


def _publisher_family_bonus(candidate_publisher: Any, seed_publisher: Any) -> bool:
    candidate = str(candidate_publisher or "").casefold()
    seed = str(seed_publisher or "").casefold()
    if "random house" in seed and ("ballantine" in candidate or "del rey" in candidate):
        return True
    return False


def _same_year(candidate_date: Any, seed_date: Any) -> bool:
    candidate = fields.parse_date(candidate_date)
    seed = fields.parse_date(seed_date)
    return bool(candidate and seed and candidate.year == seed.year)


def _same_month(candidate_date: Any, seed_date: Any) -> bool:
    candidate = fields.parse_date(candidate_date)
    seed = fields.parse_date(seed_date)
    return bool(candidate and seed and candidate.year == seed.year and candidate.month == seed.month)


def _is_comic(candidate: dict[str, Any]) -> bool:
    haystack = " ".join(
        str(value or "")
        for value in (
            candidate.get("title"),
            candidate.get("series"),
            candidate.get("label"),
            candidate.get("publisher"),
            " ".join(candidate.get("subjects") or []),
        )
    ).casefold()
    if any(marker in haystack for marker in COMIC_MARKERS):
        return True
    subjects = [str(value) for value in candidate.get("subjects") or []]
    return any(value.startswith("Y84") or value.startswith("726.1") for value in subjects)


def _dedupe_candidates(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for item in items:
        key = str(item.get("isbn") or item.get("title") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _seed_payload(seed: MetadataSeed) -> dict[str, Any]:
    return {
        "title": seed.title,
        "author": seed.author,
        "publisher": seed.publisher,
        "language": seed.language,
        "published": seed.published,
        "modified": seed.modified,
        "isbn": seed.isbn,
        "external_ids": seed.external_ids or {},
    }


def _candidate_summary(candidate: dict[str, Any], *, reason: str | None = None) -> dict[str, Any]:
    keys = ("provider", "isbn", "title", "author", "publisher", "published", "issued", "score", "series", "label", "volume")
    summary = {key: candidate.get(key) for key in keys if candidate.get(key) not in (None, "", [])}
    if reason:
        summary["reason"] = reason
    return summary
