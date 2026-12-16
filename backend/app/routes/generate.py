import logging
from collections.abc import Iterator


from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import model_validator

from ..ui_error import UiError
from ..services.tts_generation_settings_service import (
    DEFAULT_SAME_SPEAKER_PAUSE_MS, DEFAULT_PARAGRAPH_BREAK_PAUSE_MS, DEFAULT_SPEAKER_CHANGE_PAUSE_MS,
)
from ..services.tts_generation_settings_service import DEFAULT_IRODORI_WORKER_COUNT
from .tts_requests import TtsSynthesisSettingsRequest
from ..services.tts_run_service import TTS_JOB_REGISTRY
from ..services.project_service import get_book_paths
from ..services.chapter_range_service import resolve_effective_segment_range
from ..services.tts_generation_plan_service import plan_generation_selection
from ..services.tts_run_service import get_tts_manifest
from ..services.tts_service import stream_synthesize_selection

router = APIRouter(prefix="/books/{book_id}/generate", tags=["generate"])
logger = logging.getLogger(__name__)


class GenerateRequest(TtsSynthesisSettingsRequest):
    start_segment_no: int | None = None
    end_segment_no: int | None = None
    chapter_uid: str | None = None
    limit: int | None = None
    offset: int = 0
    speakers: str | None = None
    kinds: str | None = None
    only_unprocessed: bool = False
    segment_nos: list[int] | None = None
    segment_uids: dict[int, str] | None = None
    irodori_worker_count: int = DEFAULT_IRODORI_WORKER_COUNT
    same_speaker_pause_ms: int = DEFAULT_SAME_SPEAKER_PAUSE_MS
    paragraph_break_pause_ms: int = DEFAULT_PARAGRAPH_BREAK_PAUSE_MS
    speaker_change_pause_ms: int = DEFAULT_SPEAKER_CHANGE_PAUSE_MS

    @model_validator(mode="after")
    def require_selection_identity(self):
        if (self.segment_nos is None) != (self.segment_uids is None):
            raise ValueError("Explicit generation requires both segment_nos and segment_uids")
        return self


class GeneratePlanRequest(TtsSynthesisSettingsRequest):
    start_segment_no: int | None = None
    end_segment_no: int | None = None
    chapter_uid: str | None = None
    include_unprocessed: bool = False
    include_needs_regen: bool = False
    include_voice_changed: bool = False
    include_tts_changed: bool = False
    include_character_changed: bool = False
    include_generation_settings_changed: bool = False


def _build_generate_kwargs(payload: GenerateRequest) -> dict:
    return {
        "start_segment_no": payload.start_segment_no,
        "end_segment_no": payload.end_segment_no,
        "limit": payload.limit,
        "offset": payload.offset,
        "speakers": payload.speakers,
        "kinds": payload.kinds,
        "only_unprocessed": payload.only_unprocessed,
        "segment_nos": payload.segment_nos,
        "segment_uids": payload.segment_uids,
        "checkpoint": payload.checkpoint,
        "num_steps": payload.num_steps,
        "precision_mode": payload.precision_mode,
        "irodori_worker_count": payload.irodori_worker_count,
        "same_speaker_pause_ms": payload.same_speaker_pause_ms,
        "paragraph_break_pause_ms": payload.paragraph_break_pause_ms,
        "speaker_change_pause_ms": payload.speaker_change_pause_ms,
        "seed_base": payload.seed_base,
        "max_ref_seconds": payload.max_ref_seconds,
        "ref_normalize_db": payload.ref_normalize_db,
        "cfg_guidance_mode": payload.cfg_guidance_mode,
        "cfg_scale_speaker": payload.cfg_scale_speaker,
        "truncation_factor": payload.truncation_factor,
        "rescale_k": payload.rescale_k,
        "rescale_sigma": payload.rescale_sigma,
    }


def _resolve_generate_range(book_id: str, payload: GenerateRequest | GeneratePlanRequest) -> tuple[int | None, int | None]:
    start_segment_no, end_segment_no, _chapter = resolve_effective_segment_range(
        book_id,
        chapter_uid=payload.chapter_uid,
        start_segment_no=payload.start_segment_no,
        end_segment_no=payload.end_segment_no,
    )
    return start_segment_no, end_segment_no


@router.post("/plan")
def plan_generate_audio(book_id: str, payload: GeneratePlanRequest) -> dict:
    start_segment_no, end_segment_no = _resolve_generate_range(book_id, payload)
    result = plan_generation_selection(
        book_id,
        start_segment_no=start_segment_no,
        end_segment_no=end_segment_no,
        include_unprocessed=payload.include_unprocessed,
        include_needs_regen=payload.include_needs_regen,
        include_voice_changed=payload.include_voice_changed,
        include_tts_changed=payload.include_tts_changed,
        include_character_changed=payload.include_character_changed,
        include_generation_settings_changed=payload.include_generation_settings_changed,
        generation_settings={
            "checkpoint": payload.checkpoint,
            "num_steps": payload.num_steps,
            "precision_mode": payload.precision_mode,
            "seed_base": payload.seed_base,
            "max_ref_seconds": payload.max_ref_seconds,
            "ref_normalize_db": payload.ref_normalize_db,
            "cfg_guidance_mode": payload.cfg_guidance_mode,
            "cfg_scale_speaker": payload.cfg_scale_speaker,
            "truncation_factor": payload.truncation_factor,
            "rescale_k": payload.rescale_k,
            "rescale_sigma": payload.rescale_sigma,
        },
    )
    return result


@router.post("/stream")
def generate_audio_stream(book_id: str, payload: GenerateRequest) -> StreamingResponse:
    def event_stream() -> Iterator[str]:
        try:
            kwargs = _build_generate_kwargs(payload)
            kwargs["start_segment_no"], kwargs["end_segment_no"] = _resolve_generate_range(book_id, payload)
            yield from stream_synthesize_selection(book_id, **kwargs)
        except HTTPException as exc:
            logger.exception(
                "TTS streaming generate failed for book_id=%s segment_nos=%s detail=%r",
                book_id,
                payload.segment_nos,
                exc.detail,
            )
            yield '{"type":"error","message":"TTS generation failed"}\n'

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@router.post("/jobs/{job_id}/cancel")
def cancel_generate_audio(book_id: str, job_id: str) -> dict:
    return TTS_JOB_REGISTRY.request_cancel(book_id=book_id, job_id=job_id)


@router.get("/jobs/{job_id}")
def get_generate_audio_job(book_id: str, job_id: str) -> dict:
    manifest = get_tts_manifest(cache_dir=get_book_paths(book_id).runtime_cache_dir, job_id=job_id)
    if manifest is None or manifest.get("book_id") != book_id:
        raise UiError(404, "TTS job manifest not found", "errors.jobMissing")
    return manifest
