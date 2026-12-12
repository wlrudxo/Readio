from typing import Literal

from pydantic import BaseModel

from fastapi import APIRouter

from ..services.bookmark_service import add_bookmark, delete_mark, get_marks, save_scrap, update_scrap

router = APIRouter(prefix="/books/{book_id}", tags=["bookmarks"])

ScrapCategory = Literal["UNKNOWN", "AUDIO_ISSUE"]


class BookmarkPayload(BaseModel):
    segment_uid: str
    text: str
    offset_ms: int = 0


class ScrapPayload(BaseModel):
    segment_uid: str
    text: str | None = None
    category: ScrapCategory = "UNKNOWN"
    note: str = ""


class ScrapEditPayload(BaseModel):
    category: ScrapCategory
    note: str


@router.get("/bookmarks")
def get_bookmarks_route(book_id: str) -> dict:
    return {"book_id": book_id, **get_marks(book_id, "bookmark")}


@router.post("/bookmarks")
def post_bookmark_route(book_id: str, payload: BookmarkPayload) -> dict:
    return {"book_id": book_id, **add_bookmark(book_id, payload.model_dump())}


@router.delete("/bookmarks/{bookmark_id}")
def delete_bookmark_route(book_id: str, bookmark_id: str) -> dict:
    return {"book_id": book_id, **delete_mark(book_id, "bookmark", bookmark_id)}


@router.get("/scraps")
def get_scraps_route(book_id: str) -> dict:
    return {"book_id": book_id, **get_marks(book_id, "scrap")}


@router.post("/scraps")
def post_scrap_route(book_id: str, payload: ScrapPayload) -> dict:
    return {"book_id": book_id, **save_scrap(book_id, payload.model_dump(exclude_unset=True))}


@router.patch("/scraps/{scrap_id}")
def patch_scrap_route(book_id: str, scrap_id: str, payload: ScrapEditPayload) -> dict:
    return {"book_id": book_id, **update_scrap(book_id, scrap_id, payload.category, payload.note)}


@router.delete("/scraps/{scrap_id}")
def delete_scrap_route(book_id: str, scrap_id: str) -> dict:
    return {"book_id": book_id, **delete_mark(book_id, "scrap", scrap_id)}
