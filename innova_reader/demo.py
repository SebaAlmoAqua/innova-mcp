"""Synthetic catalog used by ``--demo`` and by the tests.

The shape mirrors the read-only Innova query: every row joins
``dbo.base_guinodes`` with ``dbo.base_guiitems``. ``gui`` is the row category
(``1`` for every main menu row) and ``guiitem`` is the shared form item id.
Values are invented; no production data is embedded here.
"""

from __future__ import annotations

import html
from dataclasses import replace
from typing import Sequence

from .adapter import CatalogUnavailable, QueryResult
from .catalog import MENU_GUI, Node, parse_layout


def _layout(
    items: tuple[tuple[str, str, str | None], ...], sql: str | None = None
) -> str:
    """Build a payload shaped like the stored ``DataRoot/Setup`` document.

    The ``XtraSerializer`` grid is escaped inside ``GridLayout/GridLayout`` and
    an embedded ``Sql`` statement sits next to it as a plain element.
    """
    properties = []
    for control, field_name, fmt in items:
        cell = (
            f'<property name="CellFormat"><property name="FormatString">{fmt}</property></property>'
            if fmt
            else ""
        )
        properties.append(
            f'<property name="{control}"><property name="FieldName">{field_name}</property>{cell}</property>'
        )
    serializer = (
        f'<XtraSerializer version="1.0"><property name="Root">{"".join(properties)}</property></XtraSerializer>'
    )
    statement = f"<Sql>{html.escape(sql, quote=False)}</Sql>" if sql else ""
    return (
        "<DataRoot><Setup>"
        f"{statement}"
        "<GridLayout><GridLayout>"
        f"{html.escape(serializer, quote=False)}"
        "</GridLayout></GridLayout>"
        "</Setup></DataRoot>"
    )


def demo_nodes() -> tuple[Node, ...]:
    """Return a deterministic catalog covering the named modules."""
    return (
        Node(100, None, MENU_GUI, 10, True, "Producción"),
        Node(
            751,
            100,
            MENU_GUI,
            10,
            True,
            "Órdenes de Producción",
            463,
            "TFrmProductionOrders",
            _layout((("Item13", "NRO_ORDEN", "d"),)),
        ),
        Node(760, 100, MENU_GUI, 20, True, "Registro de Captura", 9005, "TFrmCatch", None),
        Node(200, None, MENU_GUI, 20, True, "Informes"),
        Node(
            800,
            200,
            MENU_GUI,
            10,
            True,
            "Producción por período",
            463,
            "TFrmProductionOrders",
            _layout(
                (
                    ("Item21", "FECHA", None),
                    ("Item13", "NRO_ORDEN", "d"),
                    ("Item30", "PESO_NETO", "n2"),
                )
            ),
        ),
        Node(
            493,
            200,
            MENU_GUI,
            20,
            True,
            "Guías de Despacho",
            285,
            "TFrmDispatchNotes",
            _layout((("Item5", "GUIA", None),)),
        ),
        Node(300, None, MENU_GUI, 30, True, "Clientes"),
        Node(
            810,
            300,
            MENU_GUI,
            10,
            True,
            "Parámetros de Clientes",
            9010,
            "TFrmCustomerParams",
            _layout(
                (("Item12", "COD_CLIENTE", None), ("Item15", "NOMBRE", None)),
                sql="SELECT COD_CLIENTE, NOMBRE FROM CLIENTES WHERE ACTIVO = 1",
            ),
        ),
        Node(400, None, MENU_GUI, 40, True, "Configuración"),
        Node(820, 400, MENU_GUI, 10, True, "Impresoras", 9020, "TFrmPrinters", None),
        Node(830, 400, MENU_GUI, 20, True, "Editor de Menú", 9030, "TFrmMenuEditor", None),
        Node(835, 400, MENU_GUI, 30, True, "Diseños", 9040, "TFrmLayouts", None),
        Node(840, 400, MENU_GUI, 40, False, "Editor heredado", 9041, "TFrmLegacyEditor", None),
        Node(900, None, 7, 50, True, "Lote 900 / 21-05", None, "TFrmLotRecord", None),
    )


def _payload_score(xmldata: str | None) -> tuple[bool, bool]:
    if not xmldata or not xmldata.strip():
        return (False, False)
    return (parse_layout(xmldata).sql_detected, True)


class DemoCatalog:
    """In-memory catalog with the same seam as the read-only adapter."""

    def __init__(self, nodes: tuple[Node, ...] | None = None) -> None:
        self._nodes = demo_nodes() if nodes is None else nodes

    def menu(self) -> tuple[Node, ...]:
        return self._nodes

    def menu_index(self) -> tuple[Node, ...]:
        return tuple(replace(node, xmldata=None) for node in self._nodes)

    def item_xml(self, guiitems: Sequence[int | None]) -> dict[int, str | None]:
        ordered: list[int] = []
        for item in guiitems:
            if item is None:
                continue
            if isinstance(item, bool) or not isinstance(item, int):
                raise ValueError("guiitems must contain integer ids or None")
            ordered.append(item)
        requested = list(dict.fromkeys(ordered))
        result: dict[int, str | None] = {}
        for guiitem in requested:
            candidates = [node for node in self._nodes if node.guiitem == guiitem]
            if not candidates:
                continue
            best = candidates[0]
            best_score = _payload_score(best.xmldata)
            for node in candidates[1:]:
                score = _payload_score(node.xmldata)
                if score > best_score:
                    best = node
                    best_score = score
            result[guiitem] = best.xmldata
        return result

    def form(self, guiitem: int | None) -> tuple[Node, ...]:
        if guiitem is None:
            return ()
        return tuple(node for node in self._nodes if node.guiitem == guiitem)

    def execute_readonly(
        self, statement: str, params=(), *, max_rows: int = 100
    ) -> QueryResult:
        raise CatalogUnavailable(
            "Historical Cosecha execution is unavailable in demo mode"
        )
