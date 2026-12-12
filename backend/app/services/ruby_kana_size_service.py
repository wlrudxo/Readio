"""Small-kana corrections for 並字ルビ (ruby written without small kana: きようじんてい for きょうじんてい).

The TTS reads kana as written, so a 並字 reading is mispronounced. For books that write ruby
this way, each (base, reading_raw) pair is looked up in UniDic; a dictionary reading that differs
from the ruby only in kana size becomes an exact-pair correction. Nothing else is guessed:
unresolved pairs are listed for manual ruby corrections.
"""
from __future__ import annotations

import itertools
import re
from collections import defaultdict
from typing import Any

from .project_snapshot_service import require_current_project_snapshot
from .ruby_annotation_service import RUBY_SCHEMA_VERSION

GENERATOR_VERSION = 1
SMALL = "ぁぃぅぇぉゃゅょっゎゕゖァィゥェォャュョッヮヵヶ"
LARGE = "あいうえおやゆよつわかけアイウエオヤユヨツワカケ"
FOLD = str.maketrans(SMALL, LARGE)
SMALL_OF = str.maketrans(LARGE, SMALL)
VOICED = "がぎぐげござじずぜぞだぢづでどばびぶべぼぱぴぷぺぽ"
UNVOICED = "かきくけこさしすせそたちつてとはひふへほはひふへほ"
DEVOICE = str.maketrans(VOICED, UNVOICED)
# Sequences that may stand for a small kana; a pair without one needs no lookup.
CANDIDATE = re.compile(
    r"[きしちにひみりぎじぢびぴキシチニヒミリギジヂビピ][やゆよヤユヨ]"
    r"|[つツ](?=[かきくけこさしすせそたちつてとぱぴぷぺぽカキクケコサシスセソタチツテトパピプペポ])"
    r"|[テデフウヴシジチ][イエア]|[フウヴ]オ"
)
KATAKANA = re.compile(r"[ァ-ヺー・]+")
KATAKANA_SMALL = dict(zip("アイウエオヤユヨツワ", "ァィゥェォャュョッヮ"))


def _tagger():
    # Generator-only dependency (requirements-dev.txt); the app itself never imports it.
    import fugashi
    import unidic_lite

    return fugashi.Tagger("-d " + unidic_lite.DICDIR.replace("\\", "/"))


def _hiragana(text: str) -> str:
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in text)


def _plain(kana: str) -> str:
    return kana.translate(FOLD).translate(DEVOICE)


def _dictionary_reading(tagger, surface: str) -> str | None:
    """The surface-form kana of every token, or None when a token is unknown to the dictionary."""
    tokens = list(tagger(surface))
    if any(token.is_unk or not token.feature.kana for token in tokens):
        return None
    return _hiragana("".join(token.feature.kana for token in tokens))


def _katakana_reading(tagger, reading: str) -> str:
    """The small-kana variant that UniDic reads as fewest unknown, then fewest, tokens; ties keep the ruby."""
    positions = [i for i, c in enumerate(reading) if c in KATAKANA_SMALL and i > 0]
    if len(positions) > 6:
        return reading

    def score(variant: str) -> tuple[int, int]:
        tokens = list(tagger(variant))
        return sum(token.is_unk for token in tokens), len(tokens)

    variants = ("".join(KATAKANA_SMALL[c] if i in chosen else c for i, c in enumerate(reading))
                for count in range(len(positions) + 1) for chosen in itertools.combinations(positions, count))
    return min(variants, key=lambda variant: (score(variant), variant != reading))


