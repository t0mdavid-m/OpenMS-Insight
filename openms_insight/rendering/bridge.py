"""Bridge between Python components and Vue frontend."""

import contextlib
import contextvars
import hashlib
import json
import logging
import os
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

import polars as pl

from ..core.session import STREAMLIT_MISSING

try:
    import streamlit as st
except ImportError as e:  # the streamlit extra is not installed
    raise ImportError(STREAMLIT_MISSING) from e

from ..contracts import ProtocolError, validate_to_engine, validate_to_view

# Annotations live in core.annotations, for any host; kept importable from here
from ..core.annotations import (  # noqa: F401
    _ANNOTATION_READERS_KEY,
    _COMPONENT_ANNOTATIONS_KEY,
    _store_component_annotations,
    clear_component_annotations,
    decode_annotations,
)
from ..core.annotations import (
    get_component_annotations as _core_get_component_annotations,
)
from ..core.messages import keep, selection_state, view_args, view_data
from ..core.multi_select import match_selection
from ..core.panel import panel_args
from ..core.payload import (
    DELTA_MIN_ROWS,
    DELTA_VERSIONS,
    as_delta,
    hash_data,
    row_hashes,
    row_sources,
    source_runs,
)
from ..core.user_annotations import (
    ANNOTATION_EVENT,
    annotation_args,
    annotation_target,
    apply_annotation_event,
    dispatch_event,
)

# Configure debug logging for hash tracking
_DEBUG_HASH_TRACKING = os.environ.get("SVC_DEBUG_HASH", "").lower() == "true"
# Debug logging for page navigation / state sync issues
_DEBUG_STATE_SYNC = os.environ.get("SVC_DEBUG_STATE", "").lower() == "true"
_logger = logging.getLogger(__name__)

# Numeric data types for type conversion during selection validation
NUMERIC_DTYPES = (
    pl.Int8,
    pl.Int16,
    pl.Int32,
    pl.Int64,
    pl.UInt8,
    pl.UInt16,
    pl.UInt32,
    pl.UInt64,
    pl.Float32,
    pl.Float64,
)


def _make_hashable(value: Any) -> Any:
    """
    Convert a value to a hashable form for use in cache keys.

    Handles dicts and lists by converting to JSON strings.

    Args:
        value: Any value from state

    Returns:
        A hashable version of the value
    """
    if isinstance(value, dict):
        # Convert dict to sorted JSON string for consistent hashing
        return json.dumps(value, sort_keys=True)
    if isinstance(value, list):
        return json.dumps(value)
    return value


if TYPE_CHECKING:
    from ..core.base import BaseComponent
    from ..core.state import StateManager


# Cache the Vue component function
_vue_component_func = None

# Session state key for the data hash last sent to each component. Data the
# component already has is not sent again (see _render_component).
_SENT_HASH_KEY = "_svc_sent_hashes"
# The hashes recorded in _SENT_HASH_KEY during the current script run: (run, {key:
# hash before the run})
_RUN_SENT_KEY = "_svc_run_sent_hashes"
# Per component: the ``seq`` of the last value from the view whose messages were
# applied. Streamlit returns a component's last value on every run; a value is
# applied once.
_HANDLED_VALUES_KEY = "_svc_handled_values"
# Per component: the ``seq`` of the last value whose select messages were
# applied (the first view drawn in a run applies them for every view, see
# _begin_run)
_APPLIED_SELECTS_KEY = "_svc_applied_selects"
# Per component: the scope (see Table.auto_selection_scope) its first row was
# last selected in, or selected by the user in
_AUTO_SELECTION_SCOPE_KEY = "_svc_auto_selection_scopes"
# Per component drawn: its StateManager's session key, so that what its view
# sent is applied before any view of the next run draws (see _begin_run)
_DEFERRED_COMPONENTS_KEY = "_svc_deferred_components"
# The views drawn in the current script run: (run, {key: (session key of the
# StateManager, state the view was sent)}). A run reruns only when one of them
# was sent a state that changed since (see _stale_views).
_RUN_VIEWS_KEY = "_svc_run_views"

# Session state key for per-component data cache
# Each component stores exactly one entry (current filter state)
_COMPONENT_DATA_CACHE_KEY = "_svc_component_data_cache"

# Session state key for batch resend flag
# When any component requests data (e.g., after page navigation), we clear
# ALL hashes on the next render so all components get data in one rerun
_BATCH_RESEND_KEY = "_svc_batch_resend"

# Per component key: the data hash of the payload last sent and, for each table
# the component sends as a delta (BaseComponent._delta_tables), its columns and
# row hashes. A later payload of that component only sends the rows Vue does not
# hold yet (see _as_delta).
_HELD_TABLES_KEY = "_svc_held_tables"
# How deltas are made, and the hash of a payload: core.payload, shared with the
# server host. Kept under these names for the bridge's tests.
_DELTA_MIN_ROWS = DELTA_MIN_ROWS
_DELTA_VERSIONS = DELTA_VERSIONS
_hash_data = hash_data
_row_hashes = row_hashes
_row_sources = row_sources
_source_runs = source_runs


# Payload entries that ask Vue to act (not part of the data hash): a payload that
# carries one is always sent
_NAVIGATION_KEYS = ("_navigate_to_page", "_target_row_index")

# Key under which a component's cache build is folded into its payload cache key.
# Leading underscores keep it clear of state identifiers, which the key also holds.
_CACHE_GENERATION_KEY = "__cache_generation__"

# Session key: per component key, the nonce of the last view action applied
_HANDLED_EVENTS_KEY = "_svc_handled_events"

# Per component key with an annotation store: (store, scope, author) as the
# component was rendered last. A view's annotation changes are applied from
# here at the start of a run (see save_pending_annotations)
_ANNOTATED_KEY = "_svc_annotated_components"
# Per component key: which of its view's annotation changes were handled
# (core.user_annotations.apply_annotation_event)
_ANNOTATION_RECORDS_KEY = "_svc_annotation_records"
# Per component key: the ``seq`` of the last value read for annotation changes
_ANNOTATION_VALUES_KEY = "_svc_annotation_values"
# The script run at whose start the views' annotation changes were applied
_ANNOTATION_RUN_KEY = "_svc_annotation_run"

# The height each component's frame last had, per Streamlit key: a component
# drawn again (another view, a rerun after a page switch) reserves that space
# until its view has loaded, so the page below it does not jump
_FRAME_HEIGHTS_KEY = "_svc_frame_heights"

# Key under which data a component is given per render is folded in (see
# BaseComponent._get_render_key).
_RENDER_KEY = "__render_key__"


def _render_key(component: Any) -> str | None:
    """Per-render data key, or None for components that do not define one.

    SequenceView is rendered through the bridge without subclassing
    BaseComponent, so the method cannot be assumed.
    """
    getter = getattr(component, "_get_render_key", None)
    return getter() if callable(getter) else None


