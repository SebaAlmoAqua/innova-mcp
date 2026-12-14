"""MCP stdio server exposing the read-only Innova catalog.

Eleven tools, no arbitrary SQL: paged menu, menu search, form/report field
lookup, verified Cosecha definition inspection, opt-in bounded Cosecha
execution, read-only SQL Server table, column and approximate row-count
metadata, and bounded read-only plant lookups for materials, orders and lots.
Run with ``--demo`` for the synthetic catalog.
"""

from __future__ import annotations

import argparse
from typing import Annotated, Any, Callable, Protocol, Sequence

from mcp.server.mcpserver import MCPServer
from pydantic import BeforeValidator

from . import __version__, catalog, cosecha, plant_lookups, sql_catalog
from .adapter import CatalogUnavailable, QueryResult, SqlCatalog
from .catalog import Node, XmlLoader
from .demo import DemoCatalog
from .sql_catalog import SqlColumn, SqlRowCount, SqlTable

INSTRUCTIONS = (
    "Read-only historical Innova catalog (historico_magallanes). "
    "Use menu_list to page the active menu tree with ancestry, menu_search to "
    "find a node by name or form class, form_lookup to resolve the shared "
    "form item identified by guiitem (or by guinode) and its report fields, "
    "cosecha_definition to inspect the verified item 285 Cosecha filters and "
    "SQL hash metadata, and cosecha_run to execute the verified item 285 "
    "SELECT with validated parameterized filters and row bounds. "
    "Use sql_tables, sql_columns and sql_count for bounded read-only SQL "
    "Server schema metadata; sql_count returns an approximate row count from "
    "sys.partitions, not an exact COUNT(*). There is no arbitrary SQL "
    "endpoint. Embedded SQL is never executed except through cosecha_run "
    "after local env opt-in (INNOVA_COSECHA_RUN); cosecha_run never returns "
    "SQL text, and cosecha SQL text is only returned by cosecha_definition "
    "with local env opt-in plus an explicit request. "
    "Use material_lookup, order_lookup and lot_lookup for bounded, "
    "parameterized read-only plant lookups against the historical replica; "
    "verify live Innova before operational changes."
)


def _reject_boolean_as_invalid_int(value: Any) -> Any:
    # MCP argument models coerce booleans to integers; map them to an invalid
    # integer so typed validation rejects them instead of executing.
    return -1 if isinstance(value, bool) else value


_ToolInt = Annotated[int, BeforeValidator(_reject_boolean_as_invalid_int)]


class Source(Protocol):
    def menu(self) -> Sequence[Node]: ...

    def form(self, guiitem: int | None) -> Sequence[Node]: ...

    def sql_tables(
        self,
        *,
        schema: str | None = None,
        query: str | None = None,
        page: int = 1,
        page_size: int = 25,
    ) -> tuple[list[SqlTable], bool]: ...

    def sql_columns(self, *, schema: str, table: str) -> list[SqlColumn]: ...

    def sql_count(self, *, schema: str, table: str) -> SqlRowCount | None: ...

    def execute_readonly(
        self, statement: str, params: Sequence[Any] = (), *, max_rows: int = 100
    ) -> QueryResult: ...

    def material_lookup(
        self, request: plant_lookups.MaterialLookupRequest
    ) -> tuple[list[plant_lookups.MaterialRecord], bool]: ...

    def order_lookup(
        self, request: plant_lookups.OrderLookupRequest
    ) -> tuple[list[plant_lookups.OrderRecord], bool]: ...

    def lot_lookup(
        self, request: plant_lookups.LotLookupRequest
    ) -> tuple[list[plant_lookups.LotRecord], bool]: ...


