from __future__ import annotations

from collections.abc import Iterator
from xml.etree import ElementTree as ET

TEXT_BLOCK_TAGS = {"p", "div", "section", "article", "pre", "li", "blockquote", "dt", "dd", "h1", "h2", "h3", "h4", "h5", "h6", "figcaption", "td", "th"}
MEDIA_TAGS = {"img", "svg", "video", "audio", "canvas", "iframe", "object", "embed"}
SKIP_TEXT_TAGS = {"script", "style", "rt", "rp"}


def local_name(tag: object) -> str:
    return str(tag).rsplit("}", 1)[-1].lower()


def strip_xml_namespace(value: object) -> str:
    raw = str(value)
    return raw.rsplit("}", 1)[-1] if "}" in raw else raw


def strip_element_namespaces(node: ET.Element) -> None:
    node.tag = strip_xml_namespace(node.tag)
    node.attrib = {
        strip_xml_namespace(key): value
        for key, value in node.attrib.items()
    }
    for child in list(node):
        strip_element_namespaces(child)


def has_class(node: ET.Element, class_name: str) -> bool:
    return class_name in set(str(node.get("class") or "").split())


def is_gaiji_image(node: ET.Element) -> bool:
    return local_name(node.tag) == "img" and any(
        has_class(node, class_name)
        for class_name in ("gaiji", "gaiji-line", "gaiji-wide")
    )


def visible_text_slots(
    node: ET.Element, parent: ET.Element | None = None,
) -> Iterator[tuple[ET.Element, ET.Element | None, str, str]]:
    """Yield the visible text in order, including its original DOM location."""
    if local_name(node.tag) in SKIP_TEXT_TAGS:
        return
    if is_gaiji_image(node):
        if alt := node.get("alt"):
            yield node, parent, "alt", alt
        return
    if node.text:
        yield node, parent, "text", node.text
    for child in node:
        yield from visible_text_slots(child, node)
        if child.tail:
            yield child, node, "tail", child.tail


def iter_visible_text(node: ET.Element) -> list[str]:
    return [text for _, _, _, text in visible_text_slots(node)]


def contains_nested_text_block(element: ET.Element) -> bool:
    for descendant in element.iter():
        if descendant is element:
            continue
        if local_name(descendant.tag) in TEXT_BLOCK_TAGS:
            return True
    return False


def looks_like_media_block(node: ET.Element) -> bool:
    tag = local_name(node.tag)
    if tag not in MEDIA_TAGS:
        return False
    if tag == "img":
        if is_gaiji_image(node):
            return False
        return bool(node.get("src") or node.get("srcset"))
    if tag == "object":
        return bool(node.get("data"))
    if tag == "iframe":
        return bool(node.get("src"))
    return True
