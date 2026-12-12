"""Build the sample book EPUB from manuscript/*.txt and images/.

Usage: python samples/too-many-detectives/build_epub.py
Output: samples/too-many-detectives/dist/名探偵が多すぎる.epub

Manuscript markup (one line = one paragraph):
  # 見出し                    chapter heading
  ｜漢字《かんじ》            ruby
  ［＃傍点］…［＃傍点終わり］    emphasis dots
  ［＃縦中横］10［＃縦中横終わり］ tate-chu-yoko
  ［＃外字：name：alt］         inline gaiji image (images/name.*); alt may be empty
  ［＃挿絵：name：alt］         inline illustration block
  ［＃全面挿絵：name：alt］     image-only page after the current file
  ＞text / ＞＞text           quoted block line / right-aligned attribution
  ◇                           scene break
  (empty line)                blank paragraph

Missing images are replaced by generated placeholder PNGs, so the book
builds before any illustration exists. Drop real files into images/ and rebuild.
"""
from __future__ import annotations

import html
import re
import struct
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MANUSCRIPT = ROOT / "manuscript"
IMAGES = ROOT / "images"
OUTPUT = ROOT / "dist" / "名探偵が多すぎる.epub"

TITLE = "名探偵が多すぎる"
AUTHOR = "名探偵同好会 記録係"
IDENTIFIER = "urn:uuid:8a29cdfc-97a7-454f-8918-1860d65e45ca"
MODIFIED = "2026-11-06T00:00:00Z"
ZIP_TIME = (2026, 11, 6, 0, 0, 0)

# name -> (placeholder size, placeholder RGB)
IMAGE_SLOTS = {
    "cover": ((1200, 1800), (222, 206, 178)),
    "frontispiece": ((1200, 1800), (214, 200, 176)),
    "illust-01": ((1600, 1000), (206, 196, 178)),
    "illust-02": ((1600, 1000), (200, 192, 180)),
    "illust-03": ((1600, 1000), (212, 196, 186)),
    "illust-04": ((1600, 1000), (196, 190, 184)),
    "illust-05": ((1200, 1800), (190, 200, 180)),
    "paw": ((64, 64), None),
    "gaiji-shikaru": ((64, 64), (120, 110, 100)),
}
MEDIA_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}

CSS = """@charset "utf-8";
html { writing-mode: vertical-rl; -webkit-writing-mode: vertical-rl; -epub-writing-mode: vertical-rl; }
body { margin: 0; padding: 0; font-family: serif-ja, serif; line-height: 1.75; }
p { margin: 0; text-indent: 0; }
h1 { font-size: 1.4em; margin: 0 0 2em 0; font-weight: bold; }
.quote { margin: 1em 2em; }
.quote p { font-size: 0.95em; }
.attribution { text-align: right; text-align: end; margin-top: 0.5em; }
.scene-break { text-align: center; margin: 1em 0; }
.illust { text-align: center; margin: 1em 0; }
.illust img { max-width: 100%; max-height: 100%; }
.fullpage { margin: 0; padding: 0; text-align: center; }
.fullpage img { max-width: 100%; max-height: 100vh; }
em.sesame { font-style: normal; text-emphasis-style: sesame; -webkit-text-emphasis-style: sesame; -epub-text-emphasis-style: sesame; }
.tcy { text-combine-upright: all; -webkit-text-combine: horizontal; -epub-text-combine: horizontal; }
img.gaiji { width: 1em; height: 1em; vertical-align: text-bottom; }
.titlepage { text-align: center; }
.titlepage .book-title { font-size: 2em; font-weight: bold; margin: 3em 0 1em 0; }
.titlepage .book-author { font-size: 1.1em; }
.colophon p { font-size: 0.85em; }
"""


