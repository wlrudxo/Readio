from app.services.reference_voice_service import _normalize_tags


def test_normalize_tags_splits_comma_separated_list_item_and_preserves_colon() -> None:
    assert _normalize_tags(
        ["붕괴:스타레일, 남성, 청소년, 높음, 밝음, 활발, 자신감, 성실함"]
    ) == [
        "붕괴:스타레일",
        "남성",
        "청소년",
        "높음",
        "밝음",
        "활발",
        "자신감",
        "성실함",
    ]


def test_normalize_tags_removes_case_insensitive_duplicates_after_splitting() -> None:
    assert _normalize_tags(["밝음, Active", "active", "남성"]) == [
        "밝음",
        "Active",
        "남성",
    ]
