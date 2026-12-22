"""Tests for how often a page reruns. A click is applied before the first view
draws, and each view gets the data for the new state in the same run, so a page
reruns only when a view drawn earlier in the run is out of date. Inside
defer_reruns() that rerun comes once, after the last component."""

import contextlib
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import polars as pl
import pytest
from view_values import data_sent, select, selection, table, value

from openms_insight import StateManager, Table, defer_reruns
from openms_insight.rendering.bridge import render_component


def request(view):
    return {"type": "request", "view": view}


def event(view, nonce):
    return {"type": "event", "view": view, "nonce": nonce, "event": {"nonce": nonce}}


class Rerun(Exception):
    """Stands in for Streamlit's RerunException."""


@pytest.fixture
def vue(mock_streamlit):
    def draw(**kwargs):
        # Streamlit keeps the value of a drawn component under its key (None
        # until the view sends one) and drops it after a run that does not draw it
        mock_streamlit[kwargs["key"]] = vue.return_value
        return vue.return_value

    vue = MagicMock(return_value=None, side_effect=draw)
    return vue


class Runs:
    """Stands in for Streamlit's script runs: ``next()`` starts a new one, as a
    rerun does."""

    def __init__(self):
        self.ctx = SimpleNamespace(cursors={}, fragment_ids_this_run=None)

    def next(self):
        self.ctx.cursors = {}  # Streamlit makes a new dict every run


@pytest.fixture
def runs():
    runs = Runs()
    with patch(
        "streamlit.runtime.scriptrunner.get_script_run_ctx", return_value=runs.ctx
    ):
        yield runs


@pytest.fixture
def rerun(mock_streamlit, vue, runs):
    def rerun_script():
        runs.next()
        raise Rerun

    rerun = MagicMock(side_effect=rerun_script)
    with (
        patch("openms_insight.rendering.bridge.st.session_state", mock_streamlit),
        patch("openms_insight.rendering.bridge.st.rerun", rerun),
        patch(
            "openms_insight.rendering.bridge.get_vue_component_function",
            return_value=vue,
        ),
    ):
        yield rerun


def _tables(temp_cache_dir):
    data = pl.LazyFrame({"id": [0, 1, 2], "scan": [1, 1, 2]})
    common = {"data": data, "cache_path": str(temp_cache_dir), "index_field": "id"}
    return [
        Table(cache_id="scans", interactivity={"scan": "scan"}, **common),
        Table(cache_id="rows", filters={"scan": "scan"}, **common),
    ]


def test_first_render_sends_its_data_without_rerun(rerun, vue, temp_cache_dir):
    state = StateManager(session_key="no_defer")
    first, _ = _tables(temp_cache_dir)
    # No payload is cached yet: it is computed in this run and sent at once
    render_component(first, state, key="scans")
    assert rerun.call_count == 0
    assert data_sent(vue.call_args.kwargs)
    assert selection(vue.call_args.kwargs)["scan"] == 1


def test_selection_seen_by_later_components_costs_no_rerun(rerun, vue, temp_cache_dir):
    """Without defer_reruns(): a component drawn after the one that selected
    gets the selection and its data in the same run."""
    state = StateManager(session_key="later")
    first, second = _tables(temp_cache_dir)
    render_component(first, state, key="scans")
    render_component(second, state, key="rows")
    assert rerun.call_count == 0
    rows_call = vue.call_args_list[1].kwargs
    assert rows_call["key"] == "rows"
    assert data_sent(rows_call)
    assert list(table(rows_call, "tableData")["scan"]) == [1, 1]


def test_view_drawn_before_a_change_reruns_at_once(rerun, vue, temp_cache_dir):
    """Without defer_reruns(): a view drawn before the selection changed is out
    of date, so the component that changed it reruns the script."""
    state = StateManager(session_key="earlier")
    first, second = _tables(temp_cache_dir)
    render_component(second, state, key="rows")  # waits for a scan
    with pytest.raises(Rerun):
        render_component(first, state, key="scans")  # selects scan 1
    assert rerun.call_count == 1

    # Next run: both views get the state they show, nothing reruns
    render_component(second, state, key="rows")
    render_component(first, state, key="scans")
    assert rerun.call_count == 1
    rows_call = vue.call_args_list[-2].kwargs
    assert list(table(rows_call, "tableData")["scan"]) == [1, 1]


def test_one_rerun_after_all_components(rerun, vue, temp_cache_dir):
    state = StateManager(session_key="defer")
    first, second = _tables(temp_cache_dir)
    rendered = []
    with pytest.raises(Rerun):
        with defer_reruns():
            render_component(second, state, key="rows")
            rendered.append("rows")
            render_component(first, state, key="scans")
            rendered.append("scans")
    # Both rendered (rows before the selection the scans table made), then one
    # rerun for the rows
    assert rendered == ["rows", "scans"]
    assert state.get_selection("scan") == 1
    assert rerun.call_count == 1

    # Next run: every payload is cached, nothing asks for a rerun
    with defer_reruns():
        render_component(second, state, key="rows")
        render_component(first, state, key="scans")
    assert rerun.call_count == 1
    rows_call = vue.call_args_list[-2].kwargs
    assert rows_call["key"] == "rows"
    assert list(table(rows_call, "tableData")["scan"]) == [1, 1]