def _payload_cache_key(
    component: "BaseComponent",
    state: dict[str, Any],
    state_keys: set[str],
) -> tuple[tuple[str, Any], ...]:
    """
    Build the key that decides whether a cached payload is still valid.

    The payload cache lives in session state and is keyed by component id, which is
    derived from cache_id. Filter state alone therefore cannot tell a rebuilt cache
    from the one already served: rerunning a workflow rewrites the cache on disk
    under the same cache_id, and the browser would keep being sent the old payload
    until the session ended. Folding in the cache's build generation makes a
    rebuild a cache miss.

    Args:
        component: The component being rendered
        state: Current selection state
        state_keys: State identifiers that affect this component's data

    Returns:
        Hashable, order-independent key of filter state plus cache generation.
    """
    return tuple(
        sorted(
            [(k, _make_hashable(state.get(k))) for k in state_keys]
            + [(_CACHE_GENERATION_KEY, getattr(component, "_cache_generation", ""))]
            + [(_RENDER_KEY, _render_key(component))]
        )
    )


def _get_component_cache() -> dict[str, Any]:
    """Get per-component data cache from session state."""
    if _COMPONENT_DATA_CACHE_KEY not in st.session_state:
        st.session_state[_COMPONENT_DATA_CACHE_KEY] = {}
    return st.session_state[_COMPONENT_DATA_CACHE_KEY]


def clear_component_cache() -> None:
    """
    Clear all per-component cached data.

    Call this when loading a new file to ensure fresh data is sent to Vue.
    """
    if _COMPONENT_DATA_CACHE_KEY in st.session_state:
        st.session_state[_COMPONENT_DATA_CACHE_KEY].clear()


# Attributes under which components store per-render annotations. LinePlot keeps a
# single set; MirrorPlot keeps one per side. Both must be visible here, or the cached
# payload path silently drops annotations for the components it misses.
_DYNAMIC_ANNOTATION_ATTRS = (
    "_dynamic_annotations",
    "_top_dynamic_annotations",
    "_bottom_dynamic_annotations",
)


def _get_dynamic_annotations(
    component: "BaseComponent",
) -> list[tuple[str, dict[Any, Any]]] | None:
    """
    Collect a component's dynamic annotation dicts, whichever shape it uses.

    Args:
        component: The component to inspect

    Returns:
        List of (attribute name, annotations) pairs, or None if there are none.
        The attribute name is carried so the hash can tell the sides apart --
        moving a label from the top spectrum to the bottom must invalidate the cache.
    """
    present = [
        (attr, annotations)
        for attr, annotations in (
            (attr, getattr(component, attr, None)) for attr in _DYNAMIC_ANNOTATION_ATTRS
        )
        # Annotations are always dicts. Requiring that (rather than "not None") keeps
        # test doubles, whose auto-created attributes are truthy, from being mistaken
        # for real annotations.
        if isinstance(annotations, dict)
    ]
    return present or None


def _compute_annotation_hash(component: "BaseComponent") -> str | None:
    """
    Compute hash of component's dynamic annotations, if any.

    Args:
        component: The component to check for annotations

    Returns:
        Short hash string if annotations exist, None otherwise
    """
    annotation_sets = _get_dynamic_annotations(component)
    if annotation_sets is None:
        return None
    # Hash each set's sorted keys alongside the attribute it came from, so the same
    # labels on a different side produce a different hash.
    keys = [(attr, sorted(annotations.keys())) for attr, annotations in annotation_sets]
    return hashlib.md5(str(keys).encode()).hexdigest()[:8]


def _get_cached_vue_data(
    component_id: str,
    filter_state_hashable: tuple[tuple[str, Any], ...],
) -> tuple[dict[str, Any], str, str | None] | None:
    """
    Get cached Vue data for component if filter state matches.

    Each component has exactly one cached entry. If filter state changed,
    returns None (cache miss).

    Args:
        component_id: Unique identifier for this component
        filter_state_hashable: Current filter state (for cache validation)

    Returns:
        Tuple of (vue_data, data_hash, annotation_hash) if cache hit, None otherwise
    """
    cache = _get_component_cache()
    if component_id in cache:
        entry = cache[component_id]
        # Support both old (3-tuple) and new (4-tuple) format
        if len(entry) == 4:
            cached_state, vue_data, data_hash, ann_hash = entry
        else:
            cached_state, vue_data, data_hash = entry
            ann_hash = None
        if cached_state == filter_state_hashable:
            return (vue_data, data_hash, ann_hash)
    return None


def _set_cached_vue_data(
    component_id: str,
    filter_state_hashable: tuple[tuple[str, Any], ...],
    vue_data: dict[str, Any],
    data_hash: str,
    ann_hash: str | None = None,
) -> None:
    """
    Cache Vue data for component, replacing any previous entry.

    Each component stores exactly one entry, so memory = O(num_components).

    Args:
        component_id: Unique identifier for this component
        filter_state_hashable: Current filter state
        vue_data: Data to cache
        data_hash: Hash of the data
        ann_hash: Hash of dynamic annotations (if any)
    """
    cache = _get_component_cache()
    cache[component_id] = (filter_state_hashable, vue_data, data_hash, ann_hash)


