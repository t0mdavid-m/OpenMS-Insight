"""What a person or an assistant marks on a view, kept in files the app names.

A view with an annotation store offers a right-click menu on its plot: a label
on a point, a note, a line, a range, a box, and notes on the view as a whole.
Each view keeps one document per *data it shows*: the values of its filters make
the key, so the labels of spectrum 12 come back whenever spectrum 12 is shown,
on any computer that has the folder.

The files are plain JSON, one per ``(scope, key)``::

    <folder>/<scope>/<key>.json
    {"schema": 1, "key": "spectrum-12", "revision": 4, "items": [
        {"id": "a1", "kind": "label", "x": 1021.52, "y": 8.4e5, "text": "b7",
         "author": "user", "created": "...", "updated": "..."}]}

Writers send *operations* (put an item, remove one, remove all), never the whole
document, so a browser and an assistant can write to the same view without
overwriting each other. Every write replaces the file atomically and raises its
``revision``; a view is sent the document with each render and shows a newer
revision at once.

A view numbers its changes and sends every one the engine has not acknowledged
with each value it sends, so a host that keeps only a view's last value
(Streamlit) loses none of them. The host keeps a small record per view of the
numbers it handled (``apply_annotation_event``) and sends it back with the
document (``annotation_args``): the view then knows what is kept, and is told
when a change could not be (the folder cannot be written, the app shows other
data by now).

Not to be confused with ``core/annotations.py``: that passes a sequence view's
fragment annotations to the spectrum beside it and stores nothing.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import threading
import time
import uuid
from collections.abc import Iterator, Mapping, MutableMapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .cache import atomic_write

_logger = logging.getLogger(__name__)

SCHEMA = 1

#: What can be marked. ``label``: a text pointing at a data point. ``note``: a
#: text at a position. ``vline`` / ``hline``: a line across the plot. ``range``:
#: a band between two x values. ``box``: a rectangle. ``view``: a note on the
#: view as a whole (the only kind a table or a 3D plot takes).
KINDS = ("label", "note", "vline", "hline", "range", "box", "view")

#: The coordinates each kind needs.
_REQUIRED: dict[str, tuple[str, ...]] = {
    "label": ("x", "y"),
    "note": ("x", "y"),
    "vline": ("x",),
    "hline": ("y",),
    "range": ("x", "x1"),
    "box": ("x", "y", "x1", "y1"),
    "view": (),
}

MAX_ITEMS = 500
MAX_TEXT = 2000
MAX_OPS = 500
#: The type of the event a view sends its changes with
ANNOTATION_EVENT = "annotations"
#: Changes that could not be kept which a view is told about: the newest ranges
MAX_FAILED = 8
#: Farthest a label may sit from its point, in pixels
MAX_OFFSET = 2000.0

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_AXIS = re.compile(r"^[xy]\d{0,2}$")
_COLOR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
# Control characters other than the line break and the tab
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

# How long a writer waits for another one, and when a lock counts as left behind
_LOCK_WAIT = 3.0
_LOCK_STALE = 15.0

_THREAD_LOCK = threading.Lock()
# Documents read, by path: (file stamp, document)
_CACHE: dict[str, tuple[tuple[int, int, int], dict[str, Any]]] = {}
_CACHE_SIZE = 512
# What the store adds to an item
_STAMPS = {"author", "created", "updated"}


def safe_part(value: Any) -> str:
    """A file or folder name made from ``value`` (no separators, never empty)."""
    text = _SAFE.sub("_", str(value)).strip("._")
    return (text or "_")[:120]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    """An id for a new item."""
    return uuid.uuid4().hex[:12]


def empty_document(key: Any) -> dict[str, Any]:
    return {"schema": SCHEMA, "key": safe_part(key), "revision": 0, "items": []}


def _position(value: Any) -> float | str | None:
    """A coordinate: a finite number, or a category or date as short text."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, str) and 0 < len(value) <= 64:
        return _CONTROL.sub("", value)
    return None


def clean_text(value: Any, limit: int = MAX_TEXT) -> str:
    """Text as it is stored: no control characters, at most ``limit`` long."""
    if value is None:
        return ""
    text = _CONTROL.sub("", str(value)).replace("\r", "")
    return text[:limit].strip()


