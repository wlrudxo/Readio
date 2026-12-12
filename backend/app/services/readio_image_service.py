"""Phone-only image policy; production and ordinary exports retain original bytes."""
from __future__ import annotations

import html
import io
import posixpath
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import tinycss2
from PIL import Image, ImageOps

IMAGE_POLICY_VERSION = "webp-q90-2048-min200-v1"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
_IMAGE_TAG = re.compile(r"<(?:img|image)\b[^>]*>", re.I)
_ATTRIBUTE = re.compile(r"(?P<name>[\w:-]+)\s*=\s*(?P<quote>[\"'])(?P<value>.*?)(?P=quote)", re.S)


def _asset_path(value: str, base: str) -> str | None:
    parts = urlsplit(html.unescape(value))
    if parts.scheme or parts.netloc or not parts.path:
        return None
    return posixpath.normpath(posixpath.join(base, unquote(parts.path)))


def _css_assets(css: str | bytes, base: str) -> set[str]:
    found = set()

    def visit(tokens):
        for token in tokens:
            value = None
            if token.type == "url":
                value = token.value
            elif token.type == "function" and token.lower_name == "url":
                value = next((t.value for t in token.arguments if t.type not in {"whitespace", "comment"}), None)
            if value:
                path = _asset_path(value, base)
                if path:
                    found.add(path)
            if hasattr(token, "content") and token.content is not None:
                visit(token.content)
            if hasattr(token, "prelude"):
                visit(token.prelude)
            if token.type == "function":
                visit(token.arguments)

    tokens = tinycss2.parse_stylesheet_bytes(css)[0] if isinstance(css, bytes) else tinycss2.parse_component_value_list(css)
    visit(tokens)
    return found


class _InlineStyles(HTMLParser):
    def __init__(self, base: str):
        super().__init__()
        self.base = base
        self.in_style = False
        self.assets: set[str] = set()

    def handle_starttag(self, tag, attrs):
        self.in_style = tag == "style"
        for key, value in attrs:
            if key == "style":
                self.assets.update(_css_assets(value, self.base))

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False

    def handle_data(self, data):
        if self.in_style:
            self.assets.update(_css_assets(data, self.base))


def recompress_images(staging: Path, reader: dict, manifest: dict) -> None:
    root = staging / "assets"
    protected = set()
    for css in root.rglob("*.css"):
        protected.update(_css_assets(css.read_bytes(), css.relative_to(root).parent.as_posix()))
    # Standalone SVG files keep their own references and bytes as well.
    for svg in root.rglob("*.svg"):
        base = svg.relative_to(root).parent.as_posix()
        raw = svg.read_text(encoding="utf-8-sig")
        parser = _InlineStyles(base)
        parser.feed(raw)
        protected.update(parser.assets)
        for tag in _IMAGE_TAG.finditer(raw):
            for attribute in _ATTRIBUTE.finditer(tag[0]):
                if attribute["name"].lower() in {"href", "xlink:href", "src"}:
                    path = _asset_path(attribute["value"], base)
                    if path:
                        protected.add(path)
    for section in reader["sections"]:
        parser = _InlineStyles(section["asset_base_path"])
        parser.feed(section["html"])
        protected.update(parser.assets)

    replacements = {}
    for source in sorted(root.rglob("*")):
        relative = source.relative_to(root).as_posix()
        if source.suffix.lower() not in IMAGE_SUFFIXES or relative in protected:
            continue
        with Image.open(source) as original:
            if max(original.size) < 200 or getattr(original, "is_animated", False):
                continue
            image = ImageOps.exif_transpose(original)
            image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
            if image.mode not in {"RGB", "RGBA"}:
                image = image.convert("RGBA" if "transparency" in original.info else "RGB")
            encoded = io.BytesIO()
            image.save(encoded, "WEBP", quality=90)
        data = encoded.getvalue()
        if len(data) >= source.stat().st_size:
            continue
        # Retain the original suffix in the stem so foo.jpg and foo.png never collide.
        destination = source.with_name(source.name + ".webp")
        if destination.exists():
            raise ValueError(f"Readio image destination already exists: {destination.name}")
        destination.write_bytes(data)
        source.unlink()
        replacements[relative] = destination.relative_to(root).as_posix()

    for section in reader["sections"]:
        base = section["asset_base_path"]

        def rewrite_tag(tag_match):
            def rewrite_attr(match):
                if match["name"].lower() not in {"src", "href", "xlink:href"}:
                    return match[0]
                relative = _asset_path(match["value"], base)
                if relative not in replacements:
                    return match[0]
                parts = urlsplit(html.unescape(match["value"]))
                value = quote(posixpath.relpath(replacements[relative], base or "."), safe="/.-_")
                if parts.query:
                    value += "?" + parts.query
                if parts.fragment:
                    value += "#" + parts.fragment
                return f'{match["name"]}={match["quote"]}{html.escape(value, quote=True)}{match["quote"]}'
            return _ATTRIBUTE.sub(rewrite_attr, tag_match[0])

        section["html"] = _IMAGE_TAG.sub(rewrite_tag, section["html"])
    cover = manifest["cover_file"]
    if cover and cover.removeprefix("assets/") in replacements:
        manifest["cover_file"] = "assets/" + replacements[cover.removeprefix("assets/")]
