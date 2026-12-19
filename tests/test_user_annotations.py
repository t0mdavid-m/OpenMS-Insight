"""What a user marks on a view is kept in files, per view and data shown
(core/user_annotations.py), and reaches a view with every render."""

from __future__ import annotations

import gc
import json
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import polars as pl
import pytest
from view_values import render, select, value

from openms_insight import (
    AnnotationStore,
    LinePlot,
    SequenceView,
    StateManager,
    Table,
    annotate_views,
    defer_reruns,
    save_pending_annotations,
)
from openms_insight.core import user_annotations
from openms_insight.core.user_annotations import (
    MAX_FAILED,
    MAX_ITEMS,
    annotation_args,
    annotation_key,
    annotation_place,
    annotation_target,
    apply_annotation_event,
    apply_ops,
    clean_item,
    dispatch_event,
    safe_part,
)
from openms_insight.rendering import bridge
from openms_insight.rendering.bridge import render_component

LABEL = {"id": "a1", "kind": "label", "x": 1021.52, "y": 8.4e5, "text": "b7"}
NOTE = {"id": "n1", "kind": "note", "x": 500.0, "y": 2.0e5, "text": "check"}
OTHER_DATA = "the view shows other data by now"


def put(item):
    return {"op": "put", "item": item}


def changes(client, *numbered):
    """The event a view sends its changes with: each one is (its number, the
    place and the key of the document it was made on, the operation)."""
    ops = [{"n": n, "place": place, "key": key, **op} for n, place, key, op in numbered]
    return {"type": "annotations", "client": client, "ops": ops}


def _in_time(call, seconds=10):
    """Run ``call`` and fail, instead of hanging, if it does not come back."""
    done = []
    thread = threading.Thread(target=lambda: done.append(call()), daemon=True)
    thread.start()
    thread.join(seconds)
    assert done, "the call did not return"
    return done[0]


# --- Items ----------------------------------------------------------------------


def test_item_keeps_only_what_is_stored():
    item = clean_item({**LABEL, "junk": 1, "color": "#FF7501", "ax": 40, "ay": -9999})

    assert item == {
        "id": "a1",
        "kind": "label",
        "x": 1021.52,
        "y": 840000.0,
        "text": "b7",
        "color": "#ff7501",
        "ax": 40.0,
        "ay": -2000.0,
    }


@pytest.mark.parametrize(
    "item",
    [
        None,
        "label",
        {"kind": "arrow", "x": 1, "y": 1, "text": "t"},
        {"kind": "label", "x": float("nan"), "y": 1, "text": "t"},
        {"kind": "label", "x": float("inf"), "y": 1, "text": "t"},
        {"kind": "label", "x": 1, "text": "t"},
        {"kind": "label", "x": True, "y": 1, "text": "t"},
        {"kind": "label", "x": 1, "y": 1, "text": "  "},
        {"kind": "note", "x": 1, "y": 1},
        {"kind": "view", "text": ""},
        {"kind": "range", "x": 1},
        {"kind": "box", "x": 1, "y": 1, "x1": 2},
    ],
)
def test_what_is_not_an_item_is_refused(item):
    assert clean_item(item) is None


def test_lines_ranges_and_boxes_need_no_text():
    assert clean_item({"kind": "vline", "x": 5})["text"] == ""
    assert clean_item({"kind": "hline", "y": 5})["text"] == ""
    assert clean_item({"kind": "range", "x": 5, "x1": 9})["text"] == ""
    assert clean_item({"kind": "box", "x": 1, "y": 2, "x1": 3, "y1": 4})["text"] == ""


def test_text_is_cut_and_loses_control_characters():
    item = clean_item({"kind": "view", "text": "a\x00b\r\nc" + "x" * 5000})

    assert item["text"].startswith("ab\nc")
    assert len(item["text"]) == user_annotations.MAX_TEXT


def test_an_id_that_is_no_id_is_replaced():
    item = clean_item({**LABEL, "id": "../../etc/passwd"})

    assert item["id"] != "../../etc/passwd" and item["id"].isalnum()


def test_other_axes_and_categories_are_kept():
    item = clean_item(
        {"kind": "note", "x": "s2", "y": 3, "text": "t", "xref": "x2", "yref": "y"}
    )

    assert item["x"] == "s2" and item["xref"] == "x2" and "yref" not in item
    assert "xref" not in clean_item({**LABEL, "xref": "paper"})


# --- Operations -----------------------------------------------------------------


def test_put_adds_then_replaces_and_keeps_who_made_it():
    items, changed = apply_ops([], [put(LABEL)], "tom")
    assert changed and items[0]["author"] == "tom"
    created = items[0]["created"]

    items, changed = apply_ops(items, [put({**LABEL, "text": "b8"})], "assistant")

    assert changed and len(items) == 1
    assert items[0]["text"] == "b8"
    assert items[0]["author"] == "tom" and items[0]["created"] == created


def test_the_same_item_again_changes_nothing():
    items, _ = apply_ops([], [put(LABEL)])

    assert apply_ops(items, [put(LABEL)]) == (items, False)


def test_remove_and_clear():
    items, _ = apply_ops([], [put(LABEL), put({"kind": "vline", "x": 5, "id": "v"})])

    left, changed = apply_ops(items, [{"op": "remove", "id": "a1"}])
    assert changed and [i["id"] for i in left] == ["v"]
    assert apply_ops(left, [{"op": "remove", "id": "a1"}]) == (left, False)
    assert apply_ops(left, [{"op": "clear"}]) == ([], True)
    assert apply_ops([], [{"op": "clear"}]) == ([], False)


