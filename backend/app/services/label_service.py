from __future__ import annotations

import re

from fastapi import HTTPException

from ..ui_error import UiError
from .character_cast_service import get_character_cast
from .novel_text_service import get_ai_context, get_reading_evidence
from .project_state_service import acquire_project_operation
from .reference_voice_service import build_voice_notes_text
from .segment_repository import require_text_segments
from ..services.project_service import get_book_paths, load_book
from ..utils.files import ArtifactReadError, read_json, write_text_atomic


def _normalize_segment_no(item: dict) -> int:
    value = item.get("segment_no")
    if value is None:
        raise ValueError(f"speaker label missing segment_no: {item}")
    return int(value)


def _read_voice_notes() -> str:
    return build_voice_notes_text()


def _without_manual_progress_lines(ai_context: str) -> str:
    lines = [
        line
        for line in ai_context.splitlines()
        if "labeled through segment_no" not in line.lower()
    ]
    normalized = "\n".join(lines).strip()
    return f"{normalized}\n" if normalized else ""


def read_speaker_labels(book_id: str, *, require_segment_no: bool = False) -> list[dict]:
    load_book(book_id)
    path = get_book_paths(book_id).speaker_labels_tsv
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return []
    except (OSError, UnicodeError) as exc:
        raise ArtifactReadError(f"Unable to read speaker labels {path}: {exc}") from exc

    numbered_lines = [
        (line_no, line)
        for line_no, line in enumerate(raw.splitlines(), start=1)
        if line.strip()
    ]
    if not numbered_lines:
        raise ArtifactReadError(f"Speaker label artifact is empty: {path}")

    _header_line_no, header_line = numbered_lines[0]
    header = header_line.strip().lower()
    if header not in {"segment_no\tspeaker", "id\tspeaker"}:
        raise ArtifactReadError(f"Unsupported speaker label header at {path}: {header_line!r}")

    if require_segment_no and header == "id\tspeaker":
        raise ArtifactReadError(f"Convert id-based speaker labels to segment_no before rebuilding: {path}")
    key_name = "id"
    if header == "segment_no\tspeaker":
        key_name = "segment_no"
    items: list[dict] = []
    seen_keys: set[int | str] = set()
    for line_no, line in numbered_lines[1:]:
        if "\t" not in line:
            raise ArtifactReadError(
                f"Malformed speaker label at {path}, line {line_no}: expected two tab-separated fields"
            )
        key_value, speaker = line.split("\t", 1)
        key_value = key_value.strip()
        speaker = speaker.strip()
        if not key_value:
            raise ArtifactReadError(
                f"Malformed speaker label at {path}, line {line_no}: key is empty"
            )
        if not speaker:
            raise ArtifactReadError(
                f"Malformed speaker label at {path}, line {line_no}: speaker is empty"
            )
        item = {"speaker": speaker}
        if key_name == "segment_no":
            try:
                segment_no = int(key_value)
            except ValueError as exc:
                raise ArtifactReadError(
                    f"Malformed speaker label at {path}, line {line_no}: "
                    f"invalid segment_no {key_value!r}"
                ) from exc
            item["segment_no"] = segment_no
            normalized_key: int | str = segment_no
        else:
            item["id"] = key_value
            normalized_key = key_value
        if normalized_key in seen_keys:
            raise ArtifactReadError(
                f"Duplicate speaker label key at {path}, line {line_no}: {normalized_key!r}"
            )
        seen_keys.add(normalized_key)
        items.append(item)
    return items


def serialize_speaker_labels(items: list[dict]) -> str:
    lines = ["segment_no\tspeaker"]
    for item in items:
        segment_no = _normalize_segment_no(item)
        lines.append(f"{segment_no}\t{item['speaker']}")
    return "\n".join(lines) + "\n"


def _write_speaker_labels_unlocked(book_id: str, items: list[dict]) -> list[dict]:
    load_book(book_id)
    path = get_book_paths(book_id).speaker_labels_tsv
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, serialize_speaker_labels(items), encoding="utf-8")
    return [
        {
            **item,
            "segment_no": _normalize_segment_no(item),
        }
        for item in items
    ]


