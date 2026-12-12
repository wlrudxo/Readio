from types import SimpleNamespace
from xml.sax.saxutils import escape

import pytest
from fastapi import HTTPException

from app.services import document_model_service as documents, segment_v2_service as segments
from app.services import reader_document_service as reader
from app.services.segment_service import flatten_v2_segment_items


@pytest.fixture
def epub(tmp_path, monkeypatch):
    paths = SimpleNamespace(project_dir=tmp_path, epub=tmp_path / 'original.epub',
                            runtime_cache_dir=tmp_path / 'cache', epub_contents_dir=tmp_path / 'epub', document_model_json=tmp_path / 'model.json')
    paths.epub.touch()
    root = paths.epub_contents_dir
    (root / 'META-INF').mkdir(parents=True)
    (root / 'META-INF/container.xml').write_text('<container><rootfiles><rootfile full-path="book.opf"/></rootfiles></container>')
    for module in (documents, segments, reader):
        monkeypatch.setattr(module, 'get_book_paths', lambda _: paths)
    for module in (documents, segments):
        monkeypatch.setattr(module, 'load_book', lambda _: {'id': 'book'})
    for module in (documents, reader):
        monkeypatch.setattr(module, 'ensure_epub_contents', lambda paths: paths.epub_contents_dir)

    def build(bodies, toc, *, version='3.0', ncx=None, guide='', previous=None):
        items = []
        for index, (name, body) in enumerate(bodies.items()):
            (root / name).write_text(f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>試験小説</title></head><body>{body}</body></html>', encoding='utf-8')
            items.append(f'<item id="i{index}" href="{name}" media-type="application/xhtml+xml"/>')
        links = ''.join(f'<li><a href="{href}">{escape(title)}</a></li>' for href, title in toc)
        (root / 'nav.xhtml').write_text(f'<html xmlns:epub="http://www.idpf.org/2007/ops"><body><nav epub:type="toc"><ol>{links}</ol></nav></body></html>', encoding='utf-8')
        ncx_links = toc if ncx is None else ncx
        nodes = ''.join(f'<navPoint><navLabel><text>{escape(title)}</text></navLabel><content src="{href}"/></navPoint>' for href, title in ncx_links)
        (root / 'toc.ncx').write_text(f'<ncx><docTitle><text>試験小説</text></docTitle><navMap>{nodes}</navMap></ncx>', encoding='utf-8')
        (root / 'book.opf').write_text(
            f'<package xmlns="http://www.idpf.org/2007/opf" version="{version}"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>試験小説</dc:title></metadata><manifest>{"".join(items)}<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/><item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/></manifest><spine toc="ncx">' + ''.join(f'<itemref idref="i{i}"/>' for i in range(len(bodies))) + f'</spine><guide>{guide}</guide></package>', encoding='utf-8',
        )
        model = documents.build_document_model('book', save=False, previous_chapter_uids=previous)
        items = segments.build_v2_segments('book', save=False, model=model, segment_overrides={'splits': []})
        sources = {s['path']: (root / s['path']).read_text(encoding='utf-8') for s in model['spine'] if s['include_in_reader']}
        flat = flatten_v2_segment_items(items)
        viewer = reader.build_viewer_payload_candidate(book_id='book', book={'id': 'book'}, document_model=model, segment_items=flat, source_html_by_path=sources)
        payload = reader.build_reader_document_candidate(book_id='book', viewer_payload=viewer, segment_items=flat, source_html_by_path=sources, project_revision=1)
        return model, items, payload
    return build


def test_epub3_nav_wins_over_legacy_ncx_and_book_title_can_be_real_chapter(epub):
    model, items, payload = epub({'a.xhtml': '<h2 id="start">試験小説</h2><p>本文。</p>', 'colophon.xhtml': '<p>発行所</p>'},
                                [('a.xhtml#start', '試験小説'), ('colophon.xhtml', '奥付')], ncx=[('colophon.xhtml', '奥付')])
    assert [c['title'] for c in model['reader_chapters']] == ['試験小説']
    assert len({s['chapter_uid'] for s in items}) == 1
    assert payload['chapters'][0]['range']['start_segment_no'] == 1


def test_epub2_notices_physical_toc_characters_and_image_chapter_preserve_identity(epub):
    bodies = {'notice.xhtml': '<p>本作品は、縦書き表示での閲覧を推奨いたします。</p>',
              'contents.xhtml': '<p>目次</p><p>序章</p>', 'cast.xhtml': '<p>登場人物</p><p>花子</p>',
              'a.xhtml': '<img src="chapter.png"/>', 'b.xhtml': '<p>本文。</p>'}
    previous = {'a.xhtml': 'ch_0001'}
    model, items, payload = epub(bodies, [('contents.xhtml', '目次'), ('a.xhtml', '序章')], version='2.0', previous=previous)
    assert [c['title'] for c in model['reader_chapters']] == ['登場人物', '序章']
    assert {s['source']['path'] for s in items} == {'cast.xhtml', 'b.xhtml'}
    assert items[-1]['chapter_uid'] == 'ch_0001'
    assert payload['chapters'][-1]['navigation']['kind'] == 'path'
    assert payload['chapters'][-1]['range']['start_segment_no'] == items[-1]['segment_no']


def test_headings_supplement_coarse_toc_and_diagram_does_not_capture_continuation(epub):
    model, items, _ = epub({'a.xhtml': '<h2>第一章</h2><p>最初。</p>', 'map.xhtml': '<img src="map.png"/>',
                            'b.xhtml': '<p>続き。</p>', 'c.xhtml': '<h2>第二章</h2><p>次。</p>',
                            'colophon.xhtml': '<p>発行所</p>'}, [('map.xhtml', '【図版】見取図'), ('colophon.xhtml', '奥付')])
    assert [c['title'] for c in model['reader_chapters']] == ['第一章', '第二章']
    assert next(s for s in items if s['source']['path'] == 'b.xhtml')['chapter_uid'] == items[0]['chapter_uid']


def test_same_file_anchors_have_distinct_ranges_even_with_empty_blocks_and_container_ids(epub):
    model, items, payload = epub({'a.xhtml': '<p/><div id="one"><h2>１</h2><p>前半。</p></div><p/><div id="two"><h2>１</h2><div>後半。</div></div>'},
                                [('a.xhtml#one', '１'), ('a.xhtml#two', '１')], version='2.0')
    assert len(model['reader_chapters']) == 2
    assert [c['block_index'] for c in model['reader_chapters']] == [1, 3]
    assert [c['range']['start_segment_no'] for c in payload['chapters']] == [1, 3]
    assert [c['range']['end_segment_no'] for c in payload['chapters']] == [2, 4]
    assert items[0]['chapter_uid'] != items[-1]['chapter_uid']
    assert items[-1]['text'] == '後半。'


def test_unlisted_story_is_preserved_and_chapter_ids_do_not_shift(epub):
    bodies = {'a.xhtml': '<h2>第一章</h2><p>本文。</p>'}
    before, old_segments, _ = epub(bodies, [('a.xhtml', '第一章')])
    after, new_segments, _ = epub({'lead.xhtml': '<p>名もない導入。</p>', **bodies}, [('a.xhtml', '第一章')],
                                previous={c['href']: c['chapter_uid'] for c in before['reader_chapters']})
    assert after['reader_chapters'][0]['title'] == '앞부분'
    assert after['reader_chapters'][1]['chapter_uid'] == before['reader_chapters'][0]['chapter_uid']
    assert {s['segment_uid'] for s in old_segments} <= {s['segment_uid'] for s in new_segments}


def test_missing_body_anchor_is_an_explicit_contract_error(epub):
    with pytest.raises(HTTPException) as exc:
        epub({'a.xhtml': '<p>本文。</p>'}, [('a.xhtml#missing', '第一章')])
    assert exc.value.detail['code'] == 'epub_chapter_anchor_missing'


def test_split_toc_nav_is_not_narrated_and_author_preface_is_preserved(epub):
    model, items, _ = epub({'navpart.xhtml': '<nav id="toc"><ol><li><a href="a.xhtml">１</a></li></ol></nav>',
                            'preface.xhtml': '<h2>この本を読まれる方へ</h2><p>著者の序文。</p>',
                            'a.xhtml': '<p>本文。</p>'}, [('navpart.xhtml', '１'), ('a.xhtml', '１')], version='2.0')
    assert all(s['source']['path'] != 'navpart.xhtml' for s in items)
    assert model['reader_chapters'][0]['title'] == 'この本を読まれる方へ'


def test_no_toc_no_heading_still_has_one_body_chapter(epub):
    model, items, payload = epub({'a.xhtml': '<div>最初。</div>', 'b.xhtml': '<p>続き。</p>'}, [])
    assert [c['title'] for c in model['reader_chapters']] == ['본문']
    assert len({s['chapter_uid'] for s in items}) == 1
    assert payload['chapters'][0]['range']['end_segment_no'] == 2


def test_old_chapter_schema_requires_explicit_rebuild():
    from app.services.epub_chapter_service import build_block_chapter_lookup
    with pytest.raises(ValueError, match='outdated'):
        build_block_chapter_lookup({'schema_version': 2, 'toc': [], 'spine': []})
