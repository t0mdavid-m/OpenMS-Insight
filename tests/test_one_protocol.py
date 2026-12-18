"""Every component reaches its view in the messages of the view protocol, under
Streamlit as under the WebSocket server (ADR 0002: one protocol for all hosts)."""

from unittest.mock import MagicMock, patch

import pytest
from component_cases import (
    COMPONENT_ARGNAMES,
    COMPONENT_CASES,
    COMPONENT_IDS,
    build_kwargs,
)
from view_values import annotate, render, value

from openms_insight import StateManager
from openms_insight.core.session import use_session_store
from openms_insight.hosts.server import InsightServer, _Link
from openms_insight.rendering import bridge
from openms_insight.rendering.bridge import get_component_annotations, render_component


class Rerun(Exception):
    pass


@pytest.fixture
def vue(mock_streamlit):
    def draw(**kwargs):
        mock_streamlit[kwargs["key"]] = vue.return_value
        return vue.return_value

    vue = MagicMock(return_value=None, side_effect=draw)
    with (
        patch("openms_insight.rendering.bridge.st.session_state", mock_streamlit),
        patch("openms_insight.rendering.bridge.st.rerun", side_effect=Rerun),
        patch(
            "openms_insight.rendering.bridge.get_vue_component_function",
            return_value=vue,
        ),
    ):
        yield vue


def _component(request, temp_cache_dir, cls, data_fixture, extra, fixtures):
    return cls(
        cache_id=f"proto_{cls.__name__}",
        data=request.getfixturevalue(data_fixture),
        cache_path=str(temp_cache_dir),
        **build_kwargs(request, extra, fixtures),
    )


@pytest.mark.parametrize(COMPONENT_ARGNAMES, COMPONENT_CASES, ids=COMPONENT_IDS)
def test_streamlit_renders_are_protocol_messages(
    vue,
    temp_cache_dir,
    request,
    ComponentClass,
    data_fixture,
    extra_kwargs,
    fixture_kwargs,
):
    component = _component(
        request,
        temp_cache_dir,
        ComponentClass,
        data_fixture,
        extra_kwargs,
        fixture_kwargs,
    )
    state = StateManager(session_key=f"proto_{ComponentClass.__name__}")
    for _ in range(3):  # no data yet, then the data, then its hash
        try:
            render_component(component, state, key="view")
        except Rerun:
            pass
        message = render(vue.call_args.kwargs)
        assert message["view"] == "view"
        assert message["args"]["component"] == component._get_vue_component_name()
        data = message["data"]
        # Tables travel beside the message, as Streamlit's Arrow arguments
        for name, table in data.get("tables", {}).items():
            assert table == {"arrow": ""}
            assert f"table__{name}" in vue.call_args.kwargs


@pytest.mark.parametrize(COMPONENT_ARGNAMES, COMPONENT_CASES, ids=COMPONENT_IDS)
def test_server_renders_are_protocol_messages(
    temp_cache_dir,
    request,
    ComponentClass,
    data_fixture,
    extra_kwargs,
    fixture_kwargs,
):
    component = _component(
        request,
        temp_cache_dir,
        ComponentClass,
        data_fixture,
        extra_kwargs,
        fixture_kwargs,
    )
    server = InsightServer()
    server.add("view", component)
    link = _Link(socket=None)
    with use_session_store({}):
        first = server._render("s", "view", link)
        second = server._render("s", "view", link)
    from openms_insight.contracts import validate_to_view

    validate_to_view(first)
    validate_to_view(second)
    assert first["type"] == "render"
    if "tables" in first["data"]:
        assert second["type"] == "selection"  # data held, arguments unchanged


def test_annotations_are_stored_once_and_cleared_by_an_empty_table(
    vue, mock_streamlit, temp_cache_dir, request
):
    from openms_insight import Table

    table = Table(
        cache_id="ann",
        data=request.getfixturevalue("sample_table_data"),
        cache_path=str(temp_cache_dir),
    )
    state = StateManager(session_key="ann")
    vue.return_value = value(
        annotate(
            "view", {"peak_id": [1], "highlight_color": ["red"], "annotation": ["b2"]}
        )
    )
    for _ in range(2):
        try:
            render_component(table, state, key="view")
        except Rerun:
            pass
    assert get_component_annotations("view")["annotation"].to_list() == ["b2"]
    vue.return_value = value(annotate("view", None))
    try:
        render_component(table, state, key="view")
    except Rerun:
        pass
    assert get_component_annotations("view") is None
    assert bridge._HANDLED_VALUES_KEY in mock_streamlit


def test_server_renders_a_sequence_view(temp_cache_dir):
    """A component without get_initial_selection (SequenceView) renders too."""
    from openms_insight import SequenceView
    from openms_insight.contracts import validate_to_view

    server = InsightServer()
    server.add(
        "seq",
        SequenceView(
            cache_id="proto_seq",
            sequence_data=("PEPTIDEK", 1),
            cache_path=str(temp_cache_dir),
        ),
    )
    with use_session_store({}):
        message = server._render("s", "seq", _Link(socket=None))
    assert validate_to_view(message)["args"]["component"] == "SequenceView"
