from __future__ import annotations

from typing import Any


# Ornaments publishers use alone on a line between scenes (★　★　★, ※, †, ♥, ◯ ...).
SCENE_BREAK_CHARS = set("＊*◇◆□■○●△▲▽▼…・ー－—─★☆※†‡♠♤♥♡♣♧♦◯〇◎✦✧❖")
QUOTE_PAIRS = {
    "「": "」",
    "『": "』",
}
OPEN_QUOTES = set(QUOTE_PAIRS)
# Quotes that start their own segment. 『』 is usually a title, term, or quoted
# phrase inside a sentence; books that write other speakers' lines in 『』 opt in.
SPEECH_QUOTES = frozenset("「")
SPEECH_QUOTES_WITH_DOUBLE = frozenset("「『")
CLOSING_QUOTE_TAIL_CHARS = set("」』）】〗〙〟'\"》〉〕")
SENTENCE_END_CHARS = set("。！？!?")
PARENTHETICAL_PAIRS = {
    "（": "）",
    "(": ")",
}
MAX_MERGED_QUOTE_CHARS = 80
MAX_SEGMENT_CHARS_WITHOUT_SENTENCE_END = 80
MAX_NESTED_QUOTE_CHARS = 120
MAX_HARD_SEGMENT_CHARS = 120
MIN_COMMA_SPLIT_HEAD_CHARS = 20
MIN_COMMA_SPLIT_TAIL_CHARS = 15
COMMA_SPLIT_CHARS = {"、", "，", ","}
QUOTE_TAIL_CONTINUATION_PREFIXES = ("って",)
MAX_MERGED_QUOTE_TAIL_CHARS = 80
MAX_SHORT_NARRATION_SEGMENT_CHARS = 80
MAX_MERGED_SHORT_NARRATION_CHARS = 80
SHORT_NARRATION_QUOTE_CHARS = set("「」『』")
MAX_INLINE_EMPHASIS_QUOTE_CHARS = 8


def is_scene_break_text(text: str) -> bool:
    stripped = "".join(str(text).split())
    return bool(stripped) and all(ch in SCENE_BREAK_CHARS for ch in stripped)


def guess_text_kind(text: str) -> str:
    if is_scene_break_text(text):
        return "scene_break"
    return "body"


def split_sentences(text: str, *, split_double_quotes: bool = False) -> list[dict[str, Any]]:
    speech_quotes = SPEECH_QUOTES_WITH_DOUBLE if split_double_quotes else SPEECH_QUOTES
    # A 『』 that is not speech stays whole, like a parenthetical, even across 。
    opaque_pairs = PARENTHETICAL_PAIRS if split_double_quotes else {**PARENTHETICAL_PAIRS, "『": "』"}
    sentences: list[dict[str, Any]] = []
    trimmed_text = text.strip()
    if not trimmed_text:
        return sentences

    for raw_segment, raw_start in _iter_sentence_chunks(trimmed_text, opaque_pairs):
        segment = raw_segment.strip()
        if not segment:
            continue

        left_trim = len(raw_segment) - len(raw_segment.lstrip())
        start = raw_start + left_trim
        sentences.extend(_split_mixed_dialogue_segment(segment, start, speech_quotes))

    sentences = _attach_dangling_quote_tails(trimmed_text, sentences)
    sentences = _merge_segments_inside_quotes(trimmed_text, sentences)
    sentences = _merge_quote_tail_continuations(trimmed_text, sentences)
    sentences = _split_quote_narration_segments(trimmed_text, sentences, speech_quotes)
    sentences = _split_long_segments_on_commas(trimmed_text, sentences)
    sentences = _merge_short_narration_segments(trimmed_text, sentences)
    sentences = _attach_orphan_punctuation(trimmed_text, sentences)
    if sentences:
        return sentences

    return [{"text": trimmed_text, "text_start": 0, "text_end": len(trimmed_text)}]


