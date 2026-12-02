"""The annotation store and the deconvolved spectrum's annotation editor."""

import json

import polars as pl

from openms_insight import AnnotationStore, DeconvolvedSpectrum
from openms_insight.core.annotations import clean_version


def label(mass, text="y12"):
    return {"id": "a", "mass": mass, "tol_ppm": 10, "text": text, "color": "#f00"}


def test_empty_document(tmp_path):
    store = AnnotationStore(tmp_path)
    doc = store.load("deconvolved", 12)
    assert doc["versions"] == {} and doc["revision"] == 0 and doc["active"] is None
    assert not (tmp_path / "deconvolved").exists()


def test_save_writes_atomically_and_counts_revisions(tmp_path):
    store = AnnotationStore(tmp_path)
    ok, doc = store.save("deconvolved", 12, "Figure 2", {"labels": [label(1000.5)]}, 0)
    assert ok and doc["revision"] == 1 and doc["active"] == "Figure 2"
    path = tmp_path / "deconvolved" / "12.json"
    stored = json.loads(path.read_text())
    assert stored["versions"]["Figure 2"]["labels"][0]["mass"] == 1000.5
    assert not [p for p in path.parent.iterdir() if p.suffix == ".tmp"]
    ok, doc = store.save("deconvolved", 12, "Figure 2", {"labels": []}, 1)
    assert ok and doc["revision"] == 2


def test_stale_save_is_refused(tmp_path):
    store = AnnotationStore(tmp_path)
    store.save("s", 1, "A", {"labels": [label(1.0)]}, 0)
    store.save("s", 1, "A", {"labels": [label(2.0)]}, 1)
    ok, doc = store.save("s", 1, "A", {"labels": [label(3.0)]}, 1)
    assert not ok
    assert doc["versions"]["A"]["labels"][0]["mass"] == 2.0


def test_unknown_keys_and_bad_labels_are_dropped(tmp_path):
    store = AnnotationStore(tmp_path)
    _, doc = store.save(
        "s", 1, "A", {"labels": [label(1.0), {"text": "no mass"}], "evil": 1}
    )
    version = doc["versions"]["A"]
    assert "evil" not in version and len(version["labels"]) == 1


def test_versions_create_copy_rename_delete(tmp_path):
    store = AnnotationStore(tmp_path)
    store.save("s", 1, "A", {"labels": [label(1.0)]})
    doc = store.create("s", 1, "A", copy_of="A")
    assert doc["active"] == "A 2"
    assert doc["versions"]["A 2"]["labels"][0]["mass"] == 1.0
    doc = store.rename("s", 1, "A 2", "Poster")
    assert "Poster" in doc["versions"] and doc["active"] == "Poster"
    doc = store.delete("s", 1, "Poster")
    assert doc["active"] == "A"
    doc = store.delete("s", 1, "A")
    assert doc["versions"] == {}
    assert not (tmp_path / "s" / "1.json").exists()


def test_reset_keeps_versions_and_shows_default(tmp_path):
    store = AnnotationStore(tmp_path)
    store.save("s", 1, "A", {"labels": [label(1.0)]})
    doc = store.reset("s", 1)
    assert doc["active"] == "Default"
    assert doc["versions"]["Default"].get("labels") is None
    assert "A" in doc["versions"]
    assert store.select("s", 1, "A")["active"] == "A"


def test_spectrum_keys_cannot_leave_the_folder(tmp_path):
    store = AnnotationStore(tmp_path / "ann")
    store.save("../x", "../../etc/passwd", "A", {})
    written = list((tmp_path / "ann").rglob("*.json"))
    assert len(written) == 1
    assert (tmp_path / "ann") in written[0].parents


def spectrum(tmp_path):
    data = pl.DataFrame(
        {"scan": [1, 2], "masses": [[1000.0], [2000.0]], "intensities": [[5.0], [7.0]]}
    )
    return DeconvolvedSpectrum(
        cache_id="ann_test",
        data=data,
        filters={"scan": "scan"},
        cache_path=str(tmp_path / "cache"),
    )


def test_component_sends_the_document_of_the_shown_spectrum(tmp_path):
    view = spectrum(tmp_path)
    assert "annotationEditor" not in view._get_component_args()
    assert "annotations" not in view._state_args({"scan": 2})
    store = AnnotationStore(tmp_path / "ann")
    store.save("deconvolved", 2, "A", {"labels": [label(2000.0)]})
    view.set_annotation_store(store)
    assert view._get_component_args()["annotationEditor"] is True
    args = view._state_args({"scan": 2})["annotations"]
    assert args["spectrum"] == "2" and args["document"]["active"] == "A"


def test_events_save_without_rerun_and_select_with_one(tmp_path):
    view = spectrum(tmp_path)
    store = AnnotationStore(tmp_path / "ann")
    view.set_annotation_store(store)
    save = {
        "type": "annotation",
        "action": "save",
        "spectrum": "2",
        "name": "A",
        "revision": 0,
        "version": {"labels": [label(2000.0)]},
        "nonce": 1,
    }
    assert view._handle_event(save) is False
    assert store.load("deconvolved", 2)["revision"] == 1
    create = {"type": "annotation", "action": "create", "spectrum": "2", "name": "B"}
    assert view._handle_event(create) is True
    assert store.load("deconvolved", 2)["active"] == "B"
    assert view._handle_event({"type": "other"}) is False


