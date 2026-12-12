import pytest
from fastapi import HTTPException

from app.services import inline_tag_service, tts_generation_plan_service as plans
from app.services.tts_generation_settings_service import is_generation_settings_changed
from app.utils.files import write_json
from backend.scripts.irodori_text import annotated_transcript, literal_transcript


def test_tag_selection_and_change_detection(tmp_path, monkeypatch):
    monkeypatch.setattr(inline_tag_service, "get_project_dir", lambda _: tmp_path)
    rows = [{"segment_no": n, "segment_uid": f"s{n}", "text": word, "text_kind": "body"}
            for n, word in enumerate(["[soft]声", "雨"], 1)]
    monkeypatch.setattr(plans, "select_tts_segments", lambda _, **kw: rows)
    rules = ({"items": []}, {"items": [], "ruby": {"enabled": False}})

    def select():
        return plans.select_generation_items("fixture", rules_snapshot=rules)

    plain = select()
    assert all("inline_tag" not in row for row in plain)
    tag = {"text": plain[0]["tts_text"], "start": 0, "tag": "cold"}
    path = tmp_path / "segments/v5_inline_tags.json"
    write_json(path, {"s1": tag})
    tagged = select()
    assert tagged[1] == plain[1]
    assert annotated_transcript(tag["text"], tagged[0]["inline_tag"]) == "[cold]【soft】声"
    assert is_generation_settings_changed(timeline_item={}, generation_settings=None, inline_tag=tag)
    assert not is_generation_settings_changed(timeline_item={"inline_tag_snapshot": tag}, generation_settings=None, inline_tag=tag)
    assert is_generation_settings_changed(timeline_item={"inline_tag_snapshot": tag}, generation_settings=None)
    write_json(path, {"s1": {**tag, "text": "古い本文"}})
    with pytest.raises(HTTPException, match="s1"):
        select()


def test_inline_boundaries():
    text = "［声］＜息＞"
    assert annotated_transcript(text) == literal_transcript(text)
    assert annotated_transcript(text, {"text": text, "start": 1, "end": 2, "tag": "soft"}) == "【<soft>声</soft>】〈息〉"
    for annotation in ({"text": "old", "start": 0, "tag": "cold"},
                       {"text": text, "start": 1, "tag": "x][y"},
                       {"text": text, "start": -1, "tag": "cold"}):
        with pytest.raises(ValueError):
            annotated_transcript(text, annotation)
