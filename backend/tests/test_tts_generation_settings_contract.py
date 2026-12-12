from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.routes import generate as generate_routes
from app.routes import voices as voice_routes
from app.routes import segments as segment_routes
from app.services.tts_generation_settings_service import (
    COMPARABLE_GENERATION_SETTING_FIELDS,
    DEFAULT_CHECKPOINT,
    is_generation_settings_changed,
    normalize_comparable_generation_settings,
    normalize_generation_settings_snapshot,
    normalize_max_ref_seconds,
)


class TtsGenerationSettingsContractTests(unittest.TestCase):
    def test_snapshot_defaults_include_model_precision_and_reference_window(self) -> None:
        snapshot = normalize_generation_settings_snapshot(
            {
                "num_steps": None,
                "precision_mode": None,
                "seed_base": None,
                "max_ref_seconds": None,
                "ref_normalize_db": None,
                "cfg_guidance_mode": None,
                "cfg_scale_speaker": None,
            }
        )

        self.assertEqual(DEFAULT_CHECKPOINT, "Aratako/Irodori-TTS-v5-Small-MF")
        self.assertEqual(snapshot["checkpoint"], DEFAULT_CHECKPOINT)
        self.assertEqual(snapshot["num_steps"], 4)
        self.assertEqual(snapshot["precision_mode"], "bf16")
        self.assertEqual(snapshot["seed_base"], 424242)
        self.assertEqual(snapshot["max_ref_seconds"], 120.0)
        self.assertEqual(snapshot["ref_normalize_db"], -16.0)
        self.assertIsNone(snapshot["cfg_guidance_mode"])
        self.assertIsNone(snapshot["cfg_scale_speaker"])

    def test_legacy_snapshot_without_model_identity_forces_regeneration(self) -> None:
        old_snapshot = {
            "num_steps": 20,
            "seed_base": 424242,
            "ref_normalize_db": -16.0,
            "cfg_guidance_mode": "independent",
            "cfg_scale_speaker": 5.0,
            "truncation_factor": None,
            "rescale_k": None,
            "rescale_sigma": None,
        }
        timeline_item = {"generation_settings_snapshot": old_snapshot}

        self.assertTrue(
            is_generation_settings_changed(
                timeline_item=timeline_item,
                generation_settings={"precision_mode": "bf16", "max_ref_seconds": 120.0},
            )
        )

    def test_current_snapshot_defaults_non_model_fields_without_forcing_regeneration(self) -> None:
        old_snapshot = {
            "checkpoint": DEFAULT_CHECKPOINT,
            "num_steps": 4,
            "seed_base": 424242,
            "ref_normalize_db": -16.0,
            "cfg_guidance_mode": "independent",
            "cfg_scale_speaker": 5.0,
            "truncation_factor": None,
            "rescale_k": None,
            "rescale_sigma": None,
        }
        timeline_item = {"generation_settings_snapshot": old_snapshot}

        self.assertFalse(
            is_generation_settings_changed(
                timeline_item=timeline_item,
                generation_settings={"precision_mode": "bf16", "max_ref_seconds": 120.0},
            )
        )
        self.assertTrue(
            is_generation_settings_changed(
                timeline_item=timeline_item,
                generation_settings={"precision_mode": "fp32", "max_ref_seconds": 120.0},
            )
        )
        self.assertTrue(
            is_generation_settings_changed(
                timeline_item=timeline_item,
                generation_settings={"precision_mode": "bf16", "max_ref_seconds": 12.0},
            )
        )

    def test_retired_checkpoint_keeps_generated_audio(self) -> None:
        timeline_item = {
            "generation_settings_snapshot": normalize_generation_settings_snapshot(
                {"checkpoint": "retired/checkpoint"}
            )
        }

        self.assertFalse(
            is_generation_settings_changed(
                timeline_item=timeline_item,
                generation_settings={},
            )
        )

    def test_each_comparable_field_changes_regeneration_status_but_seed_does_not(self) -> None:
        snapshot = normalize_generation_settings_snapshot({"checkpoint": "Aratako/Irodori-TTS-v5-Small"})
        timeline_item = {"generation_settings_snapshot": snapshot}
        changed_values = {
            "checkpoint": "test/other",
            "num_steps": 21,
            "precision_mode": "fp32",
            "max_ref_seconds": 12.5,
            "ref_normalize_db": -20.0,
            "cfg_guidance_mode": "alternating",
            "cfg_scale_speaker": 6.0,
            "truncation_factor": 0.8,
            "rescale_k": 1.2,
            "rescale_sigma": 2.0,
        }

        self.assertEqual(set(changed_values), set(COMPARABLE_GENERATION_SETTING_FIELDS))
        for field, value in changed_values.items():
            with self.subTest(field=field):
                self.assertTrue(
                    is_generation_settings_changed(
                        timeline_item=timeline_item,
                        generation_settings={**snapshot, field: value},
                    )
                )

        self.assertFalse(
            is_generation_settings_changed(
                timeline_item=timeline_item,
                generation_settings={**snapshot, "seed_base": 0},
            )
        )

    def test_partial_status_query_uses_canonical_defaults(self) -> None:
        query = segment_routes._build_generation_settings_query(
            num_steps=12,
            precision_mode=None,
            seed_base=None,
            max_ref_seconds=None,
            ref_normalize_db=None,
            cfg_guidance_mode=None,
            cfg_scale_speaker=None,
            truncation_factor=None,
            rescale_k=None,
            rescale_sigma=None,
        )

        self.assertEqual(query, {"num_steps": 12})
        comparable = normalize_comparable_generation_settings(query)
        self.assertEqual(comparable["num_steps"], 12)
        self.assertEqual(comparable["precision_mode"], "bf16")
        self.assertEqual(comparable["max_ref_seconds"], 120.0)

    def test_reference_window_must_be_between_one_and_120_seconds(self) -> None:
        self.assertEqual(normalize_max_ref_seconds(1), 1.0)
        self.assertEqual(normalize_max_ref_seconds(120), 120.0)
        for value in (0, 120.01, float("inf"), float("nan")):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    normalize_max_ref_seconds(value)

        for request_type in (
            generate_routes.GenerateRequest,
            generate_routes.GeneratePlanRequest,
            voice_routes.GenerateVoiceSampleRequest,
            voice_routes.GenerateVoiceTestRunRequest,
        ):
            with self.subTest(request_type=request_type.__name__):
                with self.assertRaises(ValidationError):
                    request_type(max_ref_seconds=121)

    def test_generate_plan_forwards_the_full_synthesis_settings_contract(self) -> None:
        payload = generate_routes.GeneratePlanRequest(
            num_steps=18,
            precision_mode="bf16",
            seed_base=0,
            max_ref_seconds=12.5,
            ref_normalize_db=0.0,
            cfg_guidance_mode="alternating",
            cfg_scale_speaker=6.0,
            truncation_factor=0.9,
            rescale_k=1.5,
            rescale_sigma=2.5,
        )
        with (
            patch.object(generate_routes, "_resolve_generate_range", return_value=(1, 2)),
            patch.object(generate_routes, "plan_generation_selection", return_value={}) as plan,
        ):
            generate_routes.plan_generate_audio("book", payload)

        settings = plan.call_args.kwargs["generation_settings"]
        self.assertEqual(settings["precision_mode"], "bf16")
        self.assertEqual(settings["seed_base"], 0)
        self.assertEqual(settings["max_ref_seconds"], 12.5)
        self.assertEqual(settings["ref_normalize_db"], 0.0)
        self.assertEqual(
            normalize_comparable_generation_settings(settings),
            normalize_comparable_generation_settings(payload.model_dump()),
        )

    def test_status_index_and_detail_forward_the_same_full_settings(self) -> None:
        query = {
            "num_steps": 18,
            "precision_mode": "fp32",
            "seed_base": 0,
            "max_ref_seconds": 12.5,
            "ref_normalize_db": 0.0,
            "cfg_guidance_mode": "alternating",
            "cfg_scale_speaker": 6.0,
            "truncation_factor": 0.9,
            "rescale_k": 1.5,
            "rescale_sigma": 2.5,
        }
        with patch.object(segment_routes, "get_segments_status_index", return_value=[]) as status_index:
            segment_routes.get_segments_status_index_route("book", **query)
        with patch.object(segment_routes, "get_segment_view", return_value={}) as segment_detail:
            segment_routes.get_segment_view_route("book", 7, **query)

        self.assertEqual(status_index.call_args.kwargs["generation_settings"], query)
        self.assertEqual(segment_detail.call_args.kwargs["generation_settings"], query)

        selected_item = {"segment_no": 7}
        with patch.object(
            segment_routes,
            "get_segments_status_index_with_detail",
            return_value=([{"segment_no": 7, "chapter_uid": "ch"}], selected_item),
        ) as combined_status:
            payload = segment_routes.get_segments_status_index_route(
                "book",
                selected_segment_no=7,
                **query,
            )

        self.assertEqual(payload["selected_item"], selected_item)
        self.assertEqual(combined_status.call_args.args, ("book", 7))
        self.assertEqual(combined_status.call_args.kwargs["generation_settings"], query)

        with (
            patch.object(
                segment_routes,
                "get_segments_status_index_with_detail",
                return_value=([], None),
            ),
            self.assertRaises(HTTPException) as raised,
        ):
            segment_routes.get_segments_status_index_route(
                "book",
                selected_segment_no=7,
                **query,
            )
        self.assertEqual(raised.exception.status_code, 404)


def test_novel_brackets_remain_literal_after_v5_nfkc():
    import unicodedata
    from backend.scripts.irodori_text import literal_transcript

    text = "[息]声＜soft＞続き</soft>［終］﹤< [ ①"
    serialized = literal_transcript(text)
    assert serialized == "【息】声〈soft〉続き〈/soft〉【終】〈〈 【 ①"
    assert not set("[]<>").intersection(unicodedata.normalize("NFKC", serialized))


if __name__ == "__main__":
    unittest.main()
