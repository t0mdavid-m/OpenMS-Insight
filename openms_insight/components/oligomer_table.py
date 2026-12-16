"""Oligomer table: candidate compositions of protein complexes in one spectrum."""

import hashlib
import json
from collections.abc import Callable
from typing import Any

from ..core.base import BaseComponent
from ..core.registry import register_component

ACTION_OPS = ("structure", "fit", "settings")

DEFAULT_HELP = (
    "One row per candidate composition: the isolated ion first, then larger "
    "complexes whose charge states are in the full scan.\n"
    "Charge states (z−3 … z+3 around the row's charge):\n"
    "● the row's charge\n"
    "● filled: found\n"
    "○ hollow: expected, not found\n"
    "grey: shared with a smaller unit\n"
    "Isolation window:\n"
    "| the full-scan peak in the window\n"
    "● the composition without adducts, → with the adducts picked (▾)\n"
    "Chance: how likely a wrong composition fits this well. A high value "
    "means a closer look is needed, not that the composition is wrong.\n"
    "Click a structure to show it."
)


def _hash(value: Any) -> str:
    return hashlib.md5(
        json.dumps(value, sort_keys=True, default=str).encode()
    ).hexdigest()


@register_component("oligomer_table")
class OligomerTable(BaseComponent):
    """
    Candidate compositions of a protein complex in one spectrum, one row each.

    Each row shows the copies of every subunit, the charge, where the
    composition's m/z sits in the isolation window (with the mass offset and
    the adducts that would explain it, one of which the user can pick), its
    charge states around the row's charge in the full scan, a chance value and
    the structures that hold this composition (chips; clicking one reports it).
    A headline and a caption above the table say what the spectrum's result
    is, and an optional settings button reports a click.

    The table holds a few rows per spectrum, so it has no cache: the rows are
    given per render with ``set_oligomers()``, and the app hears about clicks
    through ``on_action()``.

    Example:
        table = OligomerTable(cache_id="oligomers", settings_label="Adducts")
        table.set_oligomers(payload).on_action(handle)
        table(key="oligomers")
    """

    _component_type: str = "oligomer_table"

    def __init__(
        self,
        cache_id: str,
        title: str | None = "Oligomeric state",
        settings_label: str | None = None,
        help: str | None = DEFAULT_HELP,
        **kwargs: Any,
    ):
        """
        Initialize the OligomerTable component.

        Args:
            cache_id: Unique identifier of the component (no cache is written).
            title: Title above the view (None: no title).
            settings_label: Label of a settings button in the header (None:
                no button). A click reaches the ``on_action`` handler as
                {'op': 'settings'}.
            help: Tooltip of the info icon (None: no icon). By default it
                explains the symbols of the table.
            **kwargs: Ignored (accepted for a uniform constructor).
        """
        self._cache_id = cache_id
        self._cache_path = None
        self._cache_generation = ""
        self._filters: dict[str, str] = {}
        self._filter_defaults: dict[str, Any] = {}
        self._interactivity: dict[str, str] = {}
        self._preprocessed_data: dict[str, Any] = {}
        self._raw_data = None
        self._config: dict[str, Any] = {}
        self._float_precision = "float64"
        self._stepper = None
        self._toolbar_settings = None
        self._help = help or None
        self._title = title
        self._settings_label = settings_label
        self._oligomers: dict[str, Any] | None = None
        self._handler: Callable[[dict[str, Any]], Any] | None = None

    # The table has no cache: nothing to preprocess, store or restore
    def _preprocess(self) -> None:
        pass

    def _restore_cache_config(self, config: dict[str, Any]) -> None:
        pass

    def _get_vue_component_name(self) -> str:
        return "OligomerTable"

    def _get_data_key(self) -> str:
        return "oligomers"

    def set_oligomers(self, oligomers: dict[str, Any] | None) -> "OligomerTable":
        """
        Rows to show with the next render.

        Args:
            oligomers: None (nothing to show) or a dict with:
                ``headline`` (the spectrum's result), ``headline_color``,
                ``caption`` (a line below it), ``window`` ({'low', 'high',
                'peak'}: the isolation window and the full-scan peak in it, in
                m/z), ``has_ms1`` (False: the charge-state column says so),
                ``selected`` ([row, chip id] of the structure shown) and
                ``rows``, each a dict with ``group`` (with more than one group, each
                is a tab of its own), ``copies`` ([[subunit, copies, colour], ...]),
                ``charge``, ``chance``, ``inside`` (False: drawn faded),
                ``in_window`` (False: the row also says how far it is from
                the window at best, bare or with any adduct), ``mz`` (of the
                composition without adducts), ``window_charge`` (the charge
                ``mz`` is placed at, when it differs from ``charge``; adduct
                shifts use it), ``delta`` (mass offset, Da),
                ``fits`` ([{'label', 'mass', 'error'}]: adducts explaining the
                offset; a single fit labelled 'bare' means none is needed),
                ``pick`` (index of the fit picked, -1: none of them),
                ``spectrum`` ({'low', 'high', 'top', 'peaks': [[mz, intensity]],
                'states': [{'z', 'mz', 'found', 'role'}]}, role 'own',
                'found' or 'shared') and ``chips`` ([{'id', 'label', 'kind',
                'title'}], kind 'alphafold' or 'none' drawn grey).

        Returns:
            Self for method chaining.
        """
        if oligomers is not None:
            if not isinstance(oligomers, dict):
                raise TypeError("oligomers must be a dict or None")
            rows = oligomers.get("rows", [])
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise ValueError("oligomers['rows'] must be a list of dicts")
        self._oligomers = oligomers
        return self

    def on_action(
        self, handler: Callable[[dict[str, Any]], Any] | None
    ) -> "OligomerTable":
        """
        Hear about clicks in the table.

        Args:
            handler: Called once per action with {'op': 'structure', 'row',
                'id'} (a structure chip), {'op': 'fit', 'row', 'index'} (a fit
                picked, -1: none of them) or {'op': 'settings'}. Returns True
                if the page should rerun to show the result.

        Returns:
            Self for method chaining.
        """
        self._handler = handler
        return self

    def _rows(self) -> list[dict[str, Any]]:
        return (self._oligomers or {}).get("rows") or []

    def _action(self, event: dict[str, Any]) -> dict[str, Any] | None:
        """The action of a view event, if it is well formed."""
        op = event.get("op")
        if op not in ACTION_OPS:
            return None
        if op == "settings":
            return {"op": "settings"} if self._settings_label else None
        row = event.get("row")
        if (
            isinstance(row, bool)
            or not isinstance(row, int)
            or not 0 <= row < len(self._rows())
        ):
            return None
        if op == "structure":
            chip = event.get("id")
            ids = {c.get("id") for c in self._rows()[row].get("chips") or []}
            return {"op": "structure", "row": row, "id": chip} if chip in ids else None
        index = event.get("index")
        fits = self._rows()[row].get("fits") or []
        if (
            isinstance(index, bool)
            or not isinstance(index, int)
            or not -1 <= index < len(fits)
        ):
            return None
        return {"op": "fit", "row": row, "index": index}

    def _handle_event(self, event: dict[str, Any]) -> bool:
        if self._handler is None or event.get("type") != "oligomer":
            return False
        action = self._action(event)
        return bool(self._handler(action)) if action is not None else False

    def _get_render_key(self) -> str | None:
        return None if self._oligomers is None else _hash(self._oligomers)

    def _prepare_vue_data(self, state: dict[str, Any]) -> dict[str, Any]:
        return {"oligomers": self._oligomers, "_hash": _hash(self._oligomers)}

    def _get_component_args(self) -> dict[str, Any]:
        return {
            "componentType": self._get_vue_component_name(),
            "title": self._title,
            "settingsLabel": self._settings_label,
            "actions": self._handler is not None,
        }

    def __repr__(self) -> str:
        return f"OligomerTable(cache_id='{self._cache_id}')"