def write_speaker_labels(book_id: str, items: list[dict]) -> list[dict]:
    with acquire_project_operation(book_id, "speaker_labels_replace", blocking=True):
        return _write_speaker_labels_unlocked(book_id, items)


def validate_speaker_label_items(
    book_id: str,
    items: list[dict],
    *,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
) -> list[dict]:
    if not items:
        raise HTTPException(status_code=400, detail="speaker label payload is empty")

    valid_segment_nos = {int(item["segment_no"]) for item in _get_labeling_segments(book_id)}
    character_cast = get_character_cast(book_id)
    allowed_speakers = {
        str(item["speaker_key"])
        for item in character_cast.get("items", [])
        if item.get("speaker_key")
    }

    seen_segment_nos: set[int] = set()
    normalized: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail=f"speaker label item must be an object: {item!r}")
        if "speaker" not in item:
            raise HTTPException(status_code=400, detail=f"speaker label missing speaker: {item}")

        segment_no = _normalize_segment_no(item)
        speaker = str(item["speaker"]).strip()
        if not speaker:
            raise HTTPException(status_code=400, detail=f"speaker is empty for segment_no={segment_no}")
        if segment_no in seen_segment_nos:
            raise HTTPException(status_code=400, detail=f"duplicate speaker label for segment_no={segment_no}")
        if segment_no not in valid_segment_nos:
            raise HTTPException(status_code=400, detail=f"segment_no={segment_no} is not a text segment")
        if start_segment_no is not None and segment_no < int(start_segment_no):
            raise HTTPException(status_code=400, detail=f"segment_no={segment_no} is before start_segment_no")
        if end_segment_no is not None and segment_no > int(end_segment_no):
            raise HTTPException(status_code=400, detail=f"segment_no={segment_no} is after end_segment_no")
        if speaker not in allowed_speakers:
            raise UiError(
                400,
                f"speaker {speaker!r} is not in character cast allowed_speakers",
                "errors.unknownSpeaker",
                speaker,
            )

        seen_segment_nos.add(segment_no)
        normalized.append({"segment_no": segment_no, "speaker": speaker})

    return normalized


def apply_speaker_labels(
    book_id: str,
    items: list[dict],
    *,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
    validate: bool = True,
) -> list[dict]:
    with acquire_project_operation(book_id, "speaker_labels_apply", blocking=True):
        if validate:
            items = validate_speaker_label_items(
                book_id,
                items,
                start_segment_no=start_segment_no,
                end_segment_no=end_segment_no,
            )
        current = read_speaker_labels(book_id)
        current_by_segment = {
            _normalize_segment_no(item): item["speaker"]
            for item in current
            if "speaker" in item
        }
        for item in items:
            segment_no = _normalize_segment_no(item)
            speaker = str(item["speaker"]).strip()
            if not speaker:
                raise HTTPException(status_code=400, detail=f"speaker is empty for segment_no={segment_no}")
            current_by_segment[segment_no] = speaker
        merged = [
            {"segment_no": segment_no, "speaker": current_by_segment[segment_no]}
            for segment_no in sorted(current_by_segment)
        ]
        return _write_speaker_labels_unlocked(book_id, merged)


def _get_labeling_segments(book_id: str) -> list[dict]:
    return require_text_segments(book_id, include_scene_breaks=False)