@pytest.mark.parametrize("ops", [None, "clear", 7, [None, "x", {"op": "explode"}]])
def test_operations_that_are_none_are_skipped(ops):
    items, _ = apply_ops([], [put(LABEL)])

    assert apply_ops(items, ops) == (items, False)


def test_a_view_keeps_a_limited_number_of_items():
    ops = [put({"kind": "vline", "x": i, "id": f"v{i}"}) for i in range(MAX_ITEMS + 5)]

    items, _ = apply_ops([], ops)

    assert len(items) == MAX_ITEMS


# --- The store ------------------------------------------------------------------


def test_documents_are_files_by_scope_and_key(tmp_path):
    store = AnnotationStore(tmp_path)

    doc = store.apply(["run a", "spectrum"], "spectrum-12", [put(LABEL)], "tom")

    path = tmp_path / "run_a" / "spectrum" / "spectrum-12.json"
    assert store.path(["run a", "spectrum"], "spectrum-12") == path
    assert json.loads(path.read_text()) == doc
    assert doc["revision"] == 1 and doc["key"] == "spectrum-12"
    assert doc["items"][0]["text"] == "b7" and doc["items"][0]["author"] == "tom"
    assert store.load(["run a", "spectrum"], "spectrum-12") == doc
    # Nothing is left beside the document
    assert [p.name for p in path.parent.iterdir()] == ["spectrum-12.json"]


def test_a_missing_or_broken_file_is_an_empty_document(tmp_path):
    store = AnnotationStore(tmp_path)
    assert store.load("view", "all") == {
        "schema": 1,
        "key": "all",
        "revision": 0,
        "items": [],
    }

    store.path("view", "all").parent.mkdir(parents=True)
    store.path("view", "all").write_text("{not json")
    assert store.load("view", "all")["items"] == []

    store.path("view", "all").write_text(json.dumps({"items": [LABEL, "x", LABEL]}))
    assert [i["id"] for i in store.load("view", "all")["items"]] == ["a1"]


def test_every_write_raises_the_revision_and_nothing_else_does(tmp_path):
    store = AnnotationStore(tmp_path)

    assert store.apply("view", "all", [put(LABEL)])["revision"] == 1
    assert store.apply("view", "all", [put(LABEL)])["revision"] == 1
    assert store.apply("view", "all", [{"op": "remove", "id": "nope"}])["revision"] == 1
    assert store.apply("view", "all", [{"op": "clear"}])["revision"] == 2


def test_a_change_by_another_process_is_read(tmp_path):
    """A second store on the folder stands in for an assistant's process."""
    ours, theirs = AnnotationStore(tmp_path), AnnotationStore(tmp_path)
    ours.apply("view", "all", [put(LABEL)])
    assert len(theirs.load("view", "all")["items"]) == 1

    theirs.put("view", "all", {"kind": "view", "text": "looks fine"}, "assistant")

    doc = ours.load("view", "all")
    assert [i["author"] for i in doc["items"]] == ["user", "assistant"]
    assert doc["revision"] == 2


def test_a_loaded_document_is_the_callers_own(tmp_path):
    store = AnnotationStore(tmp_path)
    store.apply("view", "all", [put(LABEL)])

    store.load("view", "all")["items"][0]["text"] = "changed"

    assert store.load("view", "all")["items"][0]["text"] == "b7"


def test_put_remove_clear_and_keys(tmp_path):
    store = AnnotationStore(tmp_path)

    kept = store.put("view", "scan-1", {"kind": "view", "text": " a note "}, "tom")
    assert kept["text"] == "a note" and kept["author"] == "tom"
    assert store.put("view", "scan-1", {"kind": "label"}) is None
    store.put("view", "scan-2", LABEL)
    assert store.keys("view") == ["scan-1", "scan-2"]

    assert store.remove("view", "scan-1", kept["id"])
    assert not store.remove("view", "scan-1", kept["id"])
    store.clear("view", "scan-2")
    assert store.keys("view") == [] and store.keys("nowhere") == []


def test_names_cannot_leave_the_folder(tmp_path):
    store = AnnotationStore(tmp_path / "store")

    path = store.path("../../outside", "../../../etc/passwd")

    assert path.is_relative_to(tmp_path / "store")
    assert safe_part("..") == "_" and safe_part("") == "_"


