from copy import deepcopy

import pytest
from fastapi import HTTPException

from app.services import label_service, novel_text_service
from app.services.document_model_service import _extract_blocks


def _install_book(monkeypatch, body):
    blocks, _, _ = _extract_blocks(f"<html><body>{body}</body></html>", starting_content_no=0)
    model = {"ruby_schema_version": 2, "spine": [{"path": "body.xhtml", "blocks": blocks}]}
    segments = [{"segment_no": n, "segment_uid": f"seg-{n}", "content_kind": "text",
                 "text": block["text"], "text_kind": "body", "chapter_title": "Chapter", "chapter_uid": "ch1",
                 "source": {"path": "body.xhtml", "block_index": block["block_index"],
                            "text_start": 0, "text_end": len(block["text"])}}
                for n, block in enumerate(blocks, 1)]
    monkeypatch.setattr(novel_text_service, "require_current_project_snapshot", lambda book: {"document_model": model})
    monkeypatch.setattr(novel_text_service, "require_text_segments", lambda book, **kwargs: segments)
    monkeypatch.setattr(label_service, "_get_labeling_segments", lambda book: segments)
    monkeypatch.setattr(label_service, "require_text_segments", lambda book, **kwargs: segments)
    monkeypatch.setattr(label_service, "read_speaker_labels", lambda book: [])
    monkeypatch.setattr(label_service, "read_json", lambda path: {"id": "book", "title": "Book"})
    monkeypatch.setattr(label_service, "get_character_cast", lambda book: {
        "book_title": "Book", "items": [{"speaker_key": key, "name": key}
        for key in ("narrator", "extra_female", "extra_male")]})
    return model, segments


@pytest.fixture
def reading_book(monkeypatch):
    return _install_book(
        monkeypatch,
        '<p>前。</p><p><ruby>資料館<rt>しりょうかん</rt></ruby>へ。</p>'
        '<p>資料館へ。</p><p><ruby>秘密<rt>・・</rt></ruby>。</p>',
    )


def _rules(monkeypatch, *, enabled, items=(), corrections=()):
    monkeypatch.setattr(novel_text_service, "resolve_tts_rules", lambda book: ({"items": []}, {
        "items": list(items), "ruby": {"enabled": enabled, "corrections": list(corrections), "gaiji": {}},
    }))


@pytest.mark.parametrize("enabled", [False, True])
def test_label_view_shows_source_ruby_and_only_book_rule_changes(monkeypatch, reading_book, enabled):
    model, segments = reading_book
    original = deepcopy((model, segments))
    _rules(monkeypatch, enabled=enabled, items=[{"mode": "literal", "pattern": "資料館", "replace": "シリョウカン"}])
    text = label_service.render_labeling_text(
        "book", start_segment_no=2, end_segment_no=3, context_before_lines=1,
        context_after_lines=1, include_ai_context=False,
    )
    assert text.splitlines()[0] == f"# Book | ruby {'on' if enabled else 'off'}"
    assert "2 資料館へ。 {資料館=しりょうかん}" in text
    # With ruby on the ruby reading protects the base; the plain occurrence still takes the book rule.
    ruby_part, plain_part = text.split("\n3 ")
    assert ("    tts: シリョウカンへ。" in ruby_part) is (not enabled)
    assert "    tts: シリョウカンへ。" in plain_part
    assert "・・" not in text  # emphasis dots are not pronunciation evidence
    assert (model, segments) == original


def test_label_view_reports_ruby_corrections_and_text_override(monkeypatch, reading_book):
    _, segments = reading_book
    segments[2]["tts"] = {"text_override": "指定したよみ。"}
    _rules(monkeypatch, enabled=True, corrections=[
        {"base": "資料館", "reading_raw": "しりょうかん", "reading": "シリョウカン"}])
    text = label_service.render_labeling_text(
        "book", start_segment_no=2, end_segment_no=3, include_ai_context=False, tts_lines="all")
    assert "    tts: シリョウカンへ。" in text
    assert "    tts: 指定したよみ。" in text
    hidden = label_service.render_labeling_text(
        "book", start_segment_no=2, end_segment_no=3, include_ai_context=False, tts_lines="none")
    assert "    tts:" not in hidden


def test_literal_rule_preview_applies_saved_ruby(monkeypatch, reading_book):
    _rules(monkeypatch, enabled=True)
    preview = novel_text_service.preview_book_literal_rule("book", "資料館", "シリョウカン")
    assert preview["ruby_readings_in_book"] == {"資料館=しりょうかん (pronunciation)": 1}
    assert preview["unchanged_segment_nos"] == [2]
    assert preview["changed_samples"] == [{"segment_no": 3, "before": "資料館へ。", "after": "シリョウカンへ。"}]


