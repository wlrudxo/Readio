from typing import Annotated

from fastapi import APIRouter, Query

from ..ui_error import UiError
from ..services.segment_service import get_segments as load_segments
from ..services.segment_service import get_segment_view
from ..services.segment_service import summarize_generated_audio
from ..services.segment_service import get_segments_with_status
from ..services.segment_service import get_segments_status_index
from ..services.segment_service import get_segments_status_index_with_detail
from ..services.chapter_range_service import build_chapter_segment_ranges
from ..services.timeline_service import get_timeline
from ..services.listening_library_service import is_package_entry
from ..services.library_read_service import get_package_segments

router = APIRouter(prefix="/books/{book_id}/segments", tags=["segments"])


def _build_generation_settings_query(
    *,
    checkpoint: str | None = None,
    num_steps: int | None,
    precision_mode: str | None,
    seed_base: int | None,
    max_ref_seconds: float | None,
    ref_normalize_db: float | None,
    cfg_guidance_mode: str | None,
    cfg_scale_speaker: float | None,
    truncation_factor: float | None,
    rescale_k: float | None,
    rescale_sigma: float | None,
) -> dict[str, int | float | str] | None:
    raw = {
        "checkpoint": checkpoint,
        "num_steps": num_steps,
        "precision_mode": precision_mode,
        "seed_base": seed_base,
        "max_ref_seconds": max_ref_seconds,
        "ref_normalize_db": ref_normalize_db,
        "cfg_guidance_mode": cfg_guidance_mode,
        "cfg_scale_speaker": cfg_scale_speaker,
        "truncation_factor": truncation_factor,
        "rescale_k": rescale_k,
        "rescale_sigma": rescale_sigma,
    }
    provided = {key: value for key, value in raw.items() if value is not None}
    return provided or None


@router.get("")
def get_segments(
    book_id: str,
    with_status: bool = False,
    start_segment_no: int | None = None,
    end_segment_no: int | None = None,
    limit: int | None = None,
    offset: int = 0,
    path: str | None = None,
    speakers: str | None = None,
    kinds: str | None = None,
    only_unprocessed: bool = False,
) -> dict:
    if is_package_entry(book_id):
        items = get_package_segments(book_id)
        items = [item for item in items if (start_segment_no is None or item["segment_no"] >= start_segment_no)
                 and (end_segment_no is None or item["segment_no"] <= end_segment_no)
                 and (path is None or item["path"] == path)]
        return {"book_id": book_id, "items": items[offset:offset + limit if limit is not None else None]}
    if with_status:
        timeline = get_timeline(book_id)
        return {
            "book_id": book_id,
            "items": get_segments_with_status(
                book_id,
                start_segment_no=start_segment_no,
                end_segment_no=end_segment_no,
                limit=limit,
                offset=offset,
                path=path,
                speakers=speakers,
                kinds=kinds,
                only_unprocessed=only_unprocessed,
            ),
            "timeline_diagnostics": {
                "unresolved_count": timeline.get("unresolved_count", 0),
                "unresolved_items": timeline.get("unresolved_items", []),
            },
        }
    return {"book_id": book_id, "items": load_segments(book_id)}


@router.get("/status-index")
def get_segments_status_index_route(
    book_id: str,
    checkpoint: str | None = None,
    num_steps: int | None = None,
    precision_mode: str | None = None,
    seed_base: int | None = None,
    max_ref_seconds: Annotated[float | None, Query(ge=1.0, le=120.0)] = None,
    ref_normalize_db: float | None = None,
    cfg_guidance_mode: str | None = None,
    cfg_scale_speaker: float | None = None,
    truncation_factor: float | None = None,
    rescale_k: float | None = None,
    rescale_sigma: float | None = None,
    selected_segment_no: Annotated[int | None, Query(ge=1)] = None,
) -> dict:
    if is_package_entry(book_id):
        items = get_package_segments(book_id)
        result = {"book_id": book_id, "items": items, "chapter_ranges": build_chapter_segment_ranges(items),
                  "audio_summary": summarize_generated_audio(items)}
        if selected_segment_no is not None:
            result["selected_item"] = next((item for item in items if item["segment_no"] == selected_segment_no), None)
        return result
    generation_settings = _build_generation_settings_query(
        checkpoint=checkpoint,
        num_steps=num_steps,
        precision_mode=precision_mode,
        seed_base=seed_base,
        max_ref_seconds=max_ref_seconds,
        ref_normalize_db=ref_normalize_db,
        cfg_guidance_mode=cfg_guidance_mode,
        cfg_scale_speaker=cfg_scale_speaker,
        truncation_factor=truncation_factor,
        rescale_k=rescale_k,
        rescale_sigma=rescale_sigma,
    )
    # Chapter ranges and the audio summary ride along so the viewer never rebuilds the index for them.
    selected_item = None
    if selected_segment_no is not None:
        items, selected_item = get_segments_status_index_with_detail(
            book_id,
            selected_segment_no,
            generation_settings=generation_settings,
        )
        if selected_item is None:
            raise UiError(404, f"Segment {selected_segment_no} not found", "errors.segmentMissing", selected_segment_no)
    else:
        items = get_segments_status_index(book_id, generation_settings=generation_settings)
    return {
        "book_id": book_id,
        "items": items,
        "chapter_ranges": build_chapter_segment_ranges(items),
        "audio_summary": summarize_generated_audio(items),
        **({"selected_item": selected_item} if selected_item is not None else {}),
    }


@router.get("/{segment_no}")
def get_segment_view_route(
    book_id: str,
    segment_no: int,
    checkpoint: str | None = None,
    num_steps: int | None = None,
    precision_mode: str | None = None,
    seed_base: int | None = None,
    max_ref_seconds: Annotated[float | None, Query(ge=1.0, le=120.0)] = None,
    ref_normalize_db: float | None = None,
    cfg_guidance_mode: str | None = None,
    cfg_scale_speaker: float | None = None,
    truncation_factor: float | None = None,
    rescale_k: float | None = None,
    rescale_sigma: float | None = None,
) -> dict:
    if is_package_entry(book_id):
        return {"book_id": book_id, "item": next((item for item in get_package_segments(book_id) if item["segment_no"] == segment_no), None)}
    generation_settings = _build_generation_settings_query(
        checkpoint=checkpoint,
        num_steps=num_steps,
        precision_mode=precision_mode,
        seed_base=seed_base,
        max_ref_seconds=max_ref_seconds,
        ref_normalize_db=ref_normalize_db,
        cfg_guidance_mode=cfg_guidance_mode,
        cfg_scale_speaker=cfg_scale_speaker,
        truncation_factor=truncation_factor,
        rescale_k=rescale_k,
        rescale_sigma=rescale_sigma,
    )
    item = get_segment_view(book_id, segment_no, generation_settings=generation_settings)
    return {
        "book_id": book_id,
        "item": item,
    }
