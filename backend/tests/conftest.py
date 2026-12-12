import pytest

from app.services import tts_model_service


@pytest.fixture
def second_checkpoint(monkeypatch):
    checkpoint = "test/second-model"
    model = tts_model_service.get_tts_model("Aratako/Irodori-TTS-v5-Small")
    monkeypatch.setitem(tts_model_service.TTS_MODELS, checkpoint, {
        **model, "checkpoint": checkpoint, "defaultSteps": 24, "batchSize": 2,
    })
    return checkpoint