def clean_item(item: Any) -> dict[str, Any] | None:
    """The parts of ``item`` that are stored, or None if it is not an item.

    What a browser sends is not trusted: unknown keys are left out, texts are
    cut, numbers must be finite, and an item without the coordinates its kind
    needs is refused.
    """
    if not isinstance(item, Mapping):
        return None
    kind = item.get("kind")
    if kind not in KINDS:
        return None
    clean: dict[str, Any] = {"kind": kind}
    item_id = item.get("id")
    clean["id"] = (
        item_id if isinstance(item_id, str) and _ID.match(item_id) else new_id()
    )
    for name in _REQUIRED[kind]:
        position = _position(item.get(name))
        if position is None:
            return None
        clean[name] = position
    clean["text"] = clean_text(item.get("text"))
    if kind in ("label", "note", "view") and not clean["text"]:
        return None
    for name in ("xref", "yref"):
        axis = item.get(name)
        if isinstance(axis, str) and _AXIS.match(axis) and axis not in ("x", "y"):
            clean[name] = axis
    color = item.get("color")
    if isinstance(color, str) and _COLOR.match(color):
        clean["color"] = color.lower()
    for name in ("ax", "ay"):
        offset = item.get(name)
        if isinstance(offset, (int, float)) and not isinstance(offset, bool):
            if math.isfinite(offset):
                clean[name] = max(-MAX_OFFSET, min(MAX_OFFSET, float(offset)))
    return clean


def _clean_document(doc: Any, key: Any) -> dict[str, Any]:
    """A document read from a file, with anything that is not an item left out."""
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        return empty_document(key)
    items = []
    seen: set[str] = set()
    for stored in doc["items"][:MAX_ITEMS]:
        item = clean_item(stored)
        if item is None or item["id"] in seen:
            continue
        seen.add(item["id"])
        for name in ("author", "created", "updated"):
            value = stored.get(name)
            if isinstance(value, str) and value:
                item[name] = clean_text(value, 64)
        items.append(item)
    revision = doc.get("revision")
    return {
        "schema": SCHEMA,
        "key": safe_part(key),
        "revision": revision if isinstance(revision, int) and revision >= 0 else 0,
        "items": items,
    }


def apply_ops(
    items: list[dict[str, Any]], ops: Any, author: str | None = None
) -> tuple[list[dict[str, Any]], bool]:
    """``items`` after ``ops``, and whether anything changed.

    An operation is ``{"op": "put", "item": {...}}`` (add the item, or replace
    the one with its id), ``{"op": "remove", "id": ...}`` or ``{"op": "clear"}``.
    Operations that are not understood are skipped.
    """
    if not isinstance(ops, Sequence) or isinstance(ops, (str, bytes)):
        return items, False
    result = [dict(item) for item in items]
    changed = False
    now = _now()
    for op in list(ops)[:MAX_OPS]:
        if not isinstance(op, Mapping):
            continue
        name = op.get("op")
        if name == "clear":
            changed = changed or bool(result)
            result = []
        elif name == "remove":
            kept = [item for item in result if item["id"] != op.get("id")]
            changed = changed or len(kept) != len(result)
            result = kept
        elif name == "put":
            item = clean_item(op.get("item"))
            if item is None:
                continue
            index = next(
                (i for i, old in enumerate(result) if old["id"] == item["id"]), None
            )
            if index is None:
                if len(result) >= MAX_ITEMS:
                    continue
                item["author"] = clean_text(author or "user", 64)
                item["created"] = item["updated"] = now
                result.append(item)
                changed = True
                continue
            old = result[index]
            if {**old, **item} == old and set(old) - set(item) <= _STAMPS:
                continue
            # Who made it and when stay; a change is stamped
            item["author"] = old.get("author", clean_text(author or "user", 64))
            item["created"] = old.get("created", now)
            item["updated"] = now
            result[index] = item
            changed = True
    return result, changed


