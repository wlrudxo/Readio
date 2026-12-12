from app.services.text_segmentation_service import guess_text_kind


def test_ornament_only_lines_are_scene_breaks():
    for text in ["★　★　★", "※　※　※", "※", "†", "♥", "◯", "* * *", "◇◆◇"]:
        assert guess_text_kind(text) == "scene_break", text


def test_lines_with_words_or_quotes_are_body():
    for text in ["「……」", "※ここから先は注意", "★の数で評価する。", "…………。"]:
        assert guess_text_kind(text) == "body", text