def test_no_rerun_when_every_view_saw_the_state(rerun, vue, temp_cache_dir):
    state = StateManager(session_key="defer_in_order")
    first, second = _tables(temp_cache_dir)
    with defer_reruns():
        render_component(first, state, key="scans")
        render_component(second, state, key="rows")
    assert rerun.call_count == 0
    assert data_sent(vue.call_args.kwargs)


def test_nested_blocks_rerun_once_after_the_outer_one(rerun, vue, temp_cache_dir):
    """A grid deferring its own reruns inside a page that defers them too."""
    state = StateManager(session_key="nested")
    first, second = _tables(temp_cache_dir)
    rendered = []
    with pytest.raises(Rerun):
        with defer_reruns():
            with defer_reruns():
                render_component(second, state, key="rows")
                render_component(first, state, key="scans")
            rendered.append("inner done")
            render_component(second, state, key="rows2")
            rendered.append("rows2")
    assert rendered == ["inner done", "rows2"]
    assert rerun.call_count == 1


def test_no_rerun_when_the_block_raises(rerun):
    with pytest.raises(ValueError):
        with defer_reruns():
            from openms_insight.rendering.bridge import _deferred_rerun

            _deferred_rerun.get()[0] = True
            raise ValueError
    rerun.assert_not_called()


def test_data_request_resends_in_a_rerun(rerun, vue, runs, temp_cache_dir):
    """A view that missed its data asks for it; the data goes out with the
    next render, so the bridge reruns instead of waiting for another event."""
    state = StateManager(session_key="request")
    first, _ = _tables(temp_cache_dir)
    render_component(first, state, key="scans")  # sends the data
    runs.next()
    render_component(first, state, key="scans")
    assert not data_sent(vue.call_args.kwargs)

    # Streamlit keeps returning the value Vue sent last, request included
    vue.return_value = value(request("scans"))
    with pytest.raises(Rerun):
        render_component(first, state, key="scans")
    render_component(first, state, key="scans")
    assert data_sent(vue.call_args.kwargs)
    # ...and the kept request does not rerun or resend again
    runs.next()
    render_component(first, state, key="scans")
    assert not data_sent(vue.call_args.kwargs)

    vue.return_value = value(request("scans"))
    with pytest.raises(Rerun):
        render_component(first, state, key="scans")


def test_view_drawn_again_gets_its_data(
    rerun, vue, runs, mock_streamlit, temp_cache_dir
):
    """A view that a run leaves out (a layout without its cell) is gone from the
    page. Drawn again under the same key it is a new view: it gets its data, and
    its first data request counts although the earlier view sent one numbered
    the same. Before, the bridge took the data as delivered and ignored the
    request, and the view showed "Loading..." for good."""
    state = StateManager(session_key="remount")
    first, _ = _tables(temp_cache_dir)
    render_component(first, state, key="scans")
    vue.return_value = value(request("scans"))
    runs.next()
    with pytest.raises(Rerun):
        render_component(first, state, key="scans")
    render_component(first, state, key="scans")  # sends the data
    runs.next()
    render_component(first, state, key="scans")
    assert not data_sent(vue.call_args.kwargs)

    # A run without this view: Streamlit forgets its value, the browser its view
    del mock_streamlit["scans"]
    vue.return_value = None
    runs.next()
    render_component(first, state, key="scans")
    assert data_sent(vue.call_args.kwargs)
    assert list(table(vue.call_args.kwargs, "tableData")["id"]) == [0, 1, 2]

    # Its own requests count from 1 again, and are acted on
    del mock_streamlit["scans"]
    vue.return_value = value(request("scans"))
    runs.next()
    with pytest.raises(Rerun):
        render_component(first, state, key="scans")


def test_data_sent_in_a_run_that_reruns_is_sent_again(rerun, vue, runs, temp_cache_dir):
    """Starting a run drops the messages of the previous run that have not been
    delivered, so the data sent in a run that reruns is not counted as sent."""
    state = StateManager(session_key="dropped")
    first, second = _tables(temp_cache_dir)
    with pytest.raises(Rerun):
        with defer_reruns():
            render_component(second, state, key="rows")
            render_component(first, state, key="scans")
    assert data_sent(vue.call_args.kwargs)

    with defer_reruns():
        render_component(second, state, key="rows")
        render_component(first, state, key="scans")
    assert data_sent(vue.call_args.kwargs)  # sent again

    runs.next()
    with defer_reruns():
        render_component(second, state, key="rows")
        render_component(first, state, key="scans")
    assert not data_sent(vue.call_args.kwargs)


