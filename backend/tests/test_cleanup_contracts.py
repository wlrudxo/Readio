from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app import config
from app.routes.tts_requests import TtsSynthesisSettingsRequest
from app.services import app_config_service, audio_probe_service


def test_data_root_never_guesses_when_config_is_missing(monkeypatch):
    monkeypatch.delenv("AI_AUDIOBOOK_DATA_DIR", raising=False)
    monkeypatch.setattr(config, "_read_local_config", lambda: {})
    with pytest.raises(RuntimeError, match="not configured"):
        config.get_configured_data_dir()
    with pytest.raises(ValueError, match="absolute"):
        config.resolve_data_dir_value("projects")


def test_malformed_local_config_is_not_treated_as_empty(tmp_path, monkeypatch):
    path = tmp_path / "local_config.json"
    path.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(config, "LOCAL_CONFIG_PATH", path)
    with pytest.raises(RuntimeError, match="Cannot read local config"):
        config._read_local_config()


def test_app_config_get_does_not_persist_normalized_defaults(tmp_path, monkeypatch):
    path = tmp_path / "app_config.json"
    path.write_text('{"schema_version": 2}', encoding="utf-8")
    monkeypatch.setattr(app_config_service, "APP_CONFIG_PATH", path)
    original = path.read_bytes()
    assert app_config_service.get_app_config()["configured"]
    assert path.read_bytes() == original
    path.write_text('{"schema_version": 1}', encoding="utf-8")
    original = path.read_bytes()
    with pytest.raises(HTTPException) as error:
        app_config_service.get_app_config()
    assert error.value.status_code == 409
    assert path.read_bytes() == original


def test_request_defaults_and_app_defaults_agree():
    app = app_config_service.normalize_app_config({})["app_settings"]["tts"]
    request = TtsSynthesisSettingsRequest().model_dump()
    for key, value in request.items():
        first, *rest = key.split("_")
        assert app[first + "".join(part.title() for part in rest)] == value


@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1", "invalid"])
def test_encoded_media_probe_rejects_invalid_durations(value, tmp_path, monkeypatch):
    media = tmp_path / "chunk.mp3"
    media.touch()
    monkeypatch.setattr(audio_probe_service, "resolve_ffmpeg_tool", lambda name: Path(name))
    monkeypatch.setattr(audio_probe_service.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout=value, stderr="",
    ))
    with pytest.raises(HTTPException):
        audio_probe_service.probe_audio_duration_ms(media)


def test_media_probe_timeout_fails_explicitly(tmp_path, monkeypatch):
    media = tmp_path / "chunk.mp3"
    media.touch()
    monkeypatch.setattr(audio_probe_service, "resolve_ffmpeg_tool", lambda name: Path(name))
    runner = Mock(side_effect=subprocess.TimeoutExpired("ffprobe", 20))
    monkeypatch.setattr(audio_probe_service.subprocess, "run", runner)
    with pytest.raises(HTTPException, match="probe failed"):
        audio_probe_service.probe_audio_duration_ms(media)
    assert runner.call_args.kwargs["timeout"] == 20
