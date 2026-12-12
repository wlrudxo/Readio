from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.services import label_service


def _segments(count: int) -> list[dict]:
    return [
        {
            "segment_no": segment_no,
            "segment_uid": f"seg-{segment_no}",
            "content_kind": "text",
            "text": f"text {segment_no}",
            "text_kind": "body",
            "chapter_title": "Chapter One",
            "chapter_uid": "ch1",
            "source": {"path": "chapter.xhtml", "block_index": segment_no},
        }
        for segment_no in range(1, count + 1)
    ]


def _cast(*speaker_keys: str) -> dict:
    return {
        "book_title": "Book",
        "items": [
            {"speaker_key": speaker_key, "name": speaker_key, "ref_audio": None}
            for speaker_key in speaker_keys
        ],
    }


class LabelingWorkflowContractTests(unittest.TestCase):
    def test_quote_continuations_point_to_their_opener(self) -> None:
        segments = [
            {"segment_no": 1, "text": "「一つ目。", "chapter_uid": "A"},
            {"segment_no": 2, "text": "続き」", "chapter_uid": "A"},
            {"segment_no": 3, "text": "地の文。", "chapter_uid": "A"},
            # Every paragraph of a long speech reopens without closing the previous one.
            {"segment_no": 4, "text": "「段落一。", "chapter_uid": "A"},
            {"segment_no": 5, "text": "「段落二。", "chapter_uid": "A"},
            {"segment_no": 6, "text": "『引用』", "chapter_uid": "A"},
            {"segment_no": 7, "text": "終わり」", "chapter_uid": "A"},
            {"segment_no": 8, "text": "新しい章。", "chapter_uid": "B"},
        ]
        self.assertEqual(label_service.quote_openers(segments), {2: 1, 6: 5, 7: 5})

    def test_double_and_angle_quote_lines_continue_until_their_close(self) -> None:
        segments = [
            {"segment_no": 1, "text": "『電話の声。", "chapter_uid": "A"},
            {"segment_no": 2, "text": "続きで「ボク」と言う。", "chapter_uid": "A"},
            {"segment_no": 3, "text": "終わり』", "chapter_uid": "A"},
            {"segment_no": 4, "text": "『題名』という本を読んだ。", "chapter_uid": "A"},
            {"segment_no": 5, "text": "地の文。", "chapter_uid": "A"},
            {"segment_no": 6, "text": "〈放送です。", "chapter_uid": "A"},
            {"segment_no": 7, "text": "以上〉", "chapter_uid": "A"},
            {"segment_no": 8, "text": "地の文。", "chapter_uid": "A"},
        ]
        self.assertEqual(label_service.quote_openers(segments), {2: 1, 3: 1, 7: 6})

    def test_continuations_inherit_the_listed_opener_speaker(self) -> None:
        segments = [{"segment_no": 1, "text": "「一。", "chapter_uid": "A"},
                    {"segment_no": 2, "text": "二。", "chapter_uid": "A"},
                    {"segment_no": 3, "text": "三。", "chapter_uid": "A"},
                    {"segment_no": 4, "text": "四」", "chapter_uid": "A"},
                    {"segment_no": 5, "text": "地の文。", "chapter_uid": "A"}]
        with (
            patch.object(label_service, "_get_labeling_segments", return_value=segments),
            patch.object(label_service, "read_speaker_labels", return_value=[{"segment_no": 3, "speaker": "narrator"}]),
        ):
            inherited = label_service.inherit_quote_speakers(
                "book", [{"segment_no": 1, "speaker": "speaker_a"}, {"segment_no": 2, "speaker": "ajisai"}],
                start_segment_no=1, end_segment_no=5)
        # 2 is listed, 3 is already labeled: only 4 inherits.
        self.assertEqual(inherited, [{"segment_no": 4, "speaker": "speaker_a"}])

    def test_label_spec_accepts_semicolons_and_skips_scene_breaks_in_ranges(self) -> None:
        items = label_service.parse_label_spec("speaker_a 1-5; narrator 7 # a; comment 9", text_segment_nos={1, 2, 4, 5, 7})
        self.assertEqual([(item["segment_no"], item["speaker"]) for item in items],
                         [(1, "speaker_a"), (2, "speaker_a"), (4, "speaker_a"), (5, "speaker_a"), (7, "narrator")])
        # A single non-text number is kept so validation rejects it.
        self.assertEqual(label_service.parse_label_spec("speaker_a 3", text_segment_nos={1})[0]["segment_no"], 3)

    def test_mixed_hint_flags_speech_with_narration_but_not_term_quotes(self) -> None:
        mixed = label_service.looks_mixed
        self.assertTrue(mixed("「行こう。」と彼は言った。", continues=False))
        self.assertTrue(mixed("彼は「もう帰ろう！」と叫んで走り出した。", continues=False))
        self.assertTrue(mixed("だから行くんだ」と彼は言った。", continues=True))
        self.assertFalse(mixed("「ボク」という一人称は珍しい。", continues=False))
        self.assertFalse(mixed("「行こう。」", continues=False))
        self.assertFalse(mixed("「はい」「いいえ」", continues=False))
        self.assertFalse(mixed("まだ続く。", continues=True))
        self.assertTrue(mixed("新妻は声を落とし、『すまんな、雨季田』", continues=False))
        self.assertTrue(mixed("『もう遅い。』と信号は言った。", continues=False))
        self.assertFalse(mixed("彼は『罪と罰』を読んでいた。", continues=False))

    def test_label_spec_round_trips_sparse_ranges(self) -> None:
        items = label_service.parse_label_spec("# comment\nspeaker_a 3 5-7  # trailing\n\nnarrator 4\n")
        self.assertEqual([(item["segment_no"], item["speaker"]) for item in items],
                         [(3, "speaker_a"), (5, "speaker_a"), (6, "speaker_a"), (7, "speaker_a"), (4, "narrator")])
        self.assertEqual(label_service.format_label_spec(items), "speaker_a 3 5-7\nnarrator 4\n")
        with self.assertRaises(HTTPException):
            label_service.parse_label_spec("speaker_a 7-5")

    def test_default_speaker_fills_only_unlisted_unlabeled_segments(self) -> None:
        with (
            patch.object(label_service, "_get_labeling_segments", return_value=_segments(6)),
            patch.object(label_service, "read_speaker_labels", return_value=[{"segment_no": 2, "speaker": "speaker_a"}]),
        ):
            items = label_service.fill_default_speaker(
                "book", [{"segment_no": 3, "speaker": "speaker_a"}], speaker="narrator",
                start_segment_no=1, end_segment_no=5,
            )
        self.assertEqual([(item["segment_no"], item["speaker"]) for item in items],
                         [(1, "narrator"), (3, "speaker_a"), (4, "narrator"), (5, "narrator")])

    def test_quote_mismatch_is_reported_against_existing_labels(self) -> None:
        segments = [{"segment_no": 1, "text": "「始まり。", "chapter_uid": "A"},
                    {"segment_no": 2, "text": "続き」", "chapter_uid": "A"}]
        with (
            patch.object(label_service, "_get_labeling_segments", return_value=segments),
            patch.object(label_service, "read_speaker_labels", return_value=[{"segment_no": 1, "speaker": "speaker_a"}]),
        ):
            mismatches = label_service.find_quote_mismatches("book", [{"segment_no": 2, "speaker": "narrator"}])
            self.assertEqual(label_service.find_quote_mismatches("book", [{"segment_no": 2, "speaker": "speaker_a"}]), [])
        self.assertEqual(mismatches, [{"segment_no": 2, "speaker": "narrator",
                                       "opener_segment_no": 1, "opener_speaker": "speaker_a"}])

    def test_next_read_range_stays_in_chapter_and_closes_open_quotes(self) -> None:
        segments = _segments(10)
        segments[2]["text"] = "「開く。"
        segments[3]["text"] = "続く。"
        segments[4]["text"] = "閉じる」"
        for item in segments[7:]:
            item["chapter_uid"] = "ch2"
        with (
            patch.object(label_service, "_get_labeling_segments", return_value=segments),
            patch.object(label_service, "read_speaker_labels", return_value=[{"segment_no": 1, "speaker": "narrator"}]),
        ):
            self.assertEqual(label_service.resolve_next_read_range("book", count=3), (2, 5))
            self.assertEqual(label_service.resolve_next_read_range("book", count=50), (2, 7))
            self.assertEqual(label_service.resolve_next_read_range("book", count=50, stay_in_chapter=False), (2, 10))
            self.assertEqual(label_service.resolve_next_read_range(
                "book", count=None, start_segment_no=2, end_segment_no=9, stay_in_chapter=False), (2, 9))

    def test_same_title_does_not_extend_a_quote_into_the_next_chapter(self) -> None:
        segments = _segments(2)
        segments[0]["text"] = "「今日は"
        segments[1].update(text="明日です。", chapter_uid="ch2")
        with (
            patch.object(label_service, "_get_labeling_segments", return_value=segments),
            patch.object(label_service, "read_speaker_labels", return_value=[]),
        ):
            self.assertEqual(label_service.resolve_next_read_range("book", count=1), (1, 1))
            self.assertEqual(label_service.resolve_next_read_range("book", count=2, stay_in_chapter=False), (1, 2))
            self.assertEqual(label_service.inherit_quote_speakers("book", [{"segment_no": 1, "speaker": "a"}]), [])
            segments[1]["text"] = "文「後"
            segments.append({"chapter_uid": "ch2", "text": "続き」", "segment_no": 3})
            self.assertNotIn(3, label_service.quote_openers(segments))

    def test_removed_cast_key_blocks_completion_without_erasing_labels(self) -> None:
        labels = [{"segment_no": 1, "speaker": "hero"}]
        progress = label_service._build_label_progress_from_state
        cast = _cast("narrator", "extra_female", "extra_male")
        result = progress(_segments(1), labels, cast)
        self.assertFalse(result["complete"])
        self.assertEqual(result["missing_count"], 0)
        self.assertEqual(result["missing_cast_keys"], ["hero"])
        self.assertIn("hero", result["contract_warnings"][0])
        cast["items"].append({"speaker_key": "hero"})
        self.assertTrue(progress(_segments(1), labels, cast)["complete"])

    def test_progress_is_derived_from_labels_and_reports_contract_drift(self) -> None:
        segments = _segments(3)
        labels = [
            {"segment_no": 1, "speaker": "narrator"},
            {"segment_no": 99, "speaker": "narrator"},
        ]

        with (
            patch.object(label_service, "_get_labeling_segments", return_value=segments),
            patch.object(label_service, "read_speaker_labels", return_value=labels),
            patch.object(label_service, "get_character_cast", return_value=_cast("narrator")),
            patch.object(
                label_service,
                "get_ai_context",
                return_value="Labeled through segment_no 50. Segment 51 onward is unlabeled.",
            ),
        ):
            progress = label_service.build_label_progress("book")

        self.assertEqual(progress["labeled_count"], 1)
        self.assertEqual(progress["missing_count"], 2)
        self.assertEqual(progress["first_missing_segment_no"], 2)
        self.assertEqual(progress["labeled_through_segment_no"], 1)
        self.assertFalse(progress["complete"])
        self.assertTrue(any("extra_female" in warning for warning in progress["contract_warnings"]))
        self.assertTrue(any("non-current" in warning for warning in progress["contract_warnings"]))
        self.assertTrue(any("manual progress" in warning for warning in progress["contract_warnings"]))

    def test_next_missing_range_selects_a_bounded_missing_batch(self) -> None:
        segments = _segments(100)
        labels = [
            {"segment_no": segment_no, "speaker": "narrator"}
            for segment_no in [*range(1, 11), 15]
        ]

        with (
            patch.object(label_service, "_get_labeling_segments", return_value=segments),
            patch.object(label_service, "read_speaker_labels", return_value=labels),
        ):
            next_range = label_service.get_next_missing_label_range(
                "book",
                count=50,
                start_segment_no=5,
                end_segment_no=80,
            )

        self.assertEqual(next_range, {
            "start_segment_no": 11,
            "end_segment_no": 61,
            "missing_count": 50,
        })

    def test_search_filters_by_pattern_speaker_and_range(self) -> None:
        segments = _segments(4)
        segments[1]["text"] = "──静かに"
        segments[3]["text"] = "──行こう"
        labels = [{"segment_no": 2, "speaker": "narrator"}, {"segment_no": 4, "speaker": "speaker_a"}]
        with (
            patch.object(label_service, "_get_labeling_segments", return_value=segments),
            patch.object(label_service, "read_speaker_labels", return_value=labels),
        ):
            everything = label_service.search_labeled_segments("book", pattern="^──")
            speaker_a = label_service.search_labeled_segments("book", pattern="^──", speaker="speaker_a")
            bounded = label_service.search_labeled_segments("book", pattern="^──", start_segment_no=1, end_segment_no=3)
        self.assertEqual(everything, "# 2 matches\n2 [narrator] ──静かに\n4 [speaker_a] ──行こう\n")
        self.assertEqual(speaker_a, "# 1 matches\n4 [speaker_a] ──行こう\n")
        self.assertEqual(bounded, "# 1 matches\n2 [narrator] ──静かに\n")

    def test_search_width_cuts_text_around_the_match(self) -> None:
        segments = _segments(1)
        segments[0]["text"] = "あいうえおかきくけこ猫さしすせそたちつてと"
        with (
            patch.object(label_service, "_get_labeling_segments", return_value=segments),
            patch.object(label_service, "read_speaker_labels", return_value=[]),
        ):
            cut = label_service.search_labeled_segments("book", pattern="猫", width=6)
            whole = label_service.search_labeled_segments("book", pattern="猫", width=50)
        self.assertEqual(cut, "# 1 matches\n1 [-] …けこ猫さしす…\n")
        self.assertEqual(whole, "# 1 matches\n1 [-] あいうえおかきくけこ猫さしすせそたちつてと\n")


if __name__ == "__main__":
    unittest.main()
