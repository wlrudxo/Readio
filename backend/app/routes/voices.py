import json

from pydantic import BaseModel

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from fastapi.responses import StreamingResponse

from ..services.tts_generation_settings_service import DEFAULT_IRODORI_WORKER_COUNT
from .tts_requests import TtsSynthesisSettingsRequest
from ..services.reference_voice_service import (
    delete_reference_voice,
    delete_reference_voice_clip,
    get_managed_voice_clip_audio_path,
    get_voice_library_item,
    import_reference_voice_files,
    import_reference_voice_folder,
    list_reference_voice_files,
    list_reference_voice_usages,
    list_voice_library_items,
    reorder_reference_voice_clips,
    update_reference_voice,
    update_reference_voice_clip,
)
from ..services.tts_service import stream_reference_voice_sample
from ..services.voice_test_service import (
    add_library_voices_to_pool,
    delete_voice_source_clips,
    get_voice_source_audio_path,
    get_voice_source_set,
    get_voice_test_run_audio_path,
    import_voice_source_files,
    reorder_voice_source_clips,
    stream_voice_test_run,
)
from ..services.voice_test_phrase_service import get_voice_test_phrases, save_voice_test_phrases

router = APIRouter(tags=["voices"])


class GenerateVoiceSampleRequest(TtsSynthesisSettingsRequest):
    text: str
    ref_audio: str


class ImportReferenceVoiceFilesRequest(BaseModel):
    file_paths: list[str]
    voice_key: str | None = None
    display_name: str | None = None
    notes: str | None = None
    work: str | None = None
    gender: str | None = None
    tags: list[str] | str | None = None
    replace: bool = False


class ImportReferenceVoiceFolderRequest(BaseModel):
    source_dir: str
    voice_key: str | None = None
    display_name: str | None = None
    notes: str | None = None
    work: str | None = None
    gender: str | None = None
    tags: list[str] | str | None = None
    replace: bool = False


class UpdateReferenceVoiceRequest(BaseModel):
    display_name: str | None = None
    notes: str | None = None
    work: str | None = None
    gender: str | None = None
    tags: list[str] | str | None = None
    enabled: bool | None = None


class UpdateReferenceVoiceClipRequest(BaseModel):
    enabled: bool | None = None
    transcript: str | None = None
    style_tags: list[str] | str | None = None


class ReorderReferenceVoiceClipsRequest(BaseModel):
    clip_uids: list[str]


class ImportVoiceSourceFilesRequest(BaseModel):
    file_paths: list[str]
    source_set_id: str | None = None
    filter_extreme_durations: bool = False


class DeleteVoiceSourceClipsRequest(BaseModel):
    clip_ids: list[str]


class ReorderVoiceSourceClipsRequest(BaseModel):
    clip_ids: list[str]


class AddLibraryVoicesRequest(BaseModel):
    voice_ids: list[str]


class GenerateVoiceTestRunRequest(TtsSynthesisSettingsRequest):
    source_set_id: str
    clip_ids: list[str]
    texts: list[str]
    irodori_worker_count: int = DEFAULT_IRODORI_WORKER_COUNT


class VoiceTestPhraseRequest(BaseModel):
    id: str | None = None
    text: str
    note: str = ""
    enabled: bool = True


class UpdateVoiceTestPhrasesRequest(BaseModel):
    items: list[VoiceTestPhraseRequest]


@router.get("/voices/reference-files")
def get_reference_voice_files() -> dict:
    return {"items": list_reference_voice_files()}


@router.get("/voices/library")
def get_voice_library() -> dict:
    return {"items": list_voice_library_items()}


@router.get("/voices/library/{voice_key}")
def get_voice_library_detail(voice_key: str) -> dict:
    return {"item": get_voice_library_item(voice_key)}


@router.get("/voices/library/{voice_key}/usages")
def get_voice_library_usages(voice_key: str) -> dict:
    return list_reference_voice_usages(voice_key)


@router.post("/voices/library/import-files")
def import_voice_files_to_library(payload: ImportReferenceVoiceFilesRequest) -> dict:
    return import_reference_voice_files(
        file_paths=payload.file_paths,
        voice_key=payload.voice_key,
        display_name=payload.display_name,
        notes=payload.notes,
        work=payload.work,
        gender=payload.gender,
        tags=payload.tags,
        replace=payload.replace,
    )


@router.post("/voices/library/import-folder")
def import_voice_folder_to_library(payload: ImportReferenceVoiceFolderRequest) -> dict:
    return import_reference_voice_folder(
        source_dir=payload.source_dir,
        voice_key=payload.voice_key,
        display_name=payload.display_name,
        notes=payload.notes,
        work=payload.work,
        gender=payload.gender,
        tags=payload.tags,
        replace=payload.replace,
    )


@router.patch("/voices/library/{voice_key}")
def patch_voice_library_item(voice_key: str, payload: UpdateReferenceVoiceRequest) -> dict:
    return update_reference_voice(
        voice_key,
        {
            key: value
            for key, value in payload.model_dump().items()
            if value is not None
        },
    )


@router.put("/voices/library/{voice_key}/clips/order")
def put_voice_library_clip_order(voice_key: str, payload: ReorderReferenceVoiceClipsRequest) -> dict:
    return reorder_reference_voice_clips(voice_key, payload.clip_uids)


