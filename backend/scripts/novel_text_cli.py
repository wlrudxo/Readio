from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
import zipfile
from pathlib import Path

from fastapi import HTTPException


ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.services.novel_text_service import (  # noqa: E402
    get_ai_context, list_gaiji_gaps, preview_book_rule_changes, save_ai_context,
)
from app.services.character_cast_service import get_character_cast, save_character_cast  # noqa: E402
from app.services.label_service import (  # noqa: E402
    apply_speaker_labels,
    build_label_progress,
    SPOKEN_STARTS,
    fill_default_speaker,
    find_quote_mismatches,
    format_label_spec,
    format_segment_nos,
    get_next_missing_label_range,
    inherit_quote_speakers,
    parse_label_spec,
    read_speaker_labels,
    render_labeling_text,
    resolve_next_read_range,
    search_labeled_segments,
    validate_speaker_label_items,
)
from app.config import PROJECTS_DIR  # noqa: E402
from app.utils.files import read_json, write_json  # noqa: E402
from app.services.project_service import get_book_paths  # noqa: E402
from app.services.reader_document_service import ensure_viewer_ready  # noqa: E402
from app.services.segment_override_service import add_segment_split_overrides  # noqa: E402
from app.services.segmentation_ruleset_service import (  # noqa: E402
    load_segmentation_settings,
    save_segmentation_settings,
)
from app.services.document_v2_bootstrap_service import (  # noqa: E402
    bootstrap_document_v2,
    get_document_v2_status,
    preview_document_v2_rebuild,
)
from app.services.segment_repository import require_text_segments  # noqa: E402
from app.services.reference_voice_service import build_voice_notes_text  # noqa: E402
from app.services.tts_rules_service import get_combined_tts_rules  # noqa: E402
from app.services.ruby_settings_service import (  # noqa: E402
    kana_size_path, load_gaiji_text, load_ruby_settings, save_gaiji_text,
)
from app.services.ruby_preview_service import refresh_document_ruby, update_ruby_corrections  # noqa: E402
from app.services.ruby_kana_size_service import build_kana_size_corrections  # noqa: E402


def _print_json(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _read_input(args: argparse.Namespace, *, label: str) -> str:
    if getattr(args, "spec", None):
        return args.spec
    if getattr(args, "file", None):
        return Path(args.file).read_text(encoding="utf-8")
    if getattr(args, "stdin", False):
        return sys.stdin.read()
    raise SystemExit(f"{label} requires --file or --stdin" + (" or --spec" if hasattr(args, "spec") else ""))


def _read_json(args: argparse.Namespace, *, label: str) -> object:
    try:
        return json.loads(_read_input(args, label=label))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"invalid {label} JSON: {exc}") from exc


def _read_label_items(args: argparse.Namespace) -> list[dict]:
    """A JSON array of {segment_no, speaker}, or the sparse `speaker 12 15-18` spec."""
    if (args.default or args.default_map) and not args.file and not args.stdin and not args.spec:
        return []  # The whole range takes the default speaker.
    text = _read_input(args, label="labels apply")
    if text.lstrip().startswith("["):
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"invalid label JSON: {exc}") from exc
    text_nos = {int(item["segment_no"]) for item in require_text_segments(args.book_id, include_scene_breaks=False)}
    return parse_label_spec(text, text_segment_nos=text_nos)


def _parse_default_map(value: str) -> list[tuple[int, int, str]]:
    """`START-END=KEY,START-END=KEY` -> sorted, non-overlapping (start, end, speaker) sections."""
    sections = []
    for entry in value.split(","):
        span, _, speaker = entry.strip().partition("=")
        first, _, last = span.partition("-")
        try:
            lower, upper = int(first), int(last or first)
        except ValueError:
            lower = upper = None
        if lower is None or not speaker.strip() or lower > upper:
            raise SystemExit(f"bad --default-map entry {entry!r}; expected START-END=KEY")
        sections.append((lower, upper, speaker.strip()))
    sections.sort()
    for (_, previous_end, _), (lower, _, _) in zip(sections, sections[1:]):
        if lower <= previous_end:
            raise SystemExit(f"--default-map sections overlap at {lower}")
    return sections


