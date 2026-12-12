import json

import pytest
from pydantic import ValidationError

from app.routes.generate import GenerateRequest, GeneratePlanRequest, _build_generate_kwargs
from app.routes.voices import GenerateVoiceSampleRequest, GenerateVoiceTestRunRequest
from app.services import app_config_service, tts_model_service, tts_worker_payload_service
from app.services.tts_runtime_service import IrodoriWorkerPoolManager, synthesis_groups
from app.services.tts_model_service import get_tts_model, runtime_configuration_key
from app.services.tts_generation_settings_service import (
    DEFAULT_CHECKPOINT, is_generation_settings_changed, normalize_generation_settings_snapshot,
)

@pytest.mark.parametrize("request_type,fields", [
    (GenerateRequest, {}), (GeneratePlanRequest, {}),
    (GenerateVoiceSampleRequest, {"text": "テスト", "ref_audio": "voice:test"}),
    (GenerateVoiceTestRunRequest, {"source_set_id": "test", "clip_ids": ["one"], "texts": ["テスト"]}),
])
def test_every_generation_entry_uses_model_defaults_and_rejects_unknown_models(request_type, fields, second_checkpoint):
    assert request_type(**fields).num_steps == 4
    assert request_type(checkpoint="Aratako/Irodori-TTS-v5-Small", **fields).num_steps == 40
    assert request_type(checkpoint=second_checkpoint, **fields).num_steps == 24
    assert request_type(checkpoint=second_checkpoint, num_steps=8, **fields).num_steps == 8
    with pytest.raises(ValidationError, match="Unknown TTS model"):
        request_type(checkpoint="unknown", **fields)
    with pytest.raises(ValidationError):
        request_type(checkpoint=second_checkpoint, num_steps=0, **fields)


def test_model_identity_reaches_generation_service(second_checkpoint):
    kwargs = _build_generate_kwargs(GenerateRequest(checkpoint=second_checkpoint))
    assert kwargs["checkpoint"] == second_checkpoint
    assert kwargs["num_steps"] == 24


def test_rf_controls_model_and_steps_change_regeneration(second_checkpoint):
    snapshot = normalize_generation_settings_snapshot({"checkpoint": second_checkpoint})
    item = {"generation_settings_snapshot": snapshot}
    assert snapshot["num_steps"] == 24
    assert not is_generation_settings_changed(timeline_item=item, generation_settings=snapshot)
    assert is_generation_settings_changed(timeline_item=item, generation_settings={
        **snapshot, "cfg_scale_speaker": 18, "cfg_guidance_mode": "alternating",
        "truncation_factor": 0.5, "rescale_k": 2, "rescale_sigma": 1,
    })
    assert is_generation_settings_changed(timeline_item=item, generation_settings={**snapshot, "num_steps": 8})
    assert is_generation_settings_changed(timeline_item=item, generation_settings={**snapshot, "checkpoint": DEFAULT_CHECKPOINT})
    assert item["generation_settings_snapshot"] == snapshot


def test_selected_model_and_previous_steps_survive_config_reload(tmp_path, monkeypatch):
    rf = "Aratako/Irodori-TTS-v5-Small"
    monkeypatch.setattr(app_config_service, "APP_CONFIG_PATH", tmp_path / "config.json")
    app_config_service.save_app_config({"app_settings": {"tts": {
        "checkpoint": rf, "numSteps": 40, "modelSteps": {DEFAULT_CHECKPOINT: 4}, "cfgScaleSpeaker": 7,
    }}})
    saved = app_config_service.get_app_config()["app_settings"]["tts"]
    assert saved["checkpoint"] == rf
    assert saved["numSteps"] == 40
    assert saved["modelSteps"][DEFAULT_CHECKPOINT] == 4
    assert saved["cfgScaleSpeaker"] == 7
    old_settings = app_config_service.normalize_app_config({"app_settings": {"tts": {"numSteps": 40}}})
    assert old_settings["app_settings"]["tts"]["checkpoint"] == DEFAULT_CHECKPOINT
    assert old_settings["app_settings"]["tts"]["numSteps"] == 40


