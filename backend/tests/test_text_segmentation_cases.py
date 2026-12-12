from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any

from app.services.text_segmentation_service import split_sentences


CASES_PATH = Path(__file__).resolve().parent / "fixtures" / "text_segmentation_cases.json"


def load_cases() -> list[dict[str, Any]]:
    payload = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"cases file must contain a list: {CASES_PATH}")
    return [item for item in payload if isinstance(item, dict)]


class TextSegmentationGoldenCasesTests(unittest.TestCase):
    def test_fixture_cases_match_expected_segments(self) -> None:
        for case in load_cases():
            case_id = str(case.get("id") or "<unnamed>")
            expected = case.get("expected")
            if not isinstance(expected, list) or not all(isinstance(item, str) for item in expected):
                raise ValueError(f"case {case_id} must define expected as a list of strings")

            with self.subTest(case_id=case_id):
                actual = [str(item.get("text") or "") for item in split_sentences(
                    str(case.get("input") or ""), split_double_quotes=bool(case.get("split_double_quotes")),
                )]
                self.assertEqual(actual, expected)

    def test_hard_cap_splits_text_without_punctuation(self) -> None:
        text = "あ" * 125

        actual = [str(item.get("text") or "") for item in split_sentences(text)]

        self.assertEqual([len(item) for item in actual], [120, 5])
        self.assertEqual("".join(actual), text)

    def test_nested_quote_dialogue_respects_120_char_hard_cap(self) -> None:
        text = f"「{'あ' * 60}。『強調』{'い' * 70}」"

        actual = [str(item.get("text") or "") for item in split_sentences(text)]

        self.assertGreater(len(actual), 1)
        self.assertLessEqual(max(map(len, actual)), 120)
        self.assertEqual("".join(actual), text)


if __name__ == "__main__":
    unittest.main()