def _normalize_query(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def _list_books() -> list[dict]:
    """Id and title of every project, read from book.json alone.

    `project_service.list_books` builds full records (cover, voice stats), which reads every other book's
    files and fails on any one unreadable file.
    """
    books = []
    for child in sorted(PROJECTS_DIR.iterdir()):
        book = read_json(child / "book.json", default=None) if child.is_dir() else None
        if book:
            books.append({"id": book["id"], "title": book.get("title")})
    return books


def _resolve_book_id(query: str) -> str:
    """Exact book id, or the one book whose id or title contains the (NFKC-normalized) query."""
    if re.fullmatch(r"[\w-]+", query):
        exact = read_json(PROJECTS_DIR / query / "book.json")
        if exact and exact["id"] == query:
            return query
    needle = _normalize_query(query)
    matches = [book for book in _list_books()
               if needle in _normalize_query(book["id"]) or needle in _normalize_query(str(book.get("title") or ""))]
    if len(matches) != 1:
        found = "".join(f"\n  {book['id']}" for book in matches) or " none"
        raise SystemExit(f"book {query!r} matched {len(matches)} books:{found}")
    print(f"# book: {matches[0]['id']}", file=sys.stderr)
    return matches[0]["id"]


def _labeled_segment_nos(book_id: str) -> set[int]:
    return {int(item["segment_no"]) for item in read_speaker_labels(book_id)}


def _chapters(book_id: str) -> list[dict]:
    """Compact chapter list with label progress per chapter."""
    labeled = _labeled_segment_nos(book_id)
    text_nos = [int(item["segment_no"]) for item in require_text_segments(book_id, include_scene_breaks=False)]
    items = []
    for chapter in ensure_viewer_ready(book_id)["chapters"]:
        label_range = chapter["label_range"]
        start, end = label_range["start_segment_no"], label_range["end_segment_no"]
        entry = {"index": chapter["index"], "title": chapter["title"], "start": start, "end": end,
                 "chapter_uid": chapter.get("chapter_uid")}
        if start is not None:
            nos = [n for n in text_nos if start <= n <= end]
            entry["missing"] = sum(1 for n in nos if n not in labeled)
            entry["segments"] = len(nos)
        items.append(entry)
    return items


def _chapter_range(book_id: str, index: int) -> tuple[int, int]:
    for chapter in _chapters(book_id):
        if chapter["index"] == index:
            if chapter["start"] is None:
                raise SystemExit(f"chapter {index} ({chapter['title']}) has no text segments")
            return chapter["start"], chapter["end"]
    raise SystemExit(f"chapter {index} not found; see `chapters`")


def _bounds(args: argparse.Namespace) -> tuple[int | None, int | None]:
    if args.chapter is not None:
        if args.start is not None or args.end is not None:
            raise SystemExit("--chapter cannot be combined with --start/--end")
        return _chapter_range(args.book_id, args.chapter)
    if (args.start is None) != (args.end is None):
        raise SystemExit("--start and --end must be given together")
    return args.start, args.end


def _optional_range(args: argparse.Namespace) -> tuple[int, int]:
    """--start/--end, each defaulting to the book's first/last text segment."""
    nos = [int(item["segment_no"]) for item in require_text_segments(args.book_id, include_scene_breaks=False)]
    return (nos[0] if args.start is None else args.start), (nos[-1] if args.end is None else args.end)


def _labels_read(args: argparse.Namespace) -> None:
    # Without --all, --start alone reads the next missing segments from that point on.
    if args.start is not None and args.end is None and not args.all and args.chapter is None:
        start, end = args.start, None
    else:
        start, end = _bounds(args)
    truncated = ""
    if args.all:
        if start is None:
            raise SystemExit("labels read --all requires --chapter or --start/--end")
        read_start, read_end = start, end
    else:
        # --start/--end reads the whole range (across chapters) unless --next is given.
        whole = args.end is not None
        count = args.next if args.next is not None else None if whole else 150
        resolved = resolve_next_read_range(args.book_id, count=count, start_segment_no=start, end_segment_no=end,
                                           stay_in_chapter=not (whole or args.cross_chapters))
        if resolved is None:
            print("# complete: no missing labels in range")
            return
        read_start, read_end = resolved
        rest = None if end is None else get_next_missing_label_range(
            args.book_id, count=None, start_segment_no=read_end + 1, end_segment_no=end)
        if rest is not None:
            truncated = (f"# truncated at {read_end}: {rest['missing_count']} missing segments remain in "
                         f"{rest['start_segment_no']}-{end}\n")
    text = render_labeling_text(
        args.book_id,
        start_segment_no=read_start,
        end_segment_no=read_end,
        only_missing=not args.all,
        context_before_lines=args.context_before,
        context_after_lines=args.context_after,
        include_ai_context=not args.no_ai_context,
        include_voice_notes=args.include_voice_notes,
        tts_lines="all" if args.tts else "none" if args.no_tts else "changed",
        brief=args.brief,
        ruby_markers=not args.no_ruby_markers,
    ) + truncated
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        target = next(line for line in text.splitlines() if line.startswith("# target: "))
        print(f"# wrote {args.out} ({len(text.splitlines())} lines); {target[2:]}"
              + (f"; {truncated[2:].strip()}" if truncated else ""))
    else:
        sys.stdout.write(text)


def _labels_apply(args: argparse.Namespace) -> None:
    items = _read_label_items(args)
    if (args.start is None) != (args.end is None):
        raise SystemExit("--start and --end must be given together")
    sections = _parse_default_map(args.default_map) if args.default_map else [
        (args.start, args.end, args.default)] if args.default else []
    if sections and args.start is None:
        raise SystemExit("labels apply --default/--default-map requires --start and --end")
    listed = {int(item["segment_no"]) for item in items}
    if args.start is not None:
        outside = [n for n in listed | {n for section in sections for n in section[:2]}
                   if not args.start <= n <= args.end]
        if outside:
            raise SystemExit(f"segments outside --start/--end {args.start}-{args.end}: "
                             f"{format_segment_nos(outside)}; drop them or widen the range")
    # Unlisted continuations of a listed opener take its speaker before any default.
    inherited = inherit_quote_speakers(args.book_id, items, start_segment_no=args.start, end_segment_no=args.end)
    items = [*items, *inherited]
    for lower, upper, speaker in sections:
        items = fill_default_speaker(args.book_id, items, speaker=speaker, start_segment_no=lower, end_segment_no=upper)
    items = validate_speaker_label_items(args.book_id, items, start_segment_no=args.start, end_segment_no=args.end)
    # Spoken lines that fell through to the default: an unlisted speaker would hide here.
    defaulted = {item["segment_no"] for item in items} - listed - {item["segment_no"] for item in inherited}
    speakers = {item["segment_no"]: item["speaker"] for item in items}
    spoken = [item for item in require_text_segments(args.book_id, include_scene_breaks=False)
              if item["segment_no"] in speakers and item["text"].startswith(SPOKEN_STARTS)]
    defaulted_quotes = [f"{item['segment_no']} {item['text'][:40]}" for item in spoken
                        if item["segment_no"] in defaulted]
    # Quote lines explicitly given (or inheriting) a narration key: a forgotten speaker shows here too.
    narration_quotes = [
        f"{item['segment_no']} [{speakers[item['segment_no']]}] {item['text'][:40]}" for item in spoken
        if item["segment_no"] not in defaulted
        and (speakers[item["segment_no"]] == "narrator" or speakers[item["segment_no"]].startswith("narrator_"))
    ]
    segment_nos = [item["segment_no"] for item in items]
    start = args.start if args.start is not None else min(segment_nos)
    end = args.end if args.end is not None else max(segment_nos)
    speaker_counts: dict[str, int] = {}
    for item in items:
        speaker_counts[item["speaker"]] = speaker_counts.get(item["speaker"], 0) + 1
    summary: dict = {
        "updated_count": len(items),
        "range": f"{start}-{end}",
        "speaker_counts": dict(sorted(speaker_counts.items())),
        "inherited_count": len(inherited),
        "default_quote_lines": defaulted_quotes,
        "narration_quote_lines": narration_quotes,
    }
    mismatches = [] if args.skip_quote_check else find_quote_mismatches(args.book_id, items)
    if args.dry_run:
        _print_json({**summary, "dry_run": True, "quote_mismatches": mismatches})
        return
    if mismatches:
        _print_json({"error": "quote continuation speaker differs from its opener; "
                     "fix the labels or pass --skip-quote-check", "quote_mismatches": mismatches})
        raise SystemExit(1)
    apply_speaker_labels(args.book_id, items, start_segment_no=start, end_segment_no=end, validate=False)
    progress = build_label_progress(args.book_id, start_segment_no=start, end_segment_no=end)
    book_progress = build_label_progress(args.book_id)
    _print_json({
        **summary,
        "range_missing_count": progress["missing_count"],
        "range_complete": progress["complete"],
        "next_missing_segment_no": book_progress["first_missing_segment_no"],
        "contract_warnings": book_progress["contract_warnings"],
        "quote_mismatches": mismatches,
    })


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="AI labeling tools for one book. Also: `list-books`, `voice-notes` (no book_id).",
    )
    parser.add_argument("book_id", help="Book id, or any unique part of its id or title")
    commands = parser.add_subparsers(dest="command", required=True)

    context = commands.add_parser("context", help="Book-specific attribution memory (ai_context.txt)").add_subparsers(
        dest="action", required=True)
    context.add_parser("get", help="Print the whole context")
    context_set = context.add_parser("set", help="Replace the whole context")
    context_set.add_argument("--file")
    context_set.add_argument("--stdin", action="store_true")
    context_add = context.add_parser("add", help="Append one line")
    context_add.add_argument("--text", required=True)

    characters = commands.add_parser("characters", help="Speaker cast").add_subparsers(dest="action", required=True)
    characters.add_parser("get", help="Print the cast JSON")
    characters_set = characters.add_parser("set", help="Replace the cast with a JSON object")
    characters_set.add_argument("--file")
    characters_set.add_argument("--stdin", action="store_true")
    characters_add = characters.add_parser("add", help="Add speakers; repeat --key/--name pairs for several")
    characters_add.add_argument("--key", action="append", required=True,
                                help="Stable speaker_key (lowercase, no spaces)")
    characters_add.add_argument("--name", action="append", required=True)
    characters_add.add_argument("--ref-audio", help="voice:id from voice library (one speaker only)")
    characters_rename = characters.add_parser("rename", help="Change display names; repeat --key/--name pairs")
    characters_rename.add_argument("--key", action="append", required=True, help="Existing speaker_key")
    characters_rename.add_argument("--name", action="append", required=True)

    commands.add_parser("chapters", help="Compact chapter list with per-chapter missing label counts")

    segments = commands.add_parser("segments", help="Segment overrides").add_subparsers(dest="action", required=True)
    split = segments.add_parser(
        "split", help="Split segments into exact text parts in one rebuild; prints the result after it is committed")
    split.add_argument("--segment-no", type=int, help="One segment; its parts come from --parts-file or --stdin")
    split.add_argument("--parts-file", dest="file", help="JSON array of strings")
    split.add_argument("--splits-file", help='JSON array of {"segment_no": N, "parts": [...]} '
                                            "using the numbers from before this call")
    split.add_argument("--stdin", action="store_true",
                       help="Read the parts (with --segment-no) or the splits array (without) from stdin")
    split.add_argument("--created-by", default="manual")
    split.add_argument("--reason", default="manual_split")
    split.add_argument("--note")
    settings = segments.add_parser("settings", help="Show or change this book's segmentation settings")
    settings.add_argument("--split-double-quotes", choices=("on", "off"),
                          help="on: 『』 lines are speech and get their own segments (only with the user's approval)")
    rebuild = segments.add_parser("rebuild", help="Rebuild segments from the EPUB with the current rules and settings")
    rebuild.add_argument("--preview", action="store_true", help="Show the segment diff without writing")

    labels = commands.add_parser("labels", help="Read, search, and apply speaker labels").add_subparsers(
        dest="action", required=True)
    status = labels.add_parser("status", help="Derived progress and contract warnings")
    status.add_argument("--start", type=int)
    status.add_argument("--end", type=int)
    read = labels.add_parser("read", help="Plain-text view of the next missing segments (or a range with --all)")
    read.add_argument("--chapter", type=int, help="Chapter index from `chapters`")
    read.add_argument("--start", type=int)
    read.add_argument("--end", type=int)
    read.add_argument("--next", type=int, metavar="COUNT",
                      help="Missing segments per window (default 150; with --start/--end the whole range)")
    read.add_argument("--cross-chapters", action="store_true",
                      help="Let the next-missing window continue into the following chapters")
    read.add_argument("--all", action="store_true", help="Show every segment in the bounds with its label")
    read.add_argument("--context-before", type=int, default=10)
    read.add_argument("--context-after", type=int, default=10)
    read.add_argument("--no-ai-context", action="store_true")
    read.add_argument("--include-voice-notes", action="store_true")
    tts = read.add_mutually_exclusive_group()
    tts.add_argument("--tts", action="store_true", help="Show tts text wherever it differs from the source")
    tts.add_argument("--no-tts", action="store_true", help="Omit tts lines (for reads after the readings are settled)")
    read.add_argument("--brief", action="store_true", help="Omit the speaker/context/legend header")
    read.add_argument("--no-ruby-markers", action="store_true", help="Omit {ruby} markers and ruby warnings")
    read.add_argument("--out", metavar="FILE", help="Write the view to FILE (UTF-8) and print a one-line summary")
    get = labels.add_parser("get", help="Existing labels as a sparse spec (whole book without --start/--end)")
    get.add_argument("--start", type=int)
    get.add_argument("--end", type=int)
    get.add_argument("--counts", action="store_true", help="Print speaker counts for the range instead")
    missing = labels.add_parser("missing", help="Missing segment numbers (whole book without --start/--end)")
    missing.add_argument("--start", type=int)
    missing.add_argument("--end", type=int)
    search = labels.add_parser("search", help="Segments whose text matches a regex, with their labels")
    search.add_argument("--pattern", required=True, help="Python regex matched against segment text")
    search.add_argument("--speaker", help="Only segments labeled with this speaker")
    search.add_argument("--start", type=int, help="Either bound may be given alone")
    search.add_argument("--end", type=int)
    search.add_argument("--limit", type=int, default=50)
    search.add_argument("--width", type=int, help="Cut each text to this many characters around the match")
    apply = labels.add_parser(
        "apply", help="Apply a sparse spec (`speaker 12 15-18`) or a JSON array",
        description="Ranges skip scene breaks. An unlisted, unlabeled quote continuation (^N) takes the speaker "
                    "listed for its opener N (inherited_count) before any default fills the rest. "
                    "default_quote_lines: quote lines the default filled; narration_quote_lines: other quote "
                    "lines that got narrator or narrator_*.")
    apply.add_argument("--file")
    apply.add_argument("--stdin", action="store_true")
    apply.add_argument("--spec", help="Inline spec text instead of a file; `;` separates lines, "
                                      "e.g. \"azuki_mother 1457-1465; renako 1466\"")
    apply.add_argument("--start", type=int)
    apply.add_argument("--end", type=int)
    default = apply.add_mutually_exclusive_group()
    default.add_argument("--default", metavar="SPEAKER",
                         help="Label every unlisted, unlabeled segment in --start..--end with SPEAKER")
    default.add_argument("--default-map", metavar="START-END=KEY,...",
                         help="Per-section defaults inside --start..--end, e.g. "
                              "\"100-180=narrator_a,181-250=narrator_b\"")
    apply.add_argument("--dry-run", action="store_true")
    apply.add_argument("--skip-quote-check", action="store_true")

    rules = commands.add_parser("tts-rules", help="Book pronunciation rules").add_subparsers(dest="action", required=True)
    rules.add_parser("list", help="Book-scoped rules and ruby settings")
    rule_help = {
        "preview": "Preview new book rules; repeat --pattern/--replace pairs for several",
        "add": "Add book rules (previewed first; nothing is saved if one fails); repeat --pattern/--replace pairs",
        "update": "Change the replacement of existing book rules; repeat --pattern/--replace pairs",
        "remove": "Remove existing book rules; repeat --pattern for several",
    }
    for name, help_text in rule_help.items():
        rule = rules.add_parser(name, help=f"{help_text}. Ruby follows the saved book setting")
        rule.add_argument("--pattern", action="append", required=True)
        if name != "remove":
            rule.add_argument("--replace", action="append", required=True)
        if name in ("preview", "add"):
            rule.add_argument("--regex", action="store_true", help="Treat every --pattern as a Python regex")
        rule.add_argument("--samples", type=int, default=8, metavar="N", help="Changed samples per pattern (default 8)")
        rule.add_argument("--summary", action="store_true", help="One compact line per pattern, no samples")
        rule.add_argument("--until", type=int, metavar="N",
                          help="Only count and sample segments <= N (keeps later text out of view)")
    gaiji = commands.add_parser("gaiji", help="Alt-less gaiji images: the text TTS reads for each").add_subparsers(
        dest="action", required=True)
    gaiji_list = gaiji.add_parser("list", help="Each image with its segments, a sample (〓 = the image), and its text")
    gaiji_list.add_argument("--extract", metavar="DIR", help="Also copy each image file from the EPUB into DIR")
    gaiji_set = gaiji.add_parser("set", help="Register the text of images; repeat --src/--text pairs")
    gaiji_set.add_argument("--src", action="append", required=True, help="Image path as printed by `gaiji list`")
    gaiji_set.add_argument("--text", action="append", required=True)
    gaiji_remove = gaiji.add_parser("remove", help="Unregister images; repeat --src")
    gaiji_remove.add_argument("--src", action="append", required=True)
    ruby = commands.add_parser("ruby", help="Ruby reading corrections").add_subparsers(dest="action", required=True)
    kana = ruby.add_parser("kana-size", help="Regenerate small-kana corrections for 並字ルビ from UniDic "
                                             "(needs requirements-dev.txt) and list unresolved pairs")
    kana.add_argument("--dry-run", action="store_true")
    ruby.add_parser("refresh", help="Recompute derived ruby/gaiji annotations (text, UIDs, labels, audio unchanged)")
    for name, help_text in (("correct", "Add or replace manual corrections; repeat --base/--raw/--reading"),
                            ("uncorrect", "Remove manual corrections; repeat --base/--raw")):
        rule = ruby.add_parser(name, help=help_text)
        rule.add_argument("--base", action="append", required=True)
        rule.add_argument("--raw", action="append", required=True, help="The ruby reading as written")
        if name == "correct":
            rule.add_argument("--reading", action="append", required=True,
                              help="What TTS reads; equal to --raw cancels a generated correction")
    return parser


