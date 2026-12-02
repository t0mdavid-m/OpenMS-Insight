"""The identifiers a view names to the page, for finding the views linked to it."""

from types import SimpleNamespace

from openms_insight.rendering.bridge import _link_identifiers


def test_filters_and_interactivity_without_pagination():
    component = SimpleNamespace(
        _filters={"scan": "scan_idx", "table_page": "x"},
        _filter_defaults={},
        _interactivity={"mass": "mass_idx", "scan": "scan_idx"},
    )
    assert _link_identifiers(component) == ["scan", "mass"]


def test_filter_groups_of_each_side():
    component = SimpleNamespace(
        get_validation_filter_groups=lambda: [
            ({"top": "a"}, {}),
            ({"bottom": "b"}, {}),
        ],
        _interactivity=None,
    )
    assert _link_identifiers(component) == ["top", "bottom"]


def test_nothing_linked():
    assert _link_identifiers(SimpleNamespace()) == []