def _prepare_vue_data_cached(
    component: "BaseComponent",
    component_id: str,
    filter_state_hashable: tuple[tuple[str, Any], ...],
    state_dict: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    """
    Prepare Vue data with per-component caching.

    Each component caches exactly one entry (its current filter state).
    When filter state changes, old entry is replaced - memory stays bounded.

    For components with dynamic annotations (e.g., LinePlot linked to SequenceView):
    - Cache stores BASE data (without annotation columns)
    - Annotations are re-applied fresh each render (cheap operation)
    - Final hash reflects current annotation state

    Args:
        component: The component to prepare data for
        component_id: Unique identifier for this component
        filter_state_hashable: Hashable version of filter state (for cache key)
        state_dict: Original state dict with actual values

    Returns:
        Tuple of (vue_data dict, data_hash string)
    """
    # Check if component has dynamic annotations (e.g., LinePlot linked to
    # SequenceView, or MirrorPlot with per-side annotations)
    has_dynamic_annotations = _get_dynamic_annotations(component) is not None

    # Try cache first (works for ALL components now)
    cached = _get_cached_vue_data(component_id, filter_state_hashable)

    if _DEBUG_HASH_TRACKING:
        cache_hit = cached is not None
        _logger.warning(f"[CacheDebug] {component._cache_id}: cache_hit={cache_hit}")

    if cached is not None:
        cached_data, cached_hash, _ = cached  # Ignore cached annotation hash here

        if has_dynamic_annotations:
            # Cache hit but need to re-apply annotations (they may have changed)
            # Use component method to apply fresh annotations to cached base data
            if hasattr(component, "_apply_fresh_annotations"):
                # Shallow copy to avoid mutating cache
                vue_data = component._apply_fresh_annotations(dict(cached_data))
                # Hash final data (includes new annotations)
                data_hash = _hash_data(vue_data)
                return vue_data, data_hash
            else:
                # Fallback: recompute if component doesn't support fresh annotations
                vue_data = component._prepare_vue_data(state_dict)
                data_hash = _hash_data(vue_data)
                return vue_data, data_hash
        else:
            # No dynamic annotations - ensure _plotConfig is present
            # When annotations are cleared, Vue needs _plotConfig with null columns
            # to stop showing stale annotations (Vue merge only updates keys present)
            if hasattr(component, "_build_plot_config"):
                vue_data = dict(cached_data)
                vue_data["_plotConfig"] = component._build_plot_config(
                    getattr(component, "_highlight_column", None),
                    getattr(component, "_annotation_column", None),
                )
                return vue_data, cached_hash
            return cached_data, cached_hash

    # Cache miss - compute data
    vue_data = component._prepare_vue_data(state_dict)

    # Compute annotation hash for cache storage
    ann_hash = _compute_annotation_hash(component)

    if has_dynamic_annotations:
        # Store BASE data (without dynamic annotation columns) in cache
        if hasattr(component, "_strip_dynamic_columns"):
            base_data = component._strip_dynamic_columns(vue_data)
        else:
            # Fallback: store without _plotConfig (may have stale column refs)
            base_data = {k: v for k, v in vue_data.items() if k != "_plotConfig"}
        base_hash = _hash_data(base_data)
        _set_cached_vue_data(
            component_id, filter_state_hashable, base_data, base_hash, ann_hash
        )

        # Return full data with annotations
        data_hash = _hash_data(vue_data)
        return vue_data, data_hash
    else:
        # Store complete data in cache
        data_hash = _hash_data(vue_data)
        _set_cached_vue_data(
            component_id, filter_state_hashable, vue_data, data_hash, ann_hash
        )
        return vue_data, data_hash


def get_vue_component_function():
    """
    Get the Streamlit component function for the Vue frontend.

    Returns:
        The declared Streamlit component function
    """
    global _vue_component_func

    if _vue_component_func is None:
        import streamlit.components.v1 as st_components

        # Check for development mode
        dev_mode = os.environ.get("SVC_DEV_MODE", "false").lower() == "true"

        if dev_mode:
            # Development mode: connect to Vite dev server
            dev_url = os.environ.get("SVC_DEV_URL", "http://localhost:5173")
            _vue_component_func = st_components.declare_component(
                "streamlit_vue_component",
                url=dev_url,
            )
        else:
            # Production mode: use built component
            parent_dir = os.path.dirname(os.path.abspath(__file__))
            build_dir = os.path.join(parent_dir, "..", "js-component", "dist")

            if not os.path.exists(build_dir):
                raise RuntimeError(
                    f"Vue component build not found at {build_dir}. "
                    "Please build the Vue component or set SVC_DEV_MODE=true "
                    "for development."
                )

            _vue_component_func = st_components.declare_component(
                "streamlit_vue_component",
                path=build_dir,
            )

    return _vue_component_func


def _get_validation_filter_groups(
    component: "BaseComponent",
) -> list[tuple[dict[str, str], dict[str, Any]]]:
    """Filter groups to validate interactivity selections against.

    A group is one independently filtered view of the component's data. Most
    components have exactly one; a MirrorPlot has one per side. Components that
    predate the hook fall back to their flat filters.
    """
    getter = getattr(component, "get_validation_filter_groups", None)
    if callable(getter):
        groups: list[tuple[dict[str, str], dict[str, Any]]] = getter()
        if groups:
            return groups

    return [
        (
            getattr(component, "_filters", None) or {},
            getattr(component, "_filter_defaults", None) or {},
        )
    ]


def _apply_auto_selection(
    component: "BaseComponent",
    component_id: str,
    selection: dict[str, Any],
    state_manager: "StateManager",
) -> bool:
    """
    Set each identifier of a component's default selection that has no value.

    A component that lets the user clear its selection reports the scope its
    rows were selected in (its filter values); it is not selected again in the
    scope the user cleared it in, only once the scope changes.

    Returns whether the state changed.
    """
    if not selection:
        return False
    scope_of = getattr(component, "auto_selection_scope", None)
    scope = scope_of(state_manager.get_state_for_vue()) if scope_of else None
    if scope is not None:
        scopes = st.session_state.setdefault(_AUTO_SELECTION_SCOPE_KEY, {})
        selected = any(
            state_manager.get_selection(identifier) is not None
            for identifier in selection
        )
        if selected or scopes.get(component_id) == scope:
            scopes[component_id] = scope
            return False
        scopes[component_id] = scope

    state_changed = False
    for identifier, value in selection.items():
        if state_manager.get_selection(identifier) is None:
            state_manager.set_selection(identifier, value)
            state_changed = True
    return state_changed


def _prefetch(
    component: "BaseComponent",
    component_id: str,
    state_manager: "StateManager",
    state: dict[str, Any],
) -> tuple[dict[str, Any], str, bool] | None:
    """
    Data for the current state when no payload is cached for it.

    Rendered one after another, a component that sees a selection made earlier in
    the same run (a click, applied before the first view drew) has no payload
    cached for it. Its data is computed now and sent in this run, instead of in
    a rerun of its own.

    Returns (payload, hash, whether the state changed), or None when the data
    cannot be sent yet: a filter has no value, or preparing the data changed the
    state it depends on (e.g. table navigation).
    """
    filters = getattr(component, "_filters", None) or {}
    filter_defaults = getattr(component, "_filter_defaults", None) or {}
    if any(
        state.get(identifier) is None and identifier not in filter_defaults
        for identifier in filters
    ):
        return None

    # A selection the new filter leaves out is cleared here, as Phase 4 would, so
    # that the default row below replaces it in this run. Sent as it was, the view
    # cleared it itself and sent that back, and the default row cost another rerun.
    state_changed = _validate_interactivity_selections(component, state_manager, state)
    if state_changed:
        state = state_manager.get_state_for_vue()

    state_keys = set(component.get_state_dependencies())
    cache_key = _payload_cache_key(component, state, state_keys)
    vue_data, data_hash = _prepare_vue_data_cached(
        component, component_id, cache_key, {k: state.get(k) for k in state_keys}
    )
    after = state_manager.get_state_for_vue()
    if _payload_cache_key(component, after, state_keys) != cache_key:
        return None

    if _apply_auto_selection(
        component, component_id, vue_data.pop("_auto_selection", {}), state_manager
    ):
        state_changed = True

    payload: dict[str, Any] = {}
    for data_key, value in vue_data.items():
        if data_key == "_hash":
            continue
        if isinstance(value, pl.LazyFrame):
            payload[data_key] = value.collect().to_pandas()
        elif isinstance(value, pl.DataFrame):
            payload[data_key] = value.to_pandas()
        else:
            payload[data_key] = value
    return payload, data_hash, state_changed


def _validate_interactivity_selections(
    component: "BaseComponent",
    state_manager: "StateManager",
    state: dict[str, Any],
) -> bool:
    """
    Validate that interactivity selections still exist in filtered data.

    When an external filter changes, the currently selected value may no longer
    exist in the filtered dataset. This function checks each interactivity
    selection and clears it if invalid.

    Args:
        component: The component to validate selections for
        state_manager: StateManager to clear invalid selections
        state: Current state dict (already has filter values)

    Returns:
        True if any selection was cleared (state changed), False otherwise
    """
    interactivity = getattr(component, "_interactivity", None)
    if not interactivity:
        return False

    filter_groups = _get_validation_filter_groups(component)
    if not any(filters for filters, _defaults in filter_groups) and not callable(
        getattr(type(component), "_apply_validation_filters", None)
    ):
        # Nothing filters this component's rows, so they are the same in every
        # run: a selection missing from them was made in another component that
        # shows other rows (a scan table of every spectrum beside a chromatogram
        # of the MS1 spectra). Clearing it would undo that click, and with a
        # table that selects its first row whenever nothing is selected, the two
        # would take the selection from each other on every run.
        return False

    # Get the preprocessed data
    preprocessed = getattr(component, "_preprocessed_data", None)
    if preprocessed is not None:
        data = preprocessed.get("data")
    else:
        data = None
    if data is None:
        data = getattr(component, "_raw_data", None)
    if data is None:
        # Component doesn't have data we can validate against
        return False

    # Ensure LazyFrame
    if isinstance(data, pl.DataFrame):
        data = data.lazy()

    # Apply filters to get the filtered dataset.
    #
    # Each group is one view of the data, and a selection is valid if it survives in
    # ANY of them. Components with a single set of filters have exactly one group, so
    # this reduces to the plain conjunction it always was. A MirrorPlot has one group
    # per side: ANDing the two together would ask for rows where scan_id equals both
    # the top and the bottom scan at once, which is never satisfiable, so every
    # selection would be judged missing and cleared the moment it was made.
    group_predicates: list[pl.Expr] = []
    schema = data.collect_schema()
    for filters, filter_defaults in filter_groups:
        if not filters:
            # An unfiltered view shows every row, so the union admits everything and
            # there is nothing any other group could rule out.
            group_predicates = []
            break

        predicate = None
        for identifier, column in filters.items():
            selected_value = state.get(identifier)
            if selected_value is None and identifier in filter_defaults:
                selected_value = filter_defaults[identifier]

            if selected_value is None:
                # Awaiting filter - no data to validate against
                return False

            term = match_selection(column, selected_value, schema.get(column))
            predicate = term if predicate is None else (predicate & term)

        if predicate is not None:
            group_predicates.append(predicate)

    if group_predicates:
        combined = group_predicates[0]
        for predicate in group_predicates[1:]:
            combined = combined | predicate
        data = data.filter(combined)

    # Restrictions that are not plain equality filters (e.g. a Table's range
    # filters) hide rows just the same, so a selection outside them is invalid too.
    # Looked up on the class, so test doubles' auto-created attributes are ignored.
    extra_filters = getattr(type(component), "_apply_validation_filters", None)
    if callable(extra_filters):
        data = extra_filters(component, data, state)

    # Collect all checks to validate
    state_changed = False
    schema = data.collect_schema()
    checks_to_validate: list[tuple[str, str, Any]] = []

    for identifier, column in interactivity.items():
        selected_value = state.get(identifier)
        if selected_value is None:
            continue  # No selection to validate

        if column not in schema.names():
            continue  # Column doesn't exist

        # Type conversion for numeric columns
        col_dtype = schema[column]
        if col_dtype in NUMERIC_DTYPES:
            if isinstance(selected_value, float) and selected_value.is_integer():
                selected_value = int(selected_value)

        checks_to_validate.append((identifier, column, selected_value))

    # Early return if nothing to validate
    if not checks_to_validate:
        return False

    # Build single query with all existence checks
    #
    # An empty frame clears every selection, and that is deliberate: it means the
    # component displays no rows at all, so nothing in it can still be selected. See
    # TestTableSelectionClearingOnInvalidFilter in tests/integration/test_tabulator.py.
    existence_exprs = [
        (pl.col(column) == value).any().alias(identifier)
        for identifier, column, value in checks_to_validate
    ]

    # Execute ONE query instead of N
    results = data.select(existence_exprs).collect().row(0, named=True)

    # Process results and clear invalid selections
    for identifier, _column, value in checks_to_validate:
        if not results[identifier]:
            state_manager.set_selection(identifier, None)
            state_changed = True
            if _DEBUG_STATE_SYNC:
                _logger.warning(
                    f"[Bridge:{component._cache_id}] Cleared invalid selection: "
                    f"{identifier}={value} not in filtered data"
                )

    return state_changed


# Set inside defer_reruns(): components record there that they need a rerun
# instead of rerunning the script themselves
_deferred_rerun: contextvars.ContextVar[list[bool] | None] = contextvars.ContextVar(
    "openms_insight_deferred_rerun", default=None
)


def _as_delta(
    key: str, component: "BaseComponent", payload: dict[str, Any], data_hash: str
) -> dict[str, Any]:
    """The payload to send, with the tables Vue mostly holds already as deltas.

    See ``core.payload.as_delta``. A rerun forgets the data sent in the run it
    ends (_rerun), as its message may never arrive, so the sent hash can be older
    than the data Vue holds, or None; as_delta then builds on a version Vue
    keeps, and Vue asks for the data when it holds none of them. That request,
    or a remounted view, clears these versions with the sent hashes, so the next
    payload goes in full. (Vue's echoed hash is not used: it can be older than
    the data it holds.)
    """
    names = getattr(component, "_delta_tables", ())
    if not names:
        return payload
    held_all = st.session_state.setdefault(_HELD_TABLES_KEY, {})
    sent = st.session_state.get(_SENT_HASH_KEY, {}).get(key)
    out, versions = as_delta(payload, names, held_all.get(key, {}), sent, data_hash)
    if versions:
        held_all[key] = versions
    else:
        held_all.pop(key, None)
    if _DEBUG_STATE_SYNC and "_delta" in out:
        _logger.warning(f"[Bridge:{key}] delta {out['_delta']}")
    return out


def _sent_this_run() -> dict[str, Any]:
    """The sent hashes recorded during this script run, with their earlier values."""
    from streamlit.runtime.scriptrunner import get_script_run_ctx

    ctx = get_script_run_ctx()
    # ScriptRunContext.reset() makes a new cursors dict for every run, so it
    # identifies the run. (widget_ids_this_run did too, until Streamlit moved it
    # to ctx.shared and began clearing it in place: then every run counted as
    # one, and a rerun reverted the sent hashes to those of the first run.)
    run = getattr(ctx, "cursors", None)
    entry = st.session_state.get(_RUN_SENT_KEY)
    if entry is None or entry[0] is not run:
        if entry is not None and len(entry) > 2 and entry[2] == "deferring":
            # The last run stopped inside defer_reruns(): a click in another
            # view started this one, which dropped the messages of that run
            # not delivered yet. Its data counts as not sent, so this run
            # sends it again rather than only its hash, which would make the
            # views that missed it ask for it and rerun once more.
            _forget_sent(entry[1])
        entry = (run, {}, "")
        st.session_state[_RUN_SENT_KEY] = entry
    return entry[1]


def _mark_run(status: str) -> None:
    """Note how far this run got in defer_reruns() ("deferring", "done")."""
    _sent_this_run()
    run, sent, _ = st.session_state[_RUN_SENT_KEY]
    st.session_state[_RUN_SENT_KEY] = (run, sent, status)


def _awaiting_filter(component: Any, state: dict[str, Any]) -> bool:
    """Whether a filter of the component has no value and no default."""
    filters = getattr(component, "_filters", None) or {}
    filter_defaults = getattr(component, "_filter_defaults", None) or {}
    return any(
        state.get(identifier) is None and identifier not in filter_defaults
        for identifier in filters
    )


def _forget_sent(sent_this_run: dict[str, Any]) -> None:
    """Restore the sent hashes to what they were before a run's sends."""
    sent = st.session_state.get(_SENT_HASH_KEY, {})
    for key, before in sent_this_run.items():
        if before is None:
            sent.pop(key, None)
        else:
            sent[key] = before
    sent_this_run.clear()


def _record_sent(key: str, data_hash: str) -> None:
    sent = st.session_state[_SENT_HASH_KEY]
    _sent_this_run().setdefault(key, sent.get(key))
    sent[key] = data_hash


def _rerun() -> None:
    """
    Rerun the script, forgetting the data sent in this run.

    Starting a run drops the messages of the previous one that have not reached
    the browser yet, so the data sent in this run may never arrive. The next
    run sends it again; a view that got it already does not parse it twice.
    """
    _forget_sent(_sent_this_run())
    st.rerun()


def _view_messages(value: Any) -> tuple[Any, list[dict[str, Any]]]:
    """The ``seq`` and the valid protocol messages of a value a view sent.

    The Streamlit host sends ``{"seq", "messages", "frameHeight"}``; a message
    that is not valid under the protocol is logged and left out.
    """
    if not isinstance(value, dict) or not isinstance(value.get("messages"), list):
        return None, []
    messages = []
    for message in value["messages"]:
        try:
            messages.append(validate_to_engine(message))
        except ProtocolError as err:
            _logger.warning(f"[Bridge] ignored a message from a view: {err}")
    return value.get("seq"), messages


def _apply_selects(
    key: str,
    state_manager: "StateManager",
    seq: Any,
    messages: list[dict[str, Any]],
    annotations: bool = False,
) -> bool:
    """Apply the select messages of value ``seq`` once; return whether the
    state changed. With ``annotations``, store its annotate messages too."""
    applied = st.session_state.setdefault(_APPLIED_SELECTS_KEY, {})
    if seq is None or applied.get(key) == seq:
        return False
    applied[key] = seq
    changed = False
    for message in messages:
        if message["type"] == "select":
            if state_manager.apply_changes(message["changes"], message["base"]):
                changed = True
        elif annotations and message["type"] == "annotate":
            _store_component_annotations(
                key, decode_annotations(message["annotations"])
            )
    return changed


def _apply_new_vue_values() -> None:
    """
    Apply the selections and annotations views sent since the last run, before
    any of them renders.

    Each value is applied once (by its ``seq``); its other messages are applied
    in Phase 3 of the component's render. Storing the annotations now lets the
    components that read them, drawn after or before the view that sent them,
    read the new ones in this run.
    """
    from ..core.state import StateManager

    deferred = st.session_state.get(_DEFERRED_COMPONENTS_KEY, {})
    for key, session_key in list(deferred.items()):
        if isinstance(session_key, tuple):  # stored by an earlier version
            session_key = session_key[0]
        if key not in st.session_state or session_key not in st.session_state:
            continue
        seq, messages = _view_messages(st.session_state.get(key))
        _apply_selects(key, StateManager(session_key), seq, messages, annotations=True)


def _fragment_run(ctx: Any) -> bool:
    """Whether the current run is a fragment's (st.fragment), which draws only
    some of the page's views."""
    return bool(getattr(ctx, "fragment_ids_this_run", None))


def _begin_run() -> dict[str, tuple[str, dict[str, Any]]]:
    """The views drawn in this run so far (see _RUN_VIEWS_KEY).

    Called before the first view of a run draws (and before a component reads
    annotations): it applies what every view sent since the last run, so a click
    is seen by all views of the run, those drawn before the clicked one too,
    and costs no rerun. A fragment's run leaves that to Phase 3, which reruns
    the whole page for a change, as the views outside the fragment are not
    drawn again.
    """
    from streamlit.runtime.scriptrunner import get_script_run_ctx

    ctx = get_script_run_ctx()
    run = getattr(ctx, "cursors", None)  # a new dict every run (_sent_this_run)
    entry = st.session_state.get(_RUN_VIEWS_KEY)
    if entry is not None and entry[0] is run:
        return entry[1]
    views: dict[str, tuple[str, dict[str, Any]]] = {}
    st.session_state[_RUN_VIEWS_KEY] = (run, views)
    if not _fragment_run(ctx):
        _apply_new_vue_values()
    return views


def _stale_views(views: dict[str, tuple[str, dict[str, Any]]]) -> bool:
    """Whether a view drawn in this run was sent a state that has changed since.

    Every view is sent the whole selection state, so it is out of date once the
    state changed after it drew (e.g. a table drawn below it selected its first
    row). A change made before a view drew it sees: no rerun for that one.
    """
    from ..core.state import StateManager

    current: dict[str, dict[str, Any]] = {}
    for session_key, sent in views.values():
        if session_key not in current:
            current[session_key] = StateManager(session_key).get_state_for_vue()
        if current[session_key] != sent:
            return True
    return False


def get_component_annotations(component_key: str | None) -> pl.DataFrame | None:
    """The annotations view ``component_key`` sent, as a DataFrame, or None.

    Read in a run, they include those its view sent since the last run (see
    _begin_run), also when the reader is drawn before that view.
    """
    from streamlit.runtime.scriptrunner import get_script_run_ctx

    if get_script_run_ctx(suppress_warning=True) is not None:
        _begin_run()
    return _core_get_component_annotations(component_key)


def save_pending_annotations() -> None:
    """Keep the annotation changes the views sent that are not kept yet.

    What a person marks on a view reaches Python as part of the view's value,
    and a component's value is otherwise read when the component is drawn.
    That is too late for a mark made just before the page shows something else
    (another view, another page), and late in an app that takes long to get to
    its components. So the values of all annotated components are read here,
    before anything is drawn: the first component a script run renders, and
    ``defer_reruns()``, call this once per run. A page that may draw none of them (any page a
    user can go to from one with annotated views) calls it itself at its start.

    Each change is applied once, however often its view sends it, and to the
    store and scope its component had when it was last drawn.
    """
    registry = st.session_state.get(_ANNOTATED_KEY)
    if not registry:
        return
    records = st.session_state.setdefault(_ANNOTATION_RECORDS_KEY, {})
    read = st.session_state.setdefault(_ANNOTATION_VALUES_KEY, {})
    for key in list(registry):
        if key not in st.session_state:
            # Not drawn in the last run: Streamlit dropped its value, the view
            # is gone
            del registry[key]
            records.pop(key, None)
            read.pop(key, None)
            continue
        value = st.session_state.get(key)
        seq = value.get("seq") if isinstance(value, dict) else None
        if seq is None or read.get(key) == seq:
            continue
        read[key] = seq
        store, scope, author = registry[key]
        for message in _view_messages(value)[1]:
            event = message.get("event")
            if message["type"] == "event" and event.get("type") == ANNOTATION_EVENT:
                apply_annotation_event(
                    store, scope, author, event, records.setdefault(key, {})
                )


def _save_annotations_once() -> None:
    """``save_pending_annotations()``, once per script run."""
    if not st.session_state.get(_ANNOTATED_KEY):
        return
    from streamlit.runtime.scriptrunner import get_script_run_ctx

    # A run is known by its cursors (see _sent_this_run); without a script run
    # (a test) every call counts as a new one
    run = getattr(get_script_run_ctx(), "cursors", None)
    if run is not None and st.session_state.get(_ANNOTATION_RUN_KEY) is run:
        return
    st.session_state[_ANNOTATION_RUN_KEY] = run
    save_pending_annotations()


def _annotation_record(key: str, component: Any) -> dict[str, Any] | None:
    """Note where the component under ``key`` keeps annotations, for the next
    run's ``save_pending_annotations()``; return what is kept of its view's
    changes (None for a component that keeps no annotations)."""
    target = annotation_target(component)
    if target is None:
        if key in st.session_state.get(_ANNOTATED_KEY, ()):
            for name in (
                _ANNOTATED_KEY,
                _ANNOTATION_RECORDS_KEY,
                _ANNOTATION_VALUES_KEY,
            ):
                st.session_state.get(name, {}).pop(key, None)
        return None
    st.session_state.setdefault(_ANNOTATED_KEY, {})[key] = target
    return st.session_state.setdefault(_ANNOTATION_RECORDS_KEY, {}).setdefault(key, {})


@contextlib.contextmanager
def defer_reruns() -> Iterator[None]:
    """
    Render several components with at most one rerun, after the last of them.

    Without this block a click already costs no rerun: it is applied before the
    first view draws, and each view computes the data for the new state in the
    same run. A component that changes the state while drawing (e.g. a table
    that selects its first row once a filter changed) makes the views drawn
    before it out of date, and reruns the script at once. Inside this block the
    remaining components draw first, with the state updated in place, and the
    script reruns once at the end, so a chain of such changes costs one rerun.

    Example:
        with defer_reruns():
            table(key="table", state_manager=state_manager)
            plot(key="plot", state_manager=state_manager)
    """
    if _deferred_rerun.get() is not None:
        # Inside another defer_reruns() (a page drawing a grid that defers its
        # own reruns): the outer block reruns once for both
        yield
        return
    _save_annotations_once()
    _apply_new_vue_values()
    _mark_run("deferring")
    pending = [False]
    token = _deferred_rerun.set(pending)
    try:
        yield
    finally:
        _deferred_rerun.reset(token)
    # Reached only when the block was not stopped by a rerun the browser asked for
    _mark_run("done")
    if pending[0]:
        _rerun()


def _css_class(key: str) -> str:
    """The class Streamlit gives the element of a widget with ``key``."""
    import re

    return "st-key-" + re.sub(r"[^a-zA-Z0-9_-]", "-", key.strip())


def _reserve_space(key: str, height: int | None) -> None:
    """Keep the component's place at its last (else its given) height while
    its frame has not drawn yet.

    Streamlit gives a component's frame no height until its view has loaded
    and reports one, so every component drawn would first take no space and
    then push the page down. A style-only ``st.html`` takes no space itself.
    """
    reserve = st.session_state.get(_FRAME_HEIGHTS_KEY, {}).get(key) or height
    if not reserve:
        return
    css = _css_class(key)
    st.html(
        f"<style>.{css}:has(iframe[height='0']), .{css}:not(:has(iframe))"
        f" {{ min-height: {int(reserve)}px; }}</style>"
    )


def _render_message(
    key: str,
    component: "BaseComponent",
    component_args: dict[str, Any],
    data_payload: dict[str, Any],
    state: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The protocol's render message for a view, and its tables.

    Streamlit carries DataFrame arguments as Arrow itself, so the tables go
    beside the message as ``table__<name>`` and ``source__<name>`` (a delta
    table's source runs), and the message's ``arrow`` fields stay empty. It
    serializes the other values too, as before: they are passed as they are.
    """
    tables: dict[str, Any] = {}

    def beside(kind: str, name: str, frame: Any) -> dict[str, str]:
        tables[f"{kind}__{name}"] = frame
        return {"arrow": ""}

    payload = {
        k: v
        for k, v in data_payload.items()
        if k not in ("selection_store", "hash", "dataChanged", "awaitingFilter")
    }
    data_hash = data_payload.get("hash") or ""
    if data_payload.get("awaitingFilter"):
        data: dict[str, Any] = {"status": "awaitingFilter"}
    elif data_payload.get("dataChanged"):
        data = view_data(payload, data_hash, beside, keep)
    elif data_hash:
        # Data the view holds; values sent along that the hash leaves out
        data = {"status": "unchanged", "hash": data_hash}
        if payload:
            data["values"] = view_data(payload, data_hash, beside, keep)["values"]
    else:
        data = {"status": "loading"}
    message = {
        "type": "render",
        "view": key,
        "args": view_args(component, component_args, keep),
        "selection": selection_state(str(state.get("id")), state),
        "data": data,
    }
    if _DEBUG_STATE_SYNC:
        validate_to_view(message)
    return message, tables


def render_component(
    component: "BaseComponent",
    state_manager: "StateManager",
    key: str | None = None,
    height: int | None = None,
) -> Any:
    """Render a component in Streamlit (see _render_component)."""
    from ..core.state import _render_state_manager

    # Components that write state while preparing data (Table navigation) write
    # it to the manager they are rendered with
    token = _render_state_manager.set(state_manager)
    try:
        return _render_component(component, state_manager, key=key, height=height)
    finally:
        _render_state_manager.reset(token)


def _render_component(
    component: "BaseComponent",
    state_manager: "StateManager",
    key: str | None = None,
    height: int | None = None,
) -> Any:
    """
    Render a component in Streamlit.

    This function uses a two-phase approach to handle state synchronization:

    Phase 1: Call vue_func with CACHED data to get Vue's request
    Phase 2: Apply Vue's request, then prepare UPDATED data for next render

    This order is critical because Vue's request (e.g., page change, sort) is only
    available after calling vue_func(). By calling it first with cached data, we:
    1. Get Vue's request immediately
    2. Apply it to state BEFORE preparing data
    3. Prepare correct data for the next render
    4. Rerun to send the correct data

    Args:
        component: The component to render
        state_manager: StateManager for cross-component state
        key: Optional unique key for the Streamlit component
        height: Optional height in pixels

    Returns:
        The value returned by the Vue component
    """
    # What people marked on any view since the last run is kept before the first
    # component of the run is drawn, so each view is sent what it holds now
    _save_annotations_once()

    # === PHASE 0: Generate key and get component info ===
    from streamlit.runtime.scriptrunner import get_script_run_ctx

    run_views = _begin_run()
    fragment_run = _fragment_run(get_script_run_ctx())
    if key is None:
        interactivity_str = json.dumps(component._interactivity or {}, sort_keys=True)
        key = f"svc_{component._cache_id}_{hashlib.md5(interactivity_str.encode()).hexdigest()[:8]}"

    component_type = component._get_vue_component_name()
    component_id = f"{component_type}:{key}"
    component_args = component._get_component_args()
    if height is not None:
        component_args["height"] = height
    help_text = getattr(component, "_help", None)
    if help_text:
        component_args["help"] = help_text
    toolbar_settings = getattr(component, "_toolbar_settings", None)
    if toolbar_settings:
        component_args["toolbarSettings"] = toolbar_settings
    # Which views full screen can show beside this one (core/panel.py)
    component_args["panel"] = panel_args(component, key)

    # Batch resend: if any component requested data in previous run, clear ALL hashes
    if st.session_state.get(_BATCH_RESEND_KEY):
        st.session_state[_SENT_HASH_KEY] = {}
        st.session_state.pop(_HELD_TABLES_KEY, None)
        _sent_this_run().clear()
        st.session_state.pop(_BATCH_RESEND_KEY, None)

    # Initialize hash cache in session state if needed
    if _SENT_HASH_KEY not in st.session_state:
        st.session_state[_SENT_HASH_KEY] = {}

    # Streamlit forgets the value of a component that a run did not draw, and the
    # browser drops its view. Drawn again (e.g. a layout that leaves this cell out,
    # then shows it again), it is a new view without data: what was sent to the
    # earlier one does not count, and its data requests are numbered from 1 again.
    if key not in st.session_state:
        st.session_state[_SENT_HASH_KEY].pop(key, None)
        st.session_state.get(_HELD_TABLES_KEY, {}).pop(key, None)
        st.session_state.get(_HANDLED_VALUES_KEY, {}).pop(key, None)
        st.session_state.get(_APPLIED_SELECTS_KEY, {}).pop(key, None)

    # === PHASE 1: Get CACHED data from previous render ===
    cache = _get_component_cache()
    cached_entry = cache.get(component_id)

    # Get current state for initial render (may be stale until we apply Vue's request)
    initial_state = state_manager.get_state_for_vue()

    # Pre-compute initial selections BEFORE Vue renders (for first render only)
    initial_selection_changed = False
    if hasattr(component, "get_initial_selection"):
        initial_selection = component.get_initial_selection(initial_state)
        if _apply_auto_selection(
            component, component_id, initial_selection or {}, state_manager
        ):
            new_state = state_manager.get_state_for_vue()
            initial_selection_changed = new_state != initial_state
            initial_state = new_state

    # Compute current filter state for cache validity check
    # This tells us what state the component SHOULD have data for
    state_keys = set(component.get_state_dependencies())
    current_filter_state = _payload_cache_key(component, initial_state, state_keys)

    # Check if cached data is VALID for current state
    # KEY FIX: Only send data when cache matches current state
    # - Before: Always sent cached data, even if stale (page 38 when Vue wants page 1)
    # - Now: Only send if cache matches current state AND annotation state matches
    cache_valid = False
    # Components rendered before this one have not seen the initial selection.
    # A prefetched payload below sends no rerun of its own, so the selection
    # asks for one itself (in a fragment's run; elsewhere _stale_views sees it)
    prefetch_changed_state = initial_selection_changed
    current_ann_hash = _compute_annotation_hash(component)

    if cached_entry is not None:
        # Support both old (3-tuple) and new (4-tuple) cache format
        if len(cached_entry) == 4:
            cached_state, cached_data, cached_hash, cached_ann_hash = cached_entry
        else:
            cached_state, cached_data, cached_hash = cached_entry
            cached_ann_hash = None

        # Cache valid only if BOTH filter state AND annotation state match
        filter_state_matches = cached_state == current_filter_state
        ann_state_matches = cached_ann_hash == current_ann_hash
        cache_valid = filter_state_matches and ann_state_matches

        if _DEBUG_STATE_SYNC:
            _logger.warning(
                f"[Bridge:{component._cache_id}] Phase1: cache_valid={cache_valid}, "
                f"filter_match={filter_state_matches}, ann_match={ann_state_matches}, "
                f"cached_ann={cached_ann_hash}, current_ann={current_ann_hash}"
            )

    # Build payload - only send data if cache is valid for current state
    if _awaiting_filter(component, initial_state):
        # A required filter has no value yet (nothing picked upstream): there is
        # no data to send, and the view must not ask for any. A cache miss
        # (hash "") made it ask, and each request reran the page and resent
        # every other view's data.
        data_payload = {
            "selection_store": initial_state,
            "hash": "awaiting_filter",
            "dataChanged": False,
            "awaitingFilter": True,
        }
    elif (
        cache_valid
        and st.session_state[_SENT_HASH_KEY].get(key) == cached_hash
        and not any(k in cached_data for k in _NAVIGATION_KEYS)
    ):
        # Vue already has this data (it was sent in an earlier run): send the
        # state and the component arguments only. Resending the data on every
        # rerun made each view parse and redraw it again, once per rerun. A
        # component that lost its data (e.g. remounted) asks for it with
        # _requestData, which clears the sent hashes.
        data_payload = {
            "selection_store": initial_state,
            "hash": cached_hash,
            "dataChanged": False,
            "awaitingFilter": False,
            **(
                {"_plotConfig": cached_data["_plotConfig"]}
                if "_plotConfig" in cached_data
                else {}
            ),
        }
    elif cache_valid:
        # Cache HIT - send cached data (it's correct for current state)
        data_payload = {
            **cached_data,
            "selection_store": initial_state,
            "hash": cached_hash,
            "dataChanged": True,
            "awaitingFilter": False,
        }
        if _DEBUG_STATE_SYNC:
            # Log pagination state for debugging
            pagination_key = next((k for k in state_keys if "page" in k.lower()), None)
            if pagination_key:
                _logger.warning(
                    f"[Bridge:{component._cache_id}] Phase1: Cache HIT, "
                    f"sending data with hash={cached_hash[:8]}, "
                    f"pagination={initial_state.get(pagination_key)}"
                )
    elif (
        prefetched := _prefetch(component, component_id, state_manager, initial_state)
    ) is not None:
        # The data for the current state, computed now and sent in this run
        # rather than after a rerun
        prefetched_data, prefetched_hash, auto_selected = prefetched
        prefetch_changed_state = prefetch_changed_state or auto_selected
        initial_state = state_manager.get_state_for_vue()
        if st.session_state[_SENT_HASH_KEY].get(key) == prefetched_hash and not any(
            k in prefetched_data for k in _NAVIGATION_KEYS
        ):
            # The new state left the data as it was (a click in this table
            # selects a row on the page it shows): the view holds it already
            data_payload = {
                "selection_store": initial_state,
                "hash": prefetched_hash,
                "dataChanged": False,
                "awaitingFilter": False,
                **(
                    {"_plotConfig": prefetched_data["_plotConfig"]}
                    if "_plotConfig" in prefetched_data
                    else {}
                ),
            }
        else:
            data_payload = {
                **prefetched_data,
                "selection_store": initial_state,
                "hash": prefetched_hash,
                "dataChanged": True,
                "awaitingFilter": False,
            }
        cache_valid = True
    else:
        # Cache MISS (no cache, or state mismatch) - don't send stale data
        # Vue will show loading or use its local cache
        data_payload = {
            "selection_store": initial_state,
            "hash": "",
            "dataChanged": False,
            "awaitingFilter": False,
        }
        if _DEBUG_STATE_SYNC:
            _logger.warning(
                f"[Bridge:{component._cache_id}] Phase1: Cache MISS, "
                f"not sending data (cached_entry={cached_entry is not None})"
            )

    if data_payload["dataChanged"]:
        data_payload = _as_delta(key, component, data_payload, data_payload["hash"])
        _record_sent(key, data_payload["hash"])

    # Arguments that follow the state (e.g. the stepper's neighbours)
    state_args = getattr(component, "_state_args", None)
    if callable(state_args):
        component_args.update(state_args(initial_state))
    # What people marked on the data the view shows, and which of the view's own
    # changes are kept (core/user_annotations.py)
    annotation_record = _annotation_record(key, component)
    component_args.update(annotation_args(component, initial_state, annotation_record))

    # === PHASE 2: Call vue_func to get Vue's request ===
    vue_func = get_vue_component_function()

    message, tables = _render_message(
        key, component, component_args, data_payload, initial_state
    )
    kwargs = {"key": key, "message": message, **tables}
    if height is not None:
        kwargs["height"] = height
    _reserve_space(key, height)

    if _DEBUG_STATE_SYNC:
        _logger.warning(
            f"[Bridge:{component._cache_id}] Phase2: Calling vue_func to get request"
        )

    result = vue_func(**kwargs)
    run_views[key] = (state_manager._session_key, initial_state)
    if isinstance(result, dict):
        frame_height = result.get("frameHeight")
        if isinstance(frame_height, (int, float)) and frame_height > 0:
            st.session_state.setdefault(_FRAME_HEIGHTS_KEY, {})[key] = int(frame_height)

    # === PHASE 3: Apply what the view sent FIRST ===
    # (or: a selection made in Phase 1 still needs its rerun)
    state_changed = prefetch_changed_state
    # Reruns whatever the state: the view lacks data, or what other components
    # read changed in a way the state does not show
    must_rerun = False
    # Registered before the view sent anything, so its first value (a click) is
    # applied before the page renders, like any later one
    st.session_state.setdefault(_DEFERRED_COMPONENTS_KEY, {})[key] = (
        state_manager._session_key
    )
    seq, messages = _view_messages(result)
    handled = st.session_state.setdefault(_HANDLED_VALUES_KEY, {})
    if seq is not None and handled.get(key) != seq:
        # Streamlit returns the view's last value on every run: each is applied
        # once. The select messages may have been applied by defer_reruns().
        handled[key] = seq
        if _DEBUG_STATE_SYNC:
            _logger.warning(
                f"[Bridge:{component._cache_id}] Phase3: value {seq}: "
                f"{[m['type'] for m in messages]}"
            )
        if _apply_selects(key, state_manager, seq, messages):
            state_changed = True
        for message in messages:
            if message["type"] == "request":
                # The view lacks its data. It goes out with the next render,
                # which this run has passed: rerun, with every view's data
                st.session_state[_BATCH_RESEND_KEY] = True
                must_rerun = True
            elif message["type"] == "event":
                event = message["event"]
                if event.get("type") == ANNOTATION_EVENT:
                    # Annotation changes are numbered and were applied before
                    # anything rendered (save_pending_annotations). One that was
                    # not known then is applied now, and the view drawn again
                    # to be told it is kept
                    if dispatch_event(component, event, annotation_record):
                        must_rerun = True
                    continue
                # An action the view sent (e.g. a file the user chose)
                handled_events = st.session_state.setdefault(_HANDLED_EVENTS_KEY, {})
                if handled_events.get(key) != message["nonce"]:
                    handled_events[key] = message["nonce"]
                    if dispatch_event(component, event):
                        must_rerun = True
            elif message["type"] == "annotate":
                # Annotations other components read (e.g. a sequence view's
                # fragments): a change reruns only if someone reads them
                annotations = decode_annotations(message["annotations"])
                if _store_component_annotations(key, annotations):
                    must_rerun = True

    # === PHASE 4: Get UPDATED state and prepare data ===
    # Now state reflects Vue's request (e.g., new page number after click)
    state = state_manager.get_state_for_vue()

    # Check if component has required filters without values
    awaiting_filter = _awaiting_filter(component, state)

    # === Validate interactivity selections BEFORE preparing data ===
    # When filter changes, the current selection may no longer exist
    # in the filtered data. Clear it so auto-selection can kick in.
    if not awaiting_filter:
        if _validate_interactivity_selections(component, state_manager, state):
            state_changed = True
            # Refresh state after clearing invalid selections
            state = state_manager.get_state_for_vue()

    if not awaiting_filter:
        # Extract state keys that affect this component's data
        state_keys = set(component.get_state_dependencies())
        relevant_state = {k: state.get(k) for k in state_keys}

        # Build hashable version for cache key
        filter_state_hashable = _payload_cache_key(component, state, state_keys)

        if _DEBUG_HASH_TRACKING:
            _logger.warning(
                f"[CacheKey] {component._cache_id}: state_keys={list(state_keys)}"
            )
            for k in state_keys:
                if "page" in k.lower():
                    _logger.warning(
                        f"[CacheKey] {component._cache_id}: {k}={state.get(k)}"
                    )

        # Prepare data with UPDATED state (includes Vue's request)
        # This may also call set_selection() to override (e.g., sort resets page)
        vue_data, data_hash = _prepare_vue_data_cached(
            component, component_id, filter_state_hashable, relevant_state
        )

        # Apply auto-selection from first row (for tables with interactivity)
        # This ensures downstream components receive data when a filter changes
        if _apply_auto_selection(
            component, component_id, vue_data.pop("_auto_selection", {}), state_manager
        ):
            state_changed = True

        # Check if Python overrode state during _prepare_vue_data
        # (e.g., table.py sets page to last page after sort)
        final_state = state_manager.get_state_for_vue()
        if final_state != state:
            state_changed = True
            if _DEBUG_STATE_SYNC:
                _logger.warning(
                    f"[Bridge:{component._cache_id}] Phase4: Python overrode state"
                )
    else:
        vue_data = {}
        data_hash = "awaiting_filter"
        filter_state_hashable = ()

    _logger.info(
        f"[bridge] Phase4: {component._cache_id} prepared data, hash={data_hash[:8] if data_hash else 'None'}"
    )

    # === PHASE 5: Cache data for next render ===
    if vue_data:
        # Convert for caching (Arrow serialization requires pandas)
        converted_data = {}
        for data_key, value in vue_data.items():
            if data_key == "_hash":
                continue
            if isinstance(value, pl.LazyFrame):
                converted_data[data_key] = value.collect().to_pandas()
            elif isinstance(value, pl.DataFrame):
                converted_data[data_key] = value.to_pandas()
            else:
                converted_data[data_key] = value

        # Store in cache for next render (include annotation hash for validity check)
        cache[component_id] = (
            filter_state_hashable,
            converted_data,
            data_hash,
            current_ann_hash,
        )

        # If cache was invalid at Phase 1, we didn't send data to Vue (dataChanged=False).
        # Trigger a rerun so the newly cached data gets sent on the next render.
        # This handles cross-component filter changes where the affected component
        # needs to receive updated data (e.g., new total_rows/total_pages).
        if not cache_valid:
            must_rerun = True
            if _DEBUG_STATE_SYNC:
                _logger.warning(
                    f"[Bridge:{component._cache_id}] Phase5: Cache was invalid, "
                    f"triggering rerun to send newly cached data"
                )

        if _DEBUG_STATE_SYNC:
            # Log what we're caching for debugging
            pagination_key = next(
                (k for k, v in filter_state_hashable if "page" in k.lower()), None
            )
            if pagination_key:
                pagination_val = next(
                    (v for k, v in filter_state_hashable if k == pagination_key), None
                )
                _logger.warning(
                    f"[Bridge:{component._cache_id}] Phase5: Cached data with hash={data_hash[:8]}, "
                    f"filter_state includes {pagination_key}={pagination_val}"
                )

    # === PHASE 6: Rerun if a view drawn in this run is out of date ===
    # This will send the UPDATED data (now in cache) to Vue. A state change only
    # reruns when a view drawn so far did not see it; the views drawn after this
    # one see it in this run. A fragment's run reruns for any change, for the
    # views outside the fragment.
    if fragment_run:
        rerun = must_rerun or state_changed
    else:
        rerun = must_rerun or _stale_views(run_views)
    if rerun:
        if _DEBUG_STATE_SYNC:
            _logger.warning(
                f"[Bridge:{component._cache_id}] Phase6: RERUN triggered, "
                f"next render will have cache HIT"
            )
        pending = _deferred_rerun.get()
        if pending is not None:
            pending[0] = True
        else:
            _rerun()
    elif _DEBUG_STATE_SYNC:
        _logger.warning(
            f"[Bridge:{component._cache_id}] Phase6: No rerun needed, state_changed=False"
        )

    return result