def _ruby(args: argparse.Namespace) -> None:
    if args.action == "refresh":
        refresh_document_ruby(args.book_id)
        print("# ruby and gaiji annotations refreshed")
        return
    if args.action == "kana-size":
        result = build_kana_size_corrections(args.book_id)
        if not args.dry_run:
            write_json(kana_size_path(args.book_id), result)
        print(f"# namiji {'yes' if result['namiji'] else 'no'}: {len(result['items'])} corrections"
              f"{' (dry run)' if args.dry_run else ' written'}, {len(result['unresolved'])} unresolved")
        for row in result["unresolved"]:
            print(f"unresolved {row['base']}={row['reading_raw']}")
        return
    if len(args.raw) != len(args.base) or args.action == "correct" and len(args.reading) != len(args.base):
        raise SystemExit(f"ruby {args.action} needs one --raw (and --reading) per --base")
    rows = [{"base": base, "reading_raw": raw, **({"reading": reading} if reading else {})}
            for base, raw, reading in zip(args.base, args.raw, getattr(args, "reading", None) or [None] * len(args.base))]
    settings = update_ruby_corrections(args.book_id, rows, remove=args.action == "uncorrect")
    print(f"# {len(settings['corrections'])} manual corrections")


def _gaiji(args: argparse.Namespace) -> None:
    groups = list_gaiji_gaps(args.book_id)
    if args.action == "list":
        members = zipfile.ZipFile(get_book_paths(args.book_id).epub) if args.extract else None
        for index, group in enumerate(groups, 1):
            line = (f"{group['src']}\t{group['text'] or '-'}\t{len(group['segment_nos'])}x "
                    f"{format_segment_nos(sorted(set(group['segment_nos'])))}\t{group['sample']}")
            if members:
                # EPUB members carry the OPF directory prefix; the image path is relative to it.
                name = next(n for n in members.namelist() if n == group["src"] or n.endswith("/" + group["src"]))
                target = Path(args.extract) / f"{index:03d}_{Path(name).name}"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(members.read(name))
                line += f"\t{target}"
            print(line)
        print(f"# {len(groups)} images, {sum(len(g['segment_nos']) for g in groups)} occurrences, "
              f"{sum(1 for g in groups if g['text'])} registered")
        return
    known = {group["src"] for group in groups}
    unknown = [src for src in args.src if src not in known]
    if unknown:
        raise SystemExit(f"not an alt-less gaiji image of this book: {', '.join(unknown)}; see `gaiji list`")
    items = load_gaiji_text(args.book_id)
    if args.action == "set":
        if len(args.src) != len(args.text) or any(not text for text in args.text):
            raise SystemExit("gaiji set needs one non-empty --text per --src")
        items.update(zip(args.src, args.text))
    else:
        for src in args.src:
            items.pop(src, None)
    save_gaiji_text(args.book_id, items)
    for group in groups:
        if group["src"] in args.src:
            print(f"{group['src']}\t{items.get(group['src'], '-')}\t{len(group['segment_nos'])} segments")


