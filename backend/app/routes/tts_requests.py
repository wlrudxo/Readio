from typing import Literal

from pydantic import BaseModel, Field, model_validator

from ..services.tts_model_service import resolve_num_steps

from ..services.tts_generation_settings_service import (
    DEFAULT_CFG_GUIDANCE_MODE,
    DEFAULT_CHECKPOINT,
    DEFAULT_CFG_SCALE_SPEAKER,
    DEFAULT_MAX_REF_SECONDS,
    DEFAULT_PRECISION_MODE,
    DEFAULT_REF_NORMALIZE_DB,
    DEFAULT_SEED_BASE,
)


class TtsSynthesisSettingsRequest(BaseModel):
    checkpoint: str = DEFAULT_CHECKPOINT
    num_steps: int | None = Field(None, ge=1, le=100)
    precision_mode: Literal["bf16"] = DEFAULT_PRECISION_MODE
    seed_base: int = DEFAULT_SEED_BASE
    max_ref_seconds: float = Field(DEFAULT_MAX_REF_SECONDS, ge=1.0, le=120.0)
    ref_normalize_db: float = DEFAULT_REF_NORMALIZE_DB
    cfg_guidance_mode: Literal["independent", "alternating"] = DEFAULT_CFG_GUIDANCE_MODE
    cfg_scale_speaker: float = DEFAULT_CFG_SCALE_SPEAKER
    truncation_factor: float | None = None
    rescale_k: float | None = None
    rescale_sigma: float | None = None

    @model_validator(mode="after")
    def resolve_model_defaults(self):
        self.num_steps = resolve_num_steps(self.checkpoint, self.num_steps)
        return self
