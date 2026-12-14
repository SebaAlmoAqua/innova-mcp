"""MCP stdio server exposing the read-only Innova catalog.

Four tools, no arbitrary SQL: paged menu, menu search, form/report field
lookup and verified Cosecha definition inspection. Run with ``--demo`` for
the synthetic catalog.
"""

from __future__ import annotations

import argparse
from typing import Callable, Protocol, Sequence

from mcp.server.mcpserver import MCPServer

from . import __version__, catalog, cosecha
from .adapter import CatalogUnavailable, SqlCatalog
from .catalog import Node
from .demo import DemoCatalog

INSTRUCTIONS = (
    "Read-only historical Innova catalog (historico_magallanes). "
    "Use menu_list to page the active menu tree with ancestry, menu_search to "
    "find a node by name or form class, form_lookup to resolve the shared "
    "form item identified by guiitem (or by guinode) and its report fields, "
    "and cosecha_definition to inspect the verified item 285 Cosecha filters "
    "and SQL hash metadata. Embedded SQL is never executed, and cosecha SQL "
    "text is only returned with local env opt-in plus an explicit request."
)


class Source(Protocol):
    def menu(self) -> Sequence[Node]: ...

    def form(self, guiitem: int | None) -> Sequence[Node]: ...


class _Unconfigured:
    """Used when the operator did not opt in to a live database."""

    _detail = (
        "INNOVA_SERVER is not set; set it to read historico_magallanes, "
        "or start the server with --demo for synthetic data"
    )

    def menu(self) -> Sequence[Node]:
        raise CatalogUnavailable(self._detail)

    def form(self, guiitem: int | None) -> Sequence[Node]:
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

    @server.tool(
        description="Page the active Innova menu tree in display order, with depth and ancestry path."
    )
    def menu_list(page: int = 1, page_size: int = 25) -> dict:
        return safe(lambda: catalog.menu_page(source.menu(), page, page_size))

    @server.tool(
        description="Search active Innova menu nodes by display name or form class."
    )
    def menu_search(query: str, page: int = 1, page_size: int = 25) -> dict:
        return safe(lambda: catalog.menu_search(source.menu(), query, page, page_size))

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
                nodes = [n for n in source.menu() if n.guinode == guinode and n.active]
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
