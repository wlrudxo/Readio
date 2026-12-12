from pydantic import BaseModel

from fastapi import APIRouter

from ..services.tts_rules_service import get_combined_tts_rules, preview_tts_rules, save_combined_tts_rules
from ..services.ruby_preview_service import save_book_ruby_settings
from ..services.ruby_settings_service import load_ruby_settings

router = APIRouter(prefix="/books/{book_id}/tts-rules", tags=["tts-rules"])


class TtsRuleItemPayload(BaseModel):
    id: str | None = None
    scope: str
    mode: str
    pattern: str
    replace: str | None = None
    pause_ms: int | None = None
    enabled: bool = True


class SaveTtsRulesPayload(BaseModel):
    items: list[TtsRuleItemPayload]


class PreviewTtsRulesPayload(BaseModel):
    text: str


class RubyCorrection(BaseModel):
    base: str
    reading_raw: str
    reading: str


class RubySettingsPayload(BaseModel):
    enabled: bool = False
    corrections: list[RubyCorrection] = []


@router.get("/ruby")
def get_ruby_settings(book_id: str) -> dict:
    return load_ruby_settings(book_id)


@router.put("/ruby")
def save_ruby_settings(book_id: str, payload: RubySettingsPayload) -> dict:
    return save_book_ruby_settings(book_id, payload.model_dump())


@router.get("/combined")
def get_combined_tts_rules_route(book_id: str) -> dict:
    return get_combined_tts_rules(book_id)


@router.put("/combined")
def put_combined_tts_rules_route(book_id: str, payload: SaveTtsRulesPayload) -> dict:
    return save_combined_tts_rules(book_id, payload.model_dump())


@router.post("/preview")
def preview_tts_rules_route(book_id: str, payload: PreviewTtsRulesPayload) -> dict:
    return preview_tts_rules(book_id, payload.text)
