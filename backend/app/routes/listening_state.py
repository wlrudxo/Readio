from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel

from ..services import listening_library_service as library
from ..services.listening_sync_service import choose_position, sync_state

router = APIRouter(tags=["listening-state"])


class StateUpdate(BaseModel):
    value: dict[str, Any]
    updated_at: str
    if_absent: bool = False
    deleted: bool = False


@router.get("/books/{book_id}/listening-state")
def get_state(book_id: str) -> dict:
    return {"records": library.book_state(book_id)}


@router.put("/books/{book_id}/listening-state/{kind}/{record_id}")
def save_state(book_id: str, kind: Literal["reading", "playback", "settings"], record_id: str, payload: StateUpdate) -> dict:
    record = library.put_record(library.state_book_id(book_id), kind, record_id, payload.value,
                                updated_at=payload.updated_at, if_absent=payload.if_absent, deleted=payload.deleted)
    return {"record": record}


@router.post("/listening/sync")
def sync() -> dict:
    return sync_state()


class PositionChoice(BaseModel):
    book_id: str
    keep: Literal["current", "cloud"]
    value: dict[str, Any]
    updated_at: str
    kind: Literal["playback", "reading"] = "playback"


@router.post("/listening/position-choice")
def position_choice(payload: PositionChoice) -> dict:
    result = choose_position(payload.book_id, payload.keep, payload.value, payload.updated_at, payload.kind)
    if result["status"] == "synced":
        result["records"] = library.book_state(payload.book_id)
    return result
