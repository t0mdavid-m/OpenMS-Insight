"""The Streamlit bridge as a view sees it, for tests: the render message a view
is sent, and the value (protocol messages) a view returns."""

import base64
import itertools
from typing import Any

import pyarrow as pa

from openms_insight.contracts import validate_to_engine, validate_to_view

_seq = itertools.count(1)
_STATE_META = {"id", "counter", "selection_counter", "pagination_counter"}


def value(*messages: dict[str, Any], frame_height: int | None = None) -> dict:
    """A value the view returns: its messages, under a new ``seq``."""
    envelope = {
        "seq": f"test:{next(_seq)}",
        "messages": [validate_to_engine(m) for m in messages],
    }
    if frame_height is not None:
        envelope["frameHeight"] = frame_height
    return envelope


def select(view: str = "view", base: int = 0, **changes: Any) -> dict:
    return {"type": "select", "view": view, "base": base, "changes": changes}


def annotate(view: str, annotations: dict[str, list] | None) -> dict:
    sink = pa.BufferOutputStream()
    table = pa.table(annotations or {"peak_id": pa.array([], pa.int64())})
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    raw = base64.b64encode(sink.getvalue().to_pybytes()).decode()
    return {"type": "annotate", "view": view, "annotations": {"arrow": raw}}


def from_state(state: dict[str, Any], view: str = "view") -> dict:
    """The value for a view state in the shape views used to send (its whole
    selection state, ``_requestData``, ``_event``, ``_annotations``)."""
    messages = []
    changes = {
        k: v for k, v in state.items() if k not in _STATE_META and not k.startswith("_")
    }
    if changes:
        base = max(int(state.get(k) or 0) for k in _STATE_META - {"id"})
        messages.append(select(view, base, **changes))
    if state.get("_requestData"):
        messages.append({"type": "request", "view": view})
    event = state.get("_event")
    if event:
        nonce = str(event.get("nonce", "n"))
        messages.append({"type": "event", "view": view, "nonce": nonce, "event": event})
    if "_annotations" in state:
        messages.append(annotate(view, state["_annotations"]))
    return value(*messages, frame_height=state.get("_frameHeight"))


def render(kwargs: dict[str, Any]) -> dict:
    """The render message of a call of the component (checked)."""
    return validate_to_view(kwargs["message"])


def data_sent(kwargs: dict[str, Any]) -> bool:
    """Whether a call carried the view's data (not only its hash or status)."""
    return "tables" in render(kwargs)["data"]


def table(kwargs: dict[str, Any], name: str) -> Any:
    """A table a call carried beside its message."""
    return kwargs[f"table__{name}"]


def selection(kwargs: dict[str, Any]) -> dict[str, Any]:
    return render(kwargs)["selection"]["values"]