@pytest.mark.parametrize("defer", [True, False])
def test_click_is_seen_by_components_rendered_before_it(
    defer, rerun, vue, runs, mock_streamlit, temp_cache_dir
):
    """A click is applied before the first view draws: the components rendered
    before the clicked one get the new selection in the same run, and the
    click costs no rerun, with defer_reruns() or without."""
    state = StateManager(session_key="click")
    scans, rows = _tables(temp_cache_dir)

    def render():
        runs.next()
        with defer_reruns() if defer else contextlib.nullcontext():
            render_component(rows, state, key="rows")
            render_component(scans, state, key="scans")

    # Streamlit returns each component's last value on every run
    vue.side_effect = lambda **kwargs: mock_streamlit.get(kwargs["key"])
    mock_streamlit["scans"] = None
    with pytest.raises(Rerun):
        render()
    render()
    assert state.get_selection("scan") == 1
    reruns = rerun.call_count

    # The user clicks scan 2 in the table rendered last
    mock_streamlit["scans"] = value(select("scans", 5, scan=2))
    render()
    assert state.get_selection("scan") == 2
    assert rerun.call_count == reruns
    rows_call = vue.call_args_list[-2].kwargs
    assert rows_call["key"] == "rows"
    assert list(table(rows_call, "tableData")["scan"]) == [2]

    # The value Streamlit keeps returning is not applied again: a selection made
    # since (here by Python) stands
    state.set_selection("scan", 1)
    render()
    assert state.get_selection("scan") == 1


def test_view_event_is_applied_once(rerun, vue, runs, temp_cache_dir):
    # Streamlit returns the view's last value on every run: an action it
    # carries is applied for the first of them only
    state = StateManager(session_key="events")
    table, _ = _tables(temp_cache_dir)
    render_component(table, state, key="scans")
    applied = []
    table._handle_event = lambda event: applied.append(event["nonce"]) or True
    vue.return_value = value(event("scans", "a"))
    with pytest.raises(Rerun):
        render_component(table, state, key="scans")
    calls = rerun.call_count
    runs.next()
    render_component(table, state, key="scans")
    assert applied == ["a"]
    assert rerun.call_count == calls
    vue.return_value = value(event("scans", "b"))
    with pytest.raises(Rerun):
        render_component(table, state, key="scans")
    assert applied == ["a", "b"]


def test_new_filter_replaces_a_stale_selection_in_the_same_run(
    rerun, vue, temp_cache_dir
):
    """A table filtered by a selection made elsewhere gets its new rows with its
    own selection already replaced. Before, the stale row went out with the new
    rows: the view cleared it and sent that back, and only the rerun after that
    selected the first row, so one click cost two more round trips."""
    data = pl.LazyFrame({"id": [0, 1, 2, 3], "scan": [1, 1, 2, 2]})
    common = {"data": data, "cache_path": str(temp_cache_dir), "index_field": "id"}
    scans = Table(cache_id="scans", interactivity={"scan": "scan"}, **common)
    rows = Table(
        cache_id="rows", filters={"scan": "scan"}, interactivity={"row": "id"}, **common
    )
    state = StateManager(session_key="stale")

    def run():
        try:
            with defer_reruns():
                render_component(scans, state, key="scans")
                render_component(rows, state, key="rows")
        except Rerun:
            pass

    for _ in range(3):
        run()
    assert (state.get_selection("scan"), state.get_selection("row")) == (1, 0)

    # A click on scan 2
    state.set_selection("scan", 2)
    run()
    rows_call = vue.call_args_list[-1].kwargs
    assert list(table(rows_call, "tableData")["scan"]) == [2, 2]
    assert selection(rows_call)["row"] == 2
    assert state.get_selection("row") == 2


def test_fragment_run_reruns_the_page_for_a_change(
    rerun, vue, runs, mock_streamlit, temp_cache_dir
):
    """A fragment's run draws only its own views: the views outside it are not
    drawn again, so a click in it reruns the whole page, as before."""
    state = StateManager(session_key="fragment")
    scans, rows = _tables(temp_cache_dir)
    vue.side_effect = lambda **kwargs: mock_streamlit.get(kwargs["key"])
    mock_streamlit["scans"] = None
    render_component(scans, state, key="scans")
    runs.next()
    render_component(scans, state, key="scans")
    assert rerun.call_count == 0

    runs.ctx.fragment_ids_this_run = ["table_fragment"]
    runs.next()
    mock_streamlit["scans"] = value(select("scans", 5, scan=2))
    with pytest.raises(Rerun):
        render_component(scans, state, key="scans")
    assert state.get_selection("scan") == 2
    assert rerun.call_count == 1
