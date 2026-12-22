"""What a view is sent, independent of the host that sends it.

The data hash that tells whether a view already holds a payload, and tables
sent as deltas: only the rows a view does not hold yet, and where each row of
the new table comes from. The Streamlit bridge and the server host both use
these; neither imports the other.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pandas as pd
import polars as pl

# A table is sent as a delta only from this many rows, and only while at most
# this share of its rows are new: below, the full table is barely larger.
DELTA_MIN_ROWS = 1000
DELTA_MAX_NEW_FRACTION = 0.5
# Versions of a delta table kept to build deltas on, here and in the view
# (streamlit-data.ts, HELD_VERSIONS)
DELTA_VERSIONS = 4


def hash_data(data: dict[str, Any]) -> str:
    """Hash of a data payload for change detection.

    Hashes DataFrames by shape and samples (preprocessing.filtering), avoiding a
    full serialization. Keys starting with ``_`` are left out, except dynamic
    annotation columns and pagination.
    """
    from ..preprocessing.filtering import (
        compute_dataframe_hash,
        compute_pandas_dataframe_hash,
    )

    hash_parts = []
    for key, value in sorted(data.items()):
        if (
            key.startswith("_")
            and not key.startswith("_dynamic")
            and not key.startswith("_pagination")
        ):
            continue
        if isinstance(value, pd.DataFrame):
            # Hash pandas directly. Converting to polars first crashes the interpreter
            # when two renders overlap -- see compute_pandas_dataframe_hash.
            hash_parts.append(f"{key}:{compute_pandas_dataframe_hash(value)}")
        elif isinstance(value, pl.DataFrame):
            hash_parts.append(f"{key}:{compute_dataframe_hash(value)}")
        elif isinstance(value, (list, dict)):
            # For small data, use string repr
            hash_parts.append(f"{key}:{hash(str(value)[:1000])}")
        else:
            hash_parts.append(f"{key}:{hash(str(value))}")

    return hashlib.sha256("|".join(hash_parts).encode()).hexdigest()


def make_hashable(value: Any) -> Any:
    """A state value in a form that can be part of a cache key (dicts and
    lists as JSON)."""
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True, default=str)
    if isinstance(value, list):
        return json.dumps(value, default=str)
    return value


# Attributes under which components keep annotations an app sets on them
# (LinePlot one set, MirrorPlot one per side); they change the payload
# without changing the state
DYNAMIC_ANNOTATION_ATTRS = (
    "_dynamic_annotations",
    "_top_dynamic_annotations",
    "_bottom_dynamic_annotations",
)


def payload_key(component: Any, state: dict[str, Any]) -> tuple[Any, ...]:
    """What a component's prepared data depends on, as a hashable key.

    The state of its ``get_state_dependencies``, the build of its cache (a
    workflow rerun rewrites the cache under the same cache id), its per-render
    data key and the annotations set on it. Equal keys, equal data: a host
    may reuse the data it prepared for the key, as the Streamlit bridge's
    payload cache does.
    """
    keys = sorted(set(component.get_state_dependencies()))
    render_key = getattr(component, "_get_render_key", None)
    annotations = tuple(
        (attr, repr(value))
        for attr in DYNAMIC_ANNOTATION_ATTRS
        if isinstance(value := getattr(component, attr, None), dict)
    )
    return (
        tuple((k, make_hashable(state.get(k))) for k in keys),
        getattr(component, "_cache_generation", ""),
        render_key() if callable(render_key) else None,
        annotations,
    )


def row_hashes(df: pd.DataFrame) -> Any:
    """One 64-bit hash per row of `df`, over its values (not its index)."""
    return pd.util.hash_pandas_object(df, index=False).to_numpy()


def row_sources(old: Any, new: Any) -> tuple[Any, Any]:
    """Where each row of a new table comes from, by row hashes.

    Returns (sources, is_new): sources[i] is the index of the old row equal to new
    row i, or -(j + 1) for the j-th new row that the old table does not have.
    """
    import numpy as np

    unique, first = np.unique(old, return_index=True)
    position = np.clip(np.searchsorted(unique, new), 0, max(len(unique) - 1, 0))
    found = unique[position] == new if len(unique) else np.zeros(len(new), dtype=bool)
    is_new = ~found
    sources = np.where(
        found,
        first[position] if len(unique) else 0,
        -np.cumsum(is_new),
    ).astype("int32")
    return sources, is_new


def source_runs(sources: Any) -> pd.DataFrame:
    """`sources` (see row_sources) as runs: ``s``, the first source, ``n`` rows.

    A run of held rows counts up from s (s, s+1, ...), a run of new rows counts
    down (s, s-1, ...: new rows j, j+1, ...). An unchanged table is one run.
    """
    import numpy as np

    if len(sources) == 0:
        return pd.DataFrame({"s": np.array([], "int32"), "n": np.array([], "int32")})
    held = sources >= 0
    step = np.where(held[1:], 1, -1)
    continues = (held[1:] == held[:-1]) & (sources[1:] - sources[:-1] == step)
    starts = np.flatnonzero(np.concatenate(([True], ~continues)))
    lengths = np.diff(np.append(starts, len(sources)))
    return pd.DataFrame(
        {"s": sources[starts].astype("int32"), "n": lengths.astype("int32")}
    )


def as_delta(
    payload: dict[str, Any],
    names: tuple[str, ...],
    versions: dict[str, Any],
    sent: str | None,
    data_hash: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The payload with the tables a view mostly holds already as deltas.

    ``names`` are the tables that may go as deltas (a component's
    ``_delta_tables``), ``versions`` the row hashes of those tables in the
    payloads sent to the view before, by data hash and newest last, and
    ``sent`` the hash sent last. Each table sent as a delta is replaced by
    ``<name>__src``, where each row of the new table comes from (the index of the
    row the view holds that equals it, or -(j + 1) for row j of ``<name>__add``)
    as runs (source_runs), and ``<name>__add``, the new rows. ``_delta`` names
    those tables and the hash the view must hold.

    The base is the data itself if it was sent before (sent again, or a zoom
    undone: no rows added), else the data sent last, else the newest version.

    Returns the payload to send and the versions to keep for the next one.
    """
    if data_hash in versions:
        base = data_hash
    elif sent in versions:
        base = sent
    else:
        base = next(reversed(versions), None)
    held = versions.get(base) if base is not None else None
    out = dict(payload)
    tables = {}
    sent_as_delta = []
    for name in names:
        df = payload.get(name)
        if not isinstance(df, pd.DataFrame):
            continue
        columns = [str(c) for c in df.columns]
        hashes = row_hashes(df)
        tables[name] = (columns, hashes)
        before = held["tables"].get(name) if held is not None else None
        if before is None or before[0] != columns or len(df) < DELTA_MIN_ROWS:
            continue
        sources, is_new = row_sources(before[1], hashes)
        if is_new.sum() > DELTA_MAX_NEW_FRACTION * len(df):
            continue
        del out[name]
        out[f"{name}__src"] = source_runs(sources)
        out[f"{name}__add"] = df[is_new].reset_index(drop=True)
        sent_as_delta.append(name)
    if sent_as_delta:
        out["_delta"] = {"base": base, "tables": sent_as_delta}
    if not tables:
        return out, {}
    versions = {h: v for h, v in versions.items() if h != data_hash}
    versions[data_hash] = {"tables": tables}
    return out, dict(list(versions.items())[-DELTA_VERSIONS:])
