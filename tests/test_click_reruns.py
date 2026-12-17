"""A click in one view should cost as few reruns as possible: views waiting for
a filter get no data request, annotations nobody reads cause no rerun, and a
run a click interrupted sends its data again instead of only its hash."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import polars as pl
import pytest

from openms_insight import StateManager, Table
from openms_insight.rendering import bridge
from openms_insight.rendering.bridge import (
    get_component_annotations,
    render_component,
)


class Rerun(Exception):
    """Stands in for Streamlit's RerunException."""


@pytest.fixture
def vue(mock_streamlit):
    def draw(**kwargs):
        mock_streamlit[kwargs["key"]] = vue.return_value
        return vue.return_value

    vue = MagicMock(return_value=None, side_effect=draw)
    return vue


@pytest.fixture
def rerun(mock_streamlit, vue):
    rerun = MagicMock(side_effect=Rerun)
    with (
        patch("openms_insight.rendering.bridge.st.session_state", mock_streamlit),
        patch("openms_insight.rendering.bridge.st.rerun", rerun),
        patch(
            "openms_insight.rendering.bridge.get_vue_component_function",
            return_value=vue,
        ),
    ):
        yield rerun


def _filtered_table(temp_cache_dir):
    return Table(
        cache_id="rows",
        data=pl.LazyFrame({"id": [0, 1, 2], "scan": [1, 1, 2]}),
        cache_path=str(temp_cache_dir),
        index_field="id",
        filters={"scan": "scan"},
    )


def _render(component, state, key):
    try:
        render_component(component, state, key=key)
    except Rerun:
        pass


def test_view_awaiting_filter_is_told_so_on_every_run(rerun, vue, temp_cache_dir):
    """Without a value for its filter the view gets no data, and is told it
    waits for one, so it does not ask for data it cannot get (a rerun)."""
    state = StateManager(session_key="awaiting")
    table = _filtered_table(temp_cache_dir)
    for _ in range(2):
        _render(table, state, "rows")
        call = vue.call_args.kwargs
        assert call["awaitingFilter"] is True
        assert call["hash"] == "awaiting_filter"
        assert call["dataChanged"] is False


def test_annotations_rerun_only_when_someone_reads_them(rerun, vue, temp_cache_dir):
    state = StateManager(session_key="annotations")
    table = _filtered_table(temp_cache_dir)
    state.set_selection("scan", 1)
    _render(table, state, "rows")  # the data, with its rerun
    _render(table, state, "rows")  # data in place: no rerun
    before = rerun.call_count

    annotations = {
        "peak_id": [1, 2],
        "highlight_color": ["red"] * 2,
        "annotation": ["b2", "y3"],
    }
    vue.return_value = {"_annotations": annotations}
    _render(table, state, "rows")
    assert rerun.call_count == before  # nobody reads them
    assert get_component_annotations("rows") is not None  # stored all the same

    # Once a component reads them, a change reruns so it sees the new ones
    vue.return_value = {"_annotations": {**annotations, "peak_id": [3, 4]}}
    _render(table, state, "rows")
    assert rerun.call_count == before + 1


def _runs(state):
    ctx = SimpleNamespace(cursors={})
    return ctx, (
        patch("openms_insight.rendering.bridge.st.session_state", state),
        patch("streamlit.runtime.scriptrunner.get_script_run_ctx", return_value=ctx),
    )


def test_run_interrupted_in_defer_resends_its_data():
    """A click that starts a run while the last one is still inside
    defer_reruns() drops the messages that run had not delivered yet."""
    state = {bridge._SENT_HASH_KEY: {"map": "h1"}}
    ctx, (p_state, p_ctx) = _runs(state)
    with p_state, p_ctx:
        bridge._mark_run("deferring")
        bridge._record_sent("map", "h2")
        ctx.cursors = {}  # the click's run, before the last one reached "done"
        bridge._sent_this_run()
    assert state[bridge._SENT_HASH_KEY]["map"] == "h1"


def test_finished_run_keeps_its_sent_hashes():
    state = {bridge._SENT_HASH_KEY: {"map": "h1"}}
    ctx, (p_state, p_ctx) = _runs(state)
    with p_state, p_ctx:
        bridge._mark_run("deferring")
        bridge._record_sent("map", "h2")
        bridge._mark_run("done")
        ctx.cursors = {}
        bridge._sent_this_run()
    assert state[bridge._SENT_HASH_KEY]["map"] == "h2"
