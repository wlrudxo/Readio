from __future__ import annotations

import json

from app.services import voice_test_phrase_service as service


def test_save_generates_stable_unique_ids_and_round_trips(tmp_path, monkeypatch) -> None:
    config_path = tmp_path / "voice_test_phrases.json"
    monkeypatch.setattr(service, "VOICE_TEST_PHRASES_PATH", config_path)

    saved = service.save_voice_test_phrases(
        [
            {"text": "첫 문장", "note": "화내는 장면", "enabled": True},
            {"id": "shared", "text": "둘째 문장", "note": "공경어", "enabled": False},
            {"id": "shared", "text": "셋째 문장", "note": "간지럽힘", "enabled": True},
        ]
    )

    assert saved["schema_version"] == 1
    assert len({item["id"] for item in saved["items"]}) == 3
    assert saved["items"][0]["id"].startswith("phrase-")
    assert saved["items"][1]["id"] == "shared"
    assert saved["items"][2]["id"] != "shared"
    assert saved["items"][1]["enabled"] is False
    assert service.get_voice_test_phrases() == saved
    assert json.loads(config_path.read_text(encoding="utf-8")) == saved


def test_rejects_blank_phrase_text() -> None:
    try:
        service.normalize_voice_test_phrases({"items": [{"text": "  ", "note": "메모"}]})
    except ValueError as exc:
        assert "has no text" in str(exc)
    else:
        raise AssertionError("blank phrase text must be rejected")