def _build_label_progress_from_state(
    segments: list[dict],
    labels: list[dict],
    character_cast: dict,
    *,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
    ai_context: str = "",
) -> dict:
    segment_nos = sorted(
        int(item["segment_no"])
        for item in segments
        if (start_segment_no is None or int(item["segment_no"]) >= int(start_segment_no))
        and (end_segment_no is None or int(item["segment_no"]) <= int(end_segment_no))
    )
    valid_segment_nos = set(segment_nos)
    all_valid_segment_nos = {int(item["segment_no"]) for item in segments}
    labeled_segment_nos = {
        _normalize_segment_no(item)
        for item in labels
        if _normalize_segment_no(item) in valid_segment_nos
    }
    missing_segment_nos = [segment_no for segment_no in segment_nos if segment_no not in labeled_segment_nos]

    labeled_through_segment_no = None
    for segment_no in segment_nos:
        if segment_no not in labeled_segment_nos:
            break
        labeled_through_segment_no = segment_no

    allowed_speakers = {
        str(item["speaker_key"])
        for item in character_cast.get("items", [])
        if item.get("speaker_key")
    }
    required_speakers = {"narrator", "extra_female", "extra_male"}
    missing_required_speakers = sorted(required_speakers - allowed_speakers)
    orphaned_label_count = sum(
        1
        for item in labels
        if _normalize_segment_no(item) not in all_valid_segment_nos
    )

    missing_cast_keys = sorted({
        item["speaker"] for item in labels
        if _normalize_segment_no(item) in valid_segment_nos and item["speaker"] not in allowed_speakers
    })
    contract_warnings: list[str] = []
    if missing_cast_keys:
        contract_warnings.append("labeled speakers missing from character cast: " + ", ".join(missing_cast_keys))
    if missing_required_speakers:
        contract_warnings.append(
            "character cast is missing required fallback speakers: "
            + ", ".join(missing_required_speakers)
        )
    if orphaned_label_count:
        contract_warnings.append(
            f"speaker label artifact contains {orphaned_label_count} labels for non-current text segments"
        )
    if "labeled through segment_no" in ai_context.lower():
        contract_warnings.append(
            "ai_context contains a manual progress line; label_progress is authoritative"
        )

    return {
        "range": {
            "start_segment_no": segment_nos[0] if segment_nos else start_segment_no,
            "end_segment_no": segment_nos[-1] if segment_nos else end_segment_no,
        },
        "text_segment_count": len(segment_nos),
        "labeled_count": len(labeled_segment_nos),
        "missing_count": len(missing_segment_nos),
        "first_missing_segment_no": missing_segment_nos[0] if missing_segment_nos else None,
        "last_labeled_segment_no": max(labeled_segment_nos) if labeled_segment_nos else None,
        "labeled_through_segment_no": labeled_through_segment_no,
        "complete": bool(segment_nos) and not missing_segment_nos and not missing_cast_keys,
        "missing_cast_keys": missing_cast_keys,
        "contract_warnings": contract_warnings,
    }


def build_label_progress(
    book_id: str,
    *,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
) -> dict:
    segments = _get_labeling_segments(book_id)
    labels = read_speaker_labels(book_id)
    character_cast = get_character_cast(book_id)
    return _build_label_progress_from_state(
        segments,
        labels,
        character_cast,
        start_segment_no=start_segment_no,
        end_segment_no=end_segment_no,
        ai_context=get_ai_context(book_id),
    )


def get_next_missing_label_range(
    book_id: str,
    *,
    count: int | None = 50,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
) -> dict | None:
    """The next `count` missing segments in the bounds; `count=None` selects all of them."""
    if count is not None and int(count) <= 0:
        raise HTTPException(status_code=400, detail="count must be > 0")
    segments = _get_labeling_segments(book_id)
    labeled_segment_nos = {
        _normalize_segment_no(item)
        for item in read_speaker_labels(book_id)
    }
    missing_segment_nos = [
        int(item["segment_no"])
        for item in segments
        if int(item["segment_no"]) not in labeled_segment_nos
        and (start_segment_no is None or int(item["segment_no"]) >= int(start_segment_no))
        and (end_segment_no is None or int(item["segment_no"]) <= int(end_segment_no))
    ]
    if not missing_segment_nos:
        return None
    selected = missing_segment_nos if count is None else missing_segment_nos[: int(count)]
    return {
        "start_segment_no": selected[0],
        "end_segment_no": selected[-1],
        "missing_count": len(selected),
    }


