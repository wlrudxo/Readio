from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest

from app.services.document_model_service import _extract_blocks
from app.services.epub_dom_utils import iter_visible_text
from app.services.ruby_annotation_service import (
    extract_ruby_annotations, normalize_document_text, project_segment_ruby, enrich_document_ruby,
)
from app.services.segment_identity_service import build_segment_uid
from app.services.segment_service import flatten_v2_segment
from app.services.segment_status_service import compose_labeled_tts_segments
from app.services.segmentation_ruleset_service import document_model_segment_signature
from app.services.tts_rules_service import apply_tts_rules_with_rules, apply_prepared_tts_rules, prepare_tts_rule_application


def segment(markup):
    node = ET.fromstring(f"<p>{markup}</p>")
    text = normalize_document_text("".join(iter_visible_text(node)))
    return {"text": text, "text_kind": "body", "segment_no": 1,
            "source": {"path": "body.xhtml", "block_index": 1, "text_start": 0, "text_end": len(text)},
            **extract_ruby_annotations(node, text)}


def apply(item, *, global_items=None, book_items=None, enabled=True, corrections=None):
    return apply_tts_rules_with_rules(item, global_rules={"items": global_items or []},
        book_rules={"items": book_items or [], "ruby": {"enabled": enabled, "corrections": corrections or []}})


@pytest.mark.parametrize("markup, expected", [
    ("十字架が<ruby>聳<rt>そび</rt></ruby>えている。", "十字架がそびえている。"),
    ("<ruby><rb>戯</rb><rt>ざれ</rt><rb>言</rb><rt>ごと</rt></ruby>", "ざれごと"),
    ("<ruby>戯<rt>ざれ</rt>言<rt>ごと</rt></ruby>", "ざれごと"),
    ("<ruby>蝸牛<rp>（</rp><rt>スネイル</rt><rp>）</rp></ruby>", "スネイル"),
    ("<ruby>宮<rt>みや</rt></ruby>", "みや"),
    ("<ruby>交換<rt>チエンジ</rt></ruby>と<ruby>寝台<rt>ベツド</rt></ruby>", "チエンジとベツド"),
    ("  A\t &amp;amp; <ruby>聳<rt>そび</rt></ruby>  B  ", "A & そび B"),
    # Kobo wraps each base in a span.
    ("<ruby><span class='koboSpan'>惹</span><rt>ひ</rt></ruby>かれる", "ひかれる"),
    ("<ruby><span class='koboSpan'>木</span><rt>き</rt><span class='koboSpan'>良</span><rt>ら</rt></ruby>", "きら"),
])
def test_raw_ruby_preserves_canonical_identity(markup, expected):
    item = segment(markup)
    before = deepcopy(item)
    uid = build_segment_uid(item)
    result = apply(item)
    assert result["tts_text"] == expected
    assert result["text"] == item["text"]
    assert build_segment_uid(result) == uid
    assert item == before


@pytest.mark.parametrize("markup, kind", [
    ("<ruby>文字<rt>・・</rt></ruby>", "emphasis"),
    ("<ruby class='emphasis'>文字<rt>もじ</rt></ruby>", "emphasis"),
    ("<ruby>文字<rt>explanation</rt></ruby>", "unclassified"),
    ("<ruby>もじ<rt>もじ</rt></ruby>", "identical"),
    ("<ruby>文字</ruby>", "unsupported"),
    ("<ruby>文字<rt>もじ</rt>残り</ruby>", "unsupported"),
    ("<ruby>文字<rtc><rt>もじ</rt></rtc></ruby>", "unsupported"),
])
def test_unsupported_or_non_pronunciation_ruby_keeps_original(markup, kind):
    item = segment(markup)
    assert item["ruby_annotations"][0]["kind"] == kind
    assert apply(item)["tts_text"] == item["text"]


def test_katakana_compound_reading_with_middle_dot_is_pronunciation():
    item = segment("<ruby>地植の薔薇<rt>ブッシュ・ローズ</rt></ruby>")
    assert item["ruby_annotations"][0]["kind"] == "pronunciation"
    assert item["ruby_warnings"] == []
    assert apply(item)["tts_text"] == "ブッシュ・ローズ"


