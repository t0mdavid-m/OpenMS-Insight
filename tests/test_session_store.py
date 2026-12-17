"""Engine state lives in the session store, not in st.session_state directly.

A host other than Streamlit makes its own store current with use_session_store;
everything the engine keeps per session must land there (ADR 0002).
"""

import threading
from unittest.mock import patch

import pytest

from openms_insight.core import image_format
from openms_insight.core.session import (
    active_session_store,
    get_session_store,
    use_session_store,
)
from openms_insight.core.state import StateManager


class _NoStreamlitState(dict):
    """Fails the test if anything falls back to st.session_state."""

    def __getattribute__(self, name):
        raise AssertionError(f"st.session_state.{name} used")

    def __contains__(self, key):
        raise AssertionError("st.session_state used")


@pytest.fixture
def no_streamlit_state():
    with patch("streamlit.session_state", _NoStreamlitState()):
        yield


def test_streamlit_is_the_default(mock_streamlit):
    assert active_session_store() is None
    assert get_session_store() is mock_streamlit


def test_use_session_store_sets_and_restores():
    store: dict = {}
    with use_session_store(store) as current:
        assert current is store
        assert get_session_store() is store
    assert active_session_store() is None


def test_state_manager_keeps_its_state_in_the_current_store(no_streamlit_state):
    store: dict = {}
    with use_session_store(store):
        manager = StateManager()
        assert manager.set_selection("spectrum", 5)
        assert manager.get_selection("spectrum") == 5
    assert store["svc_state"]["selections"] == {"spectrum": 5}
    assert store["svc_state"]["selection_counter"] == 1


def test_state_manager_with_an_explicit_store(no_streamlit_state):
    store: dict = {}
    manager = StateManager(store=store)
    manager.set_selection("peak", 3)
    assert store["svc_state"]["selections"] == {"peak": 3}


def test_stores_of_concurrent_sessions_stay_apart(no_streamlit_state):
    stores = [{} for _ in range(8)]
    barrier = threading.Barrier(len(stores))
    errors: list[BaseException] = []

    def session(i: int) -> None:
        try:
            with use_session_store(stores[i]):
                manager = StateManager()
                barrier.wait()
                manager.set_selection("spectrum", i)
                barrier.wait()
                assert manager.get_selection("spectrum") == i
        except BaseException as err:  # noqa: BLE001 - reraised in the main thread
            errors.append(err)

    threads = [threading.Thread(target=session, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert [s["svc_state"]["selections"]["spectrum"] for s in stores] == list(range(8))


def test_image_format_follows_the_current_store(no_streamlit_state):
    store: dict = {}
    with use_session_store(store):
        image_format.set_image_format("png")
        assert image_format.get_image_format() == "png"
    assert "png" in store.values()