QUOTE_PAIRS = {"「": "」", "『": "』", "〈": "〉"}
# Line starts that usually mean speech (〝〟 only as a start mark).
SPOKEN_STARTS = ("「", "『", "〈", "〝")


def quote_openers(segments: list[dict]) -> dict[int, int]:
    """Map each segment that continues an open quote to the segment that opened it.

    A segment starting with 「 always opens a new quote, so books that open every
    paragraph of a long speech without closing the previous one still pair up.
    A segment starting with 『 or 〈 opens one only outside an open quote, and then
    continues until its own closing mark; a balanced 『title』 continues nothing.
    """
    openers: dict[int, int] = {}
    opener = None
    depth = 0
    pair = ("「", "」")
    chapter = None
    for item in segments:
        text = str(item["text"])
        segment_no = int(item["segment_no"])
        if item["chapter_uid"] != chapter:
            chapter, depth, pair = item["chapter_uid"], 0, ("「", "」")
            opener = None
        first = text[:1]
        if first == "「" or (first in QUOTE_PAIRS and depth == 0):
            opener, depth, pair = segment_no, 0, (first, QUOTE_PAIRS[first])
        elif depth > 0 and opener is not None:
            openers[segment_no] = opener
        depth = max(0, depth + text.count(pair[0]) - text.count(pair[1]))
        if depth == 0:
            pair = ("「", "」")
    return openers


def _is_sentence_quote(inner: str) -> bool:
    return bool(re.search(r"[。！？!?]", inner)) or len(inner) >= 15


def looks_mixed(text: str, *, continues: bool) -> bool:
    """A 「…」 or 『…』 sentence and narration in one segment: a closed quote followed by narration,
    or narration around a whole quoted sentence. Short term quotes such as 「ボク」 or a 『title』 do not count."""
    depth, begin, spoken, outside = int(continues), 0, False, []
    title_begin = None
    for index, char in enumerate(text):
        if char == "「":
            if depth == 0:
                begin = index + 1
            depth += 1
        elif char == "」" and depth:
            depth -= 1
            if depth == 0 and (continues and begin == 0 or _is_sentence_quote(text[begin:index])):
                spoken = True
        elif depth == 0 and char == "『" and title_begin is None:
            title_begin = index + 1
        elif depth == 0 and char == "』" and title_begin is not None:
            # 『』 is usually a title; count it as speech only with a comma or sentence punctuation inside.
            inner = text[title_begin:index]
            spoken = spoken or bool(re.search(r"[、。！？!?]", inner)) or len(inner) >= 15
            title_begin = None
        elif depth == 0 and title_begin is None:
            outside.append(char)
    narration = re.sub(r"[\s。、，．！？!?…‥―─ー・「」『』（）()]", "", "".join(outside))
    return spoken and len(narration) >= 2


def format_segment_nos(segment_nos: list[int]) -> str:
    runs: list[str] = []
    ordered = sorted(segment_nos)
    index = 0
    while index < len(ordered):
        end = index
        while end + 1 < len(ordered) and ordered[end + 1] == ordered[end] + 1:
            end += 1
        runs.append(str(ordered[index]) if end == index else f"{ordered[index]}-{ordered[end]}")
        index = end + 1
    return " ".join(runs)


def format_label_spec(items: list[dict]) -> str:
    """Render labels in the sparse `speaker n n-m` form that `parse_label_spec` reads."""
    by_speaker: dict[str, list[int]] = {}
    for item in sorted(items, key=_normalize_segment_no):
        by_speaker.setdefault(str(item["speaker"]), []).append(_normalize_segment_no(item))
    return "".join(f"{speaker} {format_segment_nos(nos)}\n" for speaker, nos in by_speaker.items())


