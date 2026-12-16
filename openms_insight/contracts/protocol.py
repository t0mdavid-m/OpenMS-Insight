"""Message types of the view protocol and their validators.

Messages are plain JSON-compatible dicts. Arrow tables travel as
``{"arrow": "<base64 of the Arrow IPC stream>"}`` in the JSON encoding; a binary
transport may carry the bytes directly, but the validators check the JSON form.

Validation is strict: an unknown message type, a missing field, a field of the
wrong type or an unknown field raises ``ProtocolError``. Only ``ViewArgs`` takes
fields beyond the ones named here, because each view has its own options.
"""

from __future__ import annotations

import base64
import binascii
from typing import Any, Literal, TypedDict


class ProtocolError(ValueError):
    """A message that does not follow the view protocol."""


# --- Types -------------------------------------------------------------------


class ArrowPayload(TypedDict):
    arrow: str


class SelectionState(TypedDict):
    session: str
    revision: int
    values: dict[str, Any]


DataStatus = Literal["awaitingFilter", "loading", "unchanged"]
DATA_STATUSES: tuple[str, ...] = ("awaitingFilter", "loading", "unchanged")


class DataDelta(TypedDict):
    base: str
    tables: list[str]


class Pagination(TypedDict):
    page: int
    pageSize: int
    totalRows: int


class _ViewDataOptional(TypedDict, total=False):
    plotConfig: dict[str, Any]
    delta: DataDelta
    pagination: Pagination


class ViewData(_ViewDataOptional):
    hash: str
    tables: dict[str, ArrowPayload]


class _DataStatusOptional(TypedDict, total=False):
    hash: str


class DataStatusPayload(_DataStatusOptional):
    status: DataStatus


class _ViewArgsOptional(TypedDict, total=False):
    height: float


class ViewArgs(_ViewArgsOptional):
    """Common view arguments; each view adds its own options."""

    component: str
    interactivity: dict[str, str]
    filters: dict[str, str]


class RenderMessage(TypedDict):
    type: Literal["render"]
    view: str
    args: ViewArgs
    selection: SelectionState
    data: ViewData | DataStatusPayload


class SelectionMessage(TypedDict):
    type: Literal["selection"]
    selection: SelectionState


class ErrorMessage(TypedDict):
    type: Literal["error"]
    view: str
    message: str


ToView = RenderMessage | SelectionMessage | ErrorMessage


class SelectMessage(TypedDict):
    type: Literal["select"]
    view: str
    base: int
    changes: dict[str, Any]


class _RequestOptional(TypedDict, total=False):
    have: str


class RequestMessage(_RequestOptional):
    type: Literal["request"]
    view: str


class _RangeOptional(TypedDict, total=False):
    y: list[float]


class Range(_RangeOptional):
    x: list[float]


class _WindowOptional(TypedDict, total=False):
    page: int
    range: Range


class WindowMessage(_WindowOptional):
    type: Literal["window"]
    view: str


class AnnotateMessage(TypedDict):
    type: Literal["annotate"]
    view: str
    annotations: ArrowPayload


class EventMessage(TypedDict):
    type: Literal["event"]
    view: str
    nonce: str
    event: dict[str, Any]


ToEngine = (
    SelectMessage | RequestMessage | WindowMessage | AnnotateMessage | EventMessage
)

TO_VIEW_TYPES: tuple[str, ...] = ("render", "selection", "error")
TO_ENGINE_TYPES: tuple[str, ...] = ("select", "request", "window", "annotate", "event")


# --- Field checks ------------------------------------------------------------


def _fail(path: str, problem: str) -> ProtocolError:
    return ProtocolError(f"{path}: {problem}")


