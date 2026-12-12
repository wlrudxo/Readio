from __future__ import annotations

import unittest

from app.services.app_config_service import normalize_app_config


class AppConfigViewerSettingsTests(unittest.TestCase):
    def test_legacy_config_defaults_toc_chapter_titles_to_visible(self) -> None:
        config = normalize_app_config(
            {"viewer_settings": {"justifyText": True}}
        )

        self.assertTrue(config["viewer_settings"]["justifyText"])
        self.assertTrue(config["viewer_settings"]["showTocChapterTitles"])

    def test_hidden_toc_chapter_titles_are_preserved(self) -> None:
        config = normalize_app_config(
            {"viewer_settings": {"showTocChapterTitles": False}}
        )

        self.assertFalse(config["viewer_settings"]["showTocChapterTitles"])

    def test_reference_window_outside_app_contract_is_rejected(self) -> None:
        for value in (0, 121, "invalid"):
            with self.subTest(value=value), self.assertRaises((TypeError, ValueError)):
                normalize_app_config({"schema_version": 2, "app_settings": {"tts": {"maxRefSeconds": value}}})


if __name__ == "__main__":
    unittest.main()