def parse_label_spec(text: str, *, text_segment_nos: set[int] | None = None) -> list[dict]:
    """Parse `speaker 12 15-18` lines; `;` also ends a line, blank lines and `#` comments are ignored.

    With `text_segment_nos`, a range skips the numbers that are not text segments (scene breaks);
    a single number is kept so validation still rejects it.
    """
    items: list[dict] = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        for line in raw_line.split("#", 1)[0].split(";"):
            line = line.strip()
            if not line:
                continue
            speaker, *ranges = line.split()
            if not ranges:
                raise HTTPException(status_code=400,
                                    detail=f"label spec line {line_no} has no segment numbers: {line!r}")
            for value in ranges:
                first, _, last = value.partition("-")
                try:
                    lower, upper = int(first), int(last or first)
                except ValueError as exc:
                    raise HTTPException(status_code=400,
                                        detail=f"label spec line {line_no}: bad range {value!r}") from exc
                if lower > upper:
                    raise HTTPException(status_code=400,
                                        detail=f"label spec line {line_no}: reversed range {value!r}")
                items.extend({"segment_no": n, "speaker": speaker} for n in range(lower, upper + 1)
                             if lower == upper or text_segment_nos is None or n in text_segment_nos)
    return items


def fill_default_speaker(
    book_id: str,
    items: list[dict],
    *,
    speaker: str,
    start_segment_no: int,
    end_segment_no: int,
) -> list[dict]:
    """Add `speaker` for every text segment in the range that is neither listed nor already labeled."""
    listed = {_normalize_segment_no(item) for item in items}
    labeled = {_normalize_segment_no(item) for item in read_speaker_labels(book_id)}
    fill = [
        {"segment_no": int(item["segment_no"]), "speaker": speaker}
        for item in _get_labeling_segments(book_id)
        if start_segment_no <= int(item["segment_no"]) <= end_segment_no
        and int(item["segment_no"]) not in listed | labeled
    ]
    return sorted([*items, *fill], key=_normalize_segment_no)


def inherit_quote_speakers(
    book_id: str,
    items: list[dict],
    *,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
) -> list[dict]:
    """Labels for the unlisted, unlabeled continuations (`^N`) of listed openers: the opener's listed speaker."""
    listed = {_normalize_segment_no(item): item["speaker"] for item in items}
    labeled = {_normalize_segment_no(item) for item in read_speaker_labels(book_id)}
    return [
        {"segment_no": segment_no, "speaker": listed[opener]}
        for segment_no, opener in quote_openers(_get_labeling_segments(book_id)).items()
        if opener in listed and segment_no not in listed and segment_no not in labeled
        and (start_segment_no is None or start_segment_no <= segment_no <= end_segment_no)
    ]


def find_quote_mismatches(book_id: str, items: list[dict]) -> list[dict]:
    """Quote continuations whose speaker would differ from the segment that opened the quote."""
    labels = {_normalize_segment_no(item): item["speaker"] for item in read_speaker_labels(book_id)}
    changed = {_normalize_segment_no(item) for item in items}
    labels.update({_normalize_segment_no(item): item["speaker"] for item in items})
    return [
        {"segment_no": segment_no, "speaker": labels[segment_no],
         "opener_segment_no": opener, "opener_speaker": labels[opener]}
        for segment_no, opener in quote_openers(_get_labeling_segments(book_id)).items()
        if (segment_no in changed or opener in changed)
        and segment_no in labels and opener in labels
        and labels[segment_no] != labels[opener]
    ]


def resolve_next_read_range(
    book_id: str,
    *,
    count: int | None,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
    stay_in_chapter: bool = True,
) -> tuple[int, int] | None:
    """Range covering the next `count` (None: all) missing segments, kept inside the first missing
    segment's chapter unless `stay_in_chapter` is false, and extended so it never stops inside an open quote."""
    next_range = get_next_missing_label_range(
        book_id, count=count, start_segment_no=start_segment_no, end_segment_no=end_segment_no,
    )
    if next_range is None:
        return None
    segments = _get_labeling_segments(book_id)
    start = int(next_range["start_segment_no"])
    end = int(next_range["end_segment_no"])
    chapter = next(item["chapter_uid"] for item in segments if int(item["segment_no"]) == start)
    chapter_nos = [
        int(item["segment_no"]) for item in segments
        if (not stay_in_chapter or item["chapter_uid"] == chapter) and int(item["segment_no"]) >= start
        and (end_segment_no is None or int(item["segment_no"]) <= int(end_segment_no))
    ]
    end = max(n for n in chapter_nos if n <= end)
    openers = quote_openers(segments)
    for segment_no in chapter_nos:
        if segment_no <= end:
            continue
        if segment_no not in openers:
            break
        end = segment_no
    return start, end


