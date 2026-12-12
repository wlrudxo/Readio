import importlib.util
import json
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.services import label_service

_spec = importlib.util.spec_from_file_location(
    "novel_text_cli", Path(__file__).resolve().parents[1] / "scripts" / "novel_text_cli.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

TEXTS = {1: ("地の文。", "A"), 2: ("「一。", "A"), 3: ("二。", "A"), 4: ("三」", "A"), 5: ("「独り言。", "A"),
         6: ("続き」", "A"), 7: ("地の文。", "B"), 8: ("「はい」", "B"), 10: ("地の文。", "B")}  # 9: scene break
CAST = {"book_title": "Book", "items": [{"speaker_key": key, "name": key, "ref_audio": None} for key in (
    "narrator", "extra_female", "extra_male", "speaker_a", "narrator_speaker_a")]}


@pytest.fixture
def book(monkeypatch):
    segments = [{"segment_no": n, "text": text, "chapter_title": chapter, "chapter_uid": chapter} for n, (text, chapter) in TEXTS.items()]
    labels: list[dict] = []
    monkeypatch.setattr(label_service, "_get_labeling_segments", lambda book: segments)
    monkeypatch.setattr(label_service, "read_speaker_labels", lambda book: labels)
    monkeypatch.setattr(label_service, "get_character_cast", lambda book: CAST)
    monkeypatch.setattr(cli, "require_text_segments", lambda book, **kwargs: segments)
    monkeypatch.setattr(cli, "read_speaker_labels", lambda book: labels)
    monkeypatch.setattr(cli, "_resolve_book_id", lambda query: query)
    return labels


def test_book_lookup_skips_other_projects_only_for_exact_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "PROJECTS_DIR", tmp_path)
    for book_id, title in [("여름", "夏の旅１"), ("여름-2", "夏の旅２")]:
        cli.write_json(tmp_path / book_id / "book.json", {"id": book_id, "title": title})
    assert cli._resolve_book_id("夏の旅2") == "여름-2"
    with pytest.raises(SystemExit, match="matched 2 books"):
        cli._resolve_book_id("여")
    monkeypatch.setattr(cli, "_list_books", lambda: pytest.fail("full catalog scan"))
    assert cli._resolve_book_id("여름") == "여름"


def run(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["novel_text_cli.py", "book", *argv])
    cli.main()
    return capsys.readouterr().out


def test_apply_inherits_continuations_and_fills_default_map(monkeypatch, capsys, book):
    out = run(monkeypatch, capsys, "labels", "apply", "--start", "1", "--end", "10", "--dry-run",
              "--spec", "speaker_a 2; narrator 5 8-10", "--default-map", "1-6=narrator_speaker_a,7-10=narrator")
    result = json.loads(out)
    assert result["inherited_count"] == 3  # 3-4 from 2, 6 from 5
    assert result["speaker_counts"] == {"narrator": 5, "narrator_speaker_a": 1, "speaker_a": 3}
    assert result["quote_mismatches"] == []
    assert result["default_quote_lines"] == []
    assert result["narration_quote_lines"] == ["5 [narrator] 「独り言。", "8 [narrator] 「はい」"]


def test_listed_continuation_keeps_its_speaker_and_is_checked(monkeypatch, capsys, book):
    result = json.loads(run(monkeypatch, capsys, "labels", "apply", "--start", "1", "--end", "6", "--dry-run",
                            "--spec", "speaker_a 2 5; narrator 3", "--default", "narrator"))
    assert result["inherited_count"] == 2  # 4 from 2, 6 from 5; 3 stays listed
    assert result["quote_mismatches"] == [
        {"segment_no": 3, "speaker": "narrator", "opener_segment_no": 2, "opener_speaker": "speaker_a"}]


def test_apply_names_segments_outside_the_bounds(monkeypatch, capsys, book):
    with pytest.raises(SystemExit, match="outside --start/--end 2-6: 8; drop them or widen the range"):
        run(monkeypatch, capsys, "labels", "apply", "--start", "2", "--end", "6", "--spec", "speaker_a 2 8")


