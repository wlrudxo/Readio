from app.services.reader_style_service import ReaderStyles
from app.services.reader_dom_anchor_service import build_reader_body_html


def test_publisher_box_imports_root_classes_and_asset_paths_are_scoped(tmp_path):
    (tmp_path / "css").mkdir()
    (tmp_path / "css" / "base.css").write_text(
        '@import "ornaments.css" screen; html.vrtl body { color: navy } '
        '.body { font-weight: bold } :root { --ink: black }', encoding="utf-8",
    )
    (tmp_path / "css" / "ornaments.css").write_text(
        '.box { border: 1px solid; background-image: url("../images/paper.png") } '
        '.em { -webkit-text-emphasis-style: filled sesame }', encoding="utf-8",
    )
    raw = '<html class="vrtl"><head><link rel="stylesheet" href="../css/base.css"/></head><body class="book"><div class="box"><p class="em">本文</p></div><style>p { text-decoration: overline }</style></body></html>'
    rendered = ReaderStyles(tmp_path).wrap(raw, build_reader_body_html(raw), "text/chapter.xhtml")
    assert '<epub-html class="vrtl">' in rendered
    assert '<epub-body class="book">' in rendered
    assert '@scope {' in rendered
    assert '@media screen {' in rendered
    assert 'epub-html.vrtl epub-body' in rendered
    assert '.body {' in rendered  # A class named body is not an element selector.
    assert ':scope {' in rendered
    assert 'border: 1px solid' in rendered
    assert '../images/paper.png' in rendered
    assert 'text-emphasis-style' in rendered
    assert rendered.count('<style>') == 1
    assert '<div class="box">' in rendered


def test_missing_stylesheet_is_explicit_and_import_cycles_terminate(tmp_path, caplog):
    styles = ReaderStyles(tmp_path)
    styles.wrap('<html><head><link rel="stylesheet" href="missing.css"/></head><body/></html>', '', 'body.xhtml')
    assert 'EPUB stylesheet missing' in caplog.text
    (tmp_path / 'a.css').write_text('@import "b.css"; .a { border: 1px solid }')
    (tmp_path / 'b.css').write_text('@import "a.css"; .b { font-style: italic }')
    result = styles.wrap('<html><head><link rel="stylesheet" href="a.css"/></head><body/></html>', '', 'body.xhtml')
    assert 'border: 1px solid' in result
    assert 'font-style: italic' in result