def png_bytes(width: int, height: int, rows: list[bytes]) -> bytes:
    """Encode RGBA rows (without filter bytes) as PNG."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + row for row in rows)
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def placeholder(name: str) -> bytes:
    (width, height), color = IMAGE_SLOTS[name]
    if color is None:  # paw print glyph: one pad and four toes
        blobs = [(32, 42, 14), (14, 22, 7), (26, 14, 7), (38, 14, 7), (50, 22, 7)]
        ink, clear = bytes((40, 30, 24, 255)), bytes(4)
        rows = [b"".join(ink if any((x - cx) ** 2 + (y - cy) ** 2 <= r * r for cx, cy, r in blobs) else clear for x in range(width)) for y in range(height)]
        return png_bytes(width, height, rows)
    border = max(width, height) // 60
    edge, fill = bytes(max(0, c - 40) for c in color) + b"\xff", bytes(color) + b"\xff"
    edge_row = edge * width
    body_row = edge * border + fill * (width - 2 * border) + edge * border
    return png_bytes(width, height, [edge_row if y < border or y >= height - border else body_row for y in range(height)])


def load_images() -> dict[str, tuple[str, bytes]]:
    images = {}
    for name in IMAGE_SLOTS:
        real = next((path for ext in MEDIA_TYPES if (path := IMAGES / f"{name}{ext}").exists()), None)
        images[name] = (f"{name}{real.suffix.lower()}", real.read_bytes()) if real else (f"{name}.png", placeholder(name))
    return images


def inline(text: str, images: dict[str, tuple[str, bytes]]) -> str:
    text = html.escape(text, quote=False)
    text = re.sub(r"｜(.+?)《(.+?)》", r"<ruby>\1<rt>\2</rt></ruby>", text)
    text = text.replace("［＃傍点］", '<em class="sesame">').replace("［＃傍点終わり］", "</em>")
    text = text.replace("［＃縦中横］", '<span class="tcy">').replace("［＃縦中横終わり］", "</span>")
    return re.sub(
        r"［＃外字：(.+?)：(.*?)］",
        lambda m: f'<img class="gaiji" src="../image/{images[m.group(1)][0]}" alt="{m.group(2)}"/>',
        text,
    )


def xhtml(title: str, body: str, body_class: str = "") -> str:
    class_attr = f' class="{body_class}"' if body_class else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="ja" lang="ja">
<head>
<meta charset="UTF-8"/>
<title>{html.escape(title)}</title>
<link rel="stylesheet" type="text/css" href="../style/book.css"/>
</head>
<body{class_attr}>
{body}
</body>
</html>
"""


def image_page(title: str, image: str, alt: str) -> str:
    return xhtml(title, f'<div class="fullpage"><img src="../image/{image}" alt="{html.escape(alt)}"/></div>')


def convert(source: Path, images) -> tuple[str, str, list[tuple[str, str]]]:
    """Return (heading, xhtml body, full-page illustrations)."""
    lines = source.read_text(encoding="utf-8").splitlines()
    heading = lines[0].removeprefix("# ").strip()
    out = [f"<h1>{inline(heading, images)}</h1>"]
    fullpages = []
    quote: list[str] = []

    def flush_quote():
        if quote:
            out.append('<div class="quote">\n' + "\n".join(quote) + "\n</div>")
            quote.clear()

    for line in lines[1:]:
        if line.startswith("＞＞"):
            quote.append(f'<p class="attribution">{inline(line[2:], images)}</p>')
            continue
        if line.startswith("＞"):
            quote.append(f"<p>{inline(line[1:], images)}</p>")
            continue
        flush_quote()
        if match := re.fullmatch(r"［＃全面挿絵：(.+?)：(.+?)］", line):
            fullpages.append((match.group(1), match.group(2)))
        elif match := re.fullmatch(r"［＃挿絵：(.+?)：(.+?)］", line):
            out.append(f'<div class="illust"><img src="../image/{images[match.group(1)][0]}" alt="{html.escape(match.group(2))}"/></div>')
        elif line == "◇":
            out.append('<p class="scene-break">◇</p>')
        elif not line.strip():
            out.append("<p><br/></p>")
        else:
            out.append(f"<p>{inline(line, images)}</p>")
    flush_quote()
    return heading, "\n".join(out), fullpages