def _is_namiji_book(annotations: list[dict[str, Any]]) -> bool:
    readings = [a["reading_raw"] for a in annotations]
    small = sum(1 for r in readings if any(c in SMALL for c in r))
    candidates = sum(1 for r in readings if CANDIDATE.search(r))
    return candidates >= 5 and small <= max(2, candidates // 100)


def _runs(annotations: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Adjacent pronunciation rubies (躊{ちゆう}躇{ちよ}) read as one word."""
    runs: list[list[dict[str, Any]]] = []
    for annotation in annotations:
        if runs and runs[-1][-1]["text_end"] == annotation["text_start"]:
            runs[-1].append(annotation)
        else:
            runs.append([annotation])
    return runs


def _resolve_run(tagger, text: str, run: list[dict[str, Any]]) -> list[str] | None:
    """Per-ruby readings with dictionary kana sizes, or None when no dictionary reading folds to the ruby."""
    surface = "".join(a["base"] for a in run)
    raw = "".join(a["reading_raw"] for a in run)
    end = run[-1]["text_end"]
    okurigana = re.match(r"[ぁ-ゖ]{0,4}", text[end:]).group()
    # Longest okurigana first (喋{しやべ}る reads as しゃべる), cut back to the ruby part; the kana
    # outside ruby must match exactly, size included.
    attempts = [(okurigana[:length], True) for length in range(len(okurigana), -1, -1)]
    # Then the word may continue past the ruby (朝{ちよう}廷): compare the ruby's share as a prefix.
    attempts += [(text[end:end + length], False) for length in (2, 1) if len(text) >= end + length]
    for tail, exact_tail in attempts:
        reading = _dictionary_reading(tagger, surface + tail)
        if reading is None or exact_tail and not reading.endswith(tail):
            continue
        reading = reading[:len(reading) - len(tail)] if exact_tail else reading[:len(raw)]
        if len(reading) == len(raw) and _plain(reading) == _plain(raw):
            # Only kana size comes from the dictionary; voicing stays as written (不承不承=ふしようぶしよう).
            fixed = "".join(r.translate(SMALL_OF) if d in SMALL and d.translate(FOLD) == r else r
                            for d, r in zip(reading, raw))
            parts, cursor = [], 0
            for annotation in run:
                size = len(annotation["reading_raw"])
                parts.append(fixed[cursor:cursor + size])
                cursor += size
            return parts
    return None


def build_kana_size_corrections(book_id: str) -> dict[str, Any]:
    """Corrections for a 並字 book (empty for other books), plus the pairs left unresolved."""
    model = require_current_project_snapshot(book_id)["document_model"]
    if model.get("ruby_schema_version") != RUBY_SCHEMA_VERSION:
        raise ValueError(f"ruby annotations are outdated; run `ruby refresh` for {book_id}")
    blocks = [block for spine in model["spine"] for block in spine["blocks"]]
    pronunciation = [[a for a in block.get("ruby_annotations", []) if a["kind"] == "pronunciation"]
                     for block in blocks]
    header = {"generator_version": GENERATOR_VERSION}
    if not _is_namiji_book([a for annotations in pronunciation for a in annotations]):
        return {**header, "namiji": False, "items": [], "unresolved": []}
    tagger = _tagger()
    outcomes: dict[tuple[str, str], set[str | None]] = defaultdict(set)
    for block, annotations in zip(blocks, pronunciation):
        for run in _runs(annotations):
            if not any(CANDIDATE.search(a["reading_raw"]) for a in run):
                continue
            if all(KATAKANA.fullmatch(a["reading_raw"]) for a in run):
                resolved = [_katakana_reading(tagger, a["reading_raw"]) for a in run]
            elif any(a.get("gaiji") for a in run):
                resolved = None  # The base text lacks the gaiji character, so the dictionary cannot read it.
            else:
                resolved = _resolve_run(tagger, block["text"], run)
            for index, annotation in enumerate(run):
                if CANDIDATE.search(annotation["reading_raw"]):
                    outcomes[(annotation["base"], annotation["reading_raw"])].add(
                        None if resolved is None else resolved[index])
    items, unresolved = [], []
    for (base, raw), readings in sorted(outcomes.items()):
        # Kana size does not depend on context, so one resolved occurrence settles the pair; a pair
        # resolved two different ways is left alone.
        found = readings - {None}
        if len(found) == 1:
            reading = found.pop()
            if reading != raw:
                items.append({"base": base, "reading_raw": raw, "reading": reading})
        else:
            unresolved.append({"base": base, "reading_raw": raw})
    return {**header, "namiji": True, "items": items, "unresolved": unresolved}