@router.patch("/voices/library/{voice_key}/clips/{clip_uid}")
def patch_voice_library_clip(
    voice_key: str,
    clip_uid: str,
    payload: UpdateReferenceVoiceClipRequest,
) -> dict:
    return update_reference_voice_clip(
        voice_key,
        clip_uid,
        {key: value for key, value in payload.model_dump().items() if value is not None},
    )


@router.get("/voices/library/{voice_key}/clips/{clip_uid}/audio")
def get_voice_library_clip_audio(voice_key: str, clip_uid: str) -> FileResponse:
    return FileResponse(get_managed_voice_clip_audio_path(voice_key, clip_uid))


@router.delete("/voices/library/{voice_key}/clips/{clip_uid}")
def delete_voice_library_clip(voice_key: str, clip_uid: str) -> dict:
    return delete_reference_voice_clip(voice_key, clip_uid)


@router.delete("/voices/library/{voice_key}")
def delete_voice_library_item(voice_key: str, detach_project_casts: bool = False) -> dict:
    return delete_reference_voice(voice_key, detach_project_casts=detach_project_casts)


@router.get("/voices/test-phrases")
def get_voice_test_phrase_config() -> dict:
    return get_voice_test_phrases()


@router.put("/voices/test-phrases")
def put_voice_test_phrase_config(payload: UpdateVoiceTestPhrasesRequest) -> dict:
    try:
        return save_voice_test_phrases([item.model_dump() for item in payload.items])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/voices/test-source-sets/{source_set_id}")
def get_voice_test_source_set(source_set_id: str) -> dict:
    return get_voice_source_set(source_set_id)


@router.post("/voices/test-source-sets/import-files")
def import_voice_test_source_files(payload: ImportVoiceSourceFilesRequest) -> dict:
    return import_voice_source_files(
        file_paths=payload.file_paths,
        source_set_id=payload.source_set_id,
        filter_extreme_durations=payload.filter_extreme_durations,
    )


@router.post("/voices/test-source-sets/{source_set_id}/delete-clips")
def delete_voice_test_source_clips(
    source_set_id: str,
    payload: DeleteVoiceSourceClipsRequest,
) -> dict:
    return delete_voice_source_clips(source_set_id, payload.clip_ids)


@router.put("/voices/test-source-sets/{source_set_id}/clips/order")
def put_voice_test_source_clip_order(
    source_set_id: str,
    payload: ReorderVoiceSourceClipsRequest,
) -> dict:
    return reorder_voice_source_clips(source_set_id, payload.clip_ids)


@router.post("/voices/test-source-sets/{source_set_id}/add-from-library")
def add_library_voices_to_test_pool(
    source_set_id: str,
    payload: AddLibraryVoicesRequest,
) -> dict:
    return add_library_voices_to_pool(source_set_id, payload.voice_ids)


@router.get("/voices/test-source-sets/{source_set_id}/audio/{relative_path:path}")
def get_voice_test_source_audio(source_set_id: str, relative_path: str) -> FileResponse:
    return FileResponse(get_voice_source_audio_path(source_set_id, relative_path))


@router.post("/voices/test-runs/stream")
def generate_voice_test_run_stream(payload: GenerateVoiceTestRunRequest) -> StreamingResponse:
    def event_stream():
        try:
            for event in stream_voice_test_run(
                source_set_id=payload.source_set_id,
                clip_ids=payload.clip_ids,
                texts=payload.texts,
                tts_settings={
                    "checkpoint": payload.checkpoint,
                    "num_steps": payload.num_steps,
                    "precision_mode": payload.precision_mode,
                    "seed_base": payload.seed_base,
                    "irodori_worker_count": payload.irodori_worker_count,
                    "max_ref_seconds": payload.max_ref_seconds,
                    "ref_normalize_db": payload.ref_normalize_db,
                    "cfg_guidance_mode": payload.cfg_guidance_mode,
                    "cfg_scale_speaker": payload.cfg_scale_speaker,
                    "truncation_factor": payload.truncation_factor,
                    "rescale_k": payload.rescale_k,
                    "rescale_sigma": payload.rescale_sigma,
                },
            ):
                yield json.dumps(event, ensure_ascii=False) + "\n"
        except Exception as exc:
            yield json.dumps({"type": "error", "message": str(exc)}, ensure_ascii=False) + "\n"

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@router.get("/voices/test-runs/{run_id}/audio/{relative_path:path}")
def get_voice_test_run_audio(run_id: str, relative_path: str) -> FileResponse:
    return FileResponse(get_voice_test_run_audio_path(run_id, relative_path), media_type="audio/wav")


@router.post("/tts/sample/stream")
def generate_voice_sample_stream(payload: GenerateVoiceSampleRequest) -> StreamingResponse:
    def event_stream():
        yield from stream_reference_voice_sample(
            text=payload.text,
            ref_audio=payload.ref_audio,
            checkpoint=payload.checkpoint,
            num_steps=payload.num_steps,
            precision_mode=payload.precision_mode,
            seed_base=payload.seed_base,
            max_ref_seconds=payload.max_ref_seconds,
            ref_normalize_db=payload.ref_normalize_db,
            cfg_guidance_mode=payload.cfg_guidance_mode,
            cfg_scale_speaker=payload.cfg_scale_speaker,
            truncation_factor=payload.truncation_factor,
            rescale_k=payload.rescale_k,
            rescale_sigma=payload.rescale_sigma,
        )

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")
