"""Table component using Tabulator.js."""

import logging
import re
from collections.abc import Callable
from typing import Any

import polars as pl

from ..core.base import BaseComponent
from ..core.excel_export import (
    EXCEL_MAX_ROWS,
    about_rows,
    excel_available,
    flatten_nested,
    xlsx_payload,
)
from ..core.filter_presets import normalize_filter_presets, preset_expression
from ..core.multi_select import (
    combine,
    filter_selection,
    normalize_multi_select,
    selection_values,
)
from ..core.registry import register_component
from ..preprocessing.filtering import compute_dataframe_hash

# A spreadsheet reads a cell starting with one of these as a formula, so a value
# like ``=HYPERLINK(...)`` in exported text would run when the CSV is opened.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(df: pl.DataFrame) -> pl.DataFrame:
    """
    Neutralise spreadsheet formulas in the text columns of ``df`` (CSV injection).

    Text that starts with ``= + - @``, a tab or a carriage return gets a leading
    single quote, which spreadsheets show as text and do not evaluate (the OWASP
    recommendation). Numeric columns are left alone, so negative numbers stay
    numbers.
    """
    pattern = "^[" + re.escape("".join(FORMULA_PREFIXES)) + "]"
    text_columns = [
        name
        for name, dtype in df.schema.items()
        if dtype in (pl.Utf8, pl.Categorical) or isinstance(dtype, pl.Enum)
    ]
    if not text_columns:
        return df
    return df.with_columns(
        pl.when(pl.col(name).cast(pl.Utf8).str.contains(pattern))
        .then(pl.lit("'") + pl.col(name).cast(pl.Utf8))
        .otherwise(pl.col(name).cast(pl.Utf8))
        .alias(name)
        for name in text_columns
    )


logger = logging.getLogger(__name__)

# Numeric data types for dtype checking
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

# Table options sent to Vue under their own (camelCase) names, so they are kept
# out of the extra options passed through as they are
_VUE_OPTION_KEYS = (
    "toggle_filters",
    "range_filters",
    "on_select",
    "reclick",
    "default_row_selects",
    "scroll_position",
    "column_menu",
    "reset_sort",
    "reset_sort_on",
    "search",
    "search_placeholder",
    "numeric_filters",
    "filter_presets",
    "fill_height",
    "fill_row",
    "row_overview",
    "multi_select",
)