class AnnotationStore:
    """Annotations in a folder: one JSON file per view and data shown.

    Args:
        folder: Where the files go (created on the first write). An app that
            shares or saves a workspace keeps it inside the workspace, so the
            annotations travel with it.
    """

    def __init__(self, folder: str | os.PathLike[str]):
        self.folder = Path(folder)

    def __repr__(self) -> str:
        return f"AnnotationStore({str(self.folder)!r})"

    # --- Where a document is -------------------------------------------------

    def _scope_dir(self, scope: Any) -> Path:
        parts = scope if isinstance(scope, (list, tuple)) else [scope]
        return self.folder.joinpath(*(safe_part(part) for part in parts))

    def path(self, scope: Any, key: Any) -> Path:
        """The file of ``key`` in ``scope`` (a name, or a list of folder names)."""
        return self._scope_dir(scope) / f"{safe_part(key)}.json"

    def keys(self, scope: Any) -> list[str]:
        """The keys in ``scope`` that hold at least one item, sorted."""
        folder = self._scope_dir(scope)
        if not folder.is_dir():
            return []
        found = []
        for file in sorted(folder.glob("*.json")):
            if self.load(scope, file.stem)["items"]:
                found.append(file.stem)
        return found

    # --- Reading -------------------------------------------------------------

    def load(self, scope: Any, key: Any) -> dict[str, Any]:
        """The document of ``key`` (an empty one if there is none, or the file
        cannot be read). The caller gets its own copy."""
        path = self.path(scope, key)
        try:
            stat = path.stat()
        except OSError:
            return empty_document(key)
        # Every write is a new file (see _write), so the inode tells two
        # versions apart that a coarse file clock gives the same time
        stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        cached = _CACHE.get(str(path))
        if cached is None or cached[0] != stamp:
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return empty_document(key)
            cached = (stamp, _clean_document(doc, key))
            if len(_CACHE) >= _CACHE_SIZE:
                _CACHE.pop(next(iter(_CACHE), ""), None)
            _CACHE[str(path)] = cached
        doc = cached[1]
        return {**doc, "items": [dict(item) for item in doc["items"]]}

    # --- Writing -------------------------------------------------------------

    def apply(
        self, scope: Any, key: Any, ops: Any, author: str | None = None
    ) -> dict[str, Any]:
        """Apply ``ops`` (see ``apply_ops``) to the document and return it.

        New items are stamped with ``author``. Nothing is written when the
        operations change nothing.
        """
        path = self.path(scope, key)
        with _THREAD_LOCK, _file_lock(path):
            doc = self.load(scope, key)
            items, changed = apply_ops(doc["items"], ops, author)
            if not changed:
                return doc
            doc["items"] = items
            doc["revision"] += 1
            _write(path, doc)
            return {**doc, "items": [dict(item) for item in items]}

    def put(
        self, scope: Any, key: Any, item: Mapping[str, Any], author: str | None = None
    ) -> dict[str, Any] | None:
        """Add ``item`` (or replace the one with its id) and return it as stored,
        or None if it is not an item."""
        clean = clean_item(item)
        if clean is None:
            return None
        doc = self.apply(scope, key, [{"op": "put", "item": clean}], author)
        return next((i for i in doc["items"] if i["id"] == clean["id"]), None)

    def remove(self, scope: Any, key: Any, item_id: str) -> bool:
        """Remove one item; whether there was one."""
        before = self.load(scope, key)["revision"]
        doc = self.apply(scope, key, [{"op": "remove", "id": item_id}])
        return doc["revision"] != before

    def clear(self, scope: Any, key: Any) -> None:
        """Remove every item of ``key``."""
        self.apply(scope, key, [{"op": "clear"}])