def _gaiji_marked_text(text: str, fields: dict) -> str:
    """Show alt-less gaiji images: 〓 when unregistered, ⟨text⟩ when the book's gaiji map fills it."""
    for offset, filled in reversed(fields.get("gaiji_gaps", [])):
        text = text[:offset] + (f"⟨{filled}⟩" if filled else "〓") + text[offset:]
    return text


def _reading_markers(fields: dict) -> str:
    markers = []
    for annotation in fields.get("ruby_annotations", []):
        # 〓 marks a gaiji image in the base that the text itself cannot show.
        base = ("〓" if annotation.get("gaiji") else "") + annotation["base"]
        if annotation["kind"] == "pronunciation":
            markers.append(f"{base}={annotation['reading_raw']}")
        elif annotation["kind"] in {"unsupported", "unclassified"}:
            markers.append(f"{base}?{annotation['reading_raw']}({annotation['kind']})")
    text = " {" + ", ".join(markers) + "}" if markers else ""
    for warning in fields.get("ruby_warnings", []):
        text += f" !{warning['code']}" + (f":{warning['base']}" if warning.get("base") else "") + (
            f"?{warning['reading_raw']}" if warning.get("reading_raw") else "")
    return text


def render_labeling_text(
    book_id: str,
    *,
    start_segment_no: int,
    end_segment_no: int,
    only_missing: bool = True,
    context_before_lines: int = 10,
    context_after_lines: int = 10,
    include_ai_context: bool = True,
    include_voice_notes: bool = False,
    tts_lines: str = "changed",
    brief: bool = False,
    ruby_markers: bool = True,
) -> str:
    """Plain-text labeling view: one line per segment, headers prefixed with `#`.

    `tts_lines` is `changed` (book rules/overrides changed the text), `all` (tts differs from the source),
    or `none`. `brief` drops the speaker/context/legend header for follow-up windows. `ruby_markers=False`
    drops the ruby markers and ruby warnings.
    """
    if start_segment_no > end_segment_no:
        raise HTTPException(status_code=400, detail="start_segment_no must be <= end_segment_no")
    segments = _get_labeling_segments(book_id)
    labels = {_normalize_segment_no(item): item["speaker"] for item in read_speaker_labels(book_id)}
    in_range = [item for item in segments if start_segment_no <= int(item["segment_no"]) <= end_segment_no]
    target_nos = [int(item["segment_no"]) for item in in_range
                  if not only_missing or int(item["segment_no"]) not in labels]
    if not target_nos:
        raise UiError(404, "No target segments in requested range", "errors.noSegments")
    first_index = segments.index(in_range[0])
    last_index = segments.index(in_range[-1])
    window = segments[max(0, first_index - int(context_before_lines)):last_index + 1 + int(context_after_lines)]
    evidence, ruby_enabled = get_reading_evidence(book_id, window)
    openers = quote_openers(segments)
    targets = set(target_nos)

    cast = get_character_cast(book_id)
    book = read_json(get_book_paths(book_id).book_json)
    title = book.get("title") or book["id"]
    lines = [f"# {title} | ruby {'on' if ruby_enabled else 'off'}"]
    if not brief:
        lines.append(
            "# speakers: " + " ".join(f"{item['speaker_key']}({item['name']})" for item in cast.get("items", []))
        )
        if include_ai_context:
            context = _without_manual_progress_lines(get_ai_context(book_id))
            lines.extend(f"# context: {line}" for line in context.splitlines() if line.strip())
        if include_voice_notes:
            lines.extend(f"# voice: {line}" for line in _read_voice_notes().splitlines() if line.strip())
    labelable_nos = {int(segment["segment_no"]) for segment in segments}
    scene_breaks = [
        int(item["segment_no"]) for item in require_text_segments(book_id)
        if target_nos[0] < int(item["segment_no"]) < target_nos[-1]
        and int(item["segment_no"]) not in labelable_nos
    ]
    lines.append(
        f"# target: {format_segment_nos(target_nos)} ({len(target_nos)} segments)"
        + (f"; gaps {format_segment_nos(scene_breaks)} are scene breaks" if scene_breaks else "")
    )
    if not brief:
        lines.append(
            "# line: <segment_no> [existing label] ^<n> = continues the quote opened at n;"
            " {base=reading} = ruby; tts: = text after book rules/overrides;"
            " !mixed? = may mix a quote and narration (check for a split)"
        )

    chapter = section = None
    for item in window:
        segment_no = int(item["segment_no"])
        if segment_no in targets:
            current = "target"
        elif segment_no < start_segment_no:
            current = "context before"
        elif segment_no > end_segment_no:
            current = "context after"
        else:
            current = "labeled"
        if item["chapter_uid"] != chapter:
            chapter = item["chapter_uid"]
            lines.append(f"## chapter: {item['chapter_title']}")
        if current != section:
            section = current
            lines.append(f"## {section}")
        fields = evidence[segment_no]
        parts = [str(segment_no)]
        if segment_no in labels:
            parts.append(f"[{labels[segment_no]}]")
        if segment_no in openers:
            parts.append(f"^{openers[segment_no]}")
        parts.append(_gaiji_marked_text(str(item["text"]), fields) + (_reading_markers(fields) if ruby_markers else ""))
        if start_segment_no <= segment_no <= end_segment_no and looks_mixed(
                str(item["text"]), continues=segment_no in openers):
            parts.append("!mixed?")
        if fields.get("skip_tts"):
            parts.append("[skip_tts]")
        lines.append(" ".join(parts))
        if "tts_text" in fields and tts_lines != "none" and (
                tts_lines == "all" or fields["tts_text"] != fields["ruby_text"]):
            lines.append(f"    tts: {fields['tts_text']}")
    return "\n".join(lines) + "\n"


