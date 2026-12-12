import pytest

pytest.importorskip("fugashi")

from app.services import ruby_kana_size_service as service  # noqa: E402
from app.services.tts_rules_service import apply_tts_rules_with_rules  # noqa: E402


def ruby(base, reading, start):
    return {"base": base, "reading_raw": reading, "kind": "pronunciation", "text_start": start, "text_end": start + len(base)}


@pytest.fixture(scope="module")
def tagger():
    return service._tagger()


def test_dictionary_sets_only_kana_size_and_keeps_intended_large_kana(tagger):
    assert service._resolve_run(tagger, "躊躇した", [ruby("躊", "ちゆう", 0), ruby("躇", "ちよ", 1)]) == ["ちゅう", "ちょ"]
    assert service._resolve_run(tagger, "喋る", [ruby("喋", "しやべ", 0)]) == ["しゃべ"]
    assert service._resolve_run(tagger, "器用だ", [ruby("器用", "きよう", 0)]) == ["きよう"]
    # Voicing stays as written; only the dictionary's small kana are taken.
    assert service._resolve_run(tagger, "不承不承", [ruby("不承不承", "ふしようぶしよう", 0)]) == ["ふしょうぶしょう"]
    assert service._resolve_run(tagger, "攻防", [ruby("攻防", "いちやつき", 0)]) is None


def test_katakana_reading_takes_the_variant_the_dictionary_knows(tagger):
    assert service._katakana_reading(tagger, "チエンジ") == "チェンジ"
    assert service._katakana_reading(tagger, "ウイスキー") == "ウイスキー"


def test_only_books_without_small_kana_ruby_are_namiji():
    namiji = [{"reading_raw": r} for r in ["きよう", "ちよう", "しゆう", "りよう", "じよう"]]
    assert service._is_namiji_book(namiji)
    assert not service._is_namiji_book(namiji + [{"reading_raw": "ちょう"}] * 3)


def test_manual_correction_overrides_a_generated_one():
    item = {"text": "兇人邸", "ruby_annotations": [ruby("兇人邸", "きようじんてい", 0)]}
    generated = [{"base": "兇人邸", "reading_raw": "きようじんてい", "reading": "きょうじんてい"}]

    def tts(corrections):
        return apply_tts_rules_with_rules(item, global_rules={"items": []}, book_rules={
            "items": [], "ruby": {"enabled": True, "kana_size": generated, "corrections": corrections}})["tts_text"]

    assert tts([]) == "きょうじんてい"
    assert tts([{"base": "兇人邸", "reading_raw": "きようじんてい", "reading": "きようじんてい"}]) == "きようじんてい"
