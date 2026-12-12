from pydantic import BaseModel

from fastapi import APIRouter

from ..services.character_cast_service import get_character_cast, save_character_cast

router = APIRouter(prefix="/books/{book_id}/character-cast", tags=["character-cast"])


class CharacterCastItemPayload(BaseModel):
    speaker_key: str
    name: str | None = None
    ref_audio: str | None = None


class CharacterCastPayload(BaseModel):
    book_title: str | None = None
    items: list[CharacterCastItemPayload] = []


@router.get("")
def get_character_cast_route(book_id: str) -> dict:
    return {"book_id": book_id, **get_character_cast(book_id)}


@router.put("")
def put_character_cast_route(book_id: str, payload: CharacterCastPayload) -> dict:
    saved = save_character_cast(book_id, payload.model_dump())
    return {"book_id": book_id, **saved}