def test_reading_padded_with_spaces_is_stripped_before_classification():
    item = segment("<ruby>義姉<rt>ね　え</rt></ruby>さん、<ruby>聳<rt> そ び </rt></ruby>")
    assert [(a["reading_raw"], a["kind"]) for a in item["ruby_annotations"]] == [
        ("ねえ", "pronunciation"), ("そび", "pronunciation")]
    assert item["ruby_warnings"] == []
    assert apply(item)["tts_text"] == "ねえさん、そび"
    gloss = segment("<ruby>不可能<rt>the impossible</rt></ruby>")["ruby_annotations"][0]
    assert (gloss["reading_raw"], gloss["kind"]) == ("the impossible", "unclassified")


def test_alt_less_gaiji_in_ruby_base_keeps_its_reading():
    # The image has no text, so the base is the rest of the ruby, or empty at the image position.
    item = segment('<ruby><img class="gaiji" src="a.png"/><rt>さめ</rt>島<rt>じま</rt></ruby>先生')
    assert item["text"] == "島先生"
    assert (item["ruby_annotations"][0]["base"], item["ruby_annotations"][0]["kind"]) == ("島", "pronunciation")
    assert item["ruby_warnings"] == []
    assert apply(item)["tts_text"] == "さめじま先生"
    only = segment('お<ruby><img class="gaiji" src="b.png" alt=""/><rt>しか</rt></ruby>られる')
    assert only["text"] == "おられる"
    assert [(a["text_start"], a["text_end"], a["base"], a["gaiji"]) for a in only["ruby_annotations"]] == [(1, 1, "", True)]
    assert apply(only)["tts_text"] == "おしかられる"
    model = {"spine": [{"path": "body.xhtml", "blocks": [{"block_index": 1, **only}]}]}
    head = {**only, "text": "お", "source": {**only["source"], "text_start": 0, "text_end": 1}}
    tail = {**only, "text": "られる", "source": {**only["source"], "text_start": 1, "text_end": 4}}
    projected = project_segment_ruby([head, tail], model)
    assert [apply(item)["tts_text"] for item in projected] == ["お", "しかられる"]


def test_alt_less_gaiji_outside_ruby_is_a_gap_filled_only_by_the_book_map():
    item = segment('そのたびに<img class="gaiji" src="../images/1.png" alt=""/>られて、<ruby>聳<rt>そび</rt></ruby>')
    assert item["text"] == "そのたびにられて、聳"
    gap = item["ruby_annotations"][0]
    assert (gap["kind"], gap["text_start"], gap["text_end"], gap["src"]) == ("gaiji", 5, 5, "../images/1.png")
    model = {"spine": [{"path": "text/body.xhtml", "blocks": [{"block_index": 1, **item}]}]}
    source = {**item["source"], "path": "text/body.xhtml"}
    projected = project_segment_ruby([{**item, "source": source}], model)[0]
    assert projected["ruby_annotations"][0]["src"] == "images/1.png"
    assert apply(projected)["tts_text"] == "そのたびにられて、そび"
    rules = {"items": [], "ruby": {"enabled": False, "gaiji": {"images/1.png": "叱"}}}
    # The map applies with ruby off, and the filled text stays open to book rules.
    filled = apply_tts_rules_with_rules(projected, global_rules={"items": []}, book_rules={
        **rules, "items": [{"mode": "literal", "pattern": "叱られ", "replace": "しかられ"}]})
    assert filled["tts_text"] == "そのたびにしかられて、聳"


def test_block_ruby_warnings_stay_on_the_segment_that_holds_them():
    item = segment("前。<ruby>文字<rt>もじ</rt>残り</ruby>")
    model = {"spine": [{"path": "body.xhtml", "blocks": [{"block_index": 1, **item}]}]}
    first = {**item, "text": "前。", "source": {**item["source"], "text_start": 0, "text_end": 2}}
    second = {**item, "text": "文字残り", "source": {**item["source"], "text_start": 2, "text_end": 6}}
    projected = project_segment_ruby([first, second], model)
    assert [len(entry["ruby_warnings"]) for entry in projected] == [0, 1]


