from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from app.services import tts_generation_plan_service as generation
from app.services import tts_rules_service as rules
from app.services.audio_assembly_service import build_export_manifest
from app.utils.files import write_json


@pytest.fixture
def rule_files(tmp_path, monkeypatch):
    files = SimpleNamespace(global_path=tmp_path / "global.json", tts_rules_json=tmp_path / "book.json")
    monkeypatch.setattr(rules, "GLOBAL_TTS_RULES_PATH", files.global_path)
    monkeypatch.setattr(rules, "get_book_paths", lambda _: files)
    monkeypatch.setattr(rules, "load_book", lambda _: None)
    monkeypatch.setattr(rules, "load_ruby_settings", lambda _: {"enabled": False})
    monkeypatch.setattr(rules, "acquire_project_operation", lambda *args, **kwargs: nullcontext())
    return files


def test_scene_break_uses_saved_global_pause_unless_book_overrides(rule_files, monkeypatch, tmp_path):
    book_id = "book"
    separator = {"segment_no": 1, "segment_uid": "seg_000000000001", "speaker": "", "text": "＊＊＊"}
    monkeypatch.setattr(generation, "select_tts_segments", lambda *args, **kwargs: [separator])
    monkeypatch.setattr(generation, "read_inline_tags", lambda _: {})
    assert rules.preview_tts_rules(book_id, separator["text"])["pause_ms"] == 1200

    write_json(rule_files.global_path, {"items": [], "scene_break_pause_ms": 900})
    combined = rules.get_combined_tts_rules(book_id)
    assert combined["items"][0]["pause_ms"] == 900
    selected = generation.select_generation_items(book_id)
    manifest = build_export_manifest(project_segments_dir=tmp_path, items=selected)
    assert manifest["items"][0]["duration_ms"] == 900

    write_json(rule_files.tts_rules_json, {"items": [], "scene_break_pause_ms": 450})
    combined["items"][0]["pause_ms"] = 0
    saved = rules.save_combined_tts_rules(book_id, combined)
    assert saved["items"][0]["pause_ms"] == 0
    assert rules.preview_tts_rules(book_id, separator["text"])["pause_ms"] == 450
    rule_files.tts_rules_json.unlink()
    assert rules.preview_tts_rules(book_id, separator["text"])["pause_ms"] == 0


def test_zero_skip_pause_survives_save_and_assembly(rule_files, tmp_path):
    combined = rules.get_combined_tts_rules("book")
    combined["items"].append({"scope": "project", "mode": "skip", "pattern": "Omit this", "pause_ms": 0})
    saved = rules.save_combined_tts_rules("book", combined)
    assert saved["items"][-1]["pause_ms"] == 0

    result = rules.apply_tts_rules("book", {
        "segment_no": 1, "segment_uid": "seg_000000000001", "speaker": "", "text": "Omit this",
    })
    assert result["skip_tts"] and result["pause_ms"] == 0
    manifest = build_export_manifest(project_segments_dir=tmp_path, items=[result])
    assert manifest["items"][0]["duration_ms"] == 0
