from __future__ import annotations

import unittest
from unittest.mock import patch

from app.services import chapter_range_service


class ChapterRangeContractTests(unittest.TestCase):
    def test_missing_uid_is_not_reconstructed_from_index(self) -> None:
        with patch.object(chapter_range_service, "get_segments_status_index", return_value=[
            {"segment_no": 1, "chapter_index": 1},
            {"segment_no": 2, "chapter_uid": "ch_0001", "chapter_index": 1},
        ]):
            with self.assertRaisesRegex(ValueError, "Missing chapter_uid"):
                chapter_range_service.get_chapter_segment_ranges("book")



if __name__ == "__main__":
    unittest.main()