def test_ruby_is_protected_from_literal_regex_and_crossing_matches():
    item = segment("前<ruby>戯言<rt>ざれごと</rt></ruby>後")
    rules = [{"mode": "literal", "pattern": "戯言", "replace": "たわごと"},
             {"mode": "literal", "pattern": "ざれごと", "replace": "WRONG"},
             {"mode": "regex", "pattern": "前ざれ", "replace": "WRONG"},
             {"mode": "regex", "pattern": "^後", "replace": "WRONG"},
             {"mode": "regex", "pattern": "後$", "replace": "あと"}]
    assert apply(item, global_items=rules)["tts_text"] == "前ざれごとあと"
    assert apply(item, global_items=rules, enabled=False)["tts_text"] == "前たわごとあと"


def test_book_correction_is_exact_pair_and_global_rules_cannot_overwrite_it():
    item = segment("<ruby>交換<rt>チエンジ</rt></ruby>と<ruby>別語<rt>チエンジ</rt></ruby>")
    assert apply(item, corrections=[{"base": "交換", "reading_raw": "チエンジ", "reading": "チェンジ"}],
                 global_items=[{"mode": "literal", "pattern": "チェンジ", "replace": "WRONG"}])["tts_text"] == "チェンジとチエンジ"


def test_user_override_survives_label_join_and_is_never_double_transformed():
    item = segment("<ruby>聳<rt>そび</rt></ruby>")
    item["tts"] = {"text_override": "訂正"}
    item["content_kind"] = "text"
    joined = compose_labeled_tts_segments([flatten_v2_segment(item)], {"1": "narrator"})[0]
    rules = [{"mode": "literal", "pattern": "訂正", "replace": "訂正済"}]
    once = apply(joined, global_items=rules)
    twice = apply(once, global_items=rules)
    assert once["tts_text"] == twice["tts_text"] == "訂正済"
    assert once["text"] == "聳"


def test_empty_override_and_empty_non_skip_result_fail_explicitly():
    with pytest.raises(ValueError, match="override"):
        apply({"text": "原文", "tts": {"text_override": " "}})
    with pytest.raises(ValueError, match="empty text"):
        apply({"text": "原文"}, global_items=[{"mode": "literal", "pattern": "原文", "replace": ""}])
    assert apply({"text": "原文"}, global_items=[{"mode": "skip", "pattern": "原文"}])["skip_tts"]


def test_source_ranges_are_reprojected_after_splits_and_crossing_ruby_is_not_guessed():
    item = segment("前<ruby>戯言<rt>ざれごと</rt></ruby>後")
    model = {"spine": [{"path": "body.xhtml", "blocks": [{"block_index": 1, **item}]}]}
    inside = {**item, "text": "戯言", "source": {**item["source"], "text_start": 1, "text_end": 3}}
    split = {**item, "text": "戯", "source": {**item["source"], "text_start": 1, "text_end": 2}}
    projected = project_segment_ruby([inside, split], model)
    assert apply(projected[0])["tts_text"] == "ざれごと"
    assert apply(projected[1])["tts_text"] == "戯"
    assert projected[1]["ruby_warnings"][0]["code"] == "ruby_crosses_segment_boundary"


def test_producer_and_old_model_preparation_match_without_changing_signature():
    blocks, _, _ = _extract_blocks("<html><body><p>A <ruby>聳<rt>そび</rt></ruby></p></body></html>", starting_content_no=0)
    model = {"schema_version": 2, "spine": [{"path": "body.xhtml", "include_in_segments": True, "blocks": blocks}]}
    prepared = enrich_document_ruby(model)
    assert prepared["spine"][0]["blocks"][0]["ruby_annotations"] == blocks[0]["ruby_annotations"]
    assert document_model_segment_signature(prepared) == document_model_segment_signature(model)
    assert "ruby_schema_version" not in model