def _normalize_row_bars(
    row_bars: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Check ``row_bars`` and give every group a colour per column."""
    groups: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in row_bars or []:
        if not isinstance(entry, dict):
            raise ValueError(f"row_bars entries must be dicts, not {entry!r}")
        fields = entry.get("fields")
        if (
            not isinstance(fields, (list, tuple))
            or not fields
            or not all(isinstance(f, str) and f for f in fields)
        ):
            raise ValueError(
                f"row_bars: 'fields' must be a non-empty list of column names, not {fields!r}"
            )
        fields = list(dict.fromkeys(fields))
        twice = seen.intersection(fields)
        if twice:
            raise ValueError(
                f"row_bars: {sorted(twice)} belong to more than one group"
            )
        seen.update(fields)
        colors = entry.get("colors")
        if colors is None:
            by_field: dict[str, str] = {}
        elif isinstance(colors, str):
            by_field = {f: colors for f in fields}
        elif isinstance(colors, dict):
            unknown = set(colors) - set(fields)
            if unknown:
                raise ValueError(
                    f"row_bars: colours given for columns outside the group: {sorted(unknown)}"
                )
            by_field = {str(k): str(v) for k, v in colors.items()}
        else:
            raise ValueError(
                f"row_bars: 'colors' must be a colour or a dict of colours, not {colors!r}"
            )
        faint = list(entry.get("faint") or [])
        outside = set(faint) - set(fields)
        if outside:
            raise ValueError(
                f"row_bars: faint columns outside the group: {sorted(outside)}"
            )
        group: dict[str, Any] = {"fields": fields}
        if by_field:
            group["colors"] = by_field
        if faint:
            group["faint"] = faint
        if entry.get("values", True) is False:
            group["values"] = False
        groups.append(group)
    return groups


# Session state key for tracking last rendered selection per table component
_LAST_SELECTION_KEY = "_svc_table_last_selection"
# Session state key for tracking last sort/filter state per table component
_LAST_SORT_FILTER_KEY = "_svc_table_last_sort_filter"
# Session state key for where the selected row was shown, per table component
_LAST_ANCHOR_KEY = "_svc_table_last_anchor"
# The row each table selected by itself on first load (default_row): it does
# not hold the view, a row the user picks does
_AUTO_SELECTION_KEY = "_svc_table_auto_selection"
_USED_VIEW_KEY = "_svc_table_used_view"
# Per table, the first row shown at the last render: a row clicked there is
# selected without the rows around it moving


@register_component("table")
class Table(BaseComponent):
    """
    Interactive table component using Tabulator.js.

    Features:
    - Column definitions with formatters, sorters, tooltips
    - Row selection with cross-component linking
    - Filtering dialog (categorical, numeric, text)
    - Go-to functionality for navigation by field value
    - CSV download
    - Automatic column type detection

    Tables can have separate `filters` and `interactivity` mappings:
    - `filters`: Which selections filter this table's data
    - `interactivity`: What selection is set when a row is clicked

    Example:
        # Master table - shows all data, clicking sets 'spectrum' selection
        master_table = Table(
            cache_id="spectra_table",
            data=spectra_df,
            interactivity={'spectrum': 'scan_id'},
        )

        # Detail table - filters by 'spectrum', clicking sets 'peak' selection
        detail_table = Table(
            cache_id="peaks_table",
            data=peaks_df,
            filters={'spectrum': 'scan_id'},
            interactivity={'peak': 'mass'},
        )
    """

    _component_type: str = "table"

    def __init__(
        self,
        cache_id: str,
        data: pl.LazyFrame | None = None,
        data_path: str | None = None,
        filters: dict[str, str] | None = None,
        filter_defaults: dict[str, Any] | None = None,
        interactivity: dict[str, str] | None = None,
        cache_path: str = ".",
        regenerate_cache: bool = False,
        column_definitions: list[dict[str, Any]] | None = None,
        title: str | None = None,
        index_field: str = "id",
        go_to_fields: list[str] | None = None,
        layout: str = "fitDataFill",
        default_row: int = 0,
        initial_sort: list[dict[str, Any]] | None = None,
        pagination: bool = True,
        page_size: int = 100,
        pagination_identifier: str | None = None,
        toggle_filters: list[dict[str, Any]] | None = None,
        range_filters: dict[str, list[str]] | None = None,
        on_select: dict[str, Any] | None = None,
        reclick: str = "keep",
        default_row_selects: bool = True,
        scroll_position: str = "center",
        hidden_columns: list[str] | None = None,
        column_menu: bool = True,
        reset_sort: bool = False,
        reset_sort_on: list[str] | None = None,
        fill_height: bool = False,
        fill_row: bool = True,
        row_overview: bool | str = False,
        multi_select: dict[str, str] | None = None,
        multi_select_shown: bool = False,
        search: bool | list[str] = False,
        search_placeholder: str | None = None,
        numeric_filters: dict[str, dict[str, Any]] | None = None,
        filter_presets: list[dict[str, Any]] | None = None,
        keyboard_navigation: bool = True,
        copy_row: bool = True,
        collapse_columns: bool = True,
        level: int | None = None,
        level_identifier: str = "table_level",
        export_info: dict[str, Any] | None = None,
        row_bars: list[dict[str, Any]] | None = None,
        **kwargs,
    ):
        """
        Initialize the Table component.

        Args:
            cache_id: Unique identifier for this component's cache (MANDATORY).
                Creates a folder {cache_path}/{cache_id}/ for cached data.
            data: Polars LazyFrame with table data. Optional if cache exists.
            data_path: Path to parquet file (preferred for large datasets).
            filters: Mapping of identifier names to column names for filtering.
                Example: {'spectrum': 'scan_id'}
                When 'spectrum' selection exists, table shows only rows where
                scan_id equals the selected value.
            filter_defaults: Default values for filters when state is None.
                Example: {'identification': -1}
                When 'identification' selection is None, filter uses -1 instead.
            interactivity: Mapping of identifier names to column names for clicks.
                Example: {'peak': 'mass'}
                When a row is clicked, sets 'peak' selection to that row's mass.
            cache_path: Base path for cache storage. Default "." (current dir).
            regenerate_cache: If True, regenerate cache even if valid cache exists.
            column_definitions: List of Tabulator column definition dicts.
                Each dict can contain:
                - field: Column field name (required)
                - title: Display title (defaults to field name)
                - sorter: 'number', 'string', 'alphanum', 'boolean', 'date', etc.
                - formatter: 'money', 'progress', 'star', 'tickCross', etc.
                - formatterParams: Dict of formatter parameters
                - headerTooltip: True or tooltip string
                - hozAlign: 'left', 'center', 'right'
                - width: Column width (number or string like '100px')
                If None, auto-generates from data schema.
            title: Table title displayed above the table
            index_field: Field used as row index for selection (default: 'id')
            go_to_fields: List of field names for "Go to" navigation feature
            layout: Tabulator layout mode ('fitData', 'fitDataFill', 'fitColumns', etc.)
            default_row: Default row to select on load (-1 for none)
            initial_sort: List of sort configurations like [{'column': 'field', 'dir': 'asc'}]
            pagination: Enable pagination for large tables (default: True).
                When enabled, uses server-side pagination where only the current
                page of data is sent to the frontend, dramatically reducing browser
                memory usage for large datasets. Without it every row is sent,
                and the browser sorts, filters and exports them itself.
            page_size: Number of rows per page when pagination is enabled (default: 100)
            pagination_identifier: State key for storing pagination state (page, sort,
                filters). Default: "{cache_id}_page". Used by StateManager to track
                pagination state across reruns.
            toggle_filters: Checkboxes shown in the title row, each restricting the
                table to rows where a boolean column is true. Each entry is a dict:
                - label: Checkbox label
                - column: Boolean column the checkbox filters on
                - default: Initial state (default: True)
                - group_column: Optional column. When ticking the box hides the
                  selected row, the selection moves to the first remaining row
                  sharing its value in this column (e.g. the best hit of the
                  same spectrum) instead of to the first row of the table.
                - color: Optional checkbox colour (default: the theme's primary)
                Example: [{'label': 'Best per spectrum', 'column': 'is_best',
                'group_column': 'scan'}]
            range_filters: Mapping of identifier names to [start_column, end_column]
                pairs. While the identifier has a selection, only rows with
                start_column <= value <= end_column are shown; without one the
                table is not restricted. Example: {'residue': ['start', 'end']}
            on_select: Selections to set whenever the user clicks a row, in addition
                to those in ``interactivity``. A value of None clears the
                identifier. Example: {'peak': None} clears a dependent selection.
                Not applied to the automatic default-row selection.
            reclick: What clicking the highlighted row again does: "keep" (the
                default) keeps it selected and highlighted, "unhighlight" only
                removes the highlight (the selection stays until another row is
                clicked), "deselect" clears the ``interactivity`` selections. With
                "deselect" the default row is not selected again until the
                table's filter values change.
            default_row_selects: If False, the default row is only highlighted
                while nothing is selected, and no selection is set for it.
            scroll_position: Where a row selected from elsewhere is scrolled to:
                "center" (the default), "top", "bottom" or "nearest". Other than
                "center", a clicked row that is cut off is scrolled there too.
            hidden_columns: Fields of ``column_definitions`` to hide until the
                viewer turns them on in the column menu. Use it for optional
                columns that most viewers do not need. A column definition with
                ``"visible": False`` is treated the same way. The viewer's
                choice is kept in their browser, per table.
            column_menu: Show the toolbar button that lists the columns to show
                or hide.
            reset_sort: Without pagination, sort new rows (e.g. after a filter
                value changed) by ``initial_sort`` again instead of keeping the
                viewer's sort.
            reset_sort_on: Identifiers whose selection, when it changes, sorts
                the rows by ``initial_sort`` again, whether or not the rows
                change (e.g. a table of the tags of the selected protein).
            row_overview: Add a button to each row that opens the whole row
                as an overview: every column of ``column_definitions``, the
                hidden ones included, as title and value. Lets a table show a
                few essential columns and keep the rest one click away. True
                titles the overview "Row details"; a string is the title
                itself, with ``{field}`` replaced by that column's value in
                the row, e.g. ``"{accession}, scan {scan}"``.
            fill_height: Without pagination, keep the table at the height it is
                rendered with instead of shrinking it to its rows, so tables
                rendered side by side with one height line up.
            fill_row: In a row of ``st.columns``, grow the table so its column
                ends where the tallest column of the row ends, instead of
                leaving empty space below it (default). The table never gets
                shorter than its own height; columns stacked on a narrow
                screen are not filled. False keeps the table at its own height.
            multi_select: Mapping of identifier names to column names for
                selecting several rows at once with a check box column (Shift
                selects a range; the header box selects or unselects every row
                passing the table's filters, on all pages). The identifier holds
                the sorted distinct values of the column over the checked rows,
                or None. Independent of the clicked row (``interactivity``).
            multi_select_shown: Show the check box column of ``multi_select``
                from the start, for a table whose purpose is ticking rows (a
                list of files to pick). False (the default) keeps it behind
                the toolbar's toggle. Display-only.
            search: Show a search box in the toolbar. True searches the text
                columns of ``column_definitions``; a list of column names
                searches those columns instead (they need not be shown, e.g. a
                sequence in a second notation). The rows kept contain every
                word of the search in one of the columns, ignoring case; the
                words are matched literally, not as patterns. The search runs
                on the server, over every row, not just the current page.
            search_placeholder: Placeholder text of the search box.
            numeric_filters: Numeric columns offered in the filter dialog as a
                one-sided threshold that is quick to set, keyed by column. Each
                value is a dict:
                - op: "<=" (keep rows at or below the value) or ">=" (at or
                  above). The viewer can still switch to the other side or to
                  a range.
                - suggestions: Optional values offered as one-click choices,
                  each a number or {"value": number, "label": str}.
                - default: Optional threshold applied until the viewer changes
                  the table's filters.
                Example: {'q_value': {'op': '<=', 'suggestions': [0.01, 0.001]},
                'peptides': {'op': '>=', 'suggestions': [2, 3], 'default': 2}}
            filter_presets: Ready-made filters listed at the top of the filter
                dialog, each switched on and off with a check box and counted
                in the filter badge while on. A preset that is on keeps only
                the rows matching all of its conditions; the filtering runs on
                the server, over every row. Each entry is a dict:
                - label: Check box label
                - filters: Conditions, each {"column", "op", "value"} with op
                  one of "==", "!=", "<=", ">=", "<", ">", "in", "not in".
                  A single condition can be given as "column", "op" and
                  "value" on the preset itself.
                - help: Optional text shown below the check box
                - default: Initial state (default: False)
                - id: Optional key of its state (default: the label)
                Example: [{'label': 'Hide decoys', 'column': 'is_decoy',
                'op': '!=', 'value': True, 'default': True},
                {'label': 'Confident PSMs', 'filters': [{'column': 'q_value',
                'op': '<=', 'value': 0.01}, {'column': 'charge', 'op': '>=',
                'value': 2}]}]
            collapse_columns: Fold the columns that do not fit the width into
                a row overview (default). False keeps every column and scrolls
                the table sideways instead, which suits a narrow table whose
                columns all matter. It does not affect the cache.
            keyboard_navigation: Step through the rows with the keyboard while
                the table has focus (after a row was clicked, or tabbed to):
                Up and Down select the previous and next row, Page Up and Page
                Down move by the rows in view, Home and End go to the first and
                last row, across pages. Each row reached is highlighted at once
                and selected as if clicked once no further key has been pressed
                for 200 ms, so holding a key down does not rerun the app for
                every row it passes. False leaves the keys to the browser.
                Display-only, so not part of the cache configuration.
            level: Where the table sits in a chain of tables that narrow each
                other, such as proteins (0), their peptides (1) and those
                peptides' spectra (2). With a level, Enter or a double click on
                a row selects it and moves the keyboard to the table one level
                down, and Backspace moves it to the table one level up. The move
                is written to ``level_identifier`` as ``{"go": "down" or "up",
                "to": <level>, "from": <level>, "nonce": <ms>}``; a table with
                that level in the same state takes the keyboard, so an app with
                the levels on different views reads it to show the table it
                goes to. None (the default) leaves Enter and Backspace alone.
                Display-only, so not part of the cache configuration.
            level_identifier: The state key the tables of one chain share for
                these moves.
            copy_row: Ctrl+C (Cmd+C) while the table has focus copies the
                selected row: the shown columns' titles and the row's values
                as two tab-separated lines, which paste into a spreadsheet as
                a header and a row. Text selected in the table is copied as
                usual. False leaves the keys to the browser. Display-only.
            export_info: What the Excel download's "About" sheet says besides
                the table, its sort, filters and search: ``{"Run": "Run 3",
                "Search": "10 ppm, Trypsin/P"}``, one row per item, in this
                order. The download menu offers Excel (.xlsx) next to CSV when
                ``xlsxwriter`` is installed and the table is paginated on the
                server. Not part of the cache configuration.
            row_bars: Groups of numeric columns, such as the abundance of
                each sample or the intensity of each reporter channel, whose
                cells are drawn as vertical bars. All bars of a group in one
                row start from the same baseline and are scaled to the
                largest value of the group in that row, so a row's values can
                be compared at a glance. A value that is missing or not above
                zero gets no bar. The exact value is in the cell's tooltip;
                sorting, filters and downloads use the values as they are.
                Each entry is a dict:
                - fields: The columns of the group
                - colors: Optional bar colour, one CSS colour for every
                  column or a dict of colours by column (default: the
                  theme's primary colour)
                - faint: Optional columns drawn faint, e.g. a reference
                  channel
                - values: Show the number beside the bar (default True).
                  False draws the bar alone, in a narrow column.
                Example: [{'fields': ['ctrl_1', 'ctrl_2', 'drug_1'],
                'colors': {'ctrl_1': '#1f77b4', 'ctrl_2': '#1f77b4',
                'drug_1': '#d62728'}, 'values': False}]
                Display-only, so not part of the cache configuration.
            **kwargs: Additional configuration options
        """
        self._column_definitions = column_definitions
        self._title = title
        self._index_field = index_field
        self._go_to_fields = go_to_fields
        self._layout = layout
        self._default_row = default_row
        self._initial_sort = initial_sort
        self._pagination = pagination
        self._page_size = page_size
        # Display-only, so not part of the cache config
        self._hidden_columns = list(hidden_columns or [])
        self._column_menu = bool(column_menu)
        self._keyboard_navigation = bool(keyboard_navigation)
        self._copy_row = bool(copy_row)
        self._multi_select_shown = bool(multi_select_shown)
        self._collapse_columns = bool(collapse_columns)
        if level is not None and (
            isinstance(level, bool) or not isinstance(level, int) or level < 0
        ):
            raise ValueError(
                f"level must be a whole number of 0 or more, not {level!r}"
            )
        self._level = level
        self._level_identifier = str(level_identifier)
        self._export_info = dict(export_info or {})
        self._row_bars = _normalize_row_bars(row_bars)
        self._reset_sort = bool(reset_sort)
        self._reset_sort_on = list(reset_sort_on or [])
        self._fill_height = bool(fill_height)
        self._fill_row = bool(fill_row)
        self._row_overview = (
            row_overview
            if isinstance(row_overview, str) and row_overview
            else bool(row_overview)
        )
        # Buttons per row (on_row_action): set per render, never cached
        self._row_actions: dict[str, dict[str, Any]] = {}
        # Default pagination identifier based on cache_id
        self._pagination_identifier = pagination_identifier or f"{cache_id}_page"
        self._toggle_filters = self._normalize_toggle_filters(toggle_filters)
        if isinstance(search, (list, tuple)):
            self._search: bool | list[str] = [str(c) for c in search]
        else:
            self._search = bool(search)
        self._search_placeholder = search_placeholder
        self._numeric_filters = self._normalize_numeric_filters(numeric_filters)
        self._filter_presets = normalize_filter_presets(filter_presets)
        self._range_filters = {k: list(v) for k, v in (range_filters or {}).items()}
        self._on_select = dict(on_select) if on_select else {}
        if reclick not in ("keep", "unhighlight", "deselect"):
            raise ValueError(
                f"reclick must be 'keep', 'unhighlight' or 'deselect', not {reclick!r}"
            )
        self._reclick = reclick
        self._default_row_selects = bool(default_row_selects)
        if scroll_position not in ("center", "top", "bottom", "nearest"):
            raise ValueError(
                "scroll_position must be 'center', 'top', 'bottom' or 'nearest', "
                f"not {scroll_position!r}"
            )
        self._scroll_position = scroll_position
        self._multi_select = normalize_multi_select(multi_select)

        super().__init__(
            cache_id=cache_id,
            data=data,
            data_path=data_path,
            filters=filters,
            filter_defaults=filter_defaults,
            interactivity=interactivity,
            cache_path=cache_path,
            regenerate_cache=regenerate_cache,
            # Pass component-specific params for subprocess recreation
            column_definitions=column_definitions,
            title=title,
            index_field=index_field,
            go_to_fields=go_to_fields,
            layout=layout,
            default_row=default_row,
            initial_sort=initial_sort,
            pagination=pagination,
            page_size=page_size,
            pagination_identifier=self._pagination_identifier,
            toggle_filters=toggle_filters,
            range_filters=range_filters,
            on_select=on_select,
            reclick=reclick,
            default_row_selects=default_row_selects,
            scroll_position=scroll_position,
            column_menu=column_menu,
            reset_sort=reset_sort,
            reset_sort_on=reset_sort_on,
            fill_height=fill_height,
            fill_row=fill_row,
            row_overview=row_overview,
            multi_select=multi_select,
            search=search,
            search_placeholder=search_placeholder,
            numeric_filters=numeric_filters,
            filter_presets=filter_presets,
            **kwargs,
        )
        self._config.pop("multi_select", None)

    @staticmethod
    def _normalize_toggle_filters(
        toggle_filters: list[dict[str, Any]] | None,
    ) -> list[dict[str, Any]]:
        """Validate toggle filter entries and fill in their defaults."""
        normalized = []
        for entry in toggle_filters or []:
            if "column" not in entry:
                raise ValueError(f"toggle_filters entry needs a 'column': {entry}")
            normalized.append(
                {
                    "label": entry.get("label", entry["column"]),
                    "column": entry["column"],
                    "default": bool(entry.get("default", True)),
                    "group_column": entry.get("group_column"),
                    **({"color": entry["color"]} if entry.get("color") else {}),
                }
            )
        return normalized

    @staticmethod
    def _normalize_numeric_filters(
        numeric_filters: dict[str, dict[str, Any]] | None,
    ) -> dict[str, dict[str, Any]]:
        """Validate numeric filter entries and fill in their defaults."""
        normalized: dict[str, dict[str, Any]] = {}
        for column, entry in (numeric_filters or {}).items():
            entry = dict(entry or {})
            op = entry.get("op", "<=")
            if op not in ("<=", ">="):
                raise ValueError(
                    f"numeric_filters[{column!r}]['op'] must be '<=' or '>=', not {op!r}"
                )
            suggestions = []
            for item in entry.get("suggestions") or []:
                if isinstance(item, dict):
                    if "value" not in item:
                        raise ValueError(
                            f"numeric_filters[{column!r}] suggestion needs a 'value': {item}"
                        )
                    value = float(item["value"])
                    label = str(item.get("label") or "")
                else:
                    value, label = float(item), ""
                suggestions.append(
                    {"value": value, **({"label": label} if label else {})}
                )
            default = entry.get("default")
            normalized[str(column)] = {
                "op": op,
                "suggestions": suggestions,
                **({"default": float(default)} if default is not None else {}),
            }
        return normalized

    def _get_cache_config(self) -> dict[str, Any]:
        """
        Get configuration that affects cache validity.

        Returns:
            Dict of config values that affect preprocessing
        """
        return {
            "column_definitions": self._column_definitions,
            "index_field": self._index_field,
            "title": self._title,
            "go_to_fields": self._go_to_fields,
            "layout": self._layout,
            "default_row": self._default_row,
            "initial_sort": self._initial_sort,
            "pagination": self._pagination,
            "page_size": self._page_size,
            "pagination_identifier": self._pagination_identifier,
            # Only present when used, so tables that do not use them keep the
            # configuration hash (and with it the cache) they had before.
            **(
                {"toggle_filters": self._toggle_filters} if self._toggle_filters else {}
            ),
            **({"range_filters": self._range_filters} if self._range_filters else {}),
            **({"on_select": self._on_select} if self._on_select else {}),
            **({"reclick": self._reclick} if self._reclick != "keep" else {}),
            **({"default_row_selects": False} if not self._default_row_selects else {}),
            **(
                {"scroll_position": self._scroll_position}
                if self._scroll_position != "center"
                else {}
            ),
            **({"column_menu": False} if not self._column_menu else {}),
            **({"reset_sort": True} if self._reset_sort else {}),
            **({"reset_sort_on": self._reset_sort_on} if self._reset_sort_on else {}),
            **({"fill_height": True} if self._fill_height else {}),
            **({"fill_row": False} if not self._fill_row else {}),
            **({"row_overview": self._row_overview} if self._row_overview else {}),
            **({"multi_select": self._multi_select} if self._multi_select else {}),
            **({"search": self._search} if self._search else {}),
            **(
                {"search_placeholder": self._search_placeholder}
                if self._search_placeholder
                else {}
            ),
            **(
                {"numeric_filters": self._numeric_filters}
                if self._numeric_filters
                else {}
            ),
            **(
                {"filter_presets": self._filter_presets} if self._filter_presets else {}
            ),
        }

    def _restore_cache_config(self, config: dict[str, Any]) -> None:
        """Restore component-specific configuration from cached config."""
        self._column_definitions = config.get("column_definitions")
        self._index_field = config.get("index_field", "id")
        self._title = config.get("title")
        self._go_to_fields = config.get("go_to_fields")
        self._layout = config.get("layout", "fitDataFill")
        self._default_row = config.get("default_row", 0)
        self._initial_sort = config.get("initial_sort")
        self._pagination = config.get("pagination", True)
        self._page_size = config.get("page_size", 100)
        self._pagination_identifier = config.get(
            "pagination_identifier", f"{self._cache_id}_page"
        )
        self._toggle_filters = config.get("toggle_filters", [])
        self._range_filters = config.get("range_filters", {})
        self._on_select = config.get("on_select", {})
        self._reclick = config.get("reclick", "keep")
        self._default_row_selects = config.get("default_row_selects", True)
        self._scroll_position = config.get("scroll_position", "center")
        self._column_menu = config.get("column_menu", True)
        self._reset_sort = config.get("reset_sort", False)
        self._reset_sort_on = config.get("reset_sort_on") or []
        self._search = config.get("search", False)
        self._search_placeholder = config.get("search_placeholder")
        self._numeric_filters = config.get("numeric_filters") or {}
        self._filter_presets = config.get("filter_presets") or []
        self._fill_height = config.get("fill_height", False)
        self._fill_row = config.get("fill_row", True)
        self._row_overview = config.get("row_overview", False)
        self._multi_select = dict(config.get("multi_select") or {})
        # These are passed on to Vue explicitly; keep them out of the extra options
        for key in _VUE_OPTION_KEYS:
            self._config.pop(key, None)

    def get_state_dependencies(self) -> list[str]:
        """
        Return list of state keys that affect this component's data.

        Tables depend on:
        - filters (for data filtering)
        - pagination state (for page, sort, and column filters)
        - interactivity identifiers (for page navigation to selected row)

        Returns:
            List of state identifier keys
        """
        deps = list(self._filters.keys()) if self._filters else []
        deps.extend(k for k in self._range_filters if k not in deps)
        deps.append(self._pagination_identifier)
        # Include interactivity identifiers for page navigation
        if self._interactivity:
            deps.extend(self._interactivity.keys())
        return deps

    def auto_selection_scope(self, state: dict[str, Any]) -> tuple | None:
        """
        What the default row is selected for: the table and its filter values.

        Only with reclick="deselect" (else None, and the default row is selected
        whenever nothing is). A row the user deselected is then not selected again
        until the scope changes, e.g. the table is filtered to another spectrum.
        """
        if self._reclick != "deselect":
            return None
        identifiers = [*self._filters, *self._range_filters]
        return (self._cache_id, *(repr(state.get(i)) for i in identifiers))

    def get_initial_selection(self, state: dict[str, Any]) -> dict[str, Any] | None:
        """
        Compute the initial selection for this table WITHOUT triggering Vue updates.

        Only returns a value on INITIAL LOAD when:
        - Table has interactivity configured
        - default_row >= 0 (not disabled)
        - No selection already exists for any interactivity identifier
        - Not awaiting a required filter value
        - No pagination state exists yet (truly initial load, not page navigation)

        This is safe because:
        - We compute from the same data _prepare_vue_data() returns
        - Initial load always shows page 1 with default sort
        - No user-applied column filters exist yet

        Args:
            state: Current selection state from StateManager

        Returns:
            Dict mapping identifier names to their initial values,
            or None if no initial selection should be set.
        """
        # Skip if no interactivity or default_row disabled
        if (
            not self._interactivity
            or self._default_row < 0
            or not self._default_row_selects
        ):
            return None

        # Skip if selection already exists for ANY interactivity identifier
        for identifier in self._interactivity.keys():
            if state.get(identifier) is not None:
                return None

        # Skip if NOT initial load (pagination state exists = user already interacted)
        # This ensures we only pre-compute for the true first render
        pagination_state = state.get(self._pagination_identifier)
        if pagination_state is not None:
            return None

        # Skip if awaiting required filter (no data to select from)
        for identifier in self._filters.keys():
            filter_value = state.get(identifier)
            has_default = self._filter_defaults and identifier in self._filter_defaults
            if filter_value is None and not has_default:
                return None

        # Get first page data and extract default row values
        try:
            vue_data = self._prepare_vue_data(state)
            if not self._pagination:
                # tableData holds the rows unsorted; the browser sorts them
                return vue_data.get("_auto_selection") or None
            table_data = vue_data.get("tableData")
            if table_data is None or len(table_data) == 0:
                return None

            # Clamp to available rows
            default_idx = min(self._default_row, len(table_data) - 1)
            if default_idx < 0:
                return None

            result = {}
            for identifier, column in self._interactivity.items():
                if column in table_data.columns:
                    value = table_data[column].iloc[default_idx]
                    # Convert numpy types to Python types for JSON serialization
                    if hasattr(value, "item"):
                        value = value.item()
                    result[identifier] = value

            if result:
                self._remember_auto_selection(result)
            return result if result else None

        except Exception:
            # If anything fails, let Vue handle it normally
            return None

    def _preprocess(self) -> None:
        """
        Preprocess table data.

        Sorts by filter columns for efficient predicate pushdown, then
        collects the LazyFrame and generates column definitions if needed.
        Also computes column metadata for server-side filtering in filter dialogs.
        Data is cached by base class for fast subsequent loads.
        """
        data = self._raw_data

        # Sort by filter columns for efficient predicate pushdown.
        # This clusters identical filter values together, enabling Polars
        # to skip row groups that don't contain the target value when
        # filtering by selection state. Stable, so the rows of one filter value
        # keep their order (sorting them again keeps that order on ties).
        if self._filters:
            sort_columns = list(self._filters.values())
            data = data.sort(sort_columns, maintain_order=True)

        # Collect schema for auto-generating column definitions if needed
        schema = data.collect_schema()

        if self._column_definitions is None:
            # Auto-generate column definitions from schema
            self._column_definitions = []
            for name, dtype in zip(schema.names(), schema.dtypes(), strict=True):
                col_def: dict[str, Any] = {
                    "field": name,
                    "title": name.replace("_", " ").title(),
                    "headerTooltip": True,
                }
                # Set sorter based on data type
                if dtype in (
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
                ):
                    col_def["sorter"] = "number"
                    col_def["hozAlign"] = "right"
                elif dtype == pl.Boolean:
                    col_def["sorter"] = "boolean"
                elif dtype in (pl.Date, pl.Datetime, pl.Time):
                    col_def["sorter"] = "date"
                else:
                    col_def["sorter"] = "string"

                self._column_definitions.append(col_def)

        # Store column definitions in preprocessed data for serialization
        self._preprocessed_data["column_definitions"] = self._column_definitions

        # Compute column metadata for server-side filter dialogs
        # This is computed once at preprocessing time and cached
        column_metadata: dict[str, dict[str, Any]] = {}
        for name, dtype in zip(schema.names(), schema.dtypes(), strict=True):
            meta: dict[str, Any] = {}

            if dtype in (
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
            ):
                # Numeric column - compute min/max and unique count
                stats = data.select(
                    [
                        pl.col(name).min().alias("min"),
                        pl.col(name).max().alias("max"),
                        pl.col(name).n_unique().alias("n_unique"),
                    ]
                ).collect()
                min_val = stats["min"][0]
                max_val = stats["max"][0]
                n_unique = stats["n_unique"][0]

                # If few unique values, treat as categorical
                if n_unique is not None and n_unique <= 10:
                    meta["type"] = "categorical"
                    unique_vals = (
                        data.select(pl.col(name))
                        .unique()
                        .sort(name)
                        .collect()
                        .to_series()
                        .to_list()
                    )
                    meta["unique_values"] = [v for v in unique_vals if v is not None][
                        :100
                    ]
                    # For a threshold on it (numeric_filters)
                    if min_val is not None:
                        meta["min"] = float(min_val)
                    if max_val is not None:
                        meta["max"] = float(max_val)
                else:
                    meta["type"] = "numeric"
                    if min_val is not None:
                        meta["min"] = float(min_val)
                    if max_val is not None:
                        meta["max"] = float(max_val)
            elif dtype == pl.Utf8:
                # String column - check unique count
                n_unique = data.select(pl.col(name).n_unique()).collect().item()
                if n_unique is not None and n_unique <= 50:
                    meta["type"] = "categorical"
                    unique_vals = (
                        data.select(pl.col(name))
                        .unique()
                        .sort(name, nulls_last=True)
                        .collect()
                        .to_series()
                        .to_list()
                    )
                    meta["unique_values"] = [
                        v for v in unique_vals if v is not None and v != ""
                    ][:100]
                else:
                    meta["type"] = "text"
            elif dtype == pl.Boolean:
                meta["type"] = "categorical"
                meta["unique_values"] = [True, False]
            else:
                meta["type"] = "text"

            column_metadata[name] = meta

        self._preprocessed_data["column_metadata"] = column_metadata

        # Auto-detect go-to fields if not explicitly provided
        if self._go_to_fields is None:
            self._go_to_fields = self._auto_detect_go_to_fields(data)
        elif self._go_to_fields == []:
            # Explicitly disabled - keep empty list
            pass
        # else: use user-provided list as-is

        # Store LazyFrame for streaming to disk (filter happens at render time)
        # Base class will use sink_parquet() to stream without full materialization
        self._preprocessed_data["data"] = data  # Keep lazy

    def _auto_detect_go_to_fields(self, data: pl.LazyFrame) -> list[str]:
        """
        Auto-detect columns suitable for go-to navigation.

        Criteria:
        - Integer or String (Utf8) type only (excludes Float)
        - 100% unique values (no duplicates)
        - Samples first 10,000 rows for performance

        Args:
            data: LazyFrame to analyze for unique columns

        Returns:
            List of column names in original schema order
        """
        schema = data.collect_schema()
        sample = data.head(10000)

        candidates = []
        for col_name in schema.names():
            dtype = schema[col_name]

            # Only Integer and String types (exclude Float)
            if dtype not in (
                pl.Int8,
                pl.Int16,
                pl.Int32,
                pl.Int64,
                pl.UInt8,
                pl.UInt16,
                pl.UInt32,
                pl.UInt64,
                pl.Utf8,
            ):
                continue

            # Check 100% uniqueness in sample
            stats = sample.select(
                [
                    pl.col(col_name).len().alias("count"),
                    pl.col(col_name).n_unique().alias("n_unique"),
                ]
            ).collect()

            count = stats["count"][0]
            n_unique = stats["n_unique"][0]

            # Must be 100% unique (count == n_unique)
            if count > 0 and count == n_unique:
                candidates.append(col_name)

        return candidates

    def _get_columns_to_select(self) -> list[str] | None:
        """Get list of columns needed for this table."""
        if not self._column_definitions:
            return None

        # Once per field: a field may be shown in more than one column
        columns_to_select = list(
            dict.fromkeys(
                col_def["field"]
                for col_def in self._column_definitions
                if "field" in col_def
            )
        )
        # Always include index field for row identification
        if self._index_field and self._index_field not in columns_to_select:
            columns_to_select.append(self._index_field)
        # Include columns needed for interactivity
        if self._interactivity:
            for col in self._interactivity.values():
                if col not in columns_to_select:
                    columns_to_select.append(col)
        for col in self._multi_select.values():
            if col not in columns_to_select:
                columns_to_select.append(col)
        # Include columns needed for filtering
        if self._filters:
            for col in self._filters.values():
                if col not in columns_to_select:
                    columns_to_select.append(col)

        return columns_to_select if columns_to_select else None

    def _get_vue_component_name(self) -> str:
        """Return the Vue component name."""
        return "TabulatorTable"

    def _get_data_key(self) -> str:
        """Return the key used to send primary data to Vue."""
        return "tableData"

    def _prepare_vue_data(self, state: dict[str, Any]) -> dict[str, Any]:
        """
        Prepare table data for Vue component with server-side pagination.

        Implements streaming pagination where only the current page of data
        is sent to the frontend. Handles server-side sorting, column filtering,
        and cross-component selection navigation.

        Args:
            state: Current selection state from StateManager

        Returns:
            Dict with tableData (pandas DataFrame), _hash, _pagination metadata,
            and optional _navigate_to_page/_target_row_index for selection navigation
        """
        import time

        logger.info(f"[Table._prepare_vue_data] ===== START ===== ts={time.time()}")
        logger.info(f"[Table._prepare_vue_data] cache_id={self._cache_id}")
        logger.info(
            f"[Table._prepare_vue_data] pagination_identifier={self._pagination_identifier}"
        )
        pagination_state_for_log = state.get(self._pagination_identifier)
        logger.info(
            f"[Table._prepare_vue_data] pagination_state={pagination_state_for_log}"
        )

        # Get columns to select for projection pushdown
        columns = self._get_columns_to_select()

        # Get cached data (DataFrame or LazyFrame)
        data = self._preprocessed_data.get("data")
        if data is None:
            data = self._raw_data

        # Ensure we have a LazyFrame for filtering
        if isinstance(data, pl.DataFrame):
            data = data.lazy()

        # Column projection is applied after filtering and sorting (Polars pushes
        # it down anyway), so a CSV export can still see every cached column.
        def project(frame: pl.LazyFrame) -> pl.LazyFrame:
            if columns:
                schema_names = frame.collect_schema().names()
                available_cols = [c for c in columns if c in schema_names]
                if available_cols:
                    return frame.select(available_cols)
            return frame

        # Apply cross-component filters (from self._filters)
        for identifier, column in self._filters.items():
            selected_value = state.get(identifier)
            # Apply default if value is None and default exists
            if (
                selected_value is None
                and self._filter_defaults
                and identifier in self._filter_defaults
            ):
                selected_value = self._filter_defaults[identifier]

            if selected_value is None:
                # No selection for this filter - return empty DataFrame
                df_polars = project(data).head(0).collect()
                data_hash = compute_dataframe_hash(df_polars)
                return {
                    "tableData": df_polars.to_pandas(),
                    "_hash": data_hash,
                    "_pagination": {
                        "page": 1,
                        "page_size": self._page_size,
                        "total_rows": 0,
                        "total_pages": 0,
                    },
                    "_auto_selection": {},  # No data = no auto-selection
                }

            data = filter_selection(data, column, selected_value)

        data = self._apply_range_filters(data, state)

        # Get pagination state
        pagination_state = state.get(self._pagination_identifier)
        if pagination_state is None:
            pagination_state = {}

        # Rows before the toggle filters, for moving a selection a toggle hid
        # to another row of the same group
        untoggled_data = data

        page = pagination_state.get("page", 1)
        page_size = pagination_state.get("page_size", self._page_size)
        sort_column = pagination_state.get("sort_column")
        sort_dir = pagination_state.get("sort_dir", "asc")
        column_filters = self._effective_column_filters(pagination_state)
        search = self._search_text(pagination_state)
        go_to_request = pagination_state.get("go_to_request")
        download_request = pagination_state.get("download_request")

        data = self._apply_toggle_filters(data, pagination_state)
        data = self._apply_column_filters(data, column_filters)
        data = self._apply_search(data, search)
        # Without pagination Tabulator sorts the rows itself, starting each sort
        # from the order they arrive in (it keeps that order on ties), so they
        # are sent unsorted
        unsorted_data = data
        data = self._apply_sort(data, sort_column, sort_dir)

        # Full-table CSV export: every row that passes the current filters, in the
        # current sort order, with every cached column (not just the current page
        # and the displayed columns, which is all Tabulator's own download sees).
        download_payload = None
        if download_request is not None:
            rows = self._order_export_columns(data.collect())
            if pagination_state.get("download_format") == "xlsx" and excel_available():
                download_payload = self._xlsx_download(
                    download_request,
                    rows,
                    sort_column,
                    sort_dir,
                    column_filters,
                    search,
                )
            else:
                download_payload = {
                    "request_id": download_request,
                    "filename": f"{self._title or self._cache_id}.csv",
                    "csv": csv_safe(flatten_nested(rows)).write_csv(),
                }

        data = project(data)

        # Get total row count (after filters, before pagination)
        total_rows = data.select(pl.len()).collect().item()
        if not self._pagination:
            # Every row in one page; Tabulator sorts and filters them itself
            page, page_size = 1, max(total_rows, 1)
        total_pages = max(1, (total_rows + page_size - 1) // page_size)

        # Handle go-to request (server-side search for row by field value)
        navigate_to_page = None
        target_row_index = None
        go_to_not_found = False
        # Whether the user (or a new selection) moved the view this render;
        # if not, a selected row keeps its place while rows are added
        view_moved = True
        kept_offset = None

        if go_to_request:
            go_to_field = go_to_request.get("field")
            go_to_value = go_to_request.get("value")
            if go_to_field and go_to_value is not None:
                # Only convert to numeric if the target column is numeric
                schema = data.collect_schema()
                if go_to_field in schema and schema[go_to_field] in NUMERIC_DTYPES:
                    try:
                        go_to_value = float(go_to_value)
                        if go_to_value.is_integer():
                            go_to_value = int(go_to_value)
                    except (ValueError, TypeError):
                        # Non-numeric string for numeric column - mark as not found
                        go_to_not_found = True
                # If column is string (Utf8), keep go_to_value as-is

                # Only search if we have a valid value (not already marked as not found)
                if not go_to_not_found:
                    # Find the row with row_number
                    search_result = (
                        data.with_row_index("_row_num")
                        .filter(pl.col(go_to_field) == go_to_value)
                        .select("_row_num")
                        .head(1)
                        .collect()
                    )

                    if len(search_result) > 0:
                        row_num = search_result["_row_num"][0]
                        target_page = (row_num // page_size) + 1
                        navigate_to_page = target_page
                        target_row_index = row_num % page_size
                        page = target_page  # Jump to target page
                    else:
                        # Row not found - set flag for Vue to show "not found" feedback
                        go_to_not_found = True

        # === Selection and Sort/Filter based navigation ===
        # PURPOSE: When user sorts/filters, find where the selected row ended up and navigate there
        if self._interactivity and self._pagination:
            import json

            import streamlit as st

            # Initialize tracking dicts (per-component storage)
            if _LAST_SELECTION_KEY not in st.session_state:
                st.session_state[_LAST_SELECTION_KEY] = {}
            if _LAST_SORT_FILTER_KEY not in st.session_state:
                st.session_state[_LAST_SORT_FILTER_KEY] = {}

            # The table's own pagination slot, not its cache id: an app that
            # rebuilds the cache when the data grows (a live view) gives each
            # version its own cache id, and keyed by it every version saw the
            # selection as new and jumped to its page, costing a rerun each time
            component_key = self._pagination_identifier

            # Get PREVIOUS states (from last render)
            last_selections = st.session_state[_LAST_SELECTION_KEY].get(
                component_key, {}
            )
            last_sort_filter = st.session_state[_LAST_SORT_FILTER_KEY].get(
                component_key, {}
            )

            # Build CURRENT selection state
            current_selections = {}
            for identifier in self._interactivity.keys():
                current_selections[identifier] = state.get(identifier)

            # Build CURRENT sort/filter state
            # Use JSON for column_filters to enable deep comparison of nested dicts
            current_sort_filter = {
                "sort_column": sort_column,
                "sort_dir": sort_dir,
                "column_filters_json": json.dumps(column_filters, sort_keys=True),
            }
            if self._toggle_filters:
                current_sort_filter["toggles"] = self._toggle_states(pagination_state)
            if self._filter_presets:
                current_sort_filter["presets"] = self._preset_states(pagination_state)
            if self._search:
                current_sort_filter["search"] = search

            # DETECT what changed by comparing current vs previous
            selection_changed = current_selections != last_selections
            sort_filter_changed = current_sort_filter != last_sort_filter

            # CRITICAL: Update tracking state AFTER detecting changes
            # This prevents infinite loops: next render will see no change
            st.session_state[_LAST_SELECTION_KEY][component_key] = current_selections
            st.session_state[_LAST_SORT_FILTER_KEY][component_key] = current_sort_filter

            # DECIDE whether to navigate
            # - Don't override go_to navigation (user explicitly requested a row)
            # - Navigate if selection changed (find new selection's page)
            # - Navigate if sort/filter changed AND we have a selection (find existing selection's new page)
            view_moved = (
                selection_changed or sort_filter_changed or navigate_to_page is not None
            )
            should_navigate = False
            kept_offset = None
            if (
                selection_changed
                and not sort_filter_changed
                and navigate_to_page is None
                and self._interactivity
            ):
                # A row picked in the rows on screen: they stay as they were
                kept_offset = self._offset_keeping_view(
                    data, state, pagination_state, page_size
                )
            if navigate_to_page is None and kept_offset is None:
                if selection_changed:
                    should_navigate = True
                elif sort_filter_changed and any(
                    v is not None for v in current_selections.values()
                ):
                    should_navigate = True

            if should_navigate:
                # PRIORITY: Use index_field for navigation if available
                # index_field is guaranteed unique, so we get the correct row position
                # Find the interactivity identifier that maps to index_field column
                nav_identifier = None
                nav_column = None
                if self._index_field:
                    for ident, col in self._interactivity.items():
                        if col == self._index_field:
                            nav_identifier = ident
                            nav_column = col
                            break

                # Fall back to first interactivity identifier if no index_field match
                if nav_identifier is None:
                    for ident, col in self._interactivity.items():
                        if state.get(ident) is not None:
                            nav_identifier = ident
                            nav_column = col
                            break

                if nav_identifier is not None and nav_column is not None:
                    selected_value = state.get(nav_identifier)
                    if selected_value is not None:
                        # Type conversion based on column dtype (same logic as go-to)
                        schema = data.collect_schema()
                        if nav_column in schema:
                            col_dtype = schema[nav_column]
                            if col_dtype in NUMERIC_DTYPES:
                                # Column is numeric - convert value to numeric if possible
                                if isinstance(selected_value, str):
                                    try:
                                        selected_value = float(selected_value)
                                        if selected_value.is_integer():
                                            selected_value = int(selected_value)
                                    except (ValueError, TypeError):
                                        pass
                                elif (
                                    isinstance(selected_value, float)
                                    and selected_value.is_integer()
                                ):
                                    selected_value = int(selected_value)
                            else:
                                # Column is string - convert value to string
                                if not isinstance(selected_value, str):
                                    selected_value = str(selected_value)

                        # SEARCH for the selected row in the sorted/filtered data
                        # with_row_index adds position so we know which page it's on
                        search_result = (
                            data.with_row_index("_row_num")
                            .filter(pl.col(nav_column) == selected_value)
                            .select("_row_num")
                            .head(1)
                            .collect()
                        )

                        if len(search_result) > 0:
                            # ROW FOUND - update page in pagination state if needed
                            row_num = search_result["_row_num"][0]
                            target_page = (row_num // page_size) + 1
                            if target_page != page:
                                # Update pagination state directly (same as Vue would)
                                state_manager = self._active_state_manager()
                                updated_pagination = {
                                    **pagination_state,
                                    "page": target_page,
                                }
                                state_manager.set_selection(
                                    self._pagination_identifier, updated_pagination
                                )
                                navigate_to_page = target_page
                                target_row_index = row_num % page_size
                                page = target_page  # Use new page for slicing
                        else:
                            # ROW NOT FOUND - it was filtered out
                            # Update selection to first row's value AND set page to 1
                            if sort_filter_changed and not selection_changed:
                                first_row_result = self._group_replacement_row(
                                    untoggled_data,
                                    data,
                                    nav_column,
                                    selected_value,
                                    last_sort_filter.get("toggles"),
                                    current_sort_filter.get("toggles"),
                                )
                                if first_row_result is None:
                                    first_row_result = (
                                        data.select(pl.col(nav_column))
                                        .head(1)
                                        .collect()
                                    )
                                if len(first_row_result) > 0:
                                    first_value = first_row_result[nav_column][0]
                                    if hasattr(first_value, "item"):
                                        first_value = first_value.item()

                                    state_manager = self._active_state_manager()

                                    # Update selection to first row
                                    state_manager.set_selection(
                                        nav_identifier, first_value
                                    )

                                    # Update pagination state to page 1
                                    updated_pagination = {
                                        **pagination_state,
                                        "page": 1,
                                    }
                                    state_manager.set_selection(
                                        self._pagination_identifier, updated_pagination
                                    )
                                    page = 1  # Use page 1 for slicing

        # Clamp page to valid range
        page = max(1, min(page, total_pages))

        # Compute auto-selection from first row (before pagination)
        # This provides the first row's values for interactivity columns
        # so downstream components can receive initial data when filters change
        auto_selection: dict[str, Any] = {}
        # default_row=-1: nothing is selected until the user clicks a row
        if (
            self._interactivity
            and total_rows > 0
            and self._default_row >= 0
            and self._default_row_selects
        ):
            # Get the first row of sorted/filtered data. Without pagination the
            # browser shows every row, sorted, and highlights default_row.
            if self._pagination:
                first_row = data.head(1).collect()
            else:
                first_row = data.slice(
                    min(self._default_row, total_rows - 1), 1
                ).collect()
            if first_row.height > 0:
                for identifier, column in self._interactivity.items():
                    if column in first_row.columns:
                        value = first_row[column][0]
                        # Convert numpy/polars types to Python types for JSON
                        if hasattr(value, "item"):
                            value = value.item()
                        auto_selection[identifier] = value

        # Slice to current page
        offset = (page - 1) * page_size if kept_offset is None else kept_offset
        if self._pagination and self._interactivity:
            offset = self._anchored_offset(
                data, state, pagination_state, page, offset, view_moved
            )
        if self._pagination:
            df_polars = data.slice(offset, page_size).collect()
        else:
            df_polars = project(unsorted_data).collect()

        # Compute hash for change detection
        data_hash = compute_dataframe_hash(df_polars)
        if download_payload is not None:
            # A view that holds this page already is only sent data with a new
            # hash, and the export has to reach it
            data_hash = f"{data_hash}-download-{download_request}"

        # Build result
        result: dict[str, Any] = {
            "tableData": df_polars.to_pandas(),
            "_hash": data_hash,
            "_pagination": {
                "page": page,
                "page_size": page_size,
                "total_rows": total_rows,
                "total_pages": total_pages,
                "sort_column": sort_column,
                "sort_dir": sort_dir,
                **(
                    {"toggles": self._toggle_states(pagination_state)}
                    if self._toggle_filters
                    else {}
                ),
                **(
                    {"presets": self._preset_states(pagination_state)}
                    if self._filter_presets
                    else {}
                ),
                # The filters in force, so a view that is drawn again (e.g. after
                # the page was left and opened again) shows them
                **({"column_filters": column_filters} if column_filters else {}),
                **({"search": search} if search else {}),
            },
            "_auto_selection": auto_selection,
        }

        if navigate_to_page is not None:
            result["_navigate_to_page"] = navigate_to_page
        if target_row_index is not None:
            result["_target_row_index"] = target_row_index
        if go_to_not_found:
            result["_go_to_not_found"] = True
        if download_payload is not None:
            result["_download"] = download_payload

        logger.info(
            f"[Table._prepare_vue_data] Returning: page={page}, total_rows={total_rows}, data_rows={len(df_polars)}"
        )
        logger.info(
            f"[Table._prepare_vue_data] hash={data_hash[:8] if data_hash else 'None'}"
        )
        return result

    def _anchored_offset(
        self,
        data: pl.LazyFrame,
        state: dict[str, Any],
        pagination_state: dict[str, Any],
        page: int,
        offset: int,
        view_moved: bool,
    ) -> int:
        """First row to show, so that a selected row keeps its place.

        When rows are added (a live view) and nothing else changed (the
        selection, the sort, the filters, the page), the rows shown are moved
        by as many rows as the selected one moved, so it stays where it was
        and the rows around it stay as they were. Without a selection, or once
        the user moves the view, pages start at multiples of the page size.
        """
        import streamlit as st

        anchors = st.session_state.setdefault(_LAST_ANCHOR_KEY, {})
        key = self._pagination_identifier
        column, value = self._anchor_selection(state)
        if column is not None and self._is_auto_selection(state):
            column = None
        if column is None:
            anchors.pop(key, None)
            return offset
        value = self._coerce_to_column(data, column, value)
        found = (
            data.with_row_index("_row_num")
            .filter(pl.col(column) == value)
            .select("_row_num")
            .head(1)
            .collect()
        )
        row = int(found["_row_num"][0]) if found.height else None
        last = anchors.get(key)
        if (
            not view_moved
            and row is not None
            and last is not None
            and last["value"] == value
            and last["row"] is not None
            and last["page"] == pagination_state.get("page", 1)
        ):
            offset = max(0, min(last["offset"] + row - last["row"], row))
        anchors[key] = {"value": value, "row": row, "offset": offset, "page": page}
        return offset

    def _offset_keeping_view(
        self,
        data: pl.LazyFrame,
        state: dict[str, Any],
        pagination_state: dict[str, Any],
        page_size: int,
    ) -> int | None:
        """First row to show so that the rows on screen when a row was picked stay.

        The table names the first row of the page it showed (``view_top``) with
        the click. Rows added since it drew them would otherwise push the rows
        down (or the picked row onto another page). Returns None when there is
        nothing to keep: no such row, it is gone, or the picked row is not
        among the rows it starts.
        """
        import streamlit as st

        view_top = pagination_state.get("view_top")
        selected_column, selected = self._anchor_selection(state)
        if not isinstance(view_top, dict) or selected_column is None:
            return None
        # A click names its rows once: a later selection made elsewhere does
        # not go back to them
        used = st.session_state.setdefault(_USED_VIEW_KEY, {})
        if "at" in view_top:
            if used.get(self._pagination_identifier) == view_top["at"]:
                return None
            used[self._pagination_identifier] = view_top["at"]
        column = view_top.get("column")
        if column not in data.collect_schema().names():
            return None
        rows = data.with_row_index("_row_num")
        top_value = self._coerce_to_column(data, column, view_top.get("value"))
        top = rows.filter(pl.col(column) == top_value).select("_row_num").head(1)
        top = top.collect()
        value = self._coerce_to_column(data, selected_column, selected)
        picked = (
            rows.filter(pl.col(selected_column) == value)
            .select("_row_num")
            .head(1)
            .collect()
        )
        if not top.height or not picked.height:
            return None
        start, row = int(top["_row_num"][0]), int(picked["_row_num"][0])
        if not start <= row < start + page_size:
            return None
        return start

    def _remember_auto_selection(self, selection: dict[str, Any]) -> None:
        """Note the row selected on first load, which does not hold the view."""
        try:
            import streamlit as st

            autos = st.session_state.setdefault(_AUTO_SELECTION_KEY, {})
            autos[self._pagination_identifier] = dict(selection)
        except Exception:
            pass

    def _is_auto_selection(self, state: dict[str, Any]) -> bool:
        """Whether the selection is still the one made on first load.

        The first other selection forgets it, so picking that row again later
        holds the view like any row the user picks.
        """
        import streamlit as st

        autos = st.session_state.get(_AUTO_SELECTION_KEY, {})
        auto = autos.get(self._pagination_identifier)
        if auto is None:
            return False
        current = {identifier: state.get(identifier) for identifier in auto}
        if all(str(current[i]) == str(auto[i]) for i in auto):
            return True
        autos.pop(self._pagination_identifier, None)
        return False

    def _anchor_selection(self, state: dict[str, Any]) -> tuple[str | None, Any]:
        """The column and value of the selected row, preferring the index field."""
        if self._index_field:
            for identifier, column in self._interactivity.items():
                if column == self._index_field and state.get(identifier) is not None:
                    return column, state.get(identifier)
        for identifier, column in self._interactivity.items():
            if state.get(identifier) is not None:
                return column, state.get(identifier)
        return None, None

    @staticmethod
    def _coerce_to_column(data: pl.LazyFrame, column: str, value: Any) -> Any:
        """``value`` as the type of ``column`` (a selection may arrive as text)."""
        schema = data.collect_schema()
        if column not in schema:
            return value
        if schema[column] in NUMERIC_DTYPES:
            if isinstance(value, str):
                try:
                    value = float(value)
                except ValueError:
                    return value
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            return value
        return value if isinstance(value, str) else str(value)

    def _group_replacement_row(
        self,
        untoggled_data: pl.LazyFrame,
        data: pl.LazyFrame,
        nav_column: str,
        selected_value: Any,
        last_toggles: dict[str, bool] | None,
        current_toggles: dict[str, bool] | None,
    ) -> pl.DataFrame | None:
        """
        Find the row that takes over a selection hidden by ticking a toggle filter.

        Only toggles with a ``group_column`` do this: the selection moves to the first
        visible row sharing the hidden row's value in that column. Returns a
        one-row frame of ``nav_column``, or None to fall back to the first row.
        """
        if not current_toggles:
            return None
        for toggle in self._toggle_filters:
            column = toggle["column"]
            group_column = toggle.get("group_column")
            switched_on = current_toggles.get(column) and not (
                (last_toggles or {}).get(column, toggle["default"])
                if last_toggles is not None
                else False
            )
            if not group_column or not switched_on:
                continue
            group = (
                untoggled_data.filter(pl.col(nav_column) == selected_value)
                .select(pl.col(group_column))
                .head(1)
                .collect()
            )
            if group.height == 0:
                continue
            replacement = (
                data.filter(pl.col(group_column) == group[group_column][0])
                .select(pl.col(nav_column))
                .head(1)
                .collect()
            )
            if replacement.height > 0:
                return replacement
        return None

    def _active_state_manager(self):
        """The StateManager this table is being rendered with.

        Navigation (moving to the selected row's page, replacing a selection that
        was filtered out) writes state while preparing data. It must go to the
        manager the table was rendered with, not the default one, so that tables
        rendered with their own StateManager work.
        """
        from openms_insight.core.state import get_render_state_manager

        return get_render_state_manager()

    def _apply_range_filters(
        self, data: pl.LazyFrame, state: dict[str, Any]
    ) -> pl.LazyFrame:
        """Keep rows whose [start, end] range contains each set range selection."""
        for identifier, (start_column, end_column) in self._range_filters.items():
            value = state.get(identifier)
            if value is None:
                continue
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            data = data.filter(
                (pl.col(start_column) <= value) & (pl.col(end_column) >= value)
            )
        return data

    def _apply_validation_filters(
        self, data: pl.LazyFrame, state: dict[str, Any]
    ) -> pl.LazyFrame:
        """Restrictions beyond ``filters`` that the bridge validates selections against.

        Range filters hide rows the way a filter does, so a selection outside the
        range is dropped (and the table's default row takes over). Toggle filters
        are not included: the table itself moves a selection they hide.
        """
        return self._apply_range_filters(data, state)

    def _toggle_states(self, pagination_state: dict[str, Any]) -> dict[str, bool]:
        """Current on/off state of each toggle filter, keyed by column."""
        requested = pagination_state.get("toggles") or {}
        return {
            toggle["column"]: bool(requested.get(toggle["column"], toggle["default"]))
            for toggle in self._toggle_filters
        }

    def _apply_toggle_filters(
        self, data: pl.LazyFrame, pagination_state: dict[str, Any]
    ) -> pl.LazyFrame:
        """Keep rows whose column is true for every ticked toggle filter.

        The filter presets that are on apply here too.
        """
        for column, enabled in self._toggle_states(pagination_state).items():
            if enabled:
                data = data.filter(pl.col(column))
        for preset in self._filter_presets:
            if self._preset_states(pagination_state).get(preset["id"]):
                data = data.filter(preset_expression(preset))
        return data

    def _preset_states(self, pagination_state: dict[str, Any]) -> dict[str, bool]:
        """Current on/off state of each filter preset, keyed by id."""
        requested = pagination_state.get("presets") or {}
        return {
            preset["id"]: bool(requested.get(preset["id"], preset["default"]))
            for preset in self._filter_presets
        }

    def _effective_column_filters(
        self, pagination_state: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """The filter dialog's filters, or the ``numeric_filters`` defaults.

        The defaults apply until the view sends filters of its own, including
        none (a viewer who removed them).
        """
        if "column_filters" in pagination_state:
            return list(pagination_state.get("column_filters") or [])
        return [
            {"field": field, "type": entry["op"], "value": entry["default"]}
            for field, entry in self._numeric_filters.items()
            if entry.get("default") is not None
        ]

    def _search_text(self, pagination_state: dict[str, Any]) -> str:
        """The search box's text, normalised; empty when the table has none."""
        if not self._search:
            return ""
        return " ".join(str(pagination_state.get("search") or "").split())

    def _search_columns(self, schema: dict[str, Any] | None = None) -> list[str]:
        """Columns the search box looks in.

        The columns given in ``search``, else the text columns among
        ``column_definitions``, by their type in ``schema`` (default: the
        cached data's).
        """
        if isinstance(self._search, list):
            return list(self._search)
        if schema is None:
            data = self._preprocessed_data.get("data")
            if data is None:
                data = self._raw_data
            if data is None:
                return []
            schema = dict(data.collect_schema())
        fields = [
            col_def["field"]
            for col_def in (self._column_definitions or [])
            if col_def.get("field")
        ] or list(schema)
        return list(
            dict.fromkeys(
                f
                for f in fields
                if f in schema
                and (
                    schema[f] in (pl.Utf8, pl.Categorical)
                    or isinstance(schema[f], pl.Enum)
                )
            )
        )

    def _apply_search(self, data: pl.LazyFrame, text: str) -> pl.LazyFrame:
        """Keep rows containing every word of ``text`` in one of the search columns.

        Case-insensitive and literal (a word is not a pattern). Columns that
        are not text are searched in their text form.
        """
        words = text.lower().split()
        if not words:
            return data
        schema = data.collect_schema()
        if isinstance(self._search, list):
            columns = [c for c in self._search if c in schema]
        else:
            columns = self._search_columns(dict(schema))
        if not columns:
            return data.filter(pl.lit(False))
        lowered = [pl.col(c).cast(pl.Utf8).str.to_lowercase() for c in columns]
        for word in words:
            hit = pl.any_horizontal(
                [
                    col.str.contains(word, literal=True).fill_null(False)
                    for col in lowered
                ]
            )
            data = data.filter(hit)
        return data

    @staticmethod
    def _apply_column_filters(
        data: pl.LazyFrame, column_filters: list[dict[str, Any]]
    ) -> pl.LazyFrame:
        """Apply the filter dialog's column filters to ``data``."""
        for col_filter in column_filters:
            field = col_filter.get("field")
            filter_type = col_filter.get("type")
            value = col_filter.get("value")

            if not field or value is None:
                continue

            if filter_type == "in" and isinstance(value, list):
                # Categorical filter - match any of the values
                data = data.filter(pl.col(field).is_in(value))
            elif filter_type == ">=":
                data = data.filter(pl.col(field) >= value)
            elif filter_type == "<=":
                data = data.filter(pl.col(field) <= value)
            elif filter_type == "regex":
                # Text search with regex - invalid patterns match nothing
                try:
                    re.compile(value)
                    data = data.filter(pl.col(field).str.contains(value, literal=False))
                except re.error:
                    # Invalid regex pattern - filter to empty result
                    data = data.filter(pl.lit(False))
        return data

    def _apply_sort(
        self, data: pl.LazyFrame, sort_column: str | None, sort_dir: str = "asc"
    ) -> pl.LazyFrame:
        """Sort by the user's column, falling back to ``initial_sort``."""
        if sort_column:
            # User-applied sort from pagination state takes precedence
            return data.sort(
                sort_column, descending=sort_dir == "desc", maintain_order=True
            )
        if self._initial_sort:
            # initial_sort is a list of dicts: [{"column": "mass", "dir": "desc"}, ...]
            sort_columns = [s["column"] for s in self._initial_sort]
            sort_descending = [
                s.get("dir", "asc") == "desc" for s in self._initial_sort
            ]
            return data.sort(
                sort_columns, descending=sort_descending, maintain_order=True
            )
        return data

    def _column_titles(self, columns: list[str]) -> dict[str, str]:
        """Column titles to use as the Excel header, where they are unique."""
        titles = {
            col_def["field"]: str(col_def["title"])
            for col_def in (self._column_definitions or [])
            if col_def.get("field") in columns and col_def.get("title")
        }
        taken = [titles.get(c, c) for c in columns]
        return {f: t for f, t in titles.items() if taken.count(t) == 1}

    def _xlsx_download(
        self,
        request_id: Any,
        rows: pl.DataFrame,
        sort_column: str | None,
        sort_dir: str,
        column_filters: list[dict[str, Any]],
        search: str,
    ) -> dict[str, Any]:
        """The rows as an Excel workbook, with an 'About' sheet."""
        titles = self._column_titles(rows.columns)
        named_filters = [
            {**f, "field": titles.get(f.get("field"), f.get("field"))}
            for f in column_filters
        ]
        exported = min(rows.height, EXCEL_MAX_ROWS - 1)
        about = about_rows(
            self._title or self._cache_id,
            rows.height,
            exported,
            titles.get(sort_column, sort_column) if sort_column else None,
            sort_dir,
            named_filters,
            search,
            self._export_info,
        )
        return xlsx_payload(
            request_id,
            f"{self._title or self._cache_id}.xlsx",
            rows.rename(titles),
            self._title or self._cache_id,
            about,
        )

    def _order_export_columns(self, df: pl.DataFrame) -> pl.DataFrame:
        """Put the displayed columns first, in display order, then the rest."""
        shown = [
            col_def["field"]
            for col_def in (self._column_definitions or [])
            if col_def.get("field") in df.columns
        ]
        shown = list(dict.fromkeys(shown))
        rest = [c for c in df.columns if c not in shown]
        return df.select(shown + rest)

    def on_row_action(
        self,
        action_id: str,
        handler: Callable[[dict[str, Any]], Any] | None,
        icon: str = "mdi-open-in-new",
        label: str = "",
    ) -> "Table":
        """
        Add a button to each row that hands the row to ``handler``, for an
        action on one row (open it on another page, for example). Clicking
        the button also selects the row, as a click on the row does.

        Args:
            action_id: Name of the action; one button per name, in the order
                they are added.
            handler: Called once per click with the row: its values by
                field, as the table holds them (the index field included).
                Returns True if the page should rerun to show the result.
                None removes the button.
            icon: Material Design icon of the button (``mdi-...``).
            label: Tooltip and accessible name of the button.

        Returns:
            Self for method chaining.
        """
        if handler is None:
            self._row_actions.pop(action_id, None)
        else:
            self._row_actions[action_id] = {
                "id": action_id,
                "icon": icon,
                "label": label,
                "handler": handler,
            }
        return self

    def _handle_event(self, event: dict[str, Any]) -> bool:
        if event.get("type") == "row_action":
            action = self._row_actions.get(str(event.get("id")))
            row = event.get("row")
            if action is None or not isinstance(row, dict):
                return False
            return bool(action["handler"](row))
        return self._select_all(event)

    def _select_all(self, event: dict[str, Any]) -> bool:
        """The header check box: select (or unselect) every row passing the
        table's filters, on all pages."""
        if event.get("type") != "multi_select_all" or not self._multi_select:
            return False
        from ..core.state import get_render_state_manager

        state_manager = get_render_state_manager()
        state = state_manager.get_all_selections()
        mode = "remove" if event.get("mode") == "remove" else "add"
        rows = self.export_data(state)
        changed = False
        for identifier, column in self._multi_select.items():
            if column not in rows.columns:
                continue
            picked = selection_values(rows[column].to_list())
            if state_manager.set_selection(
                identifier, combine(state.get(identifier), picked, mode)
            ):
                changed = True
        return changed

    def export_data(self, state: dict[str, Any] | None = None) -> pl.DataFrame:
        """
        Return the table's full data for export.

        Unlike the rendered table, this is not limited to the current page or
        to the columns in ``column_definitions``: every cached column and every
        row is included, displayed columns first.

        Args:
            state: Selection state to apply, as the table would when rendered.
                Cross-component ``filters`` whose selection is set, and the
                table's own pagination state (sort and column filters), are
                honoured. ``None`` exports the unfiltered table in its initial
                sort order.

        Returns:
            Polars DataFrame, ready for ``write_csv()`` / ``write_parquet()``.
            For a CSV that people open in a spreadsheet, pass it through
            ``csv_safe()`` first, as the in-table download does.
        """
        state = state or {}
        data = self._preprocessed_data.get("data")
        if data is None:
            data = self._raw_data
        if isinstance(data, pl.DataFrame):
            data = data.lazy()

        for identifier, column in self._filters.items():
            selected_value = state.get(identifier)
            if selected_value is None and self._filter_defaults:
                selected_value = self._filter_defaults.get(identifier)
            if selected_value is None:
                continue
            data = filter_selection(data, column, selected_value)
        data = self._apply_range_filters(data, state)

        pagination_state = state.get(self._pagination_identifier) or {}
        data = self._apply_toggle_filters(data, pagination_state)
        data = self._apply_column_filters(
            data, self._effective_column_filters(pagination_state)
        )
        data = self._apply_search(data, self._search_text(pagination_state))
        data = self._apply_sort(
            data,
            pagination_state.get("sort_column"),
            pagination_state.get("sort_dir", "asc"),
        )
        return self._order_export_columns(data.collect())

    def selected_rows(
        self, state: dict[str, Any], identifier: str | None = None
    ) -> pl.DataFrame:
        """
        Return the cached rows the table's current selection points at.

        The rows are read from the table's cache with a lazy scan, filtered on
        the selection, so an app can look up the picked row of a table of
        millions of rows (to draw what depends on it) without loading the
        table itself.

        Args:
            state: Selection state, as given to the table when rendered.
            identifier: The interactivity identifier to read. Defaults to the
                table's only one; required when it has several.

        Returns:
            The matching rows with every cached column, empty when nothing is
            selected.
        """
        if identifier is None:
            if len(self._interactivity) != 1:
                raise ValueError(
                    "identifier is required for a table with "
                    f"{len(self._interactivity)} interactivity identifiers"
                )
            identifier = next(iter(self._interactivity))
        if identifier not in self._interactivity:
            raise ValueError(f"{identifier!r} is not an interactivity identifier")
        data = self._preprocessed_data.get("data")
        if data is None:
            data = self._raw_data
        if isinstance(data, pl.DataFrame):
            data = data.lazy()
        value = (state or {}).get(identifier)
        if value is None:
            return data.head(0).collect()
        return filter_selection(data, self._interactivity[identifier], value).collect()

    def _get_component_args(self) -> dict[str, Any]:
        """
        Get component arguments to send to Vue.

        Returns:
            Dict with all table configuration for Vue
        """
        # Get column definitions (may have been loaded from cache)
        column_defs = self._column_definitions
        if column_defs is None:
            column_defs = self._preprocessed_data.get("column_definitions", [])

        # Get column metadata for filter dialogs (computed during preprocessing)
        column_metadata = self._preprocessed_data.get("column_metadata", {})

        args: dict[str, Any] = {
            "componentType": self._get_vue_component_name(),
            "columnDefinitions": column_defs,
            "tableIndexField": self._index_field,
            "tableLayoutParam": self._layout,
            "defaultRow": self._default_row,
            # Pass interactivity so Vue knows which identifier to update on row click
            "interactivity": self._interactivity,
            # Pagination settings - always use server-side pagination
            "pagination": self._pagination,
            "pageSize": self._page_size,
            "paginationIdentifier": self._pagination_identifier,
            # Column metadata for filter dialogs (precomputed unique values, min/max)
            "columnMetadata": column_metadata,
        }

        if self._title:
            args["title"] = self._title

        if self._go_to_fields:
            args["goToFields"] = self._go_to_fields

        if self._initial_sort:
            args["initialSort"] = self._initial_sort

        if self._hidden_columns:
            args["hiddenColumns"] = self._hidden_columns
        if not self._column_menu:
            args["columnMenu"] = False
        if not self._keyboard_navigation:
            args["keyboardNavigation"] = False
        if self._row_bars:
            args["rowBars"] = self._row_bars
        if not getattr(self, "_copy_row", True):
            args["copyRow"] = False
        if getattr(self, "_multi_select_shown", False) and self._multi_select:
            args["multiSelectShown"] = True
        if not getattr(self, "_collapse_columns", True):
            args["collapseColumns"] = False
        if getattr(self, "_level", None) is not None:
            args["level"] = self._level
            args["levelIdentifier"] = self._level_identifier
        if self._pagination and excel_available():
            args["excelExport"] = True
        if self._reset_sort:
            args["resetSort"] = True
        if self._reset_sort_on:
            args["resetSortOn"] = self._reset_sort_on
        if self._fill_height:
            args["fillHeight"] = True
        if not self._fill_row:
            args["fillRow"] = False
        if self._row_overview:
            args["rowOverview"] = True
            if isinstance(self._row_overview, str):
                args["rowOverviewTitle"] = self._row_overview
        if self._multi_select:
            args["multiSelect"] = self._multi_select
        if self._row_actions:
            args["rowActions"] = [
                {k: v for k, v in action.items() if k != "handler"}
                for action in self._row_actions.values()
            ]

        # Add any extra config options
        args.update(self._config)
        for key in _VUE_OPTION_KEYS:
            args.pop(key, None)

        if self._toggle_filters:
            args["toggleFilters"] = self._toggle_filters
        if self._on_select:
            args["onSelect"] = self._on_select
        if self._reclick != "keep":
            args["reclick"] = self._reclick
        if not self._default_row_selects:
            args["highlightDefaultRow"] = True
        if self._scroll_position != "center":
            args["scrollPosition"] = self._scroll_position
        if self._search:
            args["search"] = True
            args["searchColumns"] = self._search_columns()
            if self._search_placeholder:
                args["searchPlaceholder"] = self._search_placeholder
        if self._numeric_filters:
            args["numericFilters"] = self._numeric_filters
        if self._filter_presets:
            args["filterPresets"] = self._filter_presets

        return args

    def with_column_formatter(
        self,
        field: str,
        formatter: str,
        formatter_params: dict[str, Any] | None = None,
    ) -> "Table":
        """
        Add or update a column formatter.

        Args:
            field: Column field name
            formatter: Tabulator formatter name
            formatter_params: Optional formatter parameters

        Returns:
            Self for method chaining
        """
        for col_def in self._column_definitions or []:
            if col_def.get("field") == field:
                col_def["formatter"] = formatter
                if formatter_params:
                    col_def["formatterParams"] = formatter_params
                break
        return self

    def with_money_format(
        self,
        field: str,
        precision: int = 2,
        symbol: str = "",
        thousand: str = ",",
        decimal: str = ".",
    ) -> "Table":
        """
        Format a column as currency/money.

        Args:
            field: Column field name
            precision: Number of decimal places
            symbol: Currency symbol (default: none)
            thousand: Thousands separator
            decimal: Decimal separator

        Returns:
            Self for method chaining
        """
        return self.with_column_formatter(
            field,
            "money",
            {
                "precision": precision,
                "symbol": symbol,
                "thousand": thousand,
                "decimal": decimal,
            },
        )

    def with_progress_bar(
        self,
        field: str,
        min_val: float = 0,
        max_val: float = 100,
        color: str | None = None,
    ) -> "Table":
        """
        Format a column as a progress bar.

        Args:
            field: Column field name
            min_val: Minimum value
            max_val: Maximum value
            color: Bar color (CSS color string)

        Returns:
            Self for method chaining
        """
        params: dict[str, Any] = {"min": min_val, "max": max_val}
        if color:
            params["color"] = color
        return self.with_column_formatter(field, "progress", params)