def _context(args: argparse.Namespace) -> None:
    if args.action == "get":
        print(get_ai_context(args.book_id), end="")
    elif args.action == "add":
        current = get_ai_context(args.book_id)
        separator = "" if not current or current.endswith("\n") else "\n"
        save_ai_context(args.book_id, f"{current}{separator}{args.text.strip()}\n")
    else:
        save_ai_context(args.book_id, _read_input(args, label="context set"))


def _characters(args: argparse.Namespace) -> None:
    book_id = args.book_id
    if args.action == "get":
        _print_json(get_character_cast(book_id))
        return
    if args.action == "set":
        _print_json(save_character_cast(book_id, _read_json(args, label="character cast")))
        return
    if len(args.key) != len(args.name):
        raise SystemExit(f"characters {args.action} needs one --name per --key")
    cast = get_character_cast(book_id)
    by_key = {item["speaker_key"]: item for item in cast["items"]}
    if args.action == "rename":
        unknown = [key for key in args.key if key not in by_key]
        if unknown:
            raise SystemExit(f"unknown speaker_key: {', '.join(unknown)}")
        for key, name in zip(args.key, args.name):
            by_key[key]["name"] = name
    else:
        if args.ref_audio and len(args.key) > 1:
            raise SystemExit("--ref-audio applies to a single speaker; add it separately")
        duplicates = sorted({key for key in args.key if key in by_key or args.key.count(key) > 1})
        if duplicates:
            raise SystemExit(f"speaker_key already exists or repeats: {', '.join(duplicates)}; "
                             "use 'characters set' to update")
        cast["items"].extend({"speaker_key": key, "name": name, "ref_audio": args.ref_audio}
                             for key, name in zip(args.key, args.name))
    _print_json(save_character_cast(book_id, cast))


