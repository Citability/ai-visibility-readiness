"""JSON-LD node walking shared by the structured-data checks (1.3, 2.2)."""

from __future__ import annotations

from typing import Any, Iterator

# Types Google and schema.org do not expect a top-level `name` on: they are
# containers or navigation, identified by their children.
NAME_NOT_REQUIRED = {
    "FAQPage", "BreadcrumbList", "ItemList", "ListItem", "Question", "Answer",
    "WebSite", "WebPage", "SearchAction", "ImageObject", "EntryPoint",
    "ReadAction", "SiteNavigationElement", "PropertyValue",
}


def iter_schema_nodes(data: Any) -> Iterator[dict]:
    """Yield every top-level JSON-LD node: walks lists and @graph (nested too)."""
    if isinstance(data, list):
        for item in data:
            yield from iter_schema_nodes(item)
    elif isinstance(data, dict):
        if "@type" in data:
            yield data
        graph = data.get("@graph")
        if graph is not None:
            yield from iter_schema_nodes(graph)


def node_types(node: dict) -> list[str]:
    """@type as a list of strings (it may be a string or a list)."""
    t = node.get("@type")
    if isinstance(t, str):
        return [t]
    if isinstance(t, list):
        return [x for x in t if isinstance(x, str)]
    return []


def needs_name(node: dict) -> bool:
    """True when at least one of the node's types is expected to carry `name`."""
    types = node_types(node)
    return bool(types) and not all(t in NAME_NOT_REQUIRED for t in types)