class _Unconfigured:
    """Used when the operator did not opt in to a live database."""

    _detail = (
        "INNOVA_SERVER is not set; set it to read historico_magallanes, "
        "or start the server with --demo for synthetic data"
    )

    def menu(self) -> Sequence[Node]:
        raise CatalogUnavailable(self._detail)

    def menu_index(self) -> Sequence[Node]:
        raise CatalogUnavailable(self._detail)

    def item_xml(self, guiitems: Sequence[int]) -> dict[int, str | None]:
        raise CatalogUnavailable(self._detail)

    def form(self, guiitem: int | None) -> Sequence[Node]:
        raise CatalogUnavailable(self._detail)

    def sql_tables(
        self,
        *,
        schema: str | None = None,
        query: str | None = None,
        page: int = 1,
        page_size: int = 25,
    ) -> tuple[list[SqlTable], bool]:
        raise CatalogUnavailable(self._detail)

    def sql_columns(self, *, schema: str, table: str) -> list[SqlColumn]:
        raise CatalogUnavailable(self._detail)

    def sql_count(self, *, schema: str, table: str) -> SqlRowCount | None:
        raise CatalogUnavailable(self._detail)

    def execute_readonly(
        self, statement: str, params: Sequence[Any] = (), *, max_rows: int = 100
    ) -> QueryResult:
        raise CatalogUnavailable(self._detail)

    def material_lookup(
        self, request: plant_lookups.MaterialLookupRequest
    ) -> tuple[list[plant_lookups.MaterialRecord], bool]:
        raise CatalogUnavailable(self._detail)

    def order_lookup(
        self, request: plant_lookups.OrderLookupRequest
    ) -> tuple[list[plant_lookups.OrderRecord], bool]:
        raise CatalogUnavailable(self._detail)

    def lot_lookup(
        self, request: plant_lookups.LotLookupRequest
    ) -> tuple[list[plant_lookups.LotRecord], bool]:
        raise CatalogUnavailable(self._detail)