def _chapters_command(args: argparse.Namespace) -> None:
    for chapter in _chapters(args.book_id):
        if chapter["start"] is None:
            span = "-"
        else:
            span = f"{chapter['start']}-{chapter['end']} missing {chapter['missing']}/{chapter['segments']}"
        print(f"{chapter['index']}\t{chapter['title']}\t{span}")


def _segments(args: argparse.Namespace) -> None:
    book_id = args.book_id
    if args.action == "settings":
        if args.split_double_quotes is not None:
            save_segmentation_settings(book_id, {
                **load_segmentation_settings(book_id), "split_double_quotes": args.split_double_quotes == "on",
            })
        _print_json({"settings": load_segmentation_settings(book_id),
                     "segmentation": get_document_v2_status(book_id)["segmentation"]})
        return
    if args.action == "rebuild":
        if args.preview:
            preview = preview_document_v2_rebuild(book_id)
            _print_json({"current": preview["current"], "next": preview["next"], "diff": preview["diff"]})
        else:
            result = bootstrap_document_v2(book_id)
            _print_json({"segments": result["segments"], "preservation": result["preservation"]})
        return
    if args.segment_no is not None:
        if args.splits_file:
            raise SystemExit("use either --segment-no with --parts-file/--stdin or --splits-file")
        splits = [{"segment_no": args.segment_no, "parts": _read_json(args, label="split parts")}]
    elif args.file:
        raise SystemExit("--parts-file needs --segment-no; use --splits-file for several splits")
    elif not args.splits_file and not args.stdin:
        raise SystemExit("segments split needs --segment-no with --parts-file/--stdin, or --splits-file/--stdin")
    else:
        args.file = args.splits_file
        splits = _read_json(args, label="splits")

    def progress(event: dict) -> None:
        if event["type"] == "phase":
            print(f"segments split: {event['message']}", file=sys.stderr, flush=True)

    result = add_segment_split_overrides(
        book_id, splits, created_by=args.created_by, reason=args.reason, note=args.note, on_event=progress,
    )
    # Printed only after the rebuild is committed: an immediate read sees these numbers.
    _print_json({
        "status": "committed",
        "project_revision": result["project_revision"],
        "segment_count": result["document_v2"]["segments"]["count"],
        "splits": [
            {"old_segment_no": item["original_segment_no"], "relabel_range": item["relabel_range"],
             "new_segments": item["new_segments"]}
            for item in result["splits"]
        ],
        "renumbering": result["renumbering"],
        "preservation": result["document_v2"]["preservation"],
    })


