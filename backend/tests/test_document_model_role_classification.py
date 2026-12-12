from __future__ import annotations

import unittest

from app.services.document_model_service import _classify_role


class DocumentModelRoleClassificationTests(unittest.TestCase):
    def test_text_before_first_toc_chapter_is_preserved_as_body(self) -> None:
        role = _classify_role(
            "item/xhtml/p-006.xhtml",
            "名探偵のいけにえ―人民教会殺人事件―",
            [
                {
                    "content_kind": "text",
                    "text_kind": "body",
                    "text": "はじめに子どもたちが死んだ。",
                }
            ],
            set(),
            "item/xhtml/p-007.xhtml",
            True,
        )

        self.assertEqual(role, "body")

    def test_image_only_item_before_first_toc_chapter_remains_visual_frontmatter(self) -> None:
        role = _classify_role(
            "item/xhtml/p-004.xhtml",
            "名探偵のいけにえ―人民教会殺人事件―",
            [{"content_kind": "image", "asset_refs": ["../image/front.jpg"]}],
            set(),
            "item/xhtml/p-007.xhtml",
            True,
        )

        self.assertEqual(role, "visual_frontmatter")

    def test_explicit_frontmatter_signal_is_still_excluded(self) -> None:
        role = _classify_role(
            "item/xhtml/p-caution.xhtml",
            "ご注意",
            [{"content_kind": "text", "text_kind": "body", "text": "注意書き"}],
            set(),
            "item/xhtml/p-007.xhtml",
            True,
        )

        self.assertEqual(role, "frontmatter")

    def test_short_artwork_credit_before_first_chapter_remains_frontmatter(self) -> None:
        role = _classify_role(
            "item/xhtml/p-001.xhtml",
            "名探偵のいけにえ―人民教会殺人事件―",
            [{"content_kind": "text", "text_kind": "body", "text": "装画　蒼木こうり"}],
            set(),
            "item/xhtml/p-007.xhtml",
            True,
        )

        self.assertEqual(role, "frontmatter")

    def test_short_book_title_page_before_first_chapter_remains_titlepage(self) -> None:
        role = _classify_role(
            "item/xhtml/p-002.xhtml",
            "名探偵のいけにえ―人民教会殺人事件―",
            [
                {
                    "content_kind": "text",
                    "text_kind": "body",
                    "text": "名探偵のいけにえ　人民教会殺人事件",
                }
            ],
            set(),
            "item/xhtml/p-007.xhtml",
            True,
        )

        self.assertEqual(role, "titlepage")

    def _classify_text(self, *texts: str) -> str:
        blocks = [{"content_kind": "text", "text_kind": "body", "text": text} for text in texts]
        return _classify_role("OEBPS/Text/p-020.xhtml", "本のタイトル", blocks, set(), "OEBPS/Text/p-003.xhtml", False)

    def test_single_incidental_signal_in_a_story_keeps_it_as_body(self) -> None:
        story = "旅の途中で立ち寄った町は、朝から祭りの支度でにぎわっていました。" * 20
        self.assertEqual(self._classify_text(story, "【初出情報】特典ペーパー"), "body")
        self.assertEqual(self._classify_text("あとがき", story, "底本を読み返して思い出したことがあります。"), "body")

    def test_colophon_with_several_signals_is_backmatter(self) -> None:
        colophon = "本のタイトル　二〇二六年一月一日発行　著者　山田太郎　発行者　鈴木一郎　発行所　株式会社サンプル出版"
        self.assertEqual(self._classify_text(colophon, "印刷・製本についての連絡先はこちらです。" * 10), "backmatter")

    def test_short_page_with_a_single_signal_is_backmatter(self) -> None:
        self.assertEqual(self._classify_text("この物語はフィクションです。登場する人物・団体は架空のものです。"), "backmatter")


if __name__ == "__main__":
    unittest.main()