def test_read_with_end_reads_the_whole_range_and_reports_truncation(monkeypatch, capsys, book, tmp_path):
    calls = []

    def render(book_id, *, start_segment_no, end_segment_no, **kwargs):
        calls.append((start_segment_no, end_segment_no, kwargs["ruby_markers"]))
        return f"# target: {start_segment_no}-{end_segment_no}\n"

    monkeypatch.setattr(cli, "render_labeling_text", render)
    assert run(monkeypatch, capsys, "labels", "read", "--start", "1", "--end", "10") == "# target: 1-10\n"
    run(monkeypatch, capsys, "labels", "read")
    run(monkeypatch, capsys, "labels", "read", "--cross-chapters", "--no-ruby-markers")
    assert calls == [(1, 10, True), (1, 6, True), (1, 10, False)]
    out_file = tmp_path / "view.txt"
    out = run(monkeypatch, capsys, "labels", "read", "--start", "1", "--end", "10", "--next", "3",
              "--out", str(out_file))
    assert out_file.read_text(encoding="utf-8") == (
        "# target: 1-4\n# truncated at 4: 5 missing segments remain in 5-10\n")
    assert out == (f"# wrote {out_file} (2 lines); target: 1-4; "
                   "truncated at 4: 5 missing segments remain in 5-10\n")


def test_get_counts_and_characters_rename(monkeypatch, capsys, book):
    book.extend([{"segment_no": 1, "speaker": "narrator"}, {"segment_no": 2, "speaker": "speaker_a"},
                 {"segment_no": 3, "speaker": "speaker_a"}, {"segment_no": 7, "speaker": "narrator"}])
    assert run(monkeypatch, capsys, "labels", "get", "--start", "1", "--end", "3", "--counts") == (
        "speaker_a 2\nnarrator 1\n# 3 labeled in 1-3\n")
    saved = []
    monkeypatch.setattr(cli, "get_character_cast", lambda book: json.loads(json.dumps(CAST)))
    monkeypatch.setattr(cli, "save_character_cast", lambda book, cast: saved.append(cast) or cast)
    run(monkeypatch, capsys, "characters", "rename", "--key", "speaker_a", "--name", "話者一")
    assert [item["name"] for item in saved[0]["items"] if item["speaker_key"] == "speaker_a"] == ["話者一"]
    with pytest.raises(SystemExit, match="unknown speaker_key: nobody"):
        run(monkeypatch, capsys, "characters", "rename", "--key", "nobody", "--name", "x")


def test_tts_rule_update_previews_every_pattern_before_saving(monkeypatch, capsys, book):
    def preview(book_id, changes, **kwargs):
        assert kwargs["save"]
        if ("無い", "b") in changes:
            raise HTTPException(404, "no book TTS rule")
        updated.extend(pattern for pattern, _ in changes)
        return [{"action": kwargs["action"], "pattern": pattern, "replace": replace, "mode": "literal",
                 "ruby_readings_in_book": {"資料館=しりょうかん (pronunciation)": 2}, "segment_count": 3,
                 "changed_count": 1, "unchanged_segment_nos": [4, 5], "saved": True}
                for pattern, replace in changes]

    updated = []
    monkeypatch.setattr(cli, "preview_book_rule_changes", preview)
    with pytest.raises(HTTPException):
        run(monkeypatch, capsys, "tts-rules", "update", "--pattern", "資料館", "--replace", "a",
            "--pattern", "無い", "--replace", "b")
    assert updated == []
    out = run(monkeypatch, capsys, "tts-rules", "update", "--pattern", "資料館", "--replace", "a",
              "--summary", "--until", "9")
    assert updated == ["資料館"]
    assert out == ("資料館 -> a (update, literal, saved, until 9): 3 segments, 1 changed, unchanged 4-5; "
                   "ruby 資料館=しりょうかん (pronunciation)×2\n")