def _labels(args: argparse.Namespace) -> None:
    book_id = args.book_id
    if args.action == "status":
        if (args.start is None) != (args.end is None):
            raise SystemExit("--start and --end must be given together")
        _print_json(build_label_progress(book_id, start_segment_no=args.start, end_segment_no=args.end))
    elif args.action == "read":
        _labels_read(args)
    elif args.action == "get":
        start, end = _optional_range(args)
        items = [item for item in read_speaker_labels(book_id) if start <= item["segment_no"] <= end]
        if args.counts:
            counts: dict[str, int] = {}
            for item in items:
                counts[item["speaker"]] = counts.get(item["speaker"], 0) + 1
            for speaker, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0])):
                print(f"{speaker} {count}")
            print(f"# {len(items)} labeled in {start}-{end}")
        else:
            sys.stdout.write(format_label_spec(items))
    elif args.action == "search":
        sys.stdout.write(search_labeled_segments(
            book_id, pattern=args.pattern, speaker=args.speaker,
            start_segment_no=args.start, end_segment_no=args.end, limit=args.limit, width=args.width,
        ))
    elif args.action == "missing":
        start, end = _optional_range(args)
        labeled = _labeled_segment_nos(book_id)
        nos = [int(item["segment_no"]) for item in require_text_segments(book_id, include_scene_breaks=False)
               if start <= int(item["segment_no"]) <= end and int(item["segment_no"]) not in labeled]
        _print_json({"range": f"{start}-{end}", "missing_count": len(nos), "missing": format_segment_nos(nos)})
    else:
        _labels_apply(args)


