"""Resolve catalog model and codec revisions without importing the GPU runtime."""
from pathlib import Path

from backend.app.services.tts_model_service import get_tts_model


def resolve_model_files(checkpoint: str) -> tuple[str, str]:
    """Resolve the pinned model snapshot (RF or MF) and codec from the shared catalog."""
    from huggingface_hub import hf_hub_download, snapshot_download

    model = get_tts_model(checkpoint)
    checkpoint_path = Path(checkpoint).expanduser()
    if not checkpoint_path.is_file():
        if checkpoint_path.suffix.lower() in {'.pt', '.safetensors'}:
            raise FileNotFoundError(f'checkpoint not found: {checkpoint_path}')
        parts = checkpoint.split('/')
        repo_id = '/'.join(parts[:2])
        subfolder = '/'.join(parts[2:])
        prefix = f'{subfolder}/' if subfolder else ''
        snapshot = Path(snapshot_download(
            repo_id=repo_id, revision=model['revision'],
            allow_patterns=[f'{prefix}model.safetensors', f'{prefix}tokenizer/*', 'tokenizer/*'],
        ))
        checkpoint_path = snapshot / prefix / 'model.safetensors'
        if not checkpoint_path.is_file():
            raise FileNotFoundError(f'Pinned checkpoint is missing: {checkpoint_path}')
    codec_path = hf_hub_download(
        repo_id=model['codecRepo'], revision=model['codecRevision'], filename='weights.pth',
    )
    return str(checkpoint_path), codec_path
