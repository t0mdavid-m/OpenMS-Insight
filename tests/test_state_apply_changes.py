"""A view's select message is applied key by key (StateManager.apply_changes)."""

from openms_insight.core.session import use_session_store
from openms_insight.core.state import StateManager


def test_changes_are_applied_whatever_the_base():
    with use_session_store({}):
        manager = StateManager()
        manager.set_selection("spectrum", 1)
        manager.set_selection("peak", 4)
        revision = manager.counter
        # A view that saw an older state still changes only its own key
        assert manager.apply_changes({"spectrum": 2}, base=0)
        assert manager.get_all_selections() == {"spectrum": 2, "peak": 4}
        assert manager.counter > revision


def test_counters_move_past_the_views_base():
    with use_session_store({}):
        manager = StateManager()
        assert manager.apply_changes({"table_page": {"page": 2}}, base=10)
        state = manager.get_state_for_vue()
        assert state["selection_counter"] == state["pagination_counter"] == 11


def test_none_clears_and_unchanged_values_change_nothing():
    with use_session_store({}):
        manager = StateManager()
        manager.set_selection("spectrum", 1)
        revision = manager.counter
        assert not manager.apply_changes({"spectrum": 1, "other": None}, base=50)
        assert manager.counter == revision
        assert manager.apply_changes({"spectrum": None}, base=0)
        assert manager.get_selection("spectrum") is None
        assert "spectrum" not in manager.get_all_selections()
