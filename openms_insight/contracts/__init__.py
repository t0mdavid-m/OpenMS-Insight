"""The view protocol: messages between the engine and a view.

The Python binding of ``@openms-insight/contracts`` (``js/packages/contracts``).
Both are written from ``docs/view-protocol.md`` and checked against the same JSON
fixtures in ``js/packages/contracts/fixtures``. This module imports nothing from
the rest of the package and nothing outside the standard library.
"""

from .protocol import (
    DATA_STATUSES,
    TO_ENGINE_TYPES,
    TO_VIEW_TYPES,
    ArrowPayload,
    DataStatus,
    ProtocolError,
    SelectionState,
    ToEngine,
    ToView,
    ViewArgs,
    ViewData,
    validate_to_engine,
    validate_to_view,
)

__all__ = [
    "DATA_STATUSES",
    "TO_ENGINE_TYPES",
    "TO_VIEW_TYPES",
    "ArrowPayload",
    "DataStatus",
    "ProtocolError",
    "SelectionState",
    "ToEngine",
    "ToView",
    "ViewArgs",
    "ViewData",
    "validate_to_engine",
    "validate_to_view",
]
