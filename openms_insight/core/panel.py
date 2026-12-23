"""What a view tells the page about itself for the panel view.

In full screen a view can show its whole panel: every view on the page linked to
it through the selection state, arranged side by side (see
``js/packages/views/src/utils/panel``). Two views are linked when they name a common
identifier, as a filter, as interactivity, as a multi-selection or as a shared
zoom; the panel is every view reachable that way.

The view gets this as its ``panel`` argument. It holds nothing of the host, so
any host that puts views on one page can arrange them.
"""

from __future__ import annotations

import re
from typing import Any

# Class names read as words in the tile's header ("SequenceView" -> "Sequence view")
_WORD = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _title(component: Any) -> str:
    title = getattr(component, "_title", None)
    if isinstance(title, str) and title.strip():
        return title.strip()
    words = _WORD.sub(" ", type(component).__name__).split(" ")
    return " ".join([words[0], *(word.lower() for word in words[1:])])


def panel_identifiers(component: Any) -> list[str]:
    """The identifiers that link this component to others, sorted."""
    names: set[str] = set()
    for attribute in ("_filters", "_interactivity", "_multi_select"):
        mapping = getattr(component, attribute, None)
        if isinstance(mapping, dict):
            names.update(str(name) for name in mapping)
    zoom = getattr(component, "_zoom_identifier", None)
    if isinstance(zoom, str) and zoom:
        names.add(zoom)
    return sorted(names)


def panel_args(component: Any, key: str) -> dict[str, Any]:
    """The ``panel`` argument of a view: its key, title and linking identifiers."""
    return {
        "key": key,
        "title": _title(component),
        "identifiers": panel_identifiers(component),
    }
