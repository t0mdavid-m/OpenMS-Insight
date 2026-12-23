"""The view protocol's messages, built from what the engine computes.

Both hosts, the Streamlit bridge and the WebSocket server, send the same
``render`` and ``selection`` messages (``openms_insight.contracts``,
docs/view-protocol.md). They differ only in how a table travels: the server
encodes it as base64 Arrow IPC in the message, or as bytes in a binary frame
beside it (``hosts.server.binary_frame``), Streamlit hands it to its own Arrow
transport and leaves ``arrow`` empty (``encode`` below).
"""

from __future__ import annotations

import base64
import math
from collections.abc import Callable
from typing import Any

# Keys of a StateManager state that are not selections
STATE_META = frozenset({"id", "counter", "selection_counter", "pagination_counter"})

# Payload keys of the old Streamlit payload that are not data
_NOT_DATA = frozenset({"_delta", "_hash"})

# encode(kind, name, frame): the ArrowPayload of a table ("table") or of the
# source runs of a delta table ("source")
Encode = Callable[[str, str, Any], dict[str, str]]


def is_frame(value: Any) -> bool:
    return hasattr(value, "to_arrow") or type(value).__name__ == "DataFrame"


def arrow_ipc(frame: Any) -> bytes:
    """A pandas or polars DataFrame as an Arrow IPC stream."""
    import pyarrow as pa

    if hasattr(frame, "to_arrow"):  # polars
        table = frame.to_arrow()
    else:
        table = pa.Table.from_pandas(frame, preserve_index=False)
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return sink.getvalue().to_pybytes()


def encode_table(frame: Any) -> dict[str, str]:
    """A pandas or polars DataFrame as {"arrow": base64 Arrow IPC stream}."""
    return {"arrow": base64.b64encode(arrow_ipc(frame)).decode()}


def inline(kind: str, name: str, frame: Any) -> dict[str, str]:
    """Encode for a transport that carries tables in the message (JSON)."""
    return encode_table(frame)


def jsonable(value: Any) -> Any:
    """Plain JSON: numpy scalars and arrays unwrapped, NaN and inf as null."""
    if isinstance(value, (str, bool, int)) or value is None:
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if is_frame(value):
        return encode_table(value)
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if hasattr(value, "tolist") and not isinstance(value, bytes):
        return jsonable(value.tolist())  # numpy arrays and scalars
    return value


def selection_state(session: str, state: dict[str, Any]) -> dict[str, Any]:
    """The SelectionState of a StateManager state (absent: not selected)."""
    return {
        "session": session,
        "revision": int(state.get("counter", 0)),
        "values": {
            key: jsonable(value)
            for key, value in state.items()
            if key not in STATE_META and value is not None
        },
    }


def _same(value: Any) -> Any:
    return value


# For a transport that serializes values itself (view_args, view_data)
keep = _same


def view_args(
    component: Any, args: dict[str, Any], plain: Callable[[Any], Any] = jsonable
) -> dict[str, Any]:
    """The ViewArgs of a component's arguments (``_get_component_args`` and
    what the host adds): ``component``, ``interactivity``, ``filters`` and the
    view's own options.

    ``plain`` makes values plain JSON; a host whose transport serializes them
    itself (Streamlit) passes ``keep``, which leaves them as they are and saves
    walking large lists in Python.
    """
    options = dict(args)
    kind = options.pop("componentType", None) or type(component).__name__
    return plain(
        {
            **options,
            "component": kind,
            "interactivity": getattr(component, "_interactivity", None) or {},
            "filters": getattr(component, "_filters", None) or {},
        }
    )


def view_data(
    payload: dict[str, Any],
    data_hash: str,
    encode: Encode = inline,
    plain: Callable[[Any], Any] = jsonable,
) -> dict[str, Any]:
    """A view's data payload as ViewData.

    ``payload`` is what a component's ``_prepare_vue_data`` returns, after
    ``core.payload.as_delta``: tables, other values, and for a delta its
    ``<name>__src`` and ``<name>__add`` tables and ``_delta``. ``plain``: see
    ``view_args``.
    """
    delta = payload.get("_delta")
    delta_tables = set(delta["tables"]) if delta else set()
    tables: dict[str, Any] = {}
    sources: dict[str, Any] = {}
    values: dict[str, Any] = {}
    for key, value in payload.items():
        if key in _NOT_DATA:
            continue
        name = key.removesuffix("__src").removesuffix("__add")
        if name != key and name in delta_tables:
            if key.endswith("__src"):
                sources[name] = encode("source", name, value)
            else:
                tables[name] = encode("table", name, value)
        elif is_frame(value):
            tables[key] = encode("table", key, value)
        else:
            values[key] = plain(value)
    data: dict[str, Any] = {"hash": data_hash, "tables": tables}
    if values:
        data["values"] = values
    if delta:
        data["delta"] = {"base": delta["base"], "sources": sources}
    return data