def _obj(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(path, "expected an object")
    return value


def _fields(
    obj: dict[str, Any],
    path: str,
    required: set[str],
    optional: frozenset[str] | set[str] = frozenset(),
) -> None:
    missing = required - obj.keys()
    if missing:
        raise _fail(path, f"missing {', '.join(sorted(missing))}")
    unknown = obj.keys() - required - optional
    if unknown:
        raise _fail(path, f"unknown {', '.join(sorted(unknown))}")


def _str(value: Any, path: str, non_empty: bool = False) -> None:
    if not isinstance(value, str):
        raise _fail(path, "expected a string")
    if non_empty and not value:
        raise _fail(path, "expected a non-empty string")


def _int(value: Any, path: str, minimum: int = 0) -> None:
    # bool is an int in Python but not in JSON
    if isinstance(value, bool) or not isinstance(value, int):
        raise _fail(path, "expected an integer")
    if value < minimum:
        raise _fail(path, f"expected at least {minimum}")


def _num(value: Any, path: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _fail(path, "expected a number")


def _str_map(value: Any, path: str) -> None:
    for key, item in _obj(value, path).items():
        _str(item, f"{path}.{key}")


def _pair(value: Any, path: str) -> None:
    if not isinstance(value, list) or len(value) != 2:
        raise _fail(path, "expected [min, max]")
    _num(value[0], f"{path}[0]")
    _num(value[1], f"{path}[1]")


def _arrow(value: Any, path: str) -> None:
    obj = _obj(value, path)
    _fields(obj, path, {"arrow"})
    _str(obj["arrow"], f"{path}.arrow")
    try:
        base64.b64decode(obj["arrow"], validate=True)
    except binascii.Error as err:
        raise _fail(f"{path}.arrow", "expected base64") from err


def _selection(value: Any, path: str) -> None:
    obj = _obj(value, path)
    _fields(obj, path, {"session", "revision", "values"})
    _str(obj["session"], f"{path}.session", non_empty=True)
    _int(obj["revision"], f"{path}.revision")
    for key, item in _obj(obj["values"], f"{path}.values").items():
        if item is None:
            raise _fail(f"{path}.values.{key}", "absent, not null, means no selection")


def _view_args(value: Any, path: str) -> None:
    obj = _obj(value, path)
    for key in ("component", "interactivity", "filters"):
        if key not in obj:
            raise _fail(path, f"missing {key}")
    _str(obj["component"], f"{path}.component", non_empty=True)
    _str_map(obj["interactivity"], f"{path}.interactivity")
    _str_map(obj["filters"], f"{path}.filters")
    if "height" in obj:
        _num(obj["height"], f"{path}.height")


def _view_data(value: Any, path: str) -> None:
    obj = _obj(value, path)
    if "status" in obj:
        _fields(obj, path, {"status"}, {"hash"})
        if obj["status"] not in DATA_STATUSES:
            raise _fail(f"{path}.status", f"expected one of {', '.join(DATA_STATUSES)}")
        if "hash" in obj:
            _str(obj["hash"], f"{path}.hash")
        return
    _fields(obj, path, {"hash", "tables"}, {"plotConfig", "delta", "pagination"})
    _str(obj["hash"], f"{path}.hash", non_empty=True)
    for name, table in _obj(obj["tables"], f"{path}.tables").items():
        _arrow(table, f"{path}.tables.{name}")
    if "plotConfig" in obj:
        _obj(obj["plotConfig"], f"{path}.plotConfig")
    if "delta" in obj:
        delta = _obj(obj["delta"], f"{path}.delta")
        _fields(delta, f"{path}.delta", {"base", "tables"})
        _str(delta["base"], f"{path}.delta.base", non_empty=True)
        if not isinstance(delta["tables"], list):
            raise _fail(f"{path}.delta.tables", "expected a list")
        for i, name in enumerate(delta["tables"]):
            _str(name, f"{path}.delta.tables[{i}]")
            if name not in obj["tables"]:
                raise _fail(f"{path}.delta.tables[{i}]", f"no table {name!r} in tables")
    if "pagination" in obj:
        page = _obj(obj["pagination"], f"{path}.pagination")
        _fields(page, f"{path}.pagination", {"page", "pageSize", "totalRows"})
        _int(page["page"], f"{path}.pagination.page")
        _int(page["pageSize"], f"{path}.pagination.pageSize", minimum=1)
        _int(page["totalRows"], f"{path}.pagination.totalRows")


def _type(message: Any, allowed: tuple[str, ...]) -> tuple[dict[str, Any], str]:
    obj = _obj(message, "message")
    kind = obj.get("type")
    if kind not in allowed:
        raise _fail("message.type", f"expected one of {', '.join(allowed)}")
    return obj, kind


# --- Validators --------------------------------------------------------------


def validate_to_view(message: Any) -> ToView:
    """Check a message from the engine to a view; return it unchanged."""
    obj, kind = _type(message, TO_VIEW_TYPES)
    if kind == "render":
        _fields(obj, "message", {"type", "view", "args", "selection", "data"})
        _str(obj["view"], "message.view", non_empty=True)
        _view_args(obj["args"], "message.args")
        _selection(obj["selection"], "message.selection")
        _view_data(obj["data"], "message.data")
    elif kind == "selection":
        _fields(obj, "message", {"type", "selection"})
        _selection(obj["selection"], "message.selection")
    else:
        _fields(obj, "message", {"type", "view", "message"})
        _str(obj["view"], "message.view", non_empty=True)
        _str(obj["message"], "message.message")
    return obj  # type: ignore[return-value]


def validate_to_engine(message: Any) -> ToEngine:
    """Check a message from a view to the engine; return it unchanged."""
    obj, kind = _type(message, TO_ENGINE_TYPES)
    if kind == "select":
        _fields(obj, "message", {"type", "view", "base", "changes"})
        _int(obj["base"], "message.base")
        _obj(obj["changes"], "message.changes")
    elif kind == "request":
        _fields(obj, "message", {"type", "view"}, {"have"})
        if "have" in obj:
            _str(obj["have"], "message.have", non_empty=True)
    elif kind == "window":
        _fields(obj, "message", {"type", "view"}, {"page", "range"})
        if "page" not in obj and "range" not in obj:
            raise _fail("message", "expected page or range")
        if "page" in obj:
            _int(obj["page"], "message.page")
        if "range" in obj:
            rng = _obj(obj["range"], "message.range")
            _fields(rng, "message.range", {"x"}, {"y"})
            _pair(rng["x"], "message.range.x")
            if "y" in rng:
                _pair(rng["y"], "message.range.y")
    elif kind == "annotate":
        _fields(obj, "message", {"type", "view", "annotations"})
        _arrow(obj["annotations"], "message.annotations")
    else:
        _fields(obj, "message", {"type", "view", "nonce", "event"})
        _str(obj["nonce"], "message.nonce", non_empty=True)
        _obj(obj["event"], "message.event")
    _str(obj["view"], "message.view", non_empty=True)
    return obj  # type: ignore[return-value]