def _tts_rules(args: argparse.Namespace) -> None:
    book_id, action = args.book_id, args.action
    if action == "list":
        ruby_settings = load_ruby_settings(book_id)
        _print_json({
            # Generated maps can hold hundreds of entries; `ruby kana-size` and `gaiji list` show them.
            "ruby": {**ruby_settings, "gaiji": len(ruby_settings["gaiji"]),
                     "kana_size": len(ruby_settings["kana_size"])},
            "book_rules": [item for item in get_combined_tts_rules(book_id)["items"] if item["scope"] == "project"],
        })
        return
    replaces = getattr(args, "replace", None) or [None] * len(args.pattern)
    if len(args.pattern) != len(replaces):
        raise SystemExit(f"tts-rules {action} needs one --replace per --pattern")
    if len(set(args.pattern)) != len(args.pattern):
        raise SystemExit("a --pattern is repeated")
    previews = preview_book_rule_changes(
        book_id, list(zip(args.pattern, replaces)), regex=getattr(args, "regex", False),
        action="add" if action == "preview" else action, save=action != "preview",
        limit=args.samples, until=args.until,
    )
    if not args.summary:
        print(json.dumps(previews, ensure_ascii=False, indent=2))
        return
    for preview in previews:
        readings = ", ".join(f"{key}×{count}" for key, count in preview["ruby_readings_in_book"].items())
        target = "" if preview["replace"] is None else f" -> {preview['replace']}"
        print(f"{preview['pattern']}{target} ({preview['action']}, {preview['mode']}"
              + (", saved" if preview.get("saved") else "")
              + (f", until {args.until}" if args.until is not None else "")
              + f"): {preview['segment_count']} segments, "
              f"{preview['changed_count']} changed, unchanged {format_segment_nos(preview['unchanged_segment_nos']) or '-'}"
              f"; ruby {readings or '-'}")


COMMANDS = {
    "context": _context,
    "characters": _characters,
    "chapters": _chapters_command,
    "segments": _segments,
    "labels": _labels,
    "tts-rules": _tts_rules,
    "ruby": _ruby,
    "gaiji": _gaiji,
}


def main() -> None:
    if len(sys.argv) == 2 and sys.argv[1] == "list-books":
        for book in _list_books():
            print(f"{book['id']}\t{book.get('title') or ''}")
        return
    if len(sys.argv) == 2 and sys.argv[1] == "voice-notes":
        print(build_voice_notes_text())
        return

    if any(name in sys.argv[2:] for name in ("list-books", "voice-notes")):
        raise SystemExit("list-books and voice-notes take no book_id: novel_text_cli.py list-books")
    args = _build_parser().parse_args()
    args.book_id = _resolve_book_id(args.book_id)
    COMMANDS[args.command](args)


if __name__ == "__main__":
    try:
        main()
    except HTTPException as exc:
        print(json.dumps({"error": exc.detail}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1) from exc
