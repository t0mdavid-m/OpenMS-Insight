"""The panel argument: which views full screen shows together (core/panel.py)."""

from types import SimpleNamespace

from openms_insight.core.panel import panel_args, panel_identifiers


class SequenceView:
    """Stand-in named like a component without a title."""

    _filters = {"spectrum": "scan_id"}
    _interactivity = {"peak": "peak_id"}


def test_identifiers_cover_every_kind_of_link():
    component = SimpleNamespace(
        _filters={"spectrum": "scan_id"},
        _interactivity={"peak": "peak_id"},
        _multi_select={"proteins": "protein_id"},
        _zoom_identifier="map_zoom",
    )
    assert panel_identifiers(component) == ["map_zoom", "peak", "proteins", "spectrum"]


def test_unlinked_component_has_no_identifiers():
    assert panel_identifiers(SimpleNamespace(_filters={}, _interactivity=None)) == []


def test_title_is_the_components_title():
    component = SimpleNamespace(_title="  Peak map ", _filters={}, _interactivity={})
    assert panel_args(component, "svc_map") == {
        "key": "svc_map",
        "title": "Peak map",
        "identifiers": [],
    }


def test_title_falls_back_to_the_class_name_in_words():
    args = panel_args(SequenceView(), "svc_seq")
    assert args["title"] == "Sequence view"
    assert args["identifiers"] == ["peak", "spectrum"]