def build_server(source: Source) -> MCPServer:
    server = MCPServer(
        name="innova-reader", version=__version__, instructions=INSTRUCTIONS
    )

    def safe(action: Callable[[], dict]) -> dict:
        try:
            return action()
        except CatalogUnavailable as exc:
            return {"error": "catalog_unavailable", "detail": str(exc)}

    def menu_source() -> tuple[Sequence[Node], XmlLoader | None]:
        menu_index = getattr(source, "menu_index", None)
        item_xml = getattr(source, "item_xml", None)
        if callable(menu_index) and callable(item_xml):
            return menu_index(), item_xml
        return source.menu(), None

    def index_nodes() -> Sequence[Node]:
        menu_index = getattr(source, "menu_index", None)
        if callable(menu_index):
            return menu_index()
        return source.menu()

    @server.tool(
        description="Page the active Innova menu tree in display order, with depth and ancestry path."
    )
    def menu_list(page: int = 1, page_size: int = 25) -> dict:
        def action() -> dict:
            nodes, xml_loader = menu_source()
            return catalog.menu_page(
                nodes, page, page_size, xml_loader=xml_loader
            )

        return safe(action)

    @server.tool(
        description="Search active Innova menu nodes by display name or form class."
    )
    def menu_search(query: str, page: int = 1, page_size: int = 25) -> dict:
        def action() -> dict:
            nodes, xml_loader = menu_source()
            return catalog.menu_search(
                nodes, query, page, page_size, xml_loader=xml_loader
            )

        return safe(action)

    @server.tool(
        description=(
            "Resolve a shared form and its report fields from a form item id "
            "(guiitem) or a menu node id (guinode). gui is the row category "
            "and is not a form id."
        )
    )
    def form_lookup(guiitem: int | None = None, guinode: int | None = None) -> dict:
        def resolve() -> dict:
            target = guiitem
            if target is None:
                if guinode is None:
                    return {
                        "error": "invalid_request",
                        "detail": "provide guiitem or guinode",
                    }
                nodes = [n for n in index_nodes() if n.guinode == guinode and n.active]
                if not nodes:
                    return {
                        "error": "not_found",
                        "detail": f"menu node {guinode} not found",
                    }
                if nodes[0].guiitem is None:
                    return {
                        "error": "not_a_form",
                        "detail": f"menu node {guinode} has no form",
                    }
                target = nodes[0].guiitem
            return catalog.form_view(source.form(target), target)

        return safe(resolve)

    @server.tool(
        description=(
            "Inspect the verified historical Cosecha definition for guiitem 285: "
            "typed lot and registration filters plus SQL SHA-256 and length. "
            "Full SQL requires local opt-in and include_sql=true; it is never executed."
        )
    )
    def cosecha_definition(include_sql: bool = False) -> dict:
        def inspect() -> dict:
            try:
                definition = cosecha.resolve_verified_definition(
                    source.form(cosecha.COSECHA_GUIITEM)
                )
            except cosecha.CosechaDefinitionError as exc:
                return {"error": exc.code, "detail": str(exc)}
            return cosecha.definition_metadata(
                definition,
                include_sql=include_sql,
                exposure_allowed=cosecha.sql_disclosure_allowed(),
            )

        return safe(inspect)

    @server.tool(
        description=(
            "Execute the verified historical item 285 Cosecha SELECT with "
            "validated parameterized filters. Requires local INNOVA_COSECHA_RUN "
            "opt-in; accepts a server-local registration window and/or a lot, "
            "with a bounded row limit. Never returns SQL text."
        )
    )
    def cosecha_run(
        start: str | None = None,
        end: str | None = None,
        lot: _ToolInt | None = None,
        max_rows: _ToolInt = cosecha.DEFAULT_MAX_ROWS,
    ) -> dict:
        if not cosecha.sql_execution_allowed():
            return {
                "error": "execution_disabled",
                "detail": (
                    "Set INNOVA_COSECHA_RUN=1 to enable verified historical "
                    "Cosecha execution."
                ),
            }
        try:
            request = cosecha.parse_query_request(
                start=start, end=end, lot=lot, max_rows=max_rows
            )
        except cosecha.CosechaQueryError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def execute() -> dict:
            try:
                definition = cosecha.resolve_verified_definition(
                    source.form(cosecha.COSECHA_GUIITEM)
                )
                prepared = cosecha.prepare_verified_query(definition, request)
            except cosecha.CosechaDefinitionError as exc:
                return {"error": exc.code, "detail": str(exc)}
            result = source.execute_readonly(
                prepared.sql, prepared.params, max_rows=request.max_rows
            )
            return {
                "guiitem": cosecha.COSECHA_GUIITEM,
                "sql_sha256": prepared.sql_sha256,
                "filters": {
                    "start": (
                        request.start.isoformat()
                        if request.start is not None
                        else None
                    ),
                    "end": (
                        request.end.isoformat() if request.end is not None else None
                    ),
                    "lot": request.lot,
                    "timezone": "server_local",
                },
                "columns": list(result.columns),
                "rows": [dict(row) for row in result.rows],
                "row_count": len(result.rows),
                "max_rows": request.max_rows,
                "truncated": result.truncated,
                "warning": (
                    "Read-only historical NOLOCK query; not a transactional "
                    "snapshot and UI parity is pending."
                ),
            }

        return safe(execute)

    @server.tool(
        description=(
            "Page read-only SQL Server table metadata from sys.tables with "
            "optional schema and table-name filters. Metadata only; there is "
            "no arbitrary SQL endpoint."
        )
    )
    def sql_tables(
        query: str | None = None,
        schema: str | None = None,
        page: _ToolInt = 1,
        page_size: _ToolInt = sql_catalog.DEFAULT_TABLES_PAGE_SIZE,
    ) -> dict:
        try:
            request = sql_catalog.parse_tables_request(
                query=query, schema=schema, page=page, page_size=page_size
            )
        except sql_catalog.SqlCatalogError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def action() -> dict:
            tables, has_more = source.sql_tables(
                schema=request.schema,
                query=request.query,
                page=request.page,
                page_size=request.page_size,
            )
            return sql_catalog.tables_view(tables, request, has_more=has_more)

        return safe(action)

    @server.tool(
        description=(
            "Read read-only SQL Server column metadata for one table from "
            "sys.columns, with bounded pagination."
        )
    )
    def sql_columns(
        table: str,
        schema: str = sql_catalog.DEFAULT_SCHEMA,
        page: _ToolInt = 1,
        page_size: _ToolInt = sql_catalog.DEFAULT_COLUMNS_PAGE_SIZE,
    ) -> dict:
        try:
            request = sql_catalog.parse_columns_request(
                schema=schema, table=table, page=page, page_size=page_size
            )
        except sql_catalog.SqlCatalogError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def action() -> dict:
            columns = source.sql_columns(schema=request.schema, table=request.table)
            try:
                return sql_catalog.columns_view(columns, request)
            except sql_catalog.SqlCatalogError as exc:
                return {"error": exc.code, "detail": str(exc)}

        return safe(action)

    @server.tool(
        description=(
            "Return an approximate row count for one table from "
            "sys.partitions (index_id IN (0, 1)), not an exact COUNT(*)."
        )
    )
    def sql_count(
        table: str,
        schema: str = sql_catalog.DEFAULT_SCHEMA,
    ) -> dict:
        try:
            target = sql_catalog.parse_table_target(schema=schema, table=table)
        except sql_catalog.SqlCatalogError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def action() -> dict:
            row_count = source.sql_count(schema=target.schema, table=target.table)
            try:
                return sql_catalog.count_view(row_count, target)
            except sql_catalog.SqlCatalogError as exc:
                return {"error": exc.code, "detail": str(exc)}

        return safe(action)

    @server.tool(
        description=(
            "Page read-only historical replica materials with optional "
            "packaging lines. Bounded, parameterized lookup; verify live "
            "Innova before operational changes."
        )
    )
    def material_lookup(
        query: str | None = None,
        code: str | None = None,
        material: _ToolInt | None = None,
        active_only: bool = True,
        include_packaging: bool = True,
        page: _ToolInt = 1,
        page_size: _ToolInt = plant_lookups.DEFAULT_PAGE_SIZE,
    ) -> dict:
        try:
            request = plant_lookups.parse_material_request(
                material=material,
                code=code,
                query=query,
                active_only=active_only,
                include_packaging=include_packaging,
                page=page,
                page_size=page_size,
            )
        except plant_lookups.PlantLookupError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def action() -> dict:
            records, has_more = source.material_lookup(request)
            return plant_lookups.materials_view(
                records, request, has_more=has_more
            )

        return safe(action)

    @server.tool(
        description=(
            "Page read-only historical replica production orders with "
            "optional bounded order lines. Bounded, parameterized lookup; "
            "verify live Innova before operational changes."
        )
    )
    def order_lookup(
        code: str | None = None,
        order: _ToolInt | None = None,
        material: _ToolInt | None = None,
        material_code: str | None = None,
        query: str | None = None,
        active_only: bool = True,
        include_lines: bool = True,
        page: _ToolInt = 1,
        page_size: _ToolInt = plant_lookups.DEFAULT_PAGE_SIZE,
    ) -> dict:
        try:
            request = plant_lookups.parse_order_request(
                order=order,
                code=code,
                material=material,
                material_code=material_code,
                query=query,
                active_only=active_only,
                include_lines=include_lines,
                page=page,
                page_size=page_size,
            )
        except plant_lookups.PlantLookupError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def action() -> dict:
            records, has_more = source.order_lookup(request)
            return plant_lookups.orders_view(
                records, request, has_more=has_more
            )

        return safe(action)

    @server.tool(
        description=(
            "Page read-only historical replica lots, newest first. Bounded, "
            "parameterized lookup; verify live Innova before operational "
            "changes."
        )
    )
    def lot_lookup(
        lot: _ToolInt | None = None,
        code: str | None = None,
        query: str | None = None,
        active_only: bool = False,
        page: _ToolInt = 1,
        page_size: _ToolInt = plant_lookups.DEFAULT_PAGE_SIZE,
    ) -> dict:
        try:
            request = plant_lookups.parse_lot_request(
                lot=lot,
                code=code,
                query=query,
                active_only=active_only,
                page=page,
                page_size=page_size,
            )
        except plant_lookups.PlantLookupError as exc:
            return {"error": exc.code, "detail": str(exc)}

        def action() -> dict:
            records, has_more = source.lot_lookup(request)
            return plant_lookups.lots_view(records, request, has_more=has_more)

        return safe(action)

    return server


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="innova-reader", description=__doc__)
    parser.add_argument(
        "--demo",
        action="store_true",
        help="serve the synthetic catalog instead of reading Innova",
    )
    args = parser.parse_args(argv)

    if args.demo:
        build_server(DemoCatalog()).run()
        return 0

    live = SqlCatalog.from_env()
    build_server(live if live is not None else _Unconfigured()).run()
    return 0