def test_html_void_tags_and_gaiji_are_preserved_in_old_model_preparation():
    blocks, _, _ = _extract_blocks('<html><body><p>A<img class="gaiji" alt="～"/><ruby>聳<rt>そび</rt></ruby><br/>B</p></body></html>', starting_content_no=0)
    model = {"schema_version": 2, "spine": [{"path": "body.xhtml", "blocks": blocks}]}
    prepared = enrich_document_ruby(model)
    new_block = prepared["spine"][0]["blocks"][0]
    assert new_block["text"] == "A～聳B"
    assert new_block["ruby_annotations"] == blocks[0]["ruby_annotations"]
    assert new_block["ruby_warnings"] == []


def test_prepared_and_regular_rule_entry_points_are_identical():
    item = segment("<ruby>聳<rt>そび</rt></ruby>")
    global_rules, book_rules = {"items": []}, {"items": [], "ruby": {"enabled": True}}
    assert apply_tts_rules_with_rules(item, global_rules=global_rules, book_rules=book_rules) == apply_prepared_tts_rules(
        item, prepared_rules=prepare_tts_rule_application(global_rules, book_rules))


def test_resegment_preserves_user_override_only_for_same_uid(monkeypatch):
    from app.services import segment_v2_service as service
    monkeypatch.setattr(service, "load_book", lambda book: {})
    monkeypatch.setattr(service, "get_book_paths", lambda book: None)
    model = {"schema_version": 2, "chapter_schema_version": 1, "reader_chapters": [{"chapter_uid": "ch_body", "index": 1, "title": "본문", "href": "body.xhtml", "path": "body.xhtml", "block_index": 0}], "toc": [], "spine": [{"path": "body.xhtml", "include_in_segments": True,
        "blocks": [{"block_index": 1, "content_kind": "text", "text_kind": "body", "text": "原文。"}]}]}
    initial = service.build_v2_segments("book", save=False, model=model, segment_overrides={"splits": []})
    initial[0]["tts"]["text_override"] = "げんぶん。"
    next_items = service.build_v2_segments("book", save=False, model=model, segment_overrides={"splits": []}, previous_segments=initial)
    assert next_items[0]["segment_uid"] == initial[0]["segment_uid"]
    assert next_items[0]["tts"]["text_override"] == "げんぶん。"
    model["spine"][0]["blocks"][0]["text"] = "変更。"
    changed = service.build_v2_segments("book", save=False, model=model, segment_overrides={"splits": []}, previous_segments=initial)
    assert changed[0]["tts"]["text_override"] is None

@pytest.mark.parametrize(("text", "spoken", "pause"), [
    ("◇　◇", "", 450), ("global", "", 800), ("book", "", 900),
    ("global suffix", "global suffix", None), ("原文", "完成", None),
])
def test_prepared_rules_preserve_skip_precedence_and_replacement_order(text, spoken, pause):
    from app.services.tts_rules_service import _default_scene_break_skip_rule

    global_rules = {"items": [
        _default_scene_break_skip_rule(),
        {"mode": "skip", "pattern": "global", "pause_ms": 800},
        {"mode": "literal", "pattern": "原文", "replace": "wrong"},
        {"mode": "regex", "pattern": "中間", "replace": "次"},
    ]}
    book_rules = {"ruby": {"enabled": True}, "scene_break_pause_ms": 450, "items": [
        {"mode": "skip", "pattern": "global|book", "pause_ms": 900},
        {"mode": "literal", "pattern": "原文", "replace": "中間"},
        {"mode": "regex", "pattern": "次", "replace": "完成"},
    ]}
    prepared = prepare_tts_rule_application(global_rules, book_rules)
    assert [rule["pattern"] for rule in prepared["global"]["skip"]] == ["global"]
    result = apply_prepared_tts_rules({"text": text}, prepared_rules=prepared)
    assert (result["tts_text"], result["skip_tts"], result["pause_ms"]) == (spoken, pause is not None, pause)
