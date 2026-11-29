"""Annotations a user draws on a spectrum, saved as files: ``AnnotationStore``.

In full screen a spectrum view offers an annotation editor (labels on peaks,
colours per fragment type, a small sequence inset). What the user draws is kept
as one JSON document per spectrum, in a folder the app chooses::

    <folder>/<scope>/<spectrum key>.json

``scope`` tells views apart that show the same spectra differently (the
deconvolved and the annotated spectrum of a run); the spectrum key is the value
of the view's first filter (a scan index, a spectrum id).

A document holds named *versions* of the annotation, one of them active::

    {
      "schema": 1,
      "spectrum": "1532",
      "revision": 14,
      "active": "Figure 2",
      "versions": {
        "Figure 2": {
          "created": "...", "updated": "...",
          "labels": [{"id", "mass", "tol_ppm", "text", "color", "size", "bold",
                      "dx", "dy", "leader"}],
          "fragment_colors": {"a": "#...", ...},
          "fragment_marks": {"show": true, "labels": true, "size": 11},
          "inset": {"show": true, "x": 0.62, "y": 0.06, "width": 0.34,
                    "residues_per_row": 25, "font": 12, "style": "boxes",
                    "show_mods": true},
          "view": {"x": [lo, hi], "y": null},
          "fragment_edits": {"hidden_types": ["a"], "hidden": ["y12"],
                             "renamed": {"b7": "b7*"},
                             "added": [{"id", "name", "kind", "x", "axis",
                                        "charge"}]}
        }
      }
    }

The default annotation (what the view draws without any edits) is never
stored: a version only holds what the user changed. ``revision`` goes up by
one with every write; a save naming an older revision is refused, so two
browser tabs on one spectrum cannot silently overwrite each other.

Nothing here knows about workspaces, runs or Streamlit: the app passes the
folder. Files are written atomically (a temporary file renamed over the old).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = 1
DEFAULT_VERSION = "Default"
MAX_NAME = 80

# Keys a version may hold; anything else the browser sends is dropped.
VERSION_KEYS = (
    "labels",
    "fragment_colors",
    "fragment_marks",
    "inset",
    "view",
    "label_format",
    "fragment_edits",
)
LABEL_KEYS = (
    "id",
    "mass",
    "tol_ppm",
    "text",
    "color",
    "size",
    "bold",
    "dx",
    "dy",
    "leader",
    "format",
    "axis",
)

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")
_LOCK = threading.Lock()


def safe_part(value: Any) -> str:
    """A file or folder name made from ``value`` (no separators, never empty)."""
    text = _SAFE.sub("_", str(value)).strip("._")
    return (text or "_")[:120]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean_name(name: Any) -> str:
    text = " ".join(str(name or "").split())[:MAX_NAME]
    if not text:
        raise ValueError("a version needs a name")
    return text


def empty_document(spectrum: Any) -> dict[str, Any]:
    """The document of a spectrum nobody annotated: no versions yet."""
    return {
        "schema": SCHEMA,
        "spectrum": str(spectrum),
        "revision": 0,
        "active": None,
        "versions": {},
    }


def clean_version(version: Any) -> dict[str, Any]:
    """Keep only what a version may hold, in the types it may hold."""
    if not isinstance(version, dict):
        return {}
    out: dict[str, Any] = {}
    labels = version.get("labels")
    if isinstance(labels, list):
        cleaned = []
        for label in labels[:500]:
            if not isinstance(label, dict):
                continue
            item = {k: label[k] for k in LABEL_KEYS if k in label}
            try:
                item["mass"] = float(item["mass"])
            except (KeyError, TypeError, ValueError):
                continue
            item["text"] = str(item.get("text", ""))[:200]
            cleaned.append(item)
        out["labels"] = cleaned
    for key in (
        "fragment_colors",
        "fragment_marks",
        "inset",
        "view",
        "label_format",
        "selections",
        "fragment_edits",
    ):
        value = version.get(key)
        if isinstance(value, dict):
            out[key] = value
    return out


class AnnotationStore:
    """The annotation documents of the spectra below one folder.

    Args:
        folder: Where the documents live. Created on the first write.
    """

    def __init__(self, folder: str | os.PathLike[str]):
        self.folder = Path(folder)

    # --- files -------------------------------------------------------------

    def path(self, scope: str, spectrum: Any) -> Path:
        return self.folder / safe_part(scope) / f"{safe_part(spectrum)}.json"

    def load(self, scope: str, spectrum: Any) -> dict[str, Any]:
        """The spectrum's document (an empty one if there is none, or it is unreadable)."""
        path = self.path(scope, spectrum)
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return empty_document(spectrum)
        if not isinstance(doc, dict) or not isinstance(doc.get("versions"), dict):
            return empty_document(spectrum)
        doc.setdefault("schema", SCHEMA)
        doc.setdefault("revision", 0)
        doc["spectrum"] = str(spectrum)
        if doc.get("active") not in doc["versions"]:
            doc["active"] = next(iter(doc["versions"]), None)
        return doc

    def _write(
        self, scope: str, spectrum: Any, doc: dict[str, Any], client: str | None = None
    ) -> dict[str, Any]:
        path = self.path(scope, spectrum)
        # Which browser tab wrote last: a tab seeing another's write reloads
        doc["client"] = str(client) if client else None
        path.parent.mkdir(parents=True, exist_ok=True)
        doc["revision"] = int(doc.get("revision", 0)) + 1
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(doc, handle, indent=1, sort_keys=True)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return doc

    # --- actions -----------------------------------------------------------

    def save(
        self,
        scope: str,
        spectrum: Any,
        name: str,
        version: dict[str, Any],
        base_revision: int | None = None,
        client: str | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """Write ``version`` under ``name`` and make it the active one.

        Refused (``False`` and the stored document) when ``base_revision`` is
        given and older than the stored revision: someone saved in between.
        """
        name = _clean_name(name)
        with _LOCK:
            doc = self.load(scope, spectrum)
            # A tab never conflicts with itself (its saves follow one another
            # faster than the document comes back); only another tab's write
            # since the revision it saw refuses the save
            if (
                base_revision is not None
                and int(base_revision) < doc["revision"]
                and not (client and doc.get("client") == str(client))
            ):
                return False, doc
            old = doc["versions"].get(name, {})
            new = clean_version(version)
            new["created"] = old.get("created") or _now()
            new["updated"] = _now()
            doc["versions"][name] = new
            doc["active"] = name
            return True, self._write(scope, spectrum, doc, client)

    def select(
        self, scope: str, spectrum: Any, name: str, client: str | None = None
    ) -> dict[str, Any]:
        """Make ``name`` the active version (an unknown name changes nothing)."""
        with _LOCK:
            doc = self.load(scope, spectrum)
            if name not in doc["versions"] or doc["active"] == name:
                return doc
            doc["active"] = name
            return self._write(scope, spectrum, doc, client)

    def create(
        self,
        scope: str,
        spectrum: Any,
        name: str,
        copy_of: str | None = None,
        client: str | None = None,
    ) -> dict[str, Any]:
        """Add a version: empty (the default annotation) or a copy of ``copy_of``.

        A name already taken gets " 2", " 3", ... added.
        """
        with _LOCK:
            doc = self.load(scope, spectrum)
            name = self._free_name(doc, _clean_name(name))
            base = doc["versions"].get(copy_of) if copy_of else None
            new = clean_version(base) if base else {}
            new["created"] = new["updated"] = _now()
            doc["versions"][name] = new
            doc["active"] = name
            return self._write(scope, spectrum, doc, client)

    def rename(
        self,
        scope: str,
        spectrum: Any,
        name: str,
        new_name: str,
        client: str | None = None,
    ) -> dict[str, Any]:
        with _LOCK:
            doc = self.load(scope, spectrum)
            new_name = _clean_name(new_name)
            if name not in doc["versions"] or new_name == name:
                return doc
            new_name = self._free_name(doc, new_name)
            doc["versions"] = {
                (new_name if k == name else k): v for k, v in doc["versions"].items()
            }
            if doc["active"] == name:
                doc["active"] = new_name
            return self._write(scope, spectrum, doc, client)

    def delete(
        self, scope: str, spectrum: Any, name: str, client: str | None = None
    ) -> dict[str, Any]:
        """Remove a version; the last one gone, the file is removed too."""
        with _LOCK:
            doc = self.load(scope, spectrum)
            if name not in doc["versions"]:
                return doc
            del doc["versions"][name]
            if not doc["versions"]:
                try:
                    self.path(scope, spectrum).unlink()
                except OSError:
                    pass
                return empty_document(spectrum)
            if doc["active"] == name:
                doc["active"] = next(iter(doc["versions"]))
            return self._write(scope, spectrum, doc, client)

    def reset(
        self, scope: str, spectrum: Any, client: str | None = None
    ) -> dict[str, Any]:
        """Show the default annotation: an empty version named "Default".

        The user's versions stay; an existing "Default" is emptied.
        """
        with _LOCK:
            doc = self.load(scope, spectrum)
            doc["versions"][DEFAULT_VERSION] = {
                "created": _now(),
                "updated": _now(),
            }
            doc["active"] = DEFAULT_VERSION
            return self._write(scope, spectrum, doc, client)

    def apply(
        self, scope: str, spectrum: Any, event: dict[str, Any]
    ) -> tuple[bool, dict[str, Any]]:
        """Apply an action the editor sent. Returns (changed, document)."""
        action = event.get("action")
        name = str(event.get("name") or "")
        client = event.get("client")
        if action == "save":
            return self.save(
                scope,
                spectrum,
                name,
                event.get("version") or {},
                event.get("revision"),
                client,
            )
        before = self.load(scope, spectrum)["revision"]
        if action == "select":
            doc = self.select(scope, spectrum, name, client)
        elif action == "create":
            doc = self.create(scope, spectrum, name, event.get("copy_of"), client)
        elif action == "rename":
            doc = self.rename(
                scope, spectrum, name, str(event.get("new_name") or ""), client
            )
        elif action == "delete":
            doc = self.delete(scope, spectrum, name, client)
        elif action == "reset":
            doc = self.reset(scope, spectrum, client)
        else:
            return False, self.load(scope, spectrum)
        return doc["revision"] != before, doc

    @staticmethod
    def _free_name(doc: dict[str, Any], name: str) -> str:
        if name not in doc["versions"]:
            return name
        n = 2
        while f"{name} {n}" in doc["versions"]:
            n += 1
        return f"{name} {n}"


def _plain(value: Any) -> bool:
    try:
        json.dumps(value)
    except (TypeError, ValueError):
        return False
    return True


def snapshot_selections(selections: dict[str, Any], skip: set[str]) -> dict[str, Any]:
    """The linked selections a version keeps, from ``StateManager.get_all_selections()``.

    Left out: pagination (``*_page``), empty selections, values that are not
    JSON, and the identifiers in ``skip`` (the spectrum's own filter, those a
    component publishes itself whenever it is drawn).
    """
    out = {}
    for identifier, value in (selections or {}).items():
        if (
            not isinstance(identifier, str)
            or identifier.startswith("_")
            or identifier.endswith("_page")
            or identifier in skip
            or value is None
            or not _plain(value)
        ):
            continue
        out[identifier] = value
    return out


def annotation_args(
    store: AnnotationStore | None, scope: str, spectrum: Any
) -> dict[str, Any]:
    """Component args for the editor: the spectrum's document, or nothing."""
    if store is None or spectrum is None:
        return {}
    return {
        "annotations": {
            "scope": scope,
            "spectrum": str(spectrum),
            "document": store.load(scope, spectrum),
        }
    }
