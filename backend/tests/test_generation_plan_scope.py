from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.routes import generate
from app.services import chapter_range_service, tts_generation_plan_service as plans


@pytest.fixture
def book(monkeypatch):
    statuses = [
        {"segment_no": 1, "generatable": True, "generated": True, "status_category": "generated"},
        {"segment_no": 2, "generatable": True, "generated": True, "status_category": "generated"},
        {"segment_no": 3, "generatable": True, "generated": False, "status_category": "labeled"},
        {"segment_no": 4, "generatable": False, "generated": False, "status_category": "unlabeled"},
        {"segment_no": 5, "generatable": True, "generated": True, "status_category": "settings_changed",
         "change_reasons": {"generation_settings_changed": True}},
        {"segment_no": 6, "generatable": True, "generated": True, "status_category": "generated"},
    ]
    for item in statuses:
        item["segment_uid"] = f"uid-{item['segment_no']}"
    monkeypatch.setattr(plans, "load_book", lambda book: {})
    monkeypatch.setattr(plans, "get_segments_view", lambda book, **kwargs: statuses)
    monkeypatch.setattr(chapter_range_service, "get_chapter_segment_ranges", lambda book: [
        {"chapter_uid": "chapter-2", "start_segment_no": 2, "end_segment_no": 5}])


def test_forced_chapter_plan_never_expands_to_whole_book_and_counts_unchanged_audio(book):
    result = generate.plan_generate_audio("book", generate.GeneratePlanRequest(
        chapter_uid="chapter-2", start_segment_no=1, end_segment_no=6,
    ))
    assert result["target_segment_nos"] == [2, 3, 5]
    assert result["target_segment_uids"] == {2: "uid-2", 3: "uid-3", 5: "uid-5"}
    assert result["new_count"] == 1
    assert result["regen_count"] == 2
    assert result["excluded_count"] == 1
    assert result["new_count"] + result["regen_count"] == result["target_count"]


def test_manual_range_and_changed_settings_select_only_requested_items(book):
    result = generate.plan_generate_audio("book", generate.GeneratePlanRequest(
        start_segment_no=3, end_segment_no=5, include_generation_settings_changed=True,
    ))
    assert result["target_segment_nos"] == [5]
    assert result["regen_count"] == 1


def test_model_only_changes_are_separate_from_default_regeneration(book):
    items = plans.get_segments_view("book")
    chapter, = chapter_range_service.build_chapter_segment_ranges([
        {**item, "chapter_uid": "ch", "needs_regen": True} for item in items
    ])
    assert chapter["needs_regen_count"] == 0
    assert chapter["settings_changed_count"] == 1
    assert plans.plan_generation_selection("book", include_needs_regen=True)["target_count"] == 0
    assert plans.plan_generation_selection("book", include_generation_settings_changed=True)["target_count"] == 1


def test_unknown_chapter_is_rejected_instead_of_generating_whole_book(book):
    with pytest.raises(HTTPException) as error:
        generate.plan_generate_audio("book", generate.GeneratePlanRequest(chapter_uid="missing"))
    assert error.value.status_code == 404


def test_explicit_generation_selection_prepares_rules_once_and_preserves_book_order(monkeypatch):
    rows = [{"segment_no": n, "text": f"sentence {n}", "text_kind": "narration"} for n in range(1, 6)]
    monkeypatch.setattr(plans, "select_tts_segments", lambda book: rows)
    with patch.object(plans, "prepare_tts_rule_application", wraps=plans.prepare_tts_rule_application) as prepare:
        selected = plans.select_generation_items("book", segment_nos=[4, 2, 4],
                                                 rules_snapshot=({"items": []}, {"items": [], "ruby": {"enabled": False}}))
    prepare.assert_called_once()
    assert [(item["segment_no"], item["tts_text"]) for item in selected] == [(2, "sentence 2"), (4, "sentence 4")]


@pytest.mark.parametrize(("numbers", "uids", "status"), [
    ([], {}, 400),
    ([1, 99], {1: "first", 99: "gone"}, 409),
    ([2], {2: "second"}, 409),
])
def test_invalid_selection_after_split_does_not_start_or_publish(monkeypatch, tmp_path, numbers, uids, status):
    from app.services import tts_service

    original = tmp_path / "second_narrator.wav"
    original.write_bytes(b"original")
    rows = [{"segment_no": n, "segment_uid": uid} for n, uid in enumerate(("first", "split", "second"), 1)]
    monkeypatch.setattr(plans, "select_tts_segments", lambda book: rows)
    request = generate.GenerateRequest(segment_nos=numbers, segment_uids=uids)
    with (patch.object(tts_service, "load_book"), patch.object(tts_service, "read_project_revision"),
          patch.object(tts_service, "resolve_tts_rules"), patch.object(tts_service, "start_tts_generation_run") as start,
          patch.object(tts_service, "finalize_synthesis_run") as publish, pytest.raises(HTTPException) as error):
        list(tts_service._generate_synthesis_events("book", **generate._build_generate_kwargs(request)))
    assert error.value.status_code == status
    start.assert_not_called()
    publish.assert_not_called()
    assert original.read_bytes() == b"original"


def test_duplicate_cast_key_rejected_before_replacing_file(tmp_path, monkeypatch):
    from app.services import character_cast_service as cast, project_service
    from app.utils.files import write_json

    monkeypatch.setattr(project_service, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(project_service, "LOCAL_PROJECT_WORKSPACE_ROOT", tmp_path / "local")
    paths = project_service.ensure_project_dirs("book")
    write_json(paths.book_json, {"id": "book", "title": "Book"})
    original = {"speaker_key": "character-2", "name": "Original", "ref_audio": "voice:a"}
    cast.save_character_cast("book", {"items": [original]})
    before = paths.character_cast_json.read_bytes()
    with pytest.raises(HTTPException, match="Duplicate"):
        cast.save_character_cast("book", {"items": [original, {"speaker_key": " character-2 "}]})
    assert paths.character_cast_json.read_bytes() == before