def _iter_sentence_chunks(text: str, opaque_pairs: dict[str, str]) -> list[tuple[str, int]]:
    chunks: list[tuple[str, int]] = []
    start = 0
    paren_stack: list[str] = []
    index = 0

    while index < len(text):
        char = text[index]
        if char in opaque_pairs:
            paren_stack.append(opaque_pairs[char])
            index += 1
            continue

        if paren_stack and char == paren_stack[-1]:
            paren_stack.pop()
            index += 1
            continue

        if char in SENTENCE_END_CHARS and not paren_stack:
            end = _sentence_end_boundary(text, index + 1)
            chunks.append((text[start:end], start))
            start = end
            index = end
            continue

        index += 1

    if start < len(text):
        chunks.append((text[start:], start))
    return chunks


ORPHAN_PUNCTUATION_CHARS = set("、。，．,.")


def _attach_orphan_punctuation(text: str, segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A piece that is only "、" or "。" (left after a split at a closing quote) joins the previous one."""
    attached: list[dict[str, Any]] = []
    for segment in segments:
        if attached and segment["text"] and set(segment["text"]) <= ORPHAN_PUNCTUATION_CHARS:
            previous = attached[-1]
            end = int(segment["text_end"])
            attached[-1] = {**previous, "text": text[int(previous["text_start"]):end], "text_end": end}
            continue
        attached.append(segment)
    return attached


def _sentence_end_boundary(text: str, end: int) -> int:
    """Extend a sentence end over what belongs to it, so none of it becomes its own segment:
    more end marks ("!?"), closing quotes, a "。"/"、" right after a closing quote ("」。"), and a
    closing quote that follows a line break ("!\n」")."""
    while end < len(text):
        char = text[end]
        if char in CLOSING_QUOTE_TAIL_CHARS or char in SENTENCE_END_CHARS:
            end += 1
            continue
        if char in "、，" and text[end - 1] in CLOSING_QUOTE_TAIL_CHARS:
            end += 1
            continue
        next_visible = end
        while next_visible < len(text) and text[next_visible].isspace():
            next_visible += 1
        if next_visible > end and next_visible < len(text) and text[next_visible] in CLOSING_QUOTE_TAIL_CHARS:
            end = next_visible
            continue
        return end
    return end


def _split_long_segments_on_commas(text: str, segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    split_segments: list[dict[str, Any]] = []
    for segment in segments:
        split_segments.extend(_split_long_segment_on_commas(text, segment))
    return split_segments


def _merge_short_narration_segments(text: str, segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(segments) < 2:
        return segments

    merged: list[dict[str, Any]] = []
    group: list[dict[str, Any]] = []

    def flush_group() -> None:
        nonlocal group
        if len(group) < 2:
            merged.extend(group)
            group = []
            return
        raw_group_text = text[int(group[0]["text_start"]) : int(group[-1]["text_end"])]
        left_trim = len(raw_group_text) - len(raw_group_text.lstrip())
        right_trim = len(raw_group_text) - len(raw_group_text.rstrip())
        merged.append(
            {
                "text": raw_group_text.strip(),
                "text_start": int(group[0]["text_start"]) + left_trim,
                "text_end": int(group[-1]["text_end"]) - right_trim,
            }
        )
        group = []

    for segment in segments:
        segment_text = str(segment.get("text") or "")
        if not _is_short_narration_merge_candidate(segment_text):
            flush_group()
            merged.append(segment)
            continue

        candidate_group = [*group, segment]
        if _merged_text_length(text, candidate_group) <= MAX_MERGED_SHORT_NARRATION_CHARS:
            group = candidate_group
            continue

        flush_group()
        group = [segment]

    flush_group()
    return merged


def _is_short_narration_merge_candidate(text: str) -> bool:
    if not text or len(text) > MAX_SHORT_NARRATION_SEGMENT_CHARS:
        return False
    if any(char in text for char in SHORT_NARRATION_QUOTE_CHARS):
        return False
    return not is_scene_break_text(text)


def _merged_text_length(text: str, group: list[dict[str, Any]]) -> int:
    if not group:
        return 0
    return len(text[int(group[0]["text_start"]) : int(group[-1]["text_end"])].strip())


def _has_nested_quote_text(text: str) -> bool:
    if len(text) < 2 or text[0] not in OPEN_QUOTES:
        return False
    return any(char in OPEN_QUOTES for char in text[1:])


def _split_long_segment_on_commas(text: str, segment: dict[str, Any]) -> list[dict[str, Any]]:
    segment_text = str(segment["text"])
    if _segment_is_within_nested_quote(text, segment) and len(segment_text) <= MAX_NESTED_QUOTE_CHARS:
        return [segment]
    if len(segment_text) <= MAX_SEGMENT_CHARS_WITHOUT_SENTENCE_END:
        return [segment]

    split_index = _find_comma_split_index(segment_text)
    if split_index is None:
        if len(segment_text) <= MAX_HARD_SEGMENT_CHARS:
            return [segment]
        split_index = MAX_HARD_SEGMENT_CHARS

    segment_start = int(segment["text_start"])
    head_raw = segment_text[:split_index]
    tail_raw = segment_text[split_index:]
    head_left_trim = len(head_raw) - len(head_raw.lstrip())
    head_right_trim = len(head_raw) - len(head_raw.rstrip())
    tail_left_trim = len(tail_raw) - len(tail_raw.lstrip())
    tail_right_trim = len(tail_raw) - len(tail_raw.rstrip())
    head_text = head_raw.strip()
    tail_text = tail_raw.strip()

    split_segments: list[dict[str, Any]] = []
    if head_text:
        split_segments.extend(
            _split_long_segment_on_commas(
                text,
                {
                    "text": head_text,
                    "text_start": segment_start + head_left_trim,
                    "text_end": segment_start + split_index - head_right_trim,
                },
            )
        )
    if tail_text:
        split_segments.extend(
            _split_long_segment_on_commas(
                text,
                {
                    "text": tail_text,
                    "text_start": segment_start + split_index + tail_left_trim,
                    "text_end": segment_start + len(segment_text) - tail_right_trim,
                },
            )
        )
    return split_segments or [segment]


def _find_comma_split_index(text: str) -> int | None:
    # Split only at the segment's own level: never inside a quote nested in it.
    leading_end = _find_leading_quote_end(text)
    base_depth = 1 if text[:1] in OPEN_QUOTES and leading_end in (None, len(text) - 1) else 0
    candidate_indices = []
    stack: list[str] = []
    for index, char in enumerate(text):
        if char in OPEN_QUOTES:
            stack.append(QUOTE_PAIRS[char])
        elif stack and char == stack[-1]:
            stack.pop()
        elif char in COMMA_SPLIT_CHARS and len(stack) == base_depth:
            candidate_indices.append(index + 1)
    if not candidate_indices:
        return None

    midpoint = len(text) / 2
    valid_candidates = [
        index
        for index in candidate_indices
        if index >= MIN_COMMA_SPLIT_HEAD_CHARS and (len(text) - index) >= MIN_COMMA_SPLIT_TAIL_CHARS
    ]
    if not valid_candidates:
        return None

    return min(valid_candidates, key=lambda index: abs(index - midpoint))


def _find_outer_quote_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    stack: list[tuple[str, int]] = []

    for index, char in enumerate(text):
        if char in OPEN_QUOTES:
            stack.append((QUOTE_PAIRS[char], index))
            continue
        if stack and char == stack[-1][0]:
            _expected_close, start_index = stack.pop()
            if not stack:
                spans.append((start_index, index + 1))

    if stack:
        # A dialogue paragraph may intentionally omit the final outer closing
        # bracket while continuing the same speaker's turn. Preserve everything
        # from that outer opening bracket through the end as one spoken span;
        # nested quotes remain emphasis or quoted wording by the same speaker.
        spans.append((stack[0][1], len(text)))

    return spans


def _segment_is_within_nested_quote(text: str, segment: dict[str, Any]) -> bool:
    segment_start = int(segment["text_start"])
    segment_end = int(segment["text_end"])
    for span_start, span_end in _find_outer_quote_spans(text):
        if span_start <= segment_start and segment_end <= span_end:
            return _has_nested_quote_text(text[span_start:span_end])
    return False


def _find_quote_span_for_segment(
    segment: dict[str, Any],
    quote_spans: list[tuple[int, int]],
) -> tuple[int, int] | None:
    text_start = int(segment["text_start"])
    text_end = int(segment["text_end"])
    for span_start, span_end in quote_spans:
        if span_start <= text_start and text_end <= span_end:
            return (span_start, span_end)
    return None


def _find_quote_span_containing_offset(
    offset: int,
    quote_spans: list[tuple[int, int]],
) -> tuple[int, int] | None:
    for span_start, span_end in quote_spans:
        if span_start <= offset < span_end:
            return (span_start, span_end)
    return None


def _make_trimmed_segment(text: str, start: int, end: int) -> dict[str, Any] | None:
    raw = text[start:end]
    left_trim = len(raw) - len(raw.lstrip())
    right_trim = len(raw) - len(raw.rstrip())
    trimmed = raw.strip()
    if not trimmed:
        return None
    return {
        "text": trimmed,
        "text_start": start + left_trim,
        "text_end": end - right_trim,
    }


def _attach_dangling_quote_tails(text: str, segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(segments) < 2:
        return segments

    quote_spans = _find_outer_quote_spans(text)
    if not quote_spans:
        return segments

    fixed: list[dict[str, Any]] = []
    index = 0
    while index < len(segments):
        segment = segments[index]
        if index + 1 >= len(segments):
            fixed.append(segment)
            break

        next_segment = segments[index + 1]
        segment_end = int(segment["text_end"])
        next_start = int(next_segment["text_start"])
        next_end = int(next_segment["text_end"])
        quote_span = _find_quote_span_containing_offset(next_start, quote_spans)
        current_span = _find_quote_span_containing_offset(int(segment["text_start"]), quote_spans)

        if quote_span is None or current_span != quote_span or segment_end > next_start:
            fixed.append(segment)
            index += 1
            continue

        _quote_start, quote_end = quote_span
        if next_end == quote_end:
            merged = _make_trimmed_segment(text, int(segment["text_start"]), quote_end)
            if merged is not None:
                fixed.append(merged)
            index += 2
            continue

        if not (next_start < quote_end < next_end):
            fixed.append(segment)
            index += 1
            continue

        merged = _make_trimmed_segment(text, int(segment["text_start"]), quote_end)
        tail = _make_trimmed_segment(text, quote_end, next_end)
        if merged is not None:
            fixed.append(merged)
        if tail is not None:
            fixed.append(tail)
        index += 2

    return fixed


def _merge_segments_inside_quotes(text: str, segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(segments) < 2:
        return segments

    quote_spans = _find_outer_quote_spans(text)
    if not quote_spans:
        return segments

    merged: list[dict[str, Any]] = []
    index = 0

    while index < len(segments):
        segment = segments[index]
        quote_span = _find_quote_span_for_segment(segment, quote_spans)
        if quote_span is None:
            merged.append(segment)
            index += 1
            continue

        group_end = index
        while group_end + 1 < len(segments):
            next_span = _find_quote_span_for_segment(segments[group_end + 1], quote_spans)
            if next_span != quote_span:
                break
            group_end += 1

        if group_end == index:
            merged.append(segment)
            index += 1
            continue

        raw_group_text = text[int(segments[index]["text_start"]) : int(segments[group_end]["text_end"])]
        left_trim = len(raw_group_text) - len(raw_group_text.lstrip())
        right_trim = len(raw_group_text) - len(raw_group_text.rstrip())
        merged_text = raw_group_text.strip()
        merge_limit = (
            MAX_NESTED_QUOTE_CHARS
            if _has_nested_quote_text(merged_text)
            else MAX_MERGED_QUOTE_CHARS
        )
        if len(merged_text) > merge_limit:
            merged.extend(segments[index : group_end + 1])
            index = group_end + 1
            continue

        merged.append(
            {
                "text": merged_text,
                "text_start": int(segments[index]["text_start"]) + left_trim,
                "text_end": int(segments[group_end]["text_end"]) - right_trim,
            }
        )
        index = group_end + 1

    return merged


def _merge_quote_tail_continuations(text: str, segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(segments) < 2:
        return segments

    quote_spans = _find_outer_quote_spans(text)
    if not quote_spans:
        return segments

    merged: list[dict[str, Any]] = []
    index = 0
    while index < len(segments):
        if index + 1 >= len(segments):
            merged.append(segments[index])
            break

        segment = segments[index]
        next_segment = segments[index + 1]
        quote_span = _find_quote_span_for_segment(segment, quote_spans)
        if quote_span is None or _find_quote_span_for_segment(next_segment, quote_spans) != quote_span:
            merged.append(segment)
            index += 1
            continue

        next_text = str(next_segment.get("text") or "").lstrip()
        raw_group_text = text[int(segment["text_start"]) : int(next_segment["text_end"])]
        merged_text = raw_group_text.strip()
        if (
            next_text.startswith(QUOTE_TAIL_CONTINUATION_PREFIXES)
            and len(merged_text) <= MAX_MERGED_QUOTE_TAIL_CHARS
        ):
            left_trim = len(raw_group_text) - len(raw_group_text.lstrip())
            right_trim = len(raw_group_text) - len(raw_group_text.rstrip())
            merged.append(
                {
                    "text": merged_text,
                    "text_start": int(segment["text_start"]) + left_trim,
                    "text_end": int(next_segment["text_end"]) - right_trim,
                }
            )
            index += 2
            continue

        merged.append(segment)
        index += 1

    return merged


def _split_quote_narration_segments(
    text: str,
    segments: list[dict[str, Any]],
    speech_quotes: frozenset[str],
) -> list[dict[str, Any]]:
    split_segments: list[dict[str, Any]] = []

    for segment in segments:
        segment_text = str(segment["text"])
        segment_start = int(segment["text_start"])
        leading_quote_end = _find_leading_quote_segment_end(segment_text, speech_quotes)
        if leading_quote_end is None or leading_quote_end >= len(segment_text) - 1:
            split_segments.append(segment)
            continue

        head_text = segment_text[: leading_quote_end + 1]
        tail_raw = segment_text[leading_quote_end + 1 :]
        tail_left_trim = len(tail_raw) - len(tail_raw.lstrip())
        tail_right_trim = len(tail_raw) - len(tail_raw.rstrip())
        tail_text = tail_raw.strip()
        if tail_text and all(char in CLOSING_QUOTE_TAIL_CHARS for char in tail_text):
            split_segments.append(segment)
            continue

        split_segments.append(
            {
                "text": head_text,
                "text_start": segment_start,
                "text_end": segment_start + len(head_text),
            }
        )

        if tail_text:
            tail_start = segment_start + leading_quote_end + 1 + tail_left_trim
            tail_end = segment_start + len(segment_text) - tail_right_trim
            split_segments.append(
                {
                    "text": tail_text,
                    "text_start": tail_start,
                    "text_end": tail_end,
                }
            )

    return split_segments


def _is_inline_emphasis_quote(text: str, open_idx: int) -> bool:
    """Return True when 「」 at open_idx is an emphasis/term inline in narration.

    Conditions (all must hold):
    - The opening bracket is 「 (single corner), not 『 (double corner / title).
    - The content inside has no sentence-end char (。！？).
    - The content is short (<= MAX_INLINE_EMPHASIS_QUOTE_CHARS).
    - The character immediately after 」 is not a sentence-end char, と, or って
      (those signal dialogue attribution and rule out an inline term).

    Only applied at the _find_quote_boundary_before_open_quote call-site, so
    it only suppresses splits where preceding narration text exists.
    """
    if not text or open_idx >= len(text) or text[open_idx] != "「":
        return False
    inner_end = _find_leading_quote_end(text[open_idx:])
    if inner_end is None:
        return False
    inner = text[open_idx + 1 : open_idx + inner_end]
    if any(ch in SENTENCE_END_CHARS for ch in inner):
        return False
    if len(inner) > MAX_INLINE_EMPHASIS_QUOTE_CHARS:
        return False
    close_abs = open_idx + inner_end
    after = text[close_abs + 1 :].lstrip() if close_abs + 1 < len(text) else ""
    if not after:
        return False
    if after[0] in SENTENCE_END_CHARS:
        return False
    if after.startswith("と") or after.startswith("って"):
        return False
    return True


def _find_leading_quote_end(text: str) -> int | None:
    if not text or text[0] not in OPEN_QUOTES:
        return None

    stack: list[str] = [QUOTE_PAIRS[text[0]]]
    for index, char in enumerate(text[1:], start=1):
        if char in OPEN_QUOTES:
            stack.append(QUOTE_PAIRS[char])
            continue
        if stack and char == stack[-1]:
            stack.pop()
            if not stack:
                return index
    return None


def _find_leading_quote_segment_end(text: str, speech_quotes: frozenset[str]) -> int | None:
    if not text or text[0] not in speech_quotes:
        return None
    quote_end = _find_leading_quote_end(text)
    if quote_end is None:
        return None

    index = quote_end + 1
    while index < len(text) and text[index] in SENTENCE_END_CHARS:
        index += 1
    return index - 1


def _find_quote_boundary_after_sentence_end(text: str, speech_quotes: frozenset[str]) -> int | None:
    for index, char in enumerate(text):
        if index == 0 or char not in speech_quotes:
            continue
        head = text[:index].rstrip()
        if head and head[-1] in SENTENCE_END_CHARS:
            return index
    return None


def _find_quote_boundary_before_open_quote(text: str, speech_quotes: frozenset[str]) -> int | None:
    for index, char in enumerate(text):
        if char in speech_quotes:
            head = text[:index].rstrip()
            if head:
                return index
    return None


def _split_mixed_dialogue_segment(
    text: str,
    start_offset: int,
    speech_quotes: frozenset[str],
) -> list[dict[str, Any]]:
    if not text:
        return []

    leading_quote_end = _find_leading_quote_segment_end(text, speech_quotes)
    if leading_quote_end is not None and leading_quote_end < len(text) - 1:
        head = text[: leading_quote_end + 1]
        tail_raw = text[leading_quote_end + 1 :]
        left_trim = len(tail_raw) - len(tail_raw.lstrip())
        tail = tail_raw.strip()

        segments = [
            {
                "text": head,
                "text_start": start_offset,
                "text_end": start_offset + len(head),
            }
        ]
        if tail:
            segments.extend(
                _split_mixed_dialogue_segment(
                    tail,
                    start_offset + leading_quote_end + 1 + left_trim,
                    speech_quotes,
                )
            )
        return segments

    quote_start = _find_quote_boundary_before_open_quote(text, speech_quotes)
    if quote_start is not None and _is_inline_emphasis_quote(text, quote_start):
        quote_start = None
    if quote_start is not None:
        head_raw = text[:quote_start]
        tail_raw = text[quote_start:]
        head_left_trim = len(head_raw) - len(head_raw.lstrip())
        head_right_trim = len(head_raw) - len(head_raw.rstrip())
        tail_left_trim = len(tail_raw) - len(tail_raw.lstrip())
        head = head_raw.strip()
        tail = tail_raw.strip()
        segments: list[dict[str, Any]] = []
        if head:
            segments.append(
                {
                    "text": head,
                    "text_start": start_offset + head_left_trim,
                    "text_end": start_offset + quote_start - head_right_trim,
                }
            )
        if tail:
            segments.extend(
                _split_mixed_dialogue_segment(
                    tail,
                    start_offset + quote_start + tail_left_trim,
                    speech_quotes,
                )
            )
        if segments:
            return segments

    quote_boundary = _find_quote_boundary_after_sentence_end(text, speech_quotes)
    if quote_boundary is not None:
        head_raw = text[:quote_boundary]
        tail_raw = text[quote_boundary:]
        head_left_trim = len(head_raw) - len(head_raw.lstrip())
        tail_left_trim = len(tail_raw) - len(tail_raw.lstrip())
        head = head_raw.strip()
        tail = tail_raw.strip()
        segments: list[dict[str, Any]] = []
        if head:
            segments.extend(
                _split_mixed_dialogue_segment(
                    head,
                    start_offset + head_left_trim,
                    speech_quotes,
                )
            )
        if tail:
            segments.extend(
                _split_mixed_dialogue_segment(
                    tail,
                    start_offset + quote_boundary + tail_left_trim,
                    speech_quotes,
                )
            )
        if segments:
            return segments

    return [
        {
            "text": text,
            "text_start": start_offset,
            "text_end": start_offset + len(text),
        }
    ]
