"""Serialize literal novel text for the v5 transcript tokenizer."""

import re
import unicodedata


_LITERAL_BRACKETS = str.maketrans("[]<>", "【】〈〉")


def literal_transcript(text: str) -> str:
    # Upstream normalizes to NFKC before its tag-drop and tokenization passes.
    pieces = []
    for char in text:
        normalized = unicodedata.normalize("NFKC", char)
        escaped = normalized.translate(_LITERAL_BRACKETS)
        pieces.append(char if escaped == normalized else escaped)
    return "".join(pieces)


def annotated_transcript(text: str, annotation: dict | None = None) -> str:
    if annotation is None:
        return literal_transcript(text)
    if annotation["text"] != text:
        raise ValueError("Inline annotation differs from composed TTS text")
    tag = annotation["tag"]
    start = annotation["start"]
    if not 0 <= start <= len(text):
        raise ValueError("Invalid inline tag offset")
    before = literal_transcript(text[:start])
    if "end" in annotation:
        end = annotation["end"]
        if tag not in ("whisper", "emphasis", "soft", "fast", "slow", "stress", "forceful") or not start < end <= len(text):
            raise ValueError("Invalid scoped inline tag")
        return before + f"<{tag}>" + literal_transcript(text[start:end]) + f"</{tag}>" + literal_transcript(text[end:])
    if not re.fullmatch(r"[a-z]+(?:[- ][a-z]+){0,2}", tag):
        raise ValueError("Invalid inline tag")
    return before + f"[{tag}]" + literal_transcript(text[start:])