def _write(path: Path, doc: dict[str, Any]) -> None:
    """Replace the file in one step: a reader sees the old or the new document.

    On Windows a file cannot be replaced while a reader holds it open, so the
    replacement is tried again for a moment (``atomic_write``). A write that
    fails leaves the document as it was and raises ``OSError``.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(path) as tmp:
        tmp.write_text(json.dumps(doc, indent=1, sort_keys=True), encoding="utf-8")
    _CACHE.pop(str(path), None)


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """One writer per document across processes (a lock file beside it).

    A lock file older than ``_LOCK_STALE`` seconds was left by a writer that
    died and is taken over; a writer that waits longer than ``_LOCK_WAIT``
    goes ahead, since losing an annotation is worse than a rare lost update.
    """
    lock = path.with_name(f".{path.name}.lock")
    held = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + _LOCK_WAIT
        while True:
            try:
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                held = True
                break
            except FileExistsError:
                try:
                    # lstat: a link to nowhere left as the lock is still there
                    if time.time() - lock.lstat().st_mtime > _LOCK_STALE:
                        lock.unlink()
                        continue
                except OSError:
                    # Gone since, or not ours to remove (a folder of that name,
                    # another user's file): wait like for any other writer, and
                    # write without the lock once the wait is over
                    pass
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.02)
    except OSError:
        # A folder that cannot hold a lock file (read-only): the write itself
        # will say so
        pass
    try:
        yield
    finally:
        if held:
            try:
                lock.unlink()
            except OSError:
                pass


# --- A component's annotations --------------------------------------------------


def _key_value(value: Any) -> str:
    """A filter's value in a key: 12 and 12.0 are the same data."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, (list, tuple, set, frozenset)):
        return "+".join(sorted(_key_value(v) for v in value))
    return str(value)


def annotation_key(component: Any, state: Mapping[str, Any]) -> str:
    """Which data a view shows, as a file name: its filters and their values.

    ``spectrum-12`` for a plot filtered to spectrum 12, ``all`` for a view
    without filters. A filter without a value yet counts as its default.
    """
    filters = getattr(component, "_filters", None) or {}
    defaults = getattr(component, "_filter_defaults", None) or {}
    parts = []
    for identifier in sorted(filters):
        value = state.get(identifier)
        if value is None:
            value = defaults.get(identifier)
        parts.append(f"{identifier}-{_key_value(value)}")
    if not parts:
        return "all"
    text = "__".join(parts)
    key = _SAFE.sub("_", text).strip("._") or "_"
    if len(key) > 100:
        # Too long for a file name: the start, and a hash of all of it
        key = f"{key[:100]}-{hashlib.sha1(text.encode()).hexdigest()[:12]}"
    return key


def annotation_scope(component: Any) -> Any:
    """The scope the documents of a component with a store of its own go to:
    the one it was given, else its cache id."""
    scope = getattr(component, "_annotation_scope", None)
    if scope:
        return scope
    return getattr(component, "_cache_id", None) or type(component).__name__


@dataclass
class _Annotating:
    """One ``annotate_views`` block: where the views drawn in it keep annotations."""

    store: AnnotationStore
    scope: tuple[Any, ...]
    author: str | None
    # The components drawn in the block, by id, each with the name it has here.
    # They are held so that no later component gets the id, and so the name, of
    # one that is gone
    drawn: dict[int, tuple[Any, str]] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)

    def name(self, component: Any) -> str:
        known = self.drawn.get(id(component))
        if known is not None:
            return known[1]
        kind = type(component).__name__
        count = self.counts[kind] = self.counts.get(kind, 0) + 1
        name = kind if count == 1 else f"{kind}_{count}"
        self.drawn[id(component)] = (component, name)
        return name


_ANNOTATING: ContextVar[_Annotating | None] = ContextVar(
    "openms_insight_annotating", default=None
)


@contextmanager
def annotate_views(
    store: AnnotationStore | str | os.PathLike[str] | None = None,
    scope: Any = None,
    author: str | None = None,
) -> Iterator[None]:
    """Let every view drawn inside the block be annotated.

    For a page that draws many components and wants all of them annotated,
    without ``set_annotation_store`` on each::

        with annotate_views(AnnotationStore(workspace / "annotations"), scope=[dataset]):
            for name, draw in panels.items():
                with annotate_views(scope=name):  # the panel's folder
                    draw()

    A view drawn inside keeps its annotations in ``store`` under the block's
    ``scope`` and its own component type (``LinePlot``; a second line plot of
    the same block is ``LinePlot_2``, in the order drawn), so name the block by
    what it shows and views of the same data share their marks wherever the
    page draws them. A component given a store of its own keeps that one;
    ``set_annotation_store(False)`` leaves a component out.

    Args:
        store: An ``AnnotationStore``, or the folder of one. Without one the
            block continues the enclosing block: ``scope`` is added to its
            scope (outside any block nothing happens).
        scope: A name or a list of names: the folder inside the store.
        author: Who is marking (default: the enclosing block's, else
            ``"user"``).
    """
    outer = _ANNOTATING.get()
    if scope is None:
        parts: tuple[Any, ...] = ()
    elif isinstance(scope, (list, tuple)):
        parts = tuple(scope)
    else:
        parts = (scope,)
    if store is None:
        if outer is None:
            yield
            return
        inner = _Annotating(outer.store, (*outer.scope, *parts), author or outer.author)
    else:
        if not isinstance(store, AnnotationStore):
            store = AnnotationStore(store)
        inner = _Annotating(store, parts, author)
    token = _ANNOTATING.set(inner)
    try:
        yield
    finally:
        _ANNOTATING.reset(token)