def search_labeled_segments(
    book_id: str,
    *,
    pattern: str,
    speaker: str | None = None,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
    limit: int = 50,
    width: int | None = None,
) -> str:
    """Segments whose text matches `pattern`, in the read-view line format.

    `width` cuts each text to that many characters around its first match.
    """
    regex = re.compile(pattern)
    segments = _get_labeling_segments(book_id)
    labels = {_normalize_segment_no(item): item["speaker"] for item in read_speaker_labels(book_id)}
    openers = quote_openers(segments)
    matches = [
        item for item in segments
        if (start_segment_no is None or start_segment_no <= int(item["segment_no"]))
        and (end_segment_no is None or int(item["segment_no"]) <= end_segment_no)
        and regex.search(str(item["text"]))
        and (speaker is None or labels.get(int(item["segment_no"])) == speaker)
    ]
    lines = [f"# {len(matches)} matches" + (f" (showing {limit})" if len(matches) > limit else "")]
    for item in matches[:limit]:
        segment_no = int(item["segment_no"])
        parts = [str(segment_no), f"[{labels.get(segment_no, '-')}]"]
        if segment_no in openers:
            parts.append(f"^{openers[segment_no]}")
        text = str(item["text"])
        if width is not None and len(text) > width:
            begin = max(0, min(regex.search(text).start() - width // 3, len(text) - width))
            text = ("…" if begin else "") + text[begin:begin + width] + ("…" if begin + width < len(text) else "")
        parts.append(text)
        lines.append(" ".join(parts))
    return "\n".join(lines) + "\n"