def build() -> Path:
    images = load_images()
    # (file name, title, xhtml, include in toc)
    pages: list[tuple[str, str, str, bool]] = [
        ("cover.xhtml", "表紙", image_page("表紙", images["cover"][0], TITLE), False),
        ("titlepage.xhtml", TITLE, xhtml(TITLE, f'<p class="book-title">{TITLE}</p>\n<p class="book-author">{AUTHOR}</p>', "titlepage"), False),
        ("frontispiece.xhtml", "口絵", image_page("口絵", images["frontispiece"][0], "口絵"), False),
    ]
    heading, body, _ = convert(MANUSCRIPT / "characters.txt", images)
    body_pages = [("characters.xhtml", heading, xhtml(heading, body), True)]
    for source in sorted(MANUSCRIPT.glob("[0-9][0-9]_*.txt")):
        heading, body, fullpages = convert(source, images)
        stem = source.stem.split("_", 1)[1]
        body_pages.append((f"{stem}.xhtml", heading, xhtml(heading, body), True))
        for name, alt in fullpages:
            body_pages.append((f"{stem}-{name}.xhtml", alt, image_page(alt, images[name][0], alt), False))

    toc_items = "\n".join(f'<li><a href="{name}">{html.escape(title)}</a></li>' for name, title, _, in_toc in body_pages if in_toc)
    first_body = body_pages[1][0]
    nav = xhtml("目次", f"""<nav epub:type="toc" id="toc">
<h1>目次</h1>
<ol>
{toc_items}
</ol>
</nav>
<nav epub:type="landmarks" hidden="">
<ol>
<li><a epub:type="cover" href="cover.xhtml">表紙</a></li>
<li><a epub:type="toc" href="nav.xhtml">目次</a></li>
<li><a epub:type="bodymatter" href="{first_body}">本文</a></li>
</ol>
</nav>""")
    colophon = xhtml("奥付", f"""<div class="colophon">
<p>{TITLE}</p>
<p><br/></p>
<p>二〇二六年十一月六日　サンプル版</p>
<p>著者　{AUTHOR}</p>
<p>発行　Readio サンプル（CC0 1.0）</p>
<p><br/></p>
<p>この物語はフィクションです。実在の人物・団体・事件とは一切関係がありません。</p>
<p>本書の文章と挿絵は CC0 1.0 で提供されます。</p>
</div>""", "colophon")
    pages += [("nav.xhtml", "目次", nav, False)] + body_pages + [("colophon.xhtml", "奥付", colophon, False)]

    manifest = ['<item id="css" href="style/book.css" media-type="text/css"/>']
    for name, (file_name, _) in images.items():
        props = ' properties="cover-image"' if name == "cover" else ""
        manifest.append(f'<item id="img-{name}" href="image/{file_name}" media-type="{MEDIA_TYPES[Path(file_name).suffix]}"{props}/>')
    spine = []
    for index, (name, *_rest) in enumerate(pages):
        item_id = f"p{index:02d}"
        props = ' properties="nav"' if name == "nav.xhtml" else ""
        manifest.append(f'<item id="{item_id}" href="text/{name}" media-type="application/xhtml+xml"{props}/>')
        spine.append(f'<itemref idref="{item_id}"/>')
    manifest_xml, spine_xml = "\n".join(manifest), "\n".join(spine)
    opf = f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="ja">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="bookid">{IDENTIFIER}</dc:identifier>
<dc:title>{TITLE}</dc:title>
<dc:creator>{AUTHOR}</dc:creator>
<dc:language>ja</dc:language>
<meta property="dcterms:modified">{MODIFIED}</meta>
<meta name="cover" content="img-cover"/>
</metadata>
<manifest>
{manifest_xml}
</manifest>
<spine page-progression-direction="rtl">
{spine_xml}
</spine>
</package>
"""
    container = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles>
<rootfile full-path="item/standard.opf" media-type="application/oebps-package+xml"/>
</rootfiles>
</container>
"""
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(OUTPUT, "w") as epub:
        def add(path: str, data: str | bytes, compress: int = zipfile.ZIP_DEFLATED):
            info = zipfile.ZipInfo(path, ZIP_TIME)
            info.compress_type = compress
            epub.writestr(info, data)

        add("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        add("META-INF/container.xml", container)
        add("item/standard.opf", opf)
        add("item/style/book.css", CSS)
        for file_name, data in images.values():
            add(f"item/image/{file_name}", data)
        for name, _title, content, _ in pages:
            add(f"item/text/{name}", content)
    placeholders = [name for name in IMAGE_SLOTS if not any((IMAGES / f"{name}{ext}").exists() for ext in MEDIA_TYPES)]
    print(f"built {OUTPUT}")
    if placeholders:
        print("placeholder images:", ", ".join(placeholders))
    return OUTPUT


if __name__ == "__main__":
    build()
