"""Pure read-only catalog logic for the Innova GUInodes tree.

Nothing here touches a database, the network or the filesystem: the server and
the adapter hand in plain ``Node`` rows.

Two Innova columns are easy to confuse and are kept apart here:

* ``gui`` is the row *category*. Every main menu row shares ``gui = 1``, so
  ``gui`` never identifies a form.
* ``guiitem`` is the shared form item id. Menu nodes ``751`` and ``800`` both
  carry ``guiitem = 463`` and therefore open the same form; folder rows carry
  no ``guiitem`` and must never match a lookup.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping, Sequence

MAX_PAGE_SIZE = 200
MENU_GUI = 1
"""Category value shared by every main menu row (``gui`` is not a form id)."""

_MAX_ESCAPE_LAYERS = 4
_FORBIDDEN_DECLARATION = re.compile(r"<!(?:doctype|entity)", re.IGNORECASE)


@dataclass(frozen=True)
class Node:
    """One joined ``base_guinodes`` / ``base_guiitems`` row."""

    guinode: int
    parent: int | None
    gui: int | None
    sequence: int
    active: bool
    displayname: str
    guiitem: int | None = None
    controllerextclass: str | None = None
    xmldata: str | None = None


@dataclass(frozen=True)
class ReportField:
    control: str
    field: str
    format: str | None = None


@dataclass(frozen=True)
class ReportLayout:
    fields: tuple[ReportField, ...] = ()
    sql_detected: bool = False
    sql_length: int = 0


def _name(element: ET.Element) -> str:
    """Element name, unwrapping the ``<property name="...">`` convention."""
    if element.tag.lower() == "property":
        return (element.get("name") or "").strip()
    return element.tag


def _parse_document(text: str) -> ET.Element | None:
    candidate = text.strip()
    for _ in range(_MAX_ESCAPE_LAYERS):
        # ponytail: 4-line declaration guard mirrors pivot_diagnostics to avoid import cycle; extract if a third XML parser appears
        if _FORBIDDEN_DECLARATION.search(candidate):
            return None
        try:
            return ET.fromstring(candidate)
        except ET.ParseError:
            unescaped = html.unescape(candidate)
            if unescaped == candidate:
                return None
            candidate = unescaped
    return None


def _documents(xmldata: str, depth: int = _MAX_ESCAPE_LAYERS) -> list[ET.Element]:
    """Parse the payload plus every escaped XML document embedded in it.

    Real payloads nest an escaped ``XtraSerializer`` inside
    ``<DataRoot><Setup><GridLayout><GridLayout>``. Escaping is undone per layer
    and each layer is parsed as XML, so nested properties keep their parent.
    """
    if depth <= 0:
        return []
    root = _parse_document(xmldata)
    if root is None:
        return []
    documents = [root]
    for element in root.iter():
        text = (element.text or "").strip()
        if text:
            documents.extend(_documents(text, depth - 1))
    return documents


def _sql_length(documents: list[ET.Element]) -> tuple[bool, int]:
    """Report whether a ``Sql`` element exists, and its length only."""
    for root in documents:
        for element in root.iter():
            if _name(element).lower() == "sql":
                return True, len((element.text or "").strip())
    return False, 0


def _controls(root: ET.Element) -> list[ET.Element]:
    """Elements that declare a column, either as ``property`` or plain tag."""
    return [
        element
        for element in root.iter()
        if any(_name(child).lower() == "fieldname" for child in element)
    ]


def _report_field(control: ET.Element) -> ReportField | None:
    field_name: str | None = None
    fmt: str | None = None
    for element in control:
        name = _name(element).lower()
        if name == "fieldname" and field_name is None:
            field_name = (element.text or "").strip() or None
        elif name == "cellformat" and fmt is None:
            for nested in element:
                if _name(nested).lower() == "formatstring":
                    fmt = (nested.text or "").strip() or None
                    break
    if not field_name:
        return None
    return ReportField(control=_name(control), field=field_name, format=fmt)


def parse_layout(xmldata: str | None) -> ReportLayout:
    """Read report fields out of the embedded GridLayout payload.

    ``ItemNN`` properties carry the column definition; ``FieldName`` names the
    data field and ``CellFormat/FormatString`` holds its display format. An
    embedded ``Sql`` element is reported as a flag and a length only: the
    statement itself is never returned, and this module never executes it.
    """
    if not xmldata or not xmldata.strip():
        return ReportLayout()

    documents = _documents(xmldata)
    fields: list[ReportField] = []
    seen: set[tuple[str, str, str | None]] = set()
    for root in documents:
        for control in _controls(root):
            field = _report_field(control)
            if field is None:
                continue
            key = (field.control, field.field, field.format)
            if key in seen:
                continue
            seen.add(key)
            fields.append(field)

    sql_detected, sql_length = _sql_length(documents)
    return ReportLayout(
        fields=tuple(fields), sql_detected=sql_detected, sql_length=sql_length
    )


def is_menu_node(node: Node) -> bool:
    """True for menu rows: ``gui`` is the category column, not a form id."""
    return node.gui == MENU_GUI


def _tree(nodes: Iterable[Node]) -> list[tuple[Node, int, tuple[str, ...]]]:
    """Depth-first walk of the active menu nodes, with depth and ancestry path."""
    active = [node for node in nodes if node.active and is_menu_node(node)]
    known = {node.guinode for node in active}
    children: dict[int | None, list[Node]] = {}
    for node in active:
        root = node.parent if node.parent in known else None
        children.setdefault(root, []).append(node)
    for group in children.values():
        group.sort(key=lambda node: (node.sequence, node.guinode))

    ordered: list[tuple[Node, int, tuple[str, ...]]] = []
    seen: set[int] = set()

    def walk(node: Node, depth: int, path: tuple[str, ...]) -> None:
        if node.guinode in seen:
            return
        seen.add(node.guinode)
        trail = path + (node.displayname,)
        ordered.append((node, depth, trail))
        for child in children.get(node.guinode, ()):
            walk(child, depth + 1, trail)

    for node in children.get(None, ()):
        walk(node, 0, ())
    for node in sorted(active, key=lambda item: (item.sequence, item.guinode)):
        walk(node, 0, ())
    return ordered


XmlLoader = Callable[[Sequence[int]], Mapping[int, str | None]]


def _entry(node: Node, depth: int, path: tuple[str, ...], xmldata: str | None) -> dict:
    layout = parse_layout(xmldata)
    return {
        "guinode": node.guinode,
        "name": node.displayname,
        "parent": node.parent,
        "depth": depth,
        "path": list(path),
        "gui": node.gui,
        "guiitem": node.guiitem,
        "form": node.controllerextclass,
        "sql_detected": layout.sql_detected,
    }


def _as_int(value: object, default: int) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _visible_entries(
    visible: list[tuple[Node, int, tuple[str, ...]]],
    xml_loader: XmlLoader | None,
) -> list[dict]:
    if xml_loader is None:
        return [
            _entry(node, depth, path, node.xmldata)
            for node, depth, path in visible
        ]
    guiitems = tuple(
        dict.fromkeys(
            node.guiitem for node, _, _ in visible if node.guiitem is not None
        )
    )
    xml_by_item = xml_loader(guiitems) if guiitems else {}
    return [
        _entry(
            node,
            depth,
            path,
            xml_by_item.get(node.guiitem) if node.guiitem is not None else None,
        )
        for node, depth, path in visible
    ]


def _page(
    tree: list[tuple[Node, int, tuple[str, ...]]],
    page: int,
    page_size: int,
    xml_loader: XmlLoader | None,
) -> dict:
    page = max(1, _as_int(page, 1))
    page_size = min(MAX_PAGE_SIZE, max(1, _as_int(page_size, 25)))
    start = (page - 1) * page_size
    total = len(tree)
    visible = tree[start : start + page_size]
    return {
        "page": page,
        "page_size": page_size,
        "total": total,
        "items": _visible_entries(visible, xml_loader),
        "has_more": start + page_size < total,
    }


def menu_page(
    nodes: Iterable[Node],
    page: int = 1,
    page_size: int = 25,
    *,
    xml_loader: XmlLoader | None = None,
) -> dict:
    """Page the active menu tree in display order, carrying ancestry."""
    return _page(_tree(nodes), page, page_size, xml_loader)


def menu_search(
    nodes: Iterable[Node],
    query: str,
    page: int = 1,
    page_size: int = 25,
    *,
    xml_loader: XmlLoader | None = None,
) -> dict:
    """Search active nodes by display name or form class, in display order."""
    needle = str(query or "").strip().casefold()
    matching = [
        entry
        for entry in _tree(nodes)
        if not needle
        or needle in entry[0].displayname.casefold()
        or needle in (entry[0].controllerextclass or "").casefold()
    ]
    return _page(matching, page, page_size, xml_loader)


def form_view(nodes: Iterable[Node], guiitem: int | None) -> dict:
    """Resolve one shared form item across every menu node that opens it.

    ``guiitem`` is the join key, so ``guiitem = 463`` returns nodes ``751`` and
    ``800`` whatever their ``gui`` category is. A missing ``guiitem`` (a folder)
    matches nothing.
    """
    empty = {
        "guiitem": guiitem,
        "name": None,
        "nodes": [],
        "references": [],
        "forms": [],
        "fields": [],
        "sql_detected": False,
        "sql_length": 0,
    }
    if guiitem is None:
        return empty

    matching = sorted(
        (node for node in nodes if node.guiitem == guiitem),
        key=lambda node: (node.sequence, node.guinode),
    )
    if not matching:
        return empty

    fields: list[dict] = []
    seen: set[tuple[str, str | None]] = set()
    sql_detected = False
    sql_length = 0
    for node in matching:
        layout = parse_layout(node.xmldata)
        sql_detected = sql_detected or layout.sql_detected
        sql_length = max(sql_length, layout.sql_length)
        for item in layout.fields:
            key = (item.field, item.format)
            if key in seen:
                continue
            seen.add(key)
            fields.append(
                {"control": item.control, "field": item.field, "format": item.format}
            )

    references = [
        {
            "guinode": node.guinode,
            "name": node.displayname,
            "parent": node.parent,
            "gui": node.gui,
            "guiitem": node.guiitem,
            "form": node.controllerextclass,
            "active": node.active,
        }
        for node in matching
    ]
    return {
        "guiitem": guiitem,
        "name": matching[0].displayname,
        "nodes": [node.guinode for node in matching],
        "references": references,
        "forms": sorted({node.controllerextclass for node in matching if node.controllerextclass}),
        "fields": fields,
        "sql_detected": sql_detected,
        "sql_length": sql_length,
    }
