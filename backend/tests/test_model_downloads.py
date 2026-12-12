import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location('model_downloads', Path(__file__).parents[1] / 'scripts/model_downloads.py')
downloads = importlib.util.module_from_spec(SPEC)
# The GPU worker uses backend.app imports from the repository root.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
SPEC.loader.exec_module(downloads)


@pytest.mark.parametrize('checkpoint', [
    'Aratako/Irodori-TTS-v5-Small',
    'Aratako/Irodori-TTS-v5-Small-MF',
    'test/second-model/weights',
])
def test_checkpoint_and_codec_downloads_use_catalog_revisions(tmp_path, monkeypatch, checkpoint):
    from backend.app.services import tts_model_service

    if checkpoint == 'test/second-model/weights':
        model = downloads.get_tts_model('Aratako/Irodori-TTS-v5-Small')
        monkeypatch.setitem(tts_model_service.TTS_MODELS, checkpoint, {
            **model, 'checkpoint': checkpoint, 'revision': 'test-model-revision',
        })
    calls = []
    relative = '/'.join(checkpoint.split('/')[2:] + ['model.safetensors'])
    target = tmp_path / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b'fixture')
    def snapshot(**kwargs):
        calls.append(kwargs)
        return str(tmp_path)
    def single(**kwargs):
        calls.append(kwargs)
        return str(tmp_path / 'weights.pth')
    monkeypatch.setitem(sys.modules, 'huggingface_hub', SimpleNamespace(snapshot_download=snapshot, hf_hub_download=single))
    model = downloads.get_tts_model(checkpoint)
    resolved, codec = downloads.resolve_model_files(checkpoint)
    assert Path(resolved) == target
    assert Path(codec).name == 'weights.pth'
    assert calls[0]['repo_id'] == '/'.join(checkpoint.split('/')[:2])
    assert calls[0]['revision'] == model['revision']
    assert calls[1]['revision'] == model['codecRevision']
    assert relative in calls[0]['allow_patterns']
    target.unlink()
    with pytest.raises(FileNotFoundError, match='Pinned checkpoint'):
        downloads.resolve_model_files(checkpoint)