def annotation_target(
    component: Any,
) -> tuple[AnnotationStore, Any, str | None] | None:
    """Where the view of ``component`` keeps annotations: the store, the scope
    and who is marking. None for a view that keeps none.

    A store given to the component counts first, then the ``annotate_views``
    block it is drawn in.
    """
    store = getattr(component, "_annotation_store", None)
    if store is False:
        return None
    if store is not None:
        author = getattr(component, "_annotation_author", None)
        return store, annotation_scope(component), author
    block = _ANNOTATING.get()
    if block is None:
        return None
    return block.store, [*block.scope, block.name(component)], block.author


def annotation_place(store: AnnotationStore, scope: Any) -> str:
    """A short name for where ``store`` keeps the documents of ``scope``.

    A view gets it with its document and names it with each of its changes. A
    change made on what a view showed before the app gave it other data (the
    next dataset under the same component) names another place than the
    component has by then: it is refused, never kept with the wrong data.
    """
    folder = os.path.abspath(store._scope_dir(scope))
    return hashlib.sha1(folder.encode("utf-8")).hexdigest()[:12]


def annotation_args(
    component: Any,
    state: Mapping[str, Any],
    record: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The view argument ``annotations`` of a component with a store (else none):
    the document of the data it shows.

    ``record`` is what the host keeps of the view's changes (see
    ``apply_annotation_event``); with it the argument says which of them the
    engine has handled (``ack``).
    """
    target = annotation_target(component)
    if target is None:
        return {}
    store, scope, _ = target
    key = annotation_key(component, state)
    doc = store.load(scope, key)
    args: dict[str, Any] = {
        "key": key,
        "place": annotation_place(store, scope),
        "revision": doc["revision"],
        "items": doc["items"],
    }
    if record and record.get("client"):
        ack: dict[str, Any] = {"client": record["client"], "n": record.get("n", 0)}
        if record.get("failed"):
            ack["failed"] = [list(entry) for entry in record["failed"]]
        args["ack"] = ack
    return {"annotations": args}


def _numbered(op: Any, above: int) -> bool:
    """Whether ``op`` is a change with a number greater than ``above``."""
    if not isinstance(op, Mapping):
        return False
    n = op.get("n")
    return isinstance(n, int) and not isinstance(n, bool) and n > above


def _why_not_written(err: OSError) -> str:
    """Why a write failed, in words for the person at the view. No path: the
    message goes to the browser, the log has the rest."""
    for cause in (err, err.__cause__):
        reason = getattr(cause, "strerror", None)
        if isinstance(reason, str) and reason:
            return reason
    return "the file could not be written"


def _refused(ops: Sequence[Mapping[str, Any]], doc: Mapping[str, Any]) -> list[int]:
    """The numbers of the changes that put an item which ``doc`` lacks."""
    wanted: dict[str, int] = {}
    for op in ops:
        name = op.get("op")
        if name == "clear":
            wanted.clear()
        elif name == "remove":
            if isinstance(op.get("id"), str):
                wanted.pop(op["id"], None)
        elif name == "put":
            item = op.get("item")
            item_id = item.get("id") if isinstance(item, Mapping) else None
            # An item without an id of its own is kept under a new one
            if isinstance(item_id, str) and _ID.match(item_id):
                wanted[item_id] = op["n"]
    kept = {item["id"] for item in doc["items"]}
    return [n for item_id, n in wanted.items() if item_id not in kept]


def _note_failed(
    record: MutableMapping[str, Any], first: int, last: int, why: str
) -> None:
    """Add the changes ``first`` to ``last`` to those ``record`` could not keep."""
    failed = record.setdefault("failed", [])
    failed.append([first, last, why])
    del failed[:-MAX_FAILED]


def apply_annotation_event(
    store: AnnotationStore,
    scope: Any,
    author: str | None,
    event: Any,
    record: MutableMapping[str, Any],
) -> bool:
    """Apply the changes of a view's annotations event that are new to ``record``.

    The event is ``{"type": "annotations", "client": <the view>, "ops": [...]}``.
    Each change is an operation of ``apply_ops`` with three more keys: ``n``, its
    number (a view counts its changes up from 1), and the ``place`` and ``key``
    of the document it was made on. A view sends every change the engine has not
    acknowledged with each value it sends, so the same change arrives several
    times; ``record`` (a dict the host keeps per view, empty at first) holds the
    last number handled, and only greater ones are applied::

        {"client": "k3...", "n": 7, "failed": [[6, 6, "Permission denied"]]}

    A change that cannot be kept is handled too: its number goes to ``failed``
    with the reason (the folder cannot be written, the component shows the data
    of another ``place`` by now, the item is incomplete or the document full).
    ``annotation_args`` sends the record back, and the view drops what it showed
    of a failed change and says so.

    Returns:
        Whether a change was handled that the record did not hold: the view
        then needs its arguments again, for the acknowledgement.
    """
    if not isinstance(event, Mapping):
        return False
    client = event.get("client")
    ops = event.get("ops")
    if not isinstance(client, str) or not client:
        return False
    if not isinstance(ops, Sequence) or isinstance(ops, (str, bytes)):
        return False
    client = client[:64]
    if record.get("client") != client:
        # Another view of this name (the page was loaded again) counts from 1
        record.clear()
        record.update(client=client, n=0, failed=[])
    handled = int(record.get("n") or 0)
    fresh = sorted(
        (op for op in list(ops)[:MAX_OPS] if _numbered(op, handled)),
        key=lambda op: op["n"],
    )
    if not fresh:
        return False
    place = annotation_place(store, scope)
    start = 0
    while start < len(fresh):
        # Changes of one document that follow each other are written together
        key, named = fresh[start].get("key"), fresh[start].get("place")
        end = start + 1
        while (
            end < len(fresh)
            and fresh[end].get("key") == key
            and fresh[end].get("place") == named
        ):
            end += 1
        group = fresh[start:end]
        first, last = group[0]["n"], group[-1]["n"]
        start = end
        if named != place:
            _note_failed(record, first, last, "the view shows other data by now")
        elif not isinstance(key, str) or not key:
            _note_failed(record, first, last, "the change names no data")
        else:
            try:
                doc = store.apply(scope, key, group, author)
            except OSError as err:
                _logger.warning(
                    "Annotations not kept in %s: %s", store.path(scope, key), err
                )
                _note_failed(record, first, last, _why_not_written(err))
            else:
                full = len(doc["items"]) >= MAX_ITEMS
                why = (
                    f"a view keeps {MAX_ITEMS} annotations"
                    if full
                    else "the annotation is incomplete"
                )
                for n in _refused(group, doc):
                    _note_failed(record, n, n, why)
        record["n"] = last
    return True


def dispatch_event(
    component: Any, event: Any, record: MutableMapping[str, Any] | None = None
) -> bool:
    """Apply an action a view sent; True if the page should redraw.

    Annotation changes go to the component's store (``apply_annotation_event``,
    with the ``record`` the host keeps for the view; without one every change
    of the event is applied). They ask for a redraw when a change was new: the
    view that sent it is told it is kept, and other views of the same data are
    sent the document. Every other action is the component's own
    (``_handle_event``).
    """
    if isinstance(event, Mapping) and event.get("type") == ANNOTATION_EVENT:
        target = annotation_target(component)
        if target is None:
            return False
        return apply_annotation_event(*target, event, {} if record is None else record)
    handler = getattr(component, "_handle_event", None)
    return bool(handler(event)) if callable(handler) else False
