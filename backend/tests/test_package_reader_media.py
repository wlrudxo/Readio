from copy import deepcopy

import pytest

from app.services.package_reader_service import freeze_reader_chapters
from app.services.reader_navigation_service import enrich_chapters_with_target_segments


def reader_fixture(sections, boundaries, segments):
    paths = [path for path, _ in sections]
    uid_index = {item["segment_uid"]: {
        "segmentNo": item["segment_no"], "path": item["path"], "blockIndex": item["block_index"],
    } for item in segments}
    no_index = {str(item["segmentNo"]): {**item, "segmentUid": uid} for uid, item in uid_index.items()}
    chapters = enrich_chapters_with_target_segments(
        chapters=[{"chapter_uid": uid, "index": index, "title": uid, "path": path,
                   "href": path, "block_index": block} for index, (uid, path, block) in enumerate(boundaries)],
        spine_paths=paths, segment_no_index=no_index,
    )
    reader = {"sections": [{"path": path, "html": html, "text_preview": "preview"} for path, html in sections],
              "spine_paths": paths, "chapters": chapters, "segment_uid_index": uid_index,
              "segment_no_index": no_index, "project_revision": 3, "_cache_version": 18}
    exports = [{"chapter_uid": chapter["chapter_uid"], "chapter_index": chapter["index"],
                "chapter_title": chapter["title"], "chapter_href": chapter["href"],
                "items": [item for item in segments if item["chapter_uid"] == chapter["chapter_uid"]]}
               for chapter in chapters]
    return reader, exports


def text_segment(number, path, block, chapter):
    return {"segment_no": number, "segment_uid": f"seg_{number}", "path": path,
            "block_index": block, "chapter_uid": chapter, "text": f"本文{number}"}


def test_image_title_and_intermediate_diagram_survive_partial_package():
    reader, exports = reader_fixture([
        ("title-a.xhtml", '<img data-reader-block-index="1" src="title-a.png">'),
        ("body-a1.xhtml", '<p data-reader-block-index="1">本文1</p>'),
        ("map-a.xhtml", '<svg data-reader-block-index="1"><image href="map-a.png"></image></svg>'),
        ("body-a2.xhtml", '<p data-reader-block-index="1">本文2</p>'),
        ("title-b.xhtml", '<img data-reader-block-index="1" src="title-b.png">'),
        ("body-b.xhtml", '<p data-reader-block-index="1">本文3</p>'),
    ], [("a", "title-a.xhtml", 0), ("b", "title-b.xhtml", 0)], [
        text_segment(1, "body-a1.xhtml", 1, "a"), text_segment(2, "body-a2.xhtml", 1, "a"),
        text_segment(3, "body-b.xhtml", 1, "b"),
    ])
    original = deepcopy(reader)
    frozen = freeze_reader_chapters(reader, exports[:1])

    assert frozen["spine_paths"] == ["title-a.xhtml", "body-a1.xhtml", "map-a.xhtml", "body-a2.xhtml"]
    assert "title-a.png" in frozen["sections"][0]["html"]
    assert "map-a.png" in frozen["sections"][2]["html"]
    assert frozen["initial_navigation"] == reader["chapters"][0]["navigation"]
    assert frozen["initial_navigation"]["kind"] == "path"
    assert frozen["chapters"][0]["path"] == "title-a.xhtml"
    assert frozen["chapters"][0]["block_index"] == 0
    for path in ("title-a.xhtml", "map-a.xhtml"):
        boundary = frozen["spine_boundaries"][path]
        assert not any(value for key, value in boundary.items() if key.startswith("has"))
        assert all(value is None for key, value in boundary.items() if not key.startswith("has"))
    assert frozen["spine_boundaries"]["body-a2.xhtml"]["firstSegmentNo"] == 2
    assert set(frozen["segment_uid_index"]) == {"seg_1", "seg_2"}
    assert reader == original


def test_shared_file_filters_unselected_chapter_images_and_text():
    html = ('<epub-html><style>@scope { p { border: 1px solid; } }</style><epub-body><div>'
            '<img data-reader-block-index="1" src="a-title.png">'
            '<p data-reader-block-index="2">本文1</p><img data-reader-block-index="3" src="a-map.png"/>'
            '<svg data-reader-block-index="4"><image href="b-title.png"></image></svg>'
            '<p data-reader-block-index="5">本文2</p><img data-reader-block-index="6" src="b-map.png">'
            '<img data-reader-block-index="7" src="c-title.png"><p data-reader-block-index="8">本文3</p>'
            '</div></epub-body></epub-html>')
    reader, exports = reader_fixture([("body.xhtml", html)], [
        ("a", "body.xhtml", 1), ("b", "body.xhtml", 4), ("c", "body.xhtml", 7),
    ], [text_segment(1, "body.xhtml", 2, "a"), text_segment(2, "body.xhtml", 5, "b"),
        text_segment(3, "body.xhtml", 8, "c")])

    frozen = freeze_reader_chapters(reader, [exports[0], exports[2]])
    html = frozen["sections"][0]["html"]
    assert all(value in html for value in ("a-title.png", "a-map.png", "c-title.png", "本文1", "本文3", "@scope"))
    assert all(value not in html for value in ("b-title.png", "b-map.png", "本文2"))
    assert [chapter["block_index"] for chapter in frozen["chapters"]] == [1, 7]
    assert set(frozen["segment_no_index"]) == {"1", "3"}


def test_package_rejects_split_block_instead_of_dropping_other_segments():
    reader, exports = reader_fixture([("body.xhtml", '<p data-reader-block-index="1">本文1本文2</p>')],
                                     [("a", "body.xhtml", 0)], [text_segment(1, "body.xhtml", 1, "a"),
                                                              text_segment(2, "body.xhtml", 1, "a")])
    exports[0]["items"] = exports[0]["items"][:1]
    with pytest.raises(ValueError, match="splits a reader block"):
        freeze_reader_chapters(reader, exports)


def test_image_only_chapter_keeps_its_shared_file_boundary_and_empty_range():
    reader, exports = reader_fixture([("body.xhtml",
        '<img data-reader-block-index="1" src="plate.png"><p data-reader-block-index="3">本文1</p>')],
        [("plate", "body.xhtml", 0), ("body", "body.xhtml", 2)], [text_segment(1, "body.xhtml", 3, "body")])
    frozen = freeze_reader_chapters(reader, exports)
    assert exports[0]["items"] == []
    assert frozen["chapters"][0]["range"]["start_segment_no"] is None
    assert [chapter["block_index"] for chapter in frozen["chapters"]] == [0, 2]
    assert "plate.png" in frozen["sections"][0]["html"]
    assert frozen["initial_navigation"] == reader["chapters"][0]["navigation"]
