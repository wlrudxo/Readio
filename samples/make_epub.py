"""Build an original CC0 text fixture; specify an output outside the source tree."""
from pathlib import Path
import argparse
import html
import zipfile

def build(output: Path) -> None:
    text = (Path(__file__).parent/'morning.txt').read_text(encoding='utf-8')
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, 'x') as archive:
        archive.writestr('mimetype', 'application/epub+zip')
        archive.writestr('META-INF/container.xml', '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OPS/content.opf"/></rootfiles></container>')
        archive.writestr('OPS/content.opf', '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">original-morning-fixture</dc:identifier><dc:title>朝のサンプル</dc:title><dc:language>ja</dc:language><dc:creator>Fixture</dc:creator></metadata><manifest><item id="body" href="body.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="body"/></spine></package>')
        archive.writestr('OPS/body.xhtml', '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>朝</title></head><body>'+''.join('<p>'+html.escape(line)+'</p>' for line in text.splitlines())+'</body></html>')

if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('output',type=Path)
    build(parser.parse_args().output)