def test_payload_and_reference_cache_use_selected_model(tmp_path, monkeypatch, second_checkpoint):
    reference = tmp_path / "ref.wav"
    reference.write_bytes(b"external reference fixture")
    voice = {"speaker": {"ref_wavs": [str(reference)]}}
    payload, _ = tts_worker_payload_service.build_synthesis_worker_payload(
        run_dir=tmp_path, selected=[{"segment_no": 1, "segment_uid": "one", "text": "テスト", "speaker": "speaker"}],
        raw_voice_map=voice, checkpoint=second_checkpoint, num_steps=None, precision_mode="bf16",
        same_speaker_pause_ms=0, paragraph_break_pause_ms=0, speaker_change_pause_ms=0,
        seed_base=0, max_ref_seconds=120, ref_normalize_db=-16,
        cfg_guidance_mode="independent", cfg_scale_speaker=5,
        truncation_factor=None, rescale_k=None, rescale_sigma=None,
    )
    assert payload["checkpoint"] == second_checkpoint
    assert payload["num_steps"] == 24
    assert payload["seed_base"] == 0
    assert json.loads((tmp_path / "runtime_voice_map.json").read_text())["speaker"]["runtime_fingerprint"] == voice["speaker"]["runtime_fingerprint"]


def test_pool_releases_all_old_models_before_replacement_including_idle_workers(tmp_path, monkeypatch, second_checkpoint):
    events = []

    class Worker:
        def shutdown(self):
            events.append("unload")

        def configure(self, payload):
            events.append("load")

        def synthesize_batch(self, payload):
            return {"results": [{"segment_no": 1}]}

    manager = IrodoriWorkerPoolManager()
    old = {"checkpoint": DEFAULT_CHECKPOINT, "model_precision": "bf16"}
    manager._runtime_key = runtime_configuration_key(old)
    manager._workers = [Worker(), Worker()]
    voice_map = tmp_path / "voices.json"
    voice_map.write_text(json.dumps({"narrator": {"ref_wavs": [], "reference_clips": [], "runtime_fingerprint": "f"}}))
    monkeypatch.setattr(manager, "ensure_minimum_pool", lambda _: [Worker()])
    list(manager.iter_synthesize_segments(
        worker_count=4, items=[{"segment_no": 1, "speaker": "narrator"}],
        base_payload={**old, "checkpoint": second_checkpoint, "voice_map": str(voice_map),
                      "output_dir": str(tmp_path), "reference_cache_dir": str(tmp_path)},
        cancel_flag_path=tmp_path / "cancel",
    ))
    assert events == ["unload", "unload", "load"]
    assert runtime_configuration_key(old) == runtime_configuration_key({**old, "num_steps": 4, "seed_base": 0})


def test_synthesis_groups_keep_every_job_index_and_batch_by_length_within_windows():
    items = [{"segment_no": no, "tts_text": "あ" * ((no * 7) % 13 + 1)} for no in range(1, 41)]
    groups = synthesis_groups(items, batch_size=8)
    assert [len(group) for group in groups] == [8, 8, 8, 8, 8]
    assert sorted(index for group in groups for index, _ in group) == list(range(1, 41))
    # A batch never mixes the first 32-item window with the rest.
    assert all(max(i for i, _ in g) <= 32 or min(i for i, _ in g) > 32 for g in groups)
    lengths = [len(item["tts_text"]) for group in groups[:4] for _, item in group]
    assert lengths == sorted(lengths)


