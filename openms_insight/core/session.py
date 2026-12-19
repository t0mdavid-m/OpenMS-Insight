"""Where per-user session data lives.

The engine keeps a little state per user session: the selection state of a
``StateManager`` and the bookkeeping of paginated tables. Under Streamlit that is
``st.session_state``; another host (a WebSocket server, a desktop app) keeps one
plain dict per connection and makes it current with ``use_session_store`` while
it handles that connection's messages.

Nothing outside this module and the Streamlit host should touch
``st.session_state`` for engine state (ADR 0002).
"""

from __future__ import annotations

import contextvars
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from typing import Any

SessionStore = MutableMapping[str, Any]

# Streamlit is an optional dependency (the ``streamlit`` extra): raised in place
# of a bare ModuleNotFoundError wherever the code needs it.
STREAMLIT_MISSING = (
    "Drawing components in a Streamlit app needs Streamlit, which is an optional "
    'dependency of openms-insight: pip install "openms-insight[streamlit]". '
    "Without Streamlit, serve the components with openms_insight.hosts.server "
    "(the server extra), or make a session store current with "
    "openms_insight.core.session.use_session_store."
)

_current: contextvars.ContextVar[SessionStore | None] = contextvars.ContextVar(
    "openms_insight_session_store", default=None
)


def active_session_store() -> SessionStore | None:
    """The store a host made current with ``use_session_store``, else None."""
    return _current.get()


def get_session_store() -> SessionStore:
    """The session store of the current user.

    The store a host made current with ``use_session_store``; without one,
    Streamlit's ``st.session_state``, so Streamlit apps need no setup.
    """
    store = _current.get()
    if store is not None:
        return store
    try:
        import streamlit as st
    except ImportError as e:
        raise ImportError(STREAMLIT_MISSING) from e

    return st.session_state


@contextmanager
def use_session_store(store: SessionStore) -> Iterator[SessionStore]:
    """Make ``store`` the session store for the code run inside the block.

    A context variable, so concurrent connections handled in different
    threads or asyncio tasks each see their own store.
    """
    token = _current.set(store)
    try:
        yield store
    finally:
        _current.reset(token)
