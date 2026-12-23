"""Annotations a view shares with other components (e.g. SequenceView's
matched fragments, read by a LinePlot), kept per session for any host.

A view sends them with the protocol's ``annotate`` message; the host stores them
here, and a component reads them with ``get_component_annotations``.
"""

from __future__ import annotations

import base64
from typing import Any

import polars as pl

from .session import get_session_store

_COMPONENT_ANNOTATIONS_KEY = "_svc_component_annotations"
# Keys of the views whose annotations a component read: a change of those reruns
# (or redraws) the page, a change nobody reads does not
_ANNOTATION_READERS_KEY = "_svc_annotation_readers"


def _store_component_annotations(
    component_key: str, annotations: dict[str, Any] | None
) -> bool:
    """Store the annotations of view ``component_key`` (None clears them).

    Returns whether a component reads them and they changed.
    """
    store = get_session_store()
    held = store.setdefault(_COMPONENT_ANNOTATIONS_KEY, {})
    changed = held.get(component_key) != annotations
    held[component_key] = annotations
    return changed and component_key in store.get(_ANNOTATION_READERS_KEY, ())


def get_component_annotations(component_key: str | None) -> pl.DataFrame | None:
    """The annotations view ``component_key`` sent, as a DataFrame, or None."""
    if component_key is None:
        return None
    store = get_session_store()
    store.setdefault(_ANNOTATION_READERS_KEY, set()).add(component_key)
    annotations = store.get(_COMPONENT_ANNOTATIONS_KEY, {}).get(component_key)
    if annotations is None:
        return None
    try:
        # {peak_id: [...], highlight_color: [...], annotation: [...]}
        return pl.DataFrame(annotations)
    except Exception:
        return None


def clear_component_annotations() -> None:
    """Clear all component annotations."""
    store = get_session_store()
    if _COMPONENT_ANNOTATIONS_KEY in store:
        store[_COMPONENT_ANNOTATIONS_KEY].clear()


def decode_annotations(payload: dict[str, str]) -> dict[str, list[Any]] | None:
    """An ``annotate`` message's table as column lists; None for no rows."""
    import pyarrow as pa

    raw = base64.b64decode(payload["arrow"])
    if not raw:
        return None
    table = pa.ipc.open_stream(raw).read_all()
    return table.to_pydict() if table.num_rows else None
