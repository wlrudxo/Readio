"""Offline conversion: run backend/.venv/Scripts/python.exe -I samples/public-domain/build_epub.py.
Source is data only; no remote scripts/styles/images are included.
Converter code is offered under CC0-1.0.
"""
from pathlib import Path
import hashlib, html, json, re, zipfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / '462_15405.html'
OUTPUT = ROOT / 'kaze-no-matasaburo.epub'
s = SOURCE.read_bytes().decode('shift_jis')
main = s.split('<div class="main_text">', 1)[1].split('<div class="bibliographical_information">', 1)[0]
# The closing main_text div belongs to the source fragment.
main = main.rsplit('</div>', 1)[0]
credits = s.split('<div class="bibliographical_information">', 1)[1].split('<div class="notation_notes">', 1)[0].rsplit('</div>', 1)[0]
# EPUB 3 ruby uses plain base text, rt and rp; rb wrappers are unnecessary.
main = re.sub(r'</?rb>', '', main)
# Replace two equation images with their exact arithmetic content.
main = re.sub(r'<img[^>]+src="fig462_01.png"[^>]+/>', '<span>25−12＝</span>', main)
main = re.sub(r'<img[^>]+src="fig462_02.png"[^>]+/>', '<span>17×4＝</span>', main)

def page(title, body):
    return '<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="ja" xml:lang="ja"><head><title>' + title + '</title><link rel="stylesheet" type="text/css" href="style.css"/></head><body>' + body + '</body></html>'

files = {
'META-INF/container.xml': '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
'EPUB/body.xhtml': page('風の又三郎', '<h1>風の又三郎</h1><p>宮沢賢治</p><div class="main_text">' + main + '</div>'),
'EPUB/credits.xhtml': page('青空文庫 出典', '<h1>青空文庫 出典</h1><div>' + credits + '</div>'),
'EPUB/nav.xhtml': page('目次', '<nav epub:type="toc" id="toc"><h1>目次</h1><ol><li><a href="body.xhtml">風の又三郎</a></li><li><a href="credits.xhtml">青空文庫 出典</a></li></ol></nav>'),
'EPUB/style.css': 'body { line-height: 1.8; } rt { font-size: 0.55em; }',
'EPUB/package.opf': '''<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book-id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="book-id">urn:readio:aozora:462</dc:identifier><dc:title>風の又三郎</dc:title><dc:creator>宮沢賢治</dc:creator><dc:language>ja</dc:language><dc:source>https://www.aozora.gr.jp/cards/000081/files/462_15405.html</dc:source><dc:rights>Public domain in Japan; Aozora Bunko credits preserved.</dc:rights><meta property="dcterms:modified">2026-11-06T00:00:00Z</meta></metadata><manifest><item id="body" href="body.xhtml" media-type="application/xhtml+xml"/><item id="credits" href="credits.xhtml" media-type="application/xhtml+xml"/><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/><item id="css" href="style.css" media-type="text/css"/></manifest><spine><itemref idref="body"/><itemref idref="credits"/></spine></package>'''
}
with zipfile.ZipFile(OUTPUT, 'w') as z:
    for name, data in [('mimetype', 'application/epub+zip'), *files.items()]:
        info = zipfile.ZipInfo(name, (2026, 11, 6, 0, 0, 0))
        info.compress_type = zipfile.ZIP_STORED if name == 'mimetype' else zipfile.ZIP_DEFLATED
        z.writestr(info, data.encode('utf-8'))
# Verify the actual ZIP, XML, manifest, spine, navigation and local references.
with zipfile.ZipFile(OUTPUT) as z:
    assert z.testzip() is None
    assert z.namelist()[0] == 'mimetype'
    assert z.getinfo('mimetype').compress_type == zipfile.ZIP_STORED
    assert z.read('mimetype') == b'application/epub+zip'
    for name in files:
        if name.endswith(('.xml', '.opf', '.xhtml')):
            root = ET.fromstring(z.read(name))
            for node in root.iter():
                for attr in ('href', 'src'):
                    ref = node.get(attr)
                    if ref and ':' not in ref:
                        assert 'EPUB/' + ref.split('#')[0] in z.namelist(), ref
    opf = ET.fromstring(z.read('EPUB/package.opf'))
    ns = {'o':'http://www.idpf.org/2007/opf'}
    ids = {x.get('id') for x in opf.findall('o:manifest/o:item', ns)}
    assert all(x.get('idref') in ids for x in opf.findall('o:spine/o:itemref',ns))
    body = ET.fromstring(z.read('EPUB/body.xhtml'))
    nsx = {'x':'http://www.w3.org/1999/xhtml'}
    m = body.find('.//x:div',nsx)
    def text_without_ruby_notes(node):
        return (node.text or '') + ''.join(('' if child.tag.rsplit('}',1)[-1] in ('rt','rp') else text_without_ruby_notes(child)) + (child.tail or '') for child in node)
    text = text_without_ruby_notes(m)
    print(json.dumps({'bytes':OUTPUT.stat().st_size,'sha256':hashlib.sha256(OUTPUT.read_bytes()).hexdigest(),'source_sha256':hashlib.sha256(SOURCE.read_bytes()).hexdigest(),'body_characters_no_whitespace_or_ruby_notes':len(re.sub(r'\s','',text)),'ruby':len(m.findall('.//x:ruby',nsx)),'dialogue_open_quotes':text.count('「'),'body_chapters':1,'spine_documents':2}, ensure_ascii=True))
