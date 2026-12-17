"""Tests of the oligomer table: its arguments, data and the events it accepts."""

import pytest

from openms_insight import OligomerTable


def _payload(**extra):
    payload = {
        "headline": "Dimer",
        "headline_color": "#2e7d32",
        "caption": "Chance 0.01",
        "window": {"low": 1000.0, "high": 1003.0, "peak": 1001.5},
        "has_ms1": True,
        "selected": None,
        "rows": [
            {
                "group": "Isolated ion",
                "copies": [["A", 2, "#1565c0"]],
                "charge": 12,
                "chance": 0.01,
                "fits": [{"name": "+Na", "delta": 22.0}],
                "pick": 0,
                "chips": [
                    {"id": "alphafold", "label": "AlphaFold"},
                    {"id": "pdb:1abc:A", "label": "1ABC"},
                ],
            },
            {"group": "Larger complexes in MS1", "copies": [], "fits": [], "chips": []},
        ],
    }
    payload.update(extra)
    return payload


def _table(handler=None, **kwargs):
    table = OligomerTable("olig", **kwargs).set_oligomers(_payload())
    if handler is not None:
        table.on_action(handler)
    return table


def test_component_args():
    table = OligomerTable("olig", settings_label="Settings")
    assert table._get_component_args() == {
        "componentType": "OligomerTable",
        "title": "Oligomeric state",
        "settingsLabel": "Settings",
        "actions": False,
    }
    table.on_action(lambda action: True)
    assert table._get_component_args()["actions"] is True


def test_help_default_and_none():
    assert "structure" in OligomerTable("olig")._help.lower()
    assert OligomerTable("olig", help=None)._help is None


def test_set_oligomers_validates():
    table = OligomerTable("olig")
    with pytest.raises(TypeError):
        table.set_oligomers(["rows"])
    with pytest.raises(ValueError):
        table.set_oligomers({"rows": ["not a dict"]})
    assert table.set_oligomers(None)._get_render_key() is None


def test_render_key_follows_payload():
    table = _table()
    first = table._get_render_key()
    data = table._prepare_vue_data({})
    assert data["oligomers"]["headline"] == "Dimer"
    assert data["_hash"] == first
    table.set_oligomers(_payload(headline="Trimer"))
    assert table._get_render_key() != first


@pytest.mark.parametrize(
    "event, action",
    [
        (
            {"op": "structure", "row": 0, "id": "pdb:1abc:A"},
            {"op": "structure", "row": 0, "id": "pdb:1abc:A"},
        ),
        ({"op": "structure", "row": 0, "id": "pdb:9zzz:A"}, None),
        ({"op": "structure", "row": 5, "id": "alphafold"}, None),
        ({"op": "structure", "row": True, "id": "alphafold"}, None),
        ({"op": "fit", "row": 0, "index": 0}, {"op": "fit", "row": 0, "index": 0}),
        ({"op": "fit", "row": 0, "index": -1}, {"op": "fit", "row": 0, "index": -1}),
        ({"op": "fit", "row": 0, "index": 1}, None),
        ({"op": "fit", "row": 0, "index": False}, None),
        ({"op": "settings"}, {"op": "settings"}),
        ({"op": "delete"}, None),
    ],
)
def test_events(event, action):
    received = []
    table = _table(lambda a: received.append(a) or True, settings_label="Settings")
    rerun = table._handle_event({"type": "oligomer", **event})
    assert received == ([action] if action else [])
    assert rerun is bool(action)


def test_settings_needs_a_label():
    received = []
    table = _table(received.append)
    assert table._handle_event({"type": "oligomer", "op": "settings"}) is False
    assert received == []


def test_other_events_and_no_handler():
    received = []
    table = _table(received.append)
    assert table._handle_event({"type": "click", "op": "settings"}) is False
    assert (
        _table()._handle_event({"type": "oligomer", "op": "fit", "row": 0, "index": 0})
        is False
    )
    assert received == []