def test_prepared_rules_require_the_ruby_setting():
    from app.services.tts_rules_service import prepare_tts_rule_application
    with pytest.raises(KeyError):
        prepare_tts_rule_application({"items": []}, {"items": []})


def test_reading_does_not_hide_a_stale_snapshot(monkeypatch, reading_book):
    def stale(book):
        raise HTTPException(409, "snapshot is stale")
    monkeypatch.setattr(novel_text_service, "require_current_project_snapshot", stale)
    with pytest.raises(HTTPException, match="snapshot is stale"):
        label_service.render_labeling_text("book", start_segment_no=2, end_segment_no=3, include_ai_context=False)


def test_brief_view_drops_header_and_names_gaps(monkeypatch, reading_book):
    _, segments = reading_book
    _rules(monkeypatch, enabled=True)
    labeling = [segments[0], segments[2], segments[3]]
    monkeypatch.setattr(label_service, "_get_labeling_segments", lambda book: labeling)
    text = label_service.render_labeling_text(
        "book", start_segment_no=1, end_segment_no=4, context_before_lines=0, context_after_lines=0, brief=True)
    assert "# speakers:" not in text and "# line:" not in text
    assert "# target: 1 3-4 (3 segments); gaps 2 are scene breaks" in text



def test_rule_preview_counts_only_ruby_on_occurrences_and_respects_until(monkeypatch):
    _install_book(monkeypatch, '<p><ruby>館<rt>やかた</rt></ruby>と資料館。</p>'
                               '<p><ruby>資料館<rt>しりょうかん</rt></ruby>へ。</p><p>資料館の後。</p>')
    _rules(monkeypatch, enabled=True)
    preview = novel_text_service.preview_book_literal_rule("book", "資料館", "しりょうかん", limit=1)
    # 館=やかた sits in a matching segment but not on an occurrence of the pattern.
    assert preview["ruby_readings_in_book"] == {"資料館=しりょうかん (pronunciation)": 1}
    assert (preview["segment_count"], preview["changed_count"], len(preview["changed_samples"])) == (3, 2, 1)
    early = novel_text_service.preview_book_literal_rule("book", "資料館", "しりょうかん", until=2)
    assert (early["segment_count"], early["until"]) == (2, 2)
    assert [sample["segment_no"] for sample in early["changed_samples"]] == [1]


def test_rule_preview_for_update_and_remove_compares_with_the_saved_rule(monkeypatch, reading_book):
    saved = {"id": "r1", "scope": "project", "mode": "literal", "pattern": "資料館", "replace": "シリョウカン"}
    _rules(monkeypatch, enabled=False, items=[saved])
    update = novel_text_service.preview_book_literal_rule("book", "資料館", "しりょうかん", action="update")
    assert update["changed_samples"][0] == {"segment_no": 2, "before": "シリョウカンへ。", "after": "しりょうかんへ。"}
    remove = novel_text_service.preview_book_literal_rule("book", "資料館", None, action="remove")
    assert remove["changed_samples"][0] == {"segment_no": 2, "before": "シリョウカンへ。", "after": "資料館へ。"}
    with pytest.raises(HTTPException, match="no book TTS rule"):
        novel_text_service.preview_book_literal_rule("book", "秘密", None, action="remove")


