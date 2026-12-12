"""Keep publisher styling inside each reader section, including imported CSS."""
from __future__ import annotations

import html
import json
import logging
import posixpath
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

import tinycss2

logger = logging.getLogger(__name__)


def _asset_url(value: str, base: str, section_base: str) -> str:
    if not value or value.startswith(("#", "//")) or urlsplit(value).scheme:
        return value
    return posixpath.relpath(posixpath.normpath(posixpath.join(base, value)), section_base or ".")


def _rewrite_urls(tokens, base: str, section_base: str) -> None:
    for token in tokens:
        if token.type == "url":
            token.value = _asset_url(token.value, base, section_base)
            token.representation = f"url({json.dumps(token.value, ensure_ascii=False)})"
        elif token.type == "function":
            if token.lower_name == "url":
                value = next(t for t in token.arguments if t.type not in {"whitespace", "comment"})
                value.value = _asset_url(value.value, base, section_base)
                value.representation = json.dumps(value.value, ensure_ascii=False)
            else:
                _rewrite_urls(token.arguments, base, section_base)
        elif hasattr(token, "content"):
            _rewrite_urls(token.content, base, section_base)


def _rewrite_selector(tokens) -> None:
    previous = None
    for token in tokens:
        if token.type == "ident" and token.lower_value in {"html", "body"}:
            if previous is None or previous.type == "whitespace" or (previous.type == "literal" and previous.value in {",", ">", "+", "~"}):
                token.value = f"epub-{token.lower_value}"
        elif token.type == "ident" and token.lower_value == "root" and previous is not None and previous.type == "literal" and previous.value == ":":
            token.value = "scope"
        elif token.type == "function":
            _rewrite_selector(token.arguments)
        previous = token


class ReaderStyles:
    def __init__(self, root: Path):
        self.root = root
        self.cache: dict[tuple[str, str], str] = {}

    def _sheet(self, path: str, section_base: str, ancestors: tuple[str, ...] = ()) -> str:
        if path in ancestors:  # CSS import cycles are ignored by browsers too.
            return ""
        key = (path, section_base)
        if key not in self.cache:
            try:
                data = (self.root / unquote(path)).read_bytes()
            except FileNotFoundError:
                logger.warning("EPUB stylesheet missing: %s", self.root / path)
                self.cache[key] = ""
                return ""
            rules, _ = tinycss2.parse_stylesheet_bytes(data, skip_comments=True, skip_whitespace=True)
            self.cache[key] = self._rules(rules, posixpath.dirname(path), section_base, (*ancestors, path))
        return self.cache[key]

    def _rules(self, rules, base: str, section_base: str, ancestors: tuple[str, ...]) -> str:
        result = []
        for rule in rules:
            if rule.type == "error":
                raise ValueError(f"Invalid EPUB stylesheet {base}: {rule.message}")
            if rule.type == "at-rule":
                if rule.lower_at_keyword in {"charset", "namespace", "page"}:
                    continue  # Print page geometry does not apply to the scrolling reader.
                if rule.lower_at_keyword == "import":
                    tokens = [t for t in rule.prelude if t.type not in {"whitespace", "comment"}]
                    target = tokens[0]
                    href = target.value if target.type in {"string", "url"} else next(t.value for t in target.arguments if t.type == "string")
                    path = posixpath.normpath(posixpath.join(base, href))
                    css = self._sheet(path, section_base, ancestors)
                    media = tinycss2.serialize(rule.prelude[rule.prelude.index(target) + 1:]).strip()
                    result.append(f"@media {media} {{{css}}}" if media else css)
                    continue
                if rule.lower_at_keyword in {"media", "supports", "layer", "container", "scope"} and rule.content is not None:
                    nested = tinycss2.parse_blocks_contents(rule.content, skip_comments=True, skip_whitespace=True)
                    css = self._rules(nested, base, section_base, ancestors)
                    result.append(f"@{rule.at_keyword} {tinycss2.serialize(rule.prelude)} {{{css}}}")
                    continue
            if rule.type == "qualified-rule":
                _rewrite_selector(rule.prelude)
            if getattr(rule, "content", None) is not None:
                _rewrite_urls(rule.content, base, section_base)
            result.append(rule.serialize())
        return "\n".join(result)

    def wrap(self, raw: str, body_html: str, path: str) -> str:
        root = ET.fromstring(raw)
        section_base = posixpath.dirname(path)
        css_parts = []
        for node in root.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "link" and "stylesheet" in node.get("rel", "").split():
                css = self._sheet(posixpath.normpath(posixpath.join(section_base, node.attrib["href"])), section_base)
            elif tag == "style":
                css = self._rules(tinycss2.parse_stylesheet(node.text or "", skip_comments=True, skip_whitespace=True), section_base, section_base, ())
            else:
                continue
            media = node.get("media")
            css_parts.append(f"@media {media} {{{css}}}" if media else css)
        # Original html/body classes are part of publisher selectors. Separate
        # elements preserve them without giving book CSS access to the app shell.
        def attrs(node: ET.Element) -> str:
            return "".join(f' {key.rsplit("}", 1)[-1]}="{html.escape(value, quote=True)}"' for key, value in node.attrib.items())

        body = root.find(".//{*}body")
        css = "\n".join(css_parts)
        return f'<epub-html{attrs(root)}><style>@scope {{\n{css}\n}}</style><epub-body{attrs(body)}>{body_html}</epub-body></epub-html>'
