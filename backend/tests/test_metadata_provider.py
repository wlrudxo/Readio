from __future__ import annotations

import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from app.services import metadata_fields as fields
from app.services import metadata_provider_service as metadata
from app.services.metadata_provider_service import MetadataSeed


class MetadataProviderTests(unittest.TestCase):
    def test_isbn_requires_valid_check_digit(self) -> None:
        self.assertEqual(metadata.normalize_isbn("978-4-8156-0377-9"), "9784815603779")
        self.assertIsNone(metadata.normalize_isbn("9784815603770"))
        self.assertEqual(metadata.normalize_isbn("4-7973-8435-X"), None)
        self.assertEqual(metadata.normalize_isbn("4797384352"), "9784797384352")

    def test_japanese_opf_isbn_must_use_japan_group(self) -> None:
        self.assertIsNone(metadata._opf_isbn(["9783470971995"], language="ja", title="変態王子と笑わない猫。2"))
        self.assertEqual(metadata._opf_isbn(["9784896378122"], language="ja", title="田中"), "9784896378122")

    def test_title_volume_ignores_label_tags(self) -> None:
        self.assertEqual(fields.title_volume("魔女の旅々１７ (GAノベル)"), 17)
        self.assertEqual(fields.title_volume("ようこそ実力至上主義の教室へ 4 <ようこそ実力至上主義の教室へ> (MF文庫J)"), 4)
        self.assertIsNone(fields.title_volume("少女を殺す100の方法"))
        self.assertEqual(fields.base_title("魔女の旅々１７ (GAノベル)"), "魔女の旅々")
        self.assertEqual(fields.search_title("兇人邸の殺人 〈屍人荘の殺人〉シリーズ"), "兇人邸の殺人")
        self.assertEqual(fields.search_title("［映］アムリタ 新装版 【新装版】[映]アムリタ"), "アムリタ")
        self.assertEqual(fields.search_title("86─エイティシックス─"), "86─エイティシックス─")

    def test_candidate_becomes_eligible_on_publication_day(self) -> None:
        seed = MetadataSeed(title="Example")
        candidate = {"title": seed.title, "published": "2026-11-11"}
        with patch.object(metadata, "date", wraps=date) as clock:
            clock.today.return_value = date(2026, 11, 10)
            self.assertEqual(metadata._reject_reason(candidate, seed), "future")
            clock.today.return_value = date(2026, 11, 11)
            self.assertIsNone(metadata._reject_reason(candidate, seed))

    def test_volume_mismatch_is_rejected(self) -> None:
        seed = MetadataSeed(title="魔女の旅々１２")
        self.assertEqual(metadata._reject_reason({"title": "魔女の旅々", "volume": "11"}, seed), "volume_mismatch")
        self.assertEqual(metadata._reject_reason({"title": "魔女の旅々"}, seed), "volume_unknown")
        self.assertIsNone(metadata._reject_reason({"title": "魔女の旅々", "volume": "12"}, seed))
        self.assertIsNone(metadata._reject_reason({"title": "魔女の旅々"}, MetadataSeed(title="魔女の旅々")))
        # Label numbers are not volumes; the candidate title decides instead.
        self.assertIsNone(metadata._reject_reason({"title": "変態王子と笑わない猫。", "volume": "さ-08-01"}, MetadataSeed(title="変態王子と笑わない猫。01")))
        self.assertEqual(metadata._candidate_volume({"title": "1Q84", "volume": "BOOK2"}), 2)

    def test_title_match_ignores_ruby_and_subtitle_separators(self) -> None:
        self.assertEqual(fields.normalized_title("冴えない彼女(ヒロイン)の育てかた"), fields.normalized_title("冴えない彼女の育てかた"))
        self.assertEqual(
            fields.normalized_title("田中 : 年齢イコール彼女いない歴の魔法使い 12"),
            fields.normalized_title("田中～年齢イコール彼女いない歴の魔法使い～ 12"),
        )

    def test_catalog_title_without_volume_keeps_epub_title(self) -> None:
        seed = MetadataSeed(title="魔女の旅々１２", author="白石定規")
        lookup = {
            "auto_applied": True,
            "selected": {"title": "魔女の旅々", "author": "白石定規", "volume": "し-12-3", "isbn": "9784815603779"},
        }
        payload = metadata._metadata_payload(seed, lookup)
        self.assertEqual(payload["title"], "魔女の旅々１２")
        self.assertEqual(payload["volume"], "12")

    def test_failed_lookup_does_not_overwrite_metadata(self) -> None:
        epub = MagicMock()
        epub.exists.return_value = True
        failed = {**metadata._offline_lookup(MetadataSeed(title="t")), "errors": ["ndl: HTTP Error 429"]}
        with (
            patch.object(metadata.project_service, "load_book", return_value={"id": "b", "title": "t"}),
            patch.object(metadata.project_service, "get_book_paths", return_value=MagicMock(epub=epub)),
            patch.object(metadata, "_read_seed", return_value=MetadataSeed(title="t")),
            patch.object(metadata, "_lookup_metadata", return_value=failed),
            patch.object(metadata.project_service, "update_book_metadata") as update,
        ):
            with self.assertRaises(HTTPException) as raised:
                metadata.regenerate_book_metadata("b")
        self.assertEqual(raised.exception.status_code, 503)
        update.assert_not_called()

    def test_author_and_date_cleanup(self) -> None:
        self.assertEqual(fields.clean_author("白石定規／著 あずーる／イラスト"), "白石定規")
        self.assertEqual(fields.clean_author("西村 京太郎 1930-2022"), "西村 京太郎")
        self.assertEqual(fields.clean_text("﻿謎解きはディナーのあとで"), "謎解きはディナーのあとで")
        self.assertEqual(fields.normalize_date("2016-01-24T16:00:00+00:00"), "2016-01-24")
        self.assertIsNone(fields.normalize_date("0101-01-01T00:00:00+00:00"))


if __name__ == "__main__":
    unittest.main()