@pytest.fixture
def rule_paths(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from app.services import tts_rules_service as rules
    paths = SimpleNamespace(tts_rules_json=tmp_path / "book.json", global_rules=tmp_path / "global.json")
    monkeypatch.setattr(rules, "GLOBAL_TTS_RULES_PATH", paths.global_rules)
    monkeypatch.setattr(rules, "get_book_paths", lambda _: paths)
    monkeypatch.setattr(rules, "load_book", lambda _: None)
    monkeypatch.setattr(rules, "load_ruby_settings", lambda _: {"enabled": False, "gaiji": {}})
    return paths


@pytest.mark.parametrize("scope,mode,pattern,replace", [
    ("global", "regex", "(", ""),
    ("project", "skip", "[", ""),
    ("project", "regex", "(晴)", r"\2"),
    ("global", "regex", "晴", r"\g<missing>"),
])
def test_invalid_rule_keeps_both_files_unchanged(rule_paths, scope, mode, pattern, replace):
    from app.services import tts_rules_service as rules
    saved = rules.save_combined_tts_rules("book", {
        "items": [{"mode": "literal", "scope": "project", "pattern": "(", "replace": r"\2"}],
    })
    before = {path: path.read_bytes() for path in (rule_paths.global_rules, rule_paths.tts_rules_json)}
    saved["items"][0]["pause_ms"] = 123
    saved["items"].append({"id": "bad", "scope": scope, "mode": mode, "pattern": pattern, "replace": replace})
    with pytest.raises(HTTPException) as rejected:
        rules.save_combined_tts_rules("book", saved)
    assert rejected.value.status_code == 400
    assert rejected.value.detail["id"] == "bad"
    assert rejected.value.detail["scope"] == scope
    assert rejected.value.detail["row"] == 2
    assert before == {path: path.read_bytes() for path in before}
    with pytest.raises(HTTPException) as cli_error:
        rules.add_book_literal_rule("book", "(test)", r"\2", regex=True)
    assert cli_error.value.status_code == 400
    assert before == {path: path.read_bytes() for path in before}


def test_update_and_remove_book_rule_keep_other_rules(rule_paths):
    from app.services import tts_rules_service as rules
    rules.save_combined_tts_rules("book", {"items": [
        {"id": "g", "scope": "global", "mode": "literal", "pattern": "資料館", "replace": "G"},
        {"id": "a", "scope": "project", "mode": "literal", "pattern": "資料館", "replace": "A"},
        {"id": "b", "scope": "project", "mode": "literal", "pattern": "秘密", "replace": "B"},
    ]})
    global_before = rule_paths.global_rules.read_bytes()
    rules.update_book_rule("book", "資料館", "しりょうかん")
    assert [item["replace"] for item in rules.load_book_tts_rules("book")["items"]] == ["しりょうかん", "B"]
    rules.remove_book_rule("book", "資料館")
    assert [item["id"] for item in rules.load_book_tts_rules("book")["items"]] == ["b"]
    with pytest.raises(HTTPException):
        rules.remove_book_rule("book", "無い")
    assert rule_paths.global_rules.read_bytes() == global_before


def test_chained_batch_preview_matches_published_text_and_writes_book_once(monkeypatch, rule_paths):
    from app.services import tts_rules_service as rules
    _, segments = _install_book(monkeypatch, "<p>晴れ。</p><p>曇り。</p><p>月曜。</p>")
    rules.save_global_tts_rules({"items": [{"mode": "literal", "pattern": "月曜", "replace": "雨"}]})
    writes = []
    write = rules.write_json
    monkeypatch.setattr(rules, "write_json", lambda path, data: writes.append(path) or write(path, data))
    changes = [("晴", "曇"), ("曇", "雨"), ("雨", "雪")]
    preview = novel_text_service.preview_book_rule_changes("book", changes, save=True)
    assert writes == [rule_paths.tts_rules_json]
    assert [p["changed_count"] for p in preview] == [1, 2, 3]
    actual = {s["segment_uid"]: rules.apply_tts_rules("book", s)["tts_text"] for s in segments}
    predicted = {segments[s["segment_no"] - 1]["segment_uid"]: s["after"] for p in preview for s in p["changed_samples"]}
    assert predicted == actual == {"seg-1": "雪れ。", "seg-2": "雪り。", "seg-3": "雪。"}
    update = novel_text_service.preview_book_rule_changes("book", [("晴", "雨")], action="update", save=True)
    assert update[0]["changed_count"] == 0
    assert rules.apply_tts_rules("book", segments[0])["tts_text"] == "雪れ。"
    with pytest.raises(HTTPException):
        novel_text_service.preview_book_rule_changes("book", [("晴", "a"), ("無い", "b")], action="update", save=True)
    assert writes == [rule_paths.tts_rules_json] * 2


def test_label_view_can_drop_ruby_markers_and_flags_mixed_segments(monkeypatch):
    _install_book(monkeypatch, '<p>「<ruby>資料館<rt>しりょうかん</rt></ruby>へ行こう。」と彼は言った。</p>'
                               '<p>「ボク」という言葉。</p>')
    _rules(monkeypatch, enabled=True)
    kwargs = dict(start_segment_no=1, end_segment_no=2, include_ai_context=False)
    text = label_service.render_labeling_text("book", **kwargs)
    assert "1 「資料館へ行こう。」と彼は言った。 {資料館=しりょうかん} !mixed?" in text
    assert "2 「ボク」という言葉。\n" in text
    bare = label_service.render_labeling_text("book", ruby_markers=False, **kwargs)
    assert "1 「資料館へ行こう。」と彼は言った。 !mixed?" in bare