def test_store_is_not_part_of_the_cache_config(tmp_path):
    view = spectrum(tmp_path)
    before = view._get_cache_config()
    view.set_annotation_store(AnnotationStore(tmp_path / "ann"))
    assert view._get_cache_config() == before


def test_versions_keep_and_restore_linked_selections(tmp_path, mock_streamlit):
    from openms_insight.core import state as state_module

    state_module.reset_default_state_manager()
    state = state_module.get_default_state_manager()
    view = spectrum(tmp_path)
    view.set_fragment_matches_identifier("fragment_matches")
    store = AnnotationStore(tmp_path / "ann")
    view.set_annotation_store(store, not_kept=["noise"])
    state.set_selection("scan", 2)
    state.set_selection("proteoform", 7)
    state.set_selection("go_terms", ["GO:1", "GO:2"])
    state.set_selection("table_page", 3)
    state.set_selection("fragment_matches", [{"ion": "b3"}])
    state.set_selection("noise", 1)
    save = {"type": "annotation", "action": "save", "spectrum": "2", "name": "A"}
    view._handle_event(save)
    kept = store.load("deconvolved", 2)["versions"]["A"]["selections"]
    assert kept == {"proteoform": 7, "go_terms": ["GO:1", "GO:2"]}

    view._handle_event(
        {"type": "annotation", "action": "create", "spectrum": "2", "name": "B"}
    )
    state.set_selection("proteoform", 9)
    state.set_selection("go_terms", ["GO:3"])
    assert view._handle_event(
        {"type": "annotation", "action": "select", "spectrum": "2", "name": "A"}
    )
    assert state.get_selection("proteoform") == 7
    assert state.get_selection("go_terms") == ["GO:1", "GO:2"]
    assert state.get_selection("scan") == 2
    state_module.reset_default_state_manager()


def test_label_format_and_per_label_format_are_kept(tmp_path):
    store = AnnotationStore(tmp_path)
    ok, doc = store.save(
        "deconv",
        "7",
        "Figure",
        {
            "label_format": {"fields": ["ion", "charge"], "decimals": 2},
            "labels": [{"mass": 1000.5, "text": "x", "format": {"fields": ["mass"]}}],
        },
    )
    assert ok
    version = doc["versions"]["Figure"]
    assert version["label_format"] == {"fields": ["ion", "charge"], "decimals": 2}
    assert version["labels"][0]["format"] == {"fields": ["mass"]}


def test_writer_is_recorded_as_client(tmp_path):
    store = AnnotationStore(tmp_path)
    changed, doc = store.apply(
        "deconv", "7", {"action": "save", "name": "A", "version": {}, "client": "tab-1"}
    )
    assert changed and doc["client"] == "tab-1"
    changed, doc = store.apply(
        "deconv", "7", {"action": "create", "name": "B", "client": "tab-2"}
    )
    assert changed and doc["client"] == "tab-2"
    assert store.load("deconv", "7")["client"] == "tab-2"


def test_a_tab_is_never_refused_its_own_save(tmp_path):
    store = AnnotationStore(tmp_path)
    store.save("deconv", "7", "A", {}, base_revision=0, client="tab-1")
    store.save("deconv", "7", "A", {}, base_revision=1, client="tab-1")
    # The tab saved again before the document came back: still its own write
    ok, doc = store.save(
        "deconv", "7", "A", {"labels": [label(5.0)]}, base_revision=1, client="tab-1"
    )
    assert ok and doc["revision"] == 3
    # Another tab with the same stale revision is refused
    ok, doc = store.save("deconv", "7", "A", {}, base_revision=1, client="tab-2")
    assert not ok and doc["revision"] == 3


def test_pending_edit_is_saved_before_switching_version(tmp_path):
    view = spectrum(tmp_path)
    store = AnnotationStore(tmp_path / "ann")
    view.set_annotation_store(store)
    store.save("deconvolved", 2, "A", {})
    store.create("deconvolved", 2, "B")
    event = {
        "type": "annotation",
        "action": "select",
        "spectrum": "2",
        "name": "A",
        "client": "tab-1",
        "pending": {"name": "B", "version": {"labels": [label(2000.0)]}, "revision": 2},
    }
    assert view._handle_event(event) is True
    doc = store.load("deconvolved", 2)
    assert doc["active"] == "A"
    assert doc["versions"]["B"]["labels"][0]["mass"] == 2000.0


def test_fragment_edits_are_kept(tmp_path):
    edits = {
        "hidden_types": ["a"],
        "hidden": ["y12"],
        "renamed": {"b7": "b7*"},
        "added": [{"id": "f1", "name": "b9", "kind": "N", "x": 1023.5, "axis": "mass"}],
    }
    assert clean_version({"fragment_edits": edits, "junk": 1}) == {
        "fragment_edits": edits
    }
