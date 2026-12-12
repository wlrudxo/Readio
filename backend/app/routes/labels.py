from pydantic import BaseModel

from fastapi import APIRouter

from ..services.label_service import (
    apply_speaker_labels,
    read_speaker_labels,
)

router = APIRouter(prefix="/books/{book_id}/speaker-labels", tags=["labels"])


class SpeakerLabelItem(BaseModel):
    segment_no: int
    speaker: str


@router.get("")
def get_speaker_labels(book_id: str) -> dict:
    return {"book_id": book_id, "items": read_speaker_labels(book_id)}


@router.post("/apply-range")
def post_apply_label_range(book_id: str, payload: list[SpeakerLabelItem]) -> dict:
    updated_items = [item.model_dump() for item in payload]
    saved = apply_speaker_labels(
        book_id,
        updated_items,
    )
    saved_by_segment_no = {item["segment_no"]: item for item in saved}
    return {
        "book_id": book_id,
        "items": saved,
        "updated_items": [
            saved_by_segment_no[item["segment_no"]]
            for item in updated_items
            if item["segment_no"] in saved_by_segment_no
        ],
        "updated_count": len(updated_items),
    }