def test_writers_at_the_same_time_lose_nothing(tmp_path):
    store = AnnotationStore(tmp_path)

    def write(worker: int) -> None:
        for i in range(10):
            item = {"kind": "vline", "x": i, "id": f"w{worker}-{i}"}
            AnnotationStore(tmp_path).apply("view", "all", [put(item)])

    threads = [threading.Thread(target=write, args=(w,)) for w in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    doc = store.load("view", "all")
    assert len(doc["items"]) == 60 and doc["revision"] == 60


def test_a_lock_left_behind_does_not_stop_writing(tmp_path, monkeypatch):
    monkeypatch.setattr(user_annotations, "_LOCK_WAIT", 0.1)
    store = AnnotationStore(tmp_path)
    path = store.path("view", "all")
    path.parent.mkdir(parents=True)
    lock = path.with_name(f".{path.name}.lock")
    lock.touch()

    # A fresh lock: the writer waits a moment, then writes all the same
    assert store.apply("view", "all", [put(LABEL)])["revision"] == 1
    assert lock.exists()

    # An old one was left by a writer that died: it is taken over and removed
    monkeypatch.setattr(user_annotations, "_LOCK_STALE", 0.0)
    assert store.apply("view", "all", [{"op": "clear"}])["revision"] == 2
    assert not lock.exists()


def test_a_lock_that_cannot_be_removed_only_delays_a_write(tmp_path, monkeypatch):
    """A folder of the lock's name is nobody's lock to take over."""
    monkeypatch.setattr(user_annotations, "_LOCK_WAIT", 0.1)
    monkeypatch.setattr(user_annotations, "_LOCK_STALE", 0.0)
    store = AnnotationStore(tmp_path)
    path = store.path("view", "all")
    lock = path.with_name(f".{path.name}.lock")
    lock.mkdir(parents=True)

    doc = _in_time(lambda: store.apply("view", "all", [put(LABEL)]))

    assert doc["revision"] == 1 and lock.is_dir()
    assert [item["id"] for item in store.load("view", "all")["items"]] == ["a1"]


def test_a_lock_that_is_a_link_to_nowhere_only_delays_a_write(tmp_path, monkeypatch):
    monkeypatch.setattr(user_annotations, "_LOCK_WAIT", 0.1)
    store = AnnotationStore(tmp_path)
    path = store.path("view", "all")
    path.parent.mkdir(parents=True)
    lock = path.with_name(f".{path.name}.lock")
    try:
        lock.symlink_to(tmp_path / "nowhere")
    except (OSError, NotImplementedError):
        pytest.skip("no symbolic links here")

    assert _in_time(lambda: store.apply("view", "all", [put(LABEL)]))["revision"] == 1

    # Old enough to be a writer's that died, it is removed like any other
    monkeypatch.setattr(user_annotations, "_LOCK_STALE", 0.0)
    assert store.apply("view", "all", [{"op": "clear"}])["revision"] == 2
    assert not lock.is_symlink()


def _no_replacing(monkeypatch):
    """Make every replacement of a file fail, as on Windows while a reader
    holds it open for too long."""

    def refuse(tmp, path, **_):
        raise OSError("Could not replace the file") from PermissionError(
            13, "Permission denied"
        )

    monkeypatch.setattr("openms_insight.core.cache._replace_with_retry", refuse)


def test_a_write_that_fails_keeps_the_document_and_leaves_no_file(
    tmp_path, monkeypatch
):
    store = AnnotationStore(tmp_path)
    store.put("view", "all", LABEL)
    _no_replacing(monkeypatch)

    with pytest.raises(OSError):
        store.put("view", "all", {**LABEL, "id": "a2"})

    doc = store.load("view", "all")
    assert doc["revision"] == 1 and [item["id"] for item in doc["items"]] == ["a1"]
    assert [file.name for file in (tmp_path / "view").iterdir()] == ["all.json"]


# --- A component's annotations --------------------------------------------------


def _component(filters=None, defaults=None, **attributes):
    return SimpleNamespace(
        _filters=filters or {}, _filter_defaults=defaults or {}, **attributes
    )


def test_the_key_names_the_data_shown():
    plot = _component({"spectrum": "scan_id"})

    assert annotation_key(plot, {"spectrum": 12}) == "spectrum-12"
    assert annotation_key(plot, {"spectrum": 12.0}) == "spectrum-12"
    assert annotation_key(plot, {"spectrum": "a/b c"}) == "spectrum-a_b_c"
    assert annotation_key(_component(), {"spectrum": 12}) == "all"
    assert annotation_key(object(), {}) == "all"


def test_the_key_takes_every_filter_and_its_default():
    view = _component({"scan": "scan_idx", "mass": "mass_idx"}, {"mass": -1})

    assert annotation_key(view, {"scan": 3}) == "mass--1__scan-3"
    assert annotation_key(view, {"scan": 3, "mass": [7, 2]}) == "mass-2_7__scan-3"


def test_a_long_key_stays_a_file_name():
    view = _component({"proteins": "accession"})
    first = annotation_key(view, {"proteins": [f"P{i:05d}" for i in range(60)]})
    other = annotation_key(view, {"proteins": [f"P{i:05d}" for i in range(61)]})

    assert len(first) <= 120 and first != other


def test_a_view_without_a_store_gets_no_argument(tmp_path):
    assert annotation_args(_component(), {}) == {}


def test_a_view_with_a_store_gets_the_document_of_its_data(tmp_path):
    store = AnnotationStore(tmp_path)
    plot = _component(
        {"spectrum": "scan_id"}, _annotation_store=store, _annotation_scope="plot"
    )
    place = annotation_place(store, "plot")
    store.put("plot", "spectrum-2", LABEL, author="tom")

    assert annotation_args(plot, {"spectrum": 1}) == {
        "annotations": {
            "key": "spectrum-1",
            "place": place,
            "revision": 0,
            "items": [],
        }
    }
    sent = annotation_args(plot, {"spectrum": 2})["annotations"]
    assert sent["key"] == "spectrum-2" and sent["revision"] == 1
    assert [(item["id"], item["author"]) for item in sent["items"]] == [("a1", "tom")]


def test_the_place_tells_the_documents_of_one_scope_from_anothers(tmp_path):
    store = AnnotationStore(tmp_path)

    assert annotation_place(store, "run1") == annotation_place(store, ["run1"])
    assert annotation_place(store, "run1") != annotation_place(store, "run2")
    assert annotation_place(store, ["run1", "plot"]) != annotation_place(store, "run1")
    assert annotation_place(AnnotationStore(tmp_path / "x"), "run1") != (
        annotation_place(store, "run1")
    )
    # A name, not a path: it goes to the browser
    assert str(tmp_path) not in annotation_place(store, "run1")


def test_the_scope_defaults_to_the_cache_id(tmp_path):
    store = AnnotationStore(tmp_path)
    plot = _component(_annotation_store=store, _cache_id="peaks")
    place = annotation_place(store, "peaks")

    dispatch_event(plot, changes("v1", (1, place, "all", put(LABEL))))

    assert store.keys("peaks") == ["all"]


# --- What a view changed --------------------------------------------------------------


def _plot(tmp_path, **attributes):
    """A component with a store, the store and the place of its documents."""
    store = AnnotationStore(tmp_path)
    plot = _component(_annotation_store=store, _annotation_scope="plot", **attributes)
    return plot, store, annotation_place(store, "plot")


def test_a_views_changes_go_to_the_store_and_ask_for_a_redraw(tmp_path):
    handler = MagicMock(return_value=True)
    plot, store, place = _plot(
        tmp_path, _annotation_author="tom", _handle_event=handler
    )
    event = changes("v1", (1, place, "spectrum-2", put(LABEL)))
    record = {}

    # The view is drawn again: it is told that its change is kept
    assert dispatch_event(plot, event, record) is True
    handler.assert_not_called()
    assert store.load("plot", "spectrum-2")["items"][0]["author"] == "tom"
    assert record == {"client": "v1", "n": 1, "failed": []}
    assert annotation_args(plot, {}, record)["annotations"]["ack"] == {
        "client": "v1",
        "n": 1,
    }


def test_a_change_is_applied_once_however_often_it_is_sent(tmp_path):
    """A view sends every change that was not acknowledged with each value."""
    plot, store, place = _plot(tmp_path)
    first = (1, place, "all", put(LABEL))
    second = (2, place, "all", put({**LABEL, "id": "a2", "text": "y4"}))
    record = {}

    assert dispatch_event(plot, changes("v1", first), record) is True
    assert dispatch_event(plot, changes("v1", first, second), record) is True
    assert store.load("plot", "all")["revision"] == 2
    assert record["n"] == 2

    # Someone else removed the first label since: sent again, it does not return
    store.remove("plot", "all", "a1")
    assert dispatch_event(plot, changes("v1", first, second), record) is False
    doc = store.load("plot", "all")
    assert doc["revision"] == 3 and [item["id"] for item in doc["items"]] == ["a2"]


def test_changes_go_to_the_document_each_was_made_on(tmp_path):
    """Made on one spectrum and sent when the view shows the next."""
    plot, store, place = _plot(tmp_path)
    event = changes(
        "v1",
        (1, place, "spectrum-1", put(LABEL)),
        (2, place, "spectrum-2", put({**LABEL, "id": "a2"})),
        (4, place, "spectrum-1", {"op": "remove", "id": "a1"}),
        (5, place, "spectrum-1", put({**LABEL, "id": "a3"})),
    )
    record = {}

    assert dispatch_event(plot, event, record) is True

    ids = {
        key: [item["id"] for item in store.load("plot", key)["items"]]
        for key in ("spectrum-1", "spectrum-2")
    }
    assert ids == {"spectrum-1": ["a3"], "spectrum-2": ["a2"]}
    assert record == {"client": "v1", "n": 5, "failed": []}


def test_another_view_of_the_same_name_counts_from_one(tmp_path):
    """A page loaded again has a new view where the old one was."""
    plot, store, place = _plot(tmp_path)
    record = {}
    dispatch_event(
        plot,
        changes("v1", (5, place, "all", put(LABEL)), (6, place, "all", put(LABEL))),
        record,
    )
    assert record["n"] == 6

    event = changes("v2", (1, place, "all", put({**LABEL, "id": "a2"})))
    assert dispatch_event(plot, event, record) is True

    assert record == {"client": "v2", "n": 1, "failed": []}
    assert len(store.load("plot", "all")["items"]) == 2


def test_a_change_made_on_other_data_is_refused_and_said(tmp_path):
    """The app gave the component another dataset before the change arrived."""
    plot, store, place = _plot(tmp_path)
    elsewhere = annotation_place(store, "another run")
    event = changes(
        "v1", (1, elsewhere, "all", put(LABEL)), (2, place, "all", put(LABEL))
    )
    record = {}

    assert dispatch_event(plot, event, record) is True

    assert record == {"client": "v1", "n": 2, "failed": [[1, 1, OTHER_DATA]]}
    assert store.keys("another run") == []
    assert store.load("plot", "all")["revision"] == 1
    assert annotation_args(plot, {}, record)["annotations"]["ack"] == {
        "client": "v1",
        "n": 2,
        "failed": [[1, 1, OTHER_DATA]],
    }


def test_a_write_that_fails_is_said_with_its_reason_and_no_path(tmp_path, caplog):
    (tmp_path / "file").write_text("not a folder")
    plot, store, place = _plot(tmp_path / "file" / "annotations")
    event = changes(
        "v1",
        (1, place, "all", put(LABEL)),
        (2, place, "all", put({**LABEL, "id": "a2"})),
    )
    record = {}

    with caplog.at_level("WARNING"):
        assert dispatch_event(plot, event, record) is True

    # Handled all the same: the view stops waiting and says what happened
    assert record == {"client": "v1", "n": 2, "failed": [[1, 2, "Not a directory"]]}
    # The path is for the log, not for the browser
    assert str(tmp_path) in caplog.text
    assert str(tmp_path) not in json.dumps(annotation_args(plot, {}, record))


def test_the_reason_of_a_file_that_cannot_be_replaced(tmp_path, monkeypatch):
    plot, store, place = _plot(tmp_path)
    _no_replacing(monkeypatch)
    record = {}

    dispatch_event(plot, changes("v1", (1, place, "all", put(LABEL))), record)

    assert record["failed"] == [[1, 1, "Permission denied"]]
    assert str(tmp_path) not in json.dumps(record)


def test_an_item_the_store_does_not_take_is_said(tmp_path):
    plot, store, place = _plot(tmp_path)
    no_text = {"id": "a1", "kind": "label", "x": 1.0, "y": 2.0, "text": " "}
    record = {}

    dispatch_event(
        plot,
        changes(
            "v1",
            (1, place, "all", put(no_text)),
            (2, place, "all", put({**LABEL, "id": "a2"})),
            # Put and removed again in one go: nothing is missing afterwards
            (3, place, "all", put({**LABEL, "id": "a3"})),
            (4, place, "all", {"op": "remove", "id": "a3"}),
        ),
        record,
    )

    assert record["failed"] == [[1, 1, "the annotation is incomplete"]]
    assert [item["id"] for item in store.load("plot", "all")["items"]] == ["a2"]

    full = [put({"kind": "vline", "x": i, "id": f"v{i}"}) for i in range(MAX_ITEMS)]
    store.apply("plot", "full", full)
    one_more = changes("v1", (5, place, "full", put({**LABEL, "id": "a9"})))
    dispatch_event(plot, one_more, record)

    assert record["failed"][-1] == [5, 5, f"a view keeps {MAX_ITEMS} annotations"]


def test_only_the_newest_failures_are_kept(tmp_path):
    plot, store, place = _plot(tmp_path)
    record = {}

    for n in range(1, MAX_FAILED + 3):
        dispatch_event(plot, changes("v1", (n, "elsewhere", "all", put(LABEL))), record)

    assert len(record["failed"]) == MAX_FAILED
    assert record["failed"][-1] == [MAX_FAILED + 2, MAX_FAILED + 2, OTHER_DATA]


def test_without_a_record_every_change_of_an_event_is_applied(tmp_path):
    plot, store, place = _plot(tmp_path)
    event = changes("v1", (3, place, "all", put(LABEL)))

    assert dispatch_event(plot, event) is True
    store.clear("plot", "all")
    assert dispatch_event(plot, event) is True
    assert len(store.load("plot", "all")["items"]) == 1


def test_other_events_stay_the_components_own():
    handler = MagicMock(return_value=True)
    plot = _component(_handle_event=handler)

    assert dispatch_event(plot, {"type": "row_action", "id": "open"}) is True
    handler.assert_called_once_with({"type": "row_action", "id": "open"})
    assert dispatch_event(_component(), {"type": "row_action"}) is False


@pytest.mark.parametrize(
    "event",
    [
        {"type": "annotations", "ops": [{"n": 1, "key": "all", **put(LABEL)}]},
        {"type": "annotations", "client": "", "ops": []},
        {"type": "annotations", "client": 3, "ops": []},
        {"type": "annotations", "client": "v1", "ops": "clear"},
        {"type": "annotations", "client": "v1", "ops": [put(LABEL), "clear", None]},
        {"type": "annotations", "client": "v1", "ops": [{"n": "1", **put(LABEL)}]},
        {"type": "annotations", "client": "v1", "ops": [{"n": True, **put(LABEL)}]},
        {"type": "annotations", "client": "v1", "ops": [{"n": 0, **put(LABEL)}]},
    ],
)
def test_an_event_without_a_view_or_numbered_changes_writes_nothing(tmp_path, event):
    plot, store, place = _plot(tmp_path)
    for op in event["ops"] if isinstance(event["ops"], list) else []:
        if isinstance(op, dict):
            op.update(place=place, key="all")

    assert dispatch_event(plot, event, {}) is False
    assert apply_annotation_event(store, "plot", None, event, {}) is False
    assert store.load("plot", "all")["revision"] == 0


def test_a_change_that_names_no_data_is_handled_and_said(tmp_path):
    plot, store, place = _plot(tmp_path)
    record = {}

    for n, key in enumerate(("", 3, None, ["all"]), start=1):
        event = changes("v1", (n, place, key, put(LABEL)))
        assert dispatch_event(plot, event, record) is True

    assert record["n"] == 4
    assert [entry[2] for entry in record["failed"]] == ["the change names no data"] * 4
    assert not list(tmp_path.rglob("*.json"))


def test_without_a_store_annotation_events_are_dropped(tmp_path):
    handler = MagicMock()
    place = annotation_place(AnnotationStore(tmp_path), "plot")
    event = changes("v1", (1, place, "all", put(LABEL)))
    record = {}

    assert dispatch_event(_component(_handle_event=handler), event, record) is False
    handler.assert_not_called()
    assert record == {}


# --- Components -----------------------------------------------------------------


def _table(cache_dir, cache_id="rows", **kwargs):
    return Table(
        cache_id=cache_id,
        data=pl.LazyFrame({"id": [0, 1, 2], "scan": [1, 1, 2]}),
        cache_path=str(cache_dir),
        index_field="id",
        **kwargs,
    )


def test_set_annotation_store_takes_a_store_or_its_folder(
    mock_streamlit, temp_cache_dir, tmp_path
):
    table = _table(temp_cache_dir)
    assert table._annotation_store is None

    assert (
        table.set_annotation_store(tmp_path / "notes", scope="t", author="tom") is table
    )
    assert isinstance(table._annotation_store, AnnotationStore)
    assert table._annotation_store.folder == tmp_path / "notes"
    assert (table._annotation_scope, table._annotation_author) == ("t", "tom")

    store = AnnotationStore(tmp_path)
    assert table.set_annotation_store(store)._annotation_store is store
    assert table.set_annotation_store(None)._annotation_store is None
    assert table.set_annotation_store(False)._annotation_store is False
    with pytest.raises(ValueError):
        table.set_annotation_store(True)


def test_the_store_is_no_part_of_the_cache(mock_streamlit, temp_cache_dir, tmp_path):
    _table(temp_cache_dir).set_annotation_store(tmp_path)

    reloaded = Table(cache_id="rows", cache_path=str(temp_cache_dir))

    assert reloaded._annotation_store is None
    assert "annotations" not in reloaded._get_component_args()


def test_every_component_can_keep_annotations():
    """Also the views that are no BaseComponent (the sequence view)."""
    assert SequenceView._annotation_store is None
    assert callable(SequenceView.set_annotation_store)
    assert callable(LinePlot.set_annotation_store)


# --- Views annotated by the block they are drawn in -----------------------------------


class Plot:
    """Stands in for a component without filters."""

    _filters: dict = {}
    _filter_defaults: dict = {}


class Grid(Plot):
    pass


def test_a_view_drawn_in_a_block_is_annotated(tmp_path):
    store = AnnotationStore(tmp_path)
    plot = Plot()
    assert annotation_args(plot, {}) == {}

    with annotate_views(store, scope=["run1"], author="tom"):
        with annotate_views(scope="spectrum"):
            sent = annotation_args(plot, {})["annotations"]
            event = changes("v1", (1, sent["place"], "all", put(LABEL)))
            assert dispatch_event(plot, event, {}) is True
        # Outside the inner block the same component is another view
        assert annotation_target(plot)[1] == ["run1", "Plot"]

    assert sent["place"] == annotation_place(store, ["run1", "spectrum", "Plot"])
    kept = store.load(["run1", "spectrum", "Plot"], "all")["items"]
    assert [(item["id"], item["author"]) for item in kept] == [("a1", "tom")]
    assert (tmp_path / "run1" / "spectrum" / "Plot" / "all.json").is_file()
    # After the block nothing is annotated any more
    assert annotation_args(plot, {}) == {} and annotation_target(plot) is None


def test_views_of_a_block_are_told_apart_by_type_and_order(tmp_path):
    with annotate_views(tmp_path, scope="cell"):
        first, grid, second = Plot(), Grid(), Plot()
        scopes = [annotation_target(view)[1] for view in (first, grid, second, first)]
        assert scopes == [
            ["cell", "Plot"],
            ["cell", "Grid"],
            ["cell", "Plot_2"],
            ["cell", "Plot"],
        ]

    # A component that is gone does not hand its name to the next one made
    with annotate_views(tmp_path, scope="cell"):
        gone = Plot()
        assert annotation_target(gone)[1] == ["cell", "Plot"]
        del gone
        gc.collect()
        assert annotation_target(Plot())[1] == ["cell", "Plot_2"]


def test_a_block_without_a_store_continues_the_one_around_it(tmp_path):
    plot = Plot()
    with annotate_views(scope="alone"):
        assert annotation_target(plot) is None

    store = AnnotationStore(tmp_path)
    with annotate_views(store, scope="run1", author="tom"):
        with annotate_views(scope=["a", "b"]):
            assert annotation_target(plot) == (store, ["run1", "a", "b", "Plot"], "tom")
        with annotate_views(scope="c", author="assistant"):
            assert annotation_target(plot)[2] == "assistant"
        # A store names a place of its own, whatever is around it
        with annotate_views(tmp_path / "other", scope="d"):
            other, scope, author = annotation_target(plot)
            assert other.folder == tmp_path / "other"
            assert (scope, author) == (["d", "Plot"], None)


def test_a_components_own_store_counts_before_the_block(
    mock_streamlit, temp_cache_dir, tmp_path
):
    table = _table(temp_cache_dir)
    own = AnnotationStore(tmp_path / "own")

    with annotate_views(tmp_path / "block", scope="run1"):
        assert annotation_target(table)[1] == ["run1", "Table"]
        table.set_annotation_store(own, scope="mine", author="tom")
        assert annotation_target(table) == (own, "mine", "tom")
        # Left out of the block
        table.set_annotation_store(False)
        assert annotation_target(table) is None
        assert annotation_args(table, {}) == {}


# --- The Streamlit host ---------------------------------------------------------


class Rerun(Exception):
    """Stands in for Streamlit's RerunException."""


@pytest.fixture
def vue(mock_streamlit):
    def draw(**kwargs):
        # Streamlit keeps a component's last value under its key
        sent = vue.values.get(kwargs["key"])
        mock_streamlit[kwargs["key"]] = sent
        return sent

    vue = MagicMock(side_effect=draw)
    vue.values = {}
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


def _draw(component, state, key="rows"):
    try:
        render_component(component, state, key=key)
    except Rerun:
        pass


def _annotations(vue, key="rows"):
    """The ``annotations`` argument the view under ``key`` was sent last."""
    calls = [call for call in vue.call_args_list if call.kwargs["key"] == key]
    return render(calls[-1].kwargs)["args"].get("annotations")


def _event(view, event, nonce="n1"):
    return {"type": "event", "view": view, "nonce": nonce, "event": event}


def _arrives(session, vue, key, *messages):
    """A value of the view under ``key``, as Streamlit holds it when the run
    it asked for starts."""
    vue.values[key] = session[key] = value(*messages)


def _annotated_table(cache_dir, folder, scope="rows", **kwargs):
    table = _table(cache_dir, **kwargs)
    table.set_annotation_store(folder, scope=scope)
    return table


def test_streamlit_view_is_sent_its_document_with_every_render(
    rerun, vue, temp_cache_dir, tmp_path
):
    state = StateManager(session_key="sent")
    table = _annotated_table(temp_cache_dir, tmp_path, filters={"scan": "scan"})
    place = annotation_place(AnnotationStore(tmp_path), "rows")
    state.set_selection("scan", 1)

    _draw(table, state)
    assert _annotations(vue) == {
        "key": "scan-1",
        "place": place,
        "revision": 0,
        "items": [],
    }

    AnnotationStore(tmp_path).put("rows", "scan-1", {"kind": "view", "text": "note"})
    _draw(table, state)
    sent = _annotations(vue)
    assert sent["revision"] == 1 and [i["text"] for i in sent["items"]] == ["note"]

    state.set_selection("scan", 2)
    _draw(table, state)
    sent = _annotations(vue)
    assert (sent["key"], sent["revision"], sent["items"]) == ("scan-2", 0, [])


def test_streamlit_view_without_a_store_has_no_argument(rerun, vue, temp_cache_dir):
    state = StateManager(session_key="plain")

    _draw(_table(temp_cache_dir), state)

    assert _annotations(vue) is None


def test_streamlit_keeps_a_views_changes_before_it_draws(
    rerun, vue, mock_streamlit, temp_cache_dir, tmp_path
):
    """The run a view's value asks for sends the view the document with its
    change and that the change is kept: one run for one annotation."""
    state = StateManager(session_key="event")
    table = _table(temp_cache_dir)
    table.set_annotation_store(tmp_path, scope="rows", author="tom")
    _draw(table, state)  # the data, with its rerun
    _draw(table, state)
    before = rerun.call_count
    place = _annotations(vue)["place"]

    event = changes("v1", (1, place, "all", put(LABEL)))
    _arrives(mock_streamlit, vue, "rows", _event("rows", event))
    _draw(table, state)

    store = AnnotationStore(tmp_path)
    sent = _annotations(vue)
    assert sent["revision"] == 1 and sent["ack"] == {"client": "v1", "n": 1}
    assert [(i["id"], i["author"]) for i in sent["items"]] == [("a1", "tom")]
    assert rerun.call_count == before
    # Streamlit keeps returning the value: it is not applied again
    store.clear("rows", "all")
    _draw(table, state)
    assert _annotations(vue)["items"] == []
    assert store.load("rows", "all")["revision"] == 2
    assert rerun.call_count == before


def test_streamlit_applies_a_change_it_sees_only_while_drawing(
    rerun, vue, temp_cache_dir, tmp_path
):
    """Not there when the run started: the component applies it, and is drawn
    again to tell its view."""
    state = StateManager(session_key="late")
    table = _annotated_table(temp_cache_dir, tmp_path)
    _draw(table, state)
    _draw(table, state)
    before = rerun.call_count
    place = _annotations(vue)["place"]

    event = changes("v1", (1, place, "all", put(LABEL)))
    vue.values["rows"] = value(_event("rows", event))
    _draw(table, state)

    store = AnnotationStore(tmp_path)
    assert len(store.load("rows", "all")["items"]) == 1
    assert rerun.call_count == before + 1
    _draw(table, state)
    assert _annotations(vue)["ack"] == {"client": "v1", "n": 1}
    assert rerun.call_count == before + 1
    assert store.load("rows", "all")["revision"] == 1


def test_streamlit_selection_action_and_changes_in_one_value(
    rerun, vue, mock_streamlit, temp_cache_dir, tmp_path
):
    """A view sends what is pending together: its selection, an action of its
    own and its annotation changes."""
    state = StateManager(session_key="both")
    table = _annotated_table(temp_cache_dir, tmp_path, interactivity={"picked": "id"})
    table._handle_event = MagicMock(return_value=False)
    _draw(table, state)
    _draw(table, state)
    place = _annotations(vue)["place"]

    _arrives(
        mock_streamlit,
        vue,
        "rows",
        select("rows", int(state.get_state_for_vue().get("counter") or 0), picked=2),
        _event("rows", {"type": "row_action", "id": "open"}, "n2"),
        _event("rows", changes("v1", (1, place, "all", put(LABEL))), "n3"),
    )
    _draw(table, state)
    _draw(table, state)

    assert state.get_selection("picked") == 2
    table._handle_event.assert_called_once_with({"type": "row_action", "id": "open"})
    assert len(AnnotationStore(tmp_path).load("rows", "all")["items"]) == 1


def test_streamlit_keeps_the_changes_of_a_view_it_no_longer_draws(
    rerun, vue, mock_streamlit, temp_cache_dir, tmp_path
):
    """Marked, then the page shows another view before the mark was sent on."""
    state = StateManager(session_key="hidden")
    annotated = _annotated_table(temp_cache_dir, tmp_path)
    other = _table(temp_cache_dir, cache_id="other")
    for _ in range(2):
        _draw(annotated, state)
        _draw(other, state, key="other")
    place = _annotations(vue)["place"]

    event = changes("v1", (1, place, "all", put(LABEL)))
    _arrives(mock_streamlit, vue, "rows", _event("rows", event))
    _draw(other, state, key="other")  # this run draws the other view only

    store = AnnotationStore(tmp_path)
    assert [item["id"] for item in store.load("rows", "all")["items"]] == ["a1"]

    # Streamlit forgets the value of a component a run did not draw; the bridge
    # then forgets the component
    del mock_streamlit["rows"]
    _draw(other, state, key="other")
    assert "rows" not in mock_streamlit[bridge._ANNOTATED_KEY]
    assert "rows" not in mock_streamlit[bridge._ANNOTATION_RECORDS_KEY]


def test_a_page_without_annotated_views_keeps_what_is_pending(
    rerun, vue, mock_streamlit, temp_cache_dir, tmp_path
):
    """The page a user goes to calls save_pending_annotations() at its start."""
    state = StateManager(session_key="page")
    table = _annotated_table(temp_cache_dir, tmp_path)
    _draw(table, state)
    _draw(table, state)
    place = _annotations(vue)["place"]
    store = AnnotationStore(tmp_path)

    event = changes("v1", (1, place, "all", put(LABEL)))
    _arrives(mock_streamlit, vue, "rows", _event("rows", event))
    save_pending_annotations()
    assert len(store.load("rows", "all")["items"]) == 1

    more = changes("v1", (1, place, "all", put(LABEL)), (2, place, "all", put(NOTE)))
    _arrives(mock_streamlit, vue, "rows", _event("rows", more))
    with defer_reruns():
        pass
    assert store.load("rows", "all")["revision"] == 2


def test_streamlit_annotates_what_is_drawn_in_a_block(
    rerun, vue, mock_streamlit, temp_cache_dir, tmp_path
):
    state = StateManager(session_key="block")
    table = _table(temp_cache_dir)
    for _ in range(2):
        with annotate_views(tmp_path, scope=["run1", "rows"], author="tom"):
            _draw(table, state)
    store = AnnotationStore(tmp_path)
    scope = ["run1", "rows", "Table"]
    sent = _annotations(vue)
    assert sent["place"] == annotation_place(store, scope)

    # What the view sends is kept where it was drawn, also when the next run
    # reads it before it gets to the block
    event = changes("v1", (1, sent["place"], "all", put(LABEL)))
    _arrives(mock_streamlit, vue, "rows", _event("rows", event))
    save_pending_annotations()
    kept = store.load(scope, "all")["items"]
    assert [(item["id"], item["author"]) for item in kept] == [("a1", "tom")]

    with annotate_views(tmp_path, scope=["run1", "rows"]):
        _draw(table, state)
    assert _annotations(vue)["ack"] == {"client": "v1", "n": 1}

    # Drawn outside any block, the view is annotated no more
    _draw(table, state)
    assert _annotations(vue) is None
    assert "rows" not in mock_streamlit[bridge._ANNOTATED_KEY]


def test_streamlit_reads_the_views_values_once_per_run(
    rerun, vue, mock_streamlit, temp_cache_dir, tmp_path, monkeypatch
):
    """However many components a run draws."""
    run = SimpleNamespace(cursors={})
    monkeypatch.setattr(
        "streamlit.runtime.scriptrunner.get_script_run_ctx", lambda *_, **__: run
    )
    state = StateManager(session_key="once")
    annotated = _annotated_table(temp_cache_dir, tmp_path)
    other = _table(temp_cache_dir, cache_id="other")
    _draw(annotated, state)

    with patch.object(bridge, "save_pending_annotations") as save:
        run.cursors = {}  # Streamlit makes new ones for every run
        _draw(annotated, state)
        _draw(other, state, key="other")
        with defer_reruns():
            _draw(annotated, state)
        assert save.call_count == 1

        run.cursors = {}
        _draw(other, state, key="other")
        assert save.call_count == 2


def test_streamlit_keeps_a_change_with_the_data_it_was_made_on(
    rerun, vue, mock_streamlit, temp_cache_dir, tmp_path
):
    """The app gives the component the next dataset in the run a change of the
    first arrives in."""
    state = StateManager(session_key="datasets")
    table = _annotated_table(temp_cache_dir, tmp_path, scope="run1")
    _draw(table, state)
    _draw(table, state)
    first = _annotations(vue)["place"]
    store = AnnotationStore(tmp_path)

    event = changes("v1", (1, first, "all", put(LABEL)))
    _arrives(mock_streamlit, vue, "rows", _event("rows", event))
    table.set_annotation_store(tmp_path, scope="run2")
    _draw(table, state)

    assert store.keys("run1") == ["all"] and store.keys("run2") == []
    sent = _annotations(vue)
    assert sent["place"] == annotation_place(store, "run2") and sent["items"] == []
    assert sent["ack"] == {"client": "v1", "n": 1}

    # Made on the first dataset after the page drew the second: refused, and
    # the view is told
    late = changes("v1", (2, first, "all", put(NOTE)))
    _arrives(mock_streamlit, vue, "rows", _event("rows", late))
    _draw(table, state)

    assert _annotations(vue)["ack"] == {
        "client": "v1",
        "n": 2,
        "failed": [[2, 2, OTHER_DATA]],
    }
    assert store.keys("run2") == []
    assert len(store.load("run1", "all")["items"]) == 1


def test_streamlit_tells_a_view_what_could_not_be_kept(
    rerun, vue, mock_streamlit, temp_cache_dir, tmp_path
):
    (tmp_path / "file").write_text("not a folder")
    state = StateManager(session_key="failed")
    table = _annotated_table(temp_cache_dir, tmp_path / "file" / "annotations")
    _draw(table, state)
    _draw(table, state)
    place = _annotations(vue)["place"]

    event = changes("v1", (1, place, "all", put(LABEL)))
    _arrives(mock_streamlit, vue, "rows", _event("rows", event))
    render_component(table, state, key="rows")  # the page is drawn all the same

    sent = _annotations(vue)
    assert sent["items"] == []
    assert sent["ack"] == {
        "client": "v1",
        "n": 1,
        "failed": [[1, 1, "Not a directory"]],
    }


def test_streamlit_forgets_a_component_that_keeps_annotations_no_more(
    rerun, vue, mock_streamlit, temp_cache_dir, tmp_path
):
    state = StateManager(session_key="off")
    table = _annotated_table(temp_cache_dir, tmp_path)
    _draw(table, state)
    _draw(table, state)
    assert "rows" in mock_streamlit[bridge._ANNOTATED_KEY]

    table.set_annotation_store(None)
    _draw(table, state)

    assert _annotations(vue) is None
    assert "rows" not in mock_streamlit[bridge._ANNOTATED_KEY]
    assert "rows" not in mock_streamlit[bridge._ANNOTATION_RECORDS_KEY]
