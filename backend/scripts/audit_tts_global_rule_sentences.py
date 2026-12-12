from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR / "backend"))
from app.config import DATA_DIR, GLOBAL_TTS_RULES_PATH
from app.services.ruby_annotation_service import RUBY_SCHEMA_VERSION, project_segment_ruby, ruby_tts_input, replace_unprotected
from app.services.ruby_settings_service import validate_ruby_settings
from app.utils.files import read_json
from app.utils.jsonl import read_jsonl
DEFAULT_OUTPUT_DIR = ROOT_DIR / "temp" / "tts_global_rule_audit"


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _iter_jsonl(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line_no, raw in enumerate(f, start=1):
            line = raw.strip()
            if not line:
                continue
            item = json.loads(line)
            if not isinstance(item, dict):
                raise ValueError(f"{path}:{line_no}: expected object")
            items.append(item)
    return items


def _load_data_dir() -> Path:
    return DATA_DIR


def _load_global_rules() -> list[dict[str, Any]]:
    payload = _read_json(GLOBAL_TTS_RULES_PATH)
    items = payload.get("items")
    if not isinstance(items, list):
        raise ValueError("global TTS rules payload missing items list")
    return [item for item in items if isinstance(item, dict) and item.get("enabled", True)]


def _matches(rule: dict[str, Any], text: str) -> bool:
    mode = str(rule.get("mode") or "literal").strip().lower()
    pattern = str(rule.get("pattern") or "")
    if not pattern:
        return False
    if mode == "literal":
        return pattern in text
    if mode in {"regex", "skip"}:
        return re.search(pattern, text) is not None
    return False


def _project_title(project_dir: Path) -> str:
    book_json = project_dir / "book.json"
    if not book_json.is_file():
        return project_dir.name
    payload = _read_json(book_json)
    return str(payload.get("title") or payload.get("name") or project_dir.name)


def build_report(data_dir: Path) -> dict[str, Any]:
    rules = _load_global_rules()
    projects_dir = data_dir / "projects"
    if not projects_dir.is_dir():
        raise FileNotFoundError(f"projects dir not found: {projects_dir}")

    hits_by_rule: dict[str, list[dict[str, Any]]] = defaultdict(list)
    hit_keys_by_rule: dict[str, set[tuple[str, int, str]]] = defaultdict(set)
    project_dirs = sorted([p for p in projects_dir.iterdir() if p.is_dir()], key=lambda p: p.name)

    for project_dir in project_dirs:
        segments_path = project_dir / "segments" / "segments.jsonl.gz"
        if not segments_path.is_file():
            continue
        title = _project_title(project_dir)
        settings_path = project_dir / "ruby_tts.json"
        settings = validate_ruby_settings(_read_json(settings_path)) if settings_path.is_file() else {"enabled": True}
        segments = read_jsonl(segments_path)
        if settings["enabled"]:
            model = read_json(project_dir / "source" / "document_model.json.gz")
            if model.get("ruby_schema_version") != RUBY_SCHEMA_VERSION:
                raise ValueError(f"Ruby annotations are not prepared: {project_dir.name}")
            segments = project_segment_ruby(segments, model)
        for item in segments:
            text = str(item.get("text") or "")
            if not text:
                continue
            ruby_text, protected = ruby_tts_input(item, settings)
            for rule in rules:
                if not _matches(rule, text):
                    continue
                rule_id = str(rule.get("id") or rule.get("pattern") or "")
                segment_no = int(item.get("segment_no") or 0)
                key = (project_dir.name, segment_no, text)
                if key in hit_keys_by_rule[rule_id]:
                    continue
                hit_keys_by_rule[rule_id].add(key)
                mode = str(rule.get("mode") or "literal")
                if mode == "skip":
                    effective = re.fullmatch(str(rule["pattern"]), ruby_text) is not None
                else:
                    changed, _ = replace_unprotected(ruby_text, protected, str(rule["pattern"]),
                        str(rule.get("replace") or ""), regex=mode == "regex")
                    effective = changed != ruby_text
                hits_by_rule[rule_id].append(
                    {
                        "book_id": project_dir.name,
                        "book_title": title,
                        "segment_no": segment_no,
                        "segment_uid": item.get("segment_uid"),
                        "text_kind": item.get("text_kind"),
                        "text": text,
                        "effective_after_ruby": effective,
                    }
                )

    rule_summaries = []
    for rule in rules:
        rule_id = str(rule.get("id") or rule.get("pattern") or "")
        hits = sorted(
            hits_by_rule.get(rule_id, []),
            key=lambda h: (str(h["book_id"]), int(h["segment_no"])),
        )
        rule_summaries.append(
            {
                "id": rule_id,
                "mode": str(rule.get("mode") or ""),
                "pattern": str(rule.get("pattern") or ""),
                "replace": str(rule.get("replace") or ""),
                "hit_count": len(hits),
                "effective_after_ruby_count": sum(hit["effective_after_ruby"] for hit in hits),
                "hits": hits,
            }
        )
    return {
        "data_dir": str(data_dir),
        "rules_path": str(GLOBAL_TTS_RULES_PATH),
        "project_count": len(project_dirs),
        "rules": rule_summaries,
    }


def _write_markdown(report: dict[str, Any], path: Path) -> None:
    lines: list[str] = []
    lines.append("# TTS Global Rule Original Sentence Audit")
    lines.append("")
    lines.append(f"- data_dir: `{report['data_dir']}`")
    lines.append(f"- projects scanned: {report['project_count']}")
    lines.append("")
    for rule in report["rules"]:
        lines.append(
            f"## {rule['id']} ({rule['mode']}) `{rule['pattern']}` -> `{rule['replace']}`"
        )
        lines.append("")
        lines.append(f"hits: {rule['hit_count']}")
        lines.append(f"effective after ruby (each rule independently): {rule['effective_after_ruby_count']}")
        lines.append("")
        for hit in rule["hits"]:
            lines.append(
                f"- `{hit['book_id']}` seg {hit['segment_no']} "
                f"uid `{hit.get('segment_uid')}`: {hit['text']}"
            )
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def _write_tts_jsonl(report: dict[str, Any], path: Path) -> None:
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, int, str]] = set()
    for rule in report["rules"]:
        for hit in rule["hits"]:
            key = (str(hit["book_id"]), int(hit["segment_no"]), str(hit["text"]))
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                {
                    "segment_no": len(rows) + 1,
                    "segment_uid": f"tts_global_rule_audit_{len(rows) + 1:04d}",
                    "source_book_id": hit["book_id"],
                    "source_segment_no": hit["segment_no"],
                    "source_segment_uid": hit.get("segment_uid"),
                    "text_kind": "body",
                    "content_kind": "text",
                    "text": hit["text"],
                    "tts_text": hit["text"],
                    "speaker": "speaker",
                    "skip_tts": False,
                }
            )
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _write_representative_tts_jsonl(report: dict[str, Any], path: Path) -> None:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rule in report["rules"]:
        if int(rule["hit_count"]) <= 0:
            continue
        if str(rule["mode"]) == "skip":
            continue
        pattern = str(rule["pattern"])
        if pattern in {"[〈〉〝〟]", "──"}:
            continue
        hit = rule["hits"][0]
        text = str(hit["text"])
        if text in seen:
            continue
        seen.add(text)
        rows.append(
            {
                "segment_no": len(rows) + 1,
                "segment_uid": f"tts_global_rule_representative_{len(rows) + 1:04d}",
                "rule_id": rule["id"],
                "rule_pattern": rule["pattern"],
                "rule_replace": rule["replace"],
                "source_book_id": hit["book_id"],
                "source_segment_no": hit["segment_no"],
                "source_segment_uid": hit.get("segment_uid"),
                "text_kind": "body",
                "content_kind": "text",
                "text": text,
                "tts_text": text,
                "speaker": "speaker",
                "skip_tts": False,
            }
        )
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Find original project sentences containing enabled global TTS rule patterns."
    )
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    args = parser.parse_args()

    data_dir = Path(args.data_dir) if args.data_dir else _load_data_dir()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    report = build_report(data_dir)
    json_path = output_dir / "tts_global_rule_sentence_audit.json"
    md_path = output_dir / "tts_global_rule_sentence_audit.md"
    tts_jsonl_path = output_dir / "irodori_raw_review_segments.jsonl"
    representative_tts_jsonl_path = output_dir / "irodori_raw_representative_review_segments.jsonl"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_markdown(report, md_path)
    _write_tts_jsonl(report, tts_jsonl_path)
    _write_representative_tts_jsonl(report, representative_tts_jsonl_path)

    print(json.dumps(
        {
            "json": str(json_path),
            "markdown": str(md_path),
            "tts_jsonl": str(tts_jsonl_path),
            "representative_tts_jsonl": str(representative_tts_jsonl_path),
            "total_hits": sum(int(rule["hit_count"]) for rule in report["rules"]),
            "unique_tts_rows": sum(1 for _ in tts_jsonl_path.open("r", encoding="utf-8")),
            "representative_tts_rows": sum(1 for _ in representative_tts_jsonl_path.open("r", encoding="utf-8")),
        },
        ensure_ascii=False,
        indent=2,
    ))


if __name__ == "__main__":
    main()
