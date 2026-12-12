from __future__ import annotations

import unittest
from unittest.mock import patch

from app.routes import segments as segment_routes
from app.services import segment_service


class GeneratedAudioSummaryTests(unittest.TestCase):
    def test_summary_counts_only_current_segment_audio_files(self) -> None:
        summary = segment_service.summarize_generated_audio(
            [
                {"has_segment_audio": True, "duration_ms": 1_500},
                {"has_segment_audio": True, "duration_ms": "2500", "stale": True},
                {"has_segment_audio": False, "duration_ms": 9_000},
                {"has_segment_audio": True, "duration_ms": None},
                {"has_segment_audio": True, "duration_ms": -100},
            ]
        )

        self.assertEqual(
            summary,
            {
                "generated_audio_count": 4,
                "duration_missing_count": 2,
                "total_duration_ms": 4_000,
            },
        )

    def test_status_index_bundles_chapter_ranges_and_summary_from_the_same_items(self) -> None:
        items = [
            {"segment_no": 1, "chapter_uid": "ch-a", "has_segment_audio": True, "duration_ms": 1_000},
            {"segment_no": 2, "chapter_uid": "ch-a"},
            {"segment_no": 3, "chapter_uid": "ch-b", "has_segment_audio": True, "duration_ms": 2_000},
        ]
        with patch.object(segment_routes, "get_segments_status_index", return_value=items):
            payload = segment_routes.get_segments_status_index_route("book")

        self.assertEqual(payload["items"], items)
        self.assertEqual(payload["audio_summary"], {
            "generated_audio_count": 2,
            "duration_missing_count": 0,
            "total_duration_ms": 3_000,
        })
        self.assertEqual(
            [(chapter["chapter_uid"], chapter["generated_audio_count"], chapter["missing_audio_count"])
             for chapter in payload["chapter_ranges"]],
            [("ch-a", 1, 1), ("ch-b", 1, 0)],
        )


if __name__ == "__main__":
    unittest.main()