@pytest.mark.parametrize("use_second_model,expected_batch_lengths", [(False, [7, 2]), (True, [2, 1, 2, 2, 2])])
def test_jobs_send_batches_with_job_position_seeds(tmp_path, monkeypatch, second_checkpoint, use_second_model, expected_batch_lengths):
    checkpoint = second_checkpoint if use_second_model else DEFAULT_CHECKPOINT
    monkeypatch.setitem(tts_model_service.TTS_MODELS, DEFAULT_CHECKPOINT, {
        **get_tts_model(DEFAULT_CHECKPOINT), "batchSize": 8,
    })
    calls = []
    completions = []

    class Worker:
        def configure(self, payload):
            pass

        def synthesize_batch(self, payload):
            calls.append(payload)
            return {"results": [
                {"segment_no": s["item"]["segment_no"], "output_wav": s["output_wav"]} for s in payload["batch_segments"]
            ], "captured_stdout_tail": "tail"}

    voice_map = tmp_path / "voices.json"
    voice_map.write_text(json.dumps({"narrator": {"ref_wavs": ["a.wav"], "reference_clips": [], "runtime_fingerprint": "f" * 64}}))
    items = [{"segment_no": 100 + i, "speaker": "narrator", "tts_text": "あ" * i, "skip_tts": i == 3} for i in range(1, 11)]
    manager = IrodoriWorkerPoolManager()
    manager.ensure_minimum_pool = lambda _: [Worker()]
    events = list(manager.iter_synthesize_segments(
        worker_count=1, items=items,
        base_payload={"checkpoint": checkpoint, "seed_base": 0, "voice_map": str(voice_map),
                      "output_dir": str(tmp_path), "reference_cache_dir": str(tmp_path / "refs")},
        cancel_flag_path=tmp_path / "cancel", on_segment_complete=completions.append,
    ))
    sent = {s["item"]["segment_no"]: s for call in calls for s in call["batch_segments"]}
    # Segment 103 is skipped within the second batch for the two-item model.
    assert [len(call["batch_segments"]) for call in calls] == expected_batch_lengths
    assert 103 not in sent
    assert all(s["seed"] == no - 101 for no, s in sent.items())
    assert sorted(c["segment_no"] for c in completions) == [101 + i for i in range(10)]
    assert events[-1]["result"]["completed_count"] == 10

@pytest.mark.parametrize("revision_field", ["revision", "codecRevision"])
def test_reference_cache_separates_revisions(monkeypatch, revision_field):
    def fingerprint():
        return tts_model_service.reference_runtime_fingerprint("asset", DEFAULT_CHECKPOINT, "bf16", 120, -16)

    before = fingerprint()
    monkeypatch.setitem(get_tts_model(DEFAULT_CHECKPOINT), revision_field, "different-revision")
    assert fingerprint() != before


def test_meanflow_catalog_entry_selects_four_steps_and_ignores_rf_controls():
    settings = GenerateRequest(checkpoint="Aratako/Irodori-TTS-v5-Small-MF").model_dump()
    assert GenerateRequest().checkpoint == DEFAULT_CHECKPOINT
    assert settings["num_steps"] == 4
    snapshot = normalize_generation_settings_snapshot(settings)
    assert snapshot["cfg_scale_speaker"] is None
    assert not is_generation_settings_changed(
        timeline_item={"generation_settings_snapshot": snapshot},
        generation_settings={**settings, "cfg_scale_speaker": 18},
    )


def test_pool_tracks_speech_batches_and_retires_only_above_user_limit(tmp_path, monkeypatch):
    from app.services import tts_runtime_service as runtime
    calls = []

    class Worker:
        def __init__(self, number):
            self.number = number

        def ensure(self):
            pass

        def configure(self, payload):
            calls.append(("configure", self.number))

        def shutdown(self):
            calls.append(("shutdown", self.number))

        def synthesize_batch(self, payload):
            return {"results": [{"segment_no": s["item"]["segment_no"]} for s in payload["batch_segments"]]}

    monkeypatch.setattr(runtime, "IrodoriSegmentWorker", Worker)
    monkeypatch.setitem(get_tts_model(DEFAULT_CHECKPOINT), "batchSize", 4)
    manager = IrodoriWorkerPoolManager()
    voice_map = tmp_path / "voice.json"
    voice_map.write_text(json.dumps({"narrator": {"ref_wavs": [], "reference_clips": [], "runtime_fingerprint": "f"}}))

    def generate(count, limit, skip=0):
        calls.clear()
        list(manager.iter_synthesize_segments(
            worker_count=limit,
            items=[{"segment_no": n + 1, "speaker": "narrator", "skip_tts": n < skip} for n in range(count)],
            base_payload={"checkpoint": DEFAULT_CHECKPOINT, "voice_map": str(voice_map),
                          "output_dir": str(tmp_path), "reference_cache_dir": str(tmp_path)},
            cancel_flag_path=tmp_path / "cancel",
        ))
        return len(manager._workers)

    assert generate(4, 4) == 1
    assert generate(8, 4, skip=4) == 1
    assert generate(16, 4) == 4
    assert generate(1, 4) == 4
    assert calls == [("configure", 1)]
    assert generate(1, None) == 4
    assert generate(16, 4) == 4
    assert calls == [("configure", i) for i in range(1, 5)]
    assert generate(16, 1) == 1
    assert calls == [("shutdown", 2), ("shutdown", 3), ("shutdown", 4), ("configure", 1)]
