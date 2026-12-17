"""3D plot component (stems or polylines) using Plotly.js."""

from typing import Any

import polars as pl

from ..core.base import BaseComponent
from ..core.image_format import image_format_args
from ..core.registry import register_component
from ..core.zoom import normalize_zoom
from ..preprocessing.filtering import filter_and_collect_cached


@register_component("plot3d")
class Plot3D(BaseComponent):
    """
    Interactive 3D plot drawn as vertical stems or as polylines.

    - ``mode='stems'``: every point is a vertical line from the floor to its z
      value, e.g. the isotope peaks of a deconvolved mass across charge states
      (x = mass, y = charge, z = intensity).
    - ``mode='lines'``: points sharing a ``trace_column`` value are joined in
      order, each trace rising from the floor at its first point, e.g. the
      mass traces of a feature (x = m/z, y = retention time, z = intensity).

    The data is tidy (one row per point), or holds list columns with all points
    of one entity per row (e.g. one row per mass with the peaks of that mass).
    List columns must have equal lengths within a row; they are spread into
    points after filtering, which keeps the cache compact and per-selection
    reads small.

    Points are coloured and listed in the legend by ``series_column``.

    ``highlight`` draws the points whose column holds the selected value of an
    identifier in a colour and legend entry of their own, e.g. the peaks of the
    spectrum selected in another component among the peaks of a whole run.

    Example:
        signals = Plot3D(
            cache_id="mass_signals",
            data=peaks,  # columns: scan, mass_idx, kind, mass, charge, intensity
            filters={"spectrum": "scan", "mass": "mass_idx"},
            filter_defaults={"mass": -1},
            x_column="mass",
            y_column="charge",
            z_column="intensity",
            series_column="kind",
            series_colors={"Signal": "#3366CC", "Noise": "#DC3912"},
            title="Precursor signals",
            selection_titles={"mass": "Mass signals"},
        )
        signals(key="signals", state_manager=state_manager)
    """

    _supports_stepper = True

    _component_type: str = "plot3d"
    _render_features = ("image_format",)
    _parquet_row_group_size = 4096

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
        x_column: str = "x",
        y_column: str = "y",
        z_column: str = "z",
        mode: str = "stems",
        series_column: str | None = None,
        series_names: dict[str, str] | None = None,
        series_name_template: str | None = None,
        series_colors: dict[str, str] | None = None,
        color: str = "#3366CC",
        trace_column: str | None = None,
        highlight: dict[str, str] | None = None,
        highlight_name: str = "Selected",
        highlight_color: str = "#ff7501",
        title: str | None = None,
        selection_titles: dict[str, str] | None = None,
        x_label: str | None = None,
        y_label: str | None = None,
        z_label: str | None = None,
        y_dtick: float | None = None,
        camera_eye: dict[str, float] | None = None,
        aspect_ratio: dict[str, float] | None = None,
        camera_center: dict[str, float] | None = None,
        show_legend: bool = True,
        svg_filename: str | None = None,
        title_bold: bool = True,
        border: bool = True,
        export_format: str = "svg",
        image_format: str | None = None,
        zoom_identifier: str | None = None,
        zoom_columns: tuple[str, str] | None = None,
        max_points: int | None = None,
        **kwargs,
    ):
        """
        Initialize the Plot3D component.

        Args:
            cache_id: Unique identifier for this component's cache (MANDATORY).
            data: Polars LazyFrame with one row per point.
            data_path: Path to a parquet file with the data.
            filters: Mapping of identifier names to column names for filtering.
            filter_defaults: Default values for filters when state is None, e.g.
                {'mass': -1} to show rows stored under -1 while no mass is selected.
            interactivity: Accepted for API symmetry; 3D points are not clickable.
            cache_path: Base path for cache storage.
            regenerate_cache: Rebuild the cache even if a matching one exists.
            x_column, y_column, z_column: Columns with the coordinates. z is the
                height of a stem or the value along a trace.
            mode: 'stems' or 'lines' (see class docstring).
            series_column: Column naming the legend entry of each point. None
                draws a single trace.
            series_names: Legend name per series value (default: the value, or
                series_name_template). Series are drawn in this order first.
            series_name_template: Legend name pattern, '{}' is replaced by the
                series value (e.g. 'Charge: {}').
            series_colors: Colour per series value.
            color: Colour for series without an entry in series_colors.
            trace_column: In 'lines' mode, column separating the polylines within
                a series. Without it each series is one polyline.
            highlight: Mapping of identifier names to column names. Points whose
                column holds the selected value of the identifier are drawn on
                top in ``highlight_color`` as a legend entry of their own; the
                selection is not a filter, the other points stay.
            highlight_name: Legend name of the highlighted points.
            highlight_color: Colour of the highlighted points.
            title: Plot title.
            selection_titles: Title to use while an identifier has a selection,
                checked in order, e.g. {'mass': 'Mass signals'}.
            x_label, y_label, z_label: Axis titles (default: column names).
            y_dtick: Tick spacing on the y axis (e.g. 1 for charge states).
            camera_eye: Initial camera position, e.g. {'x': 2.5, 'y': 0, 'z': 0.2}.
            aspect_ratio: Relative lengths of the axes of the 3D box, e.g.
                {'x': 2, 'y': 1, 'z': 0.6} for a box wider than deep, which
                fills a wide cell. None (default) lets Plotly choose.
            camera_center: Point the camera looks at, in the box's own
                coordinates (default the middle, {'x': 0, 'y': 0, 'z': 0}); a
                negative z moves the box up in the view.
            show_legend: Show the legend.
            svg_filename: File name (without extension) of the image download
                (default: title); the extension follows the image format.
            title_bold: Draw the title in bold.
            border: Draw a border around the plot.
            export_format: Deprecated, use image_format. 'png' downloads PNG
                (unless image_format is given); 'svg' (default) follows
                image_format.
            image_format: Format of the image download: 'svg', 'png', 'jpeg'
                or 'webp'. None (default) follows
                ``openms_insight.set_image_format()`` (default 'svg') when the
                component is drawn. Render-time only: not part of the cache.
            zoom_identifier: Show only the points inside the zoom another plot
                stores under this identifier, e.g. the ``zoom_identifier`` of a
                Heatmap (``{"xRange": [lo, hi], "yRange": [lo, hi]}``, a
                missing axis or ``[-1, -1]`` is the full range). Render-time
                only: not part of the cache.
            zoom_columns: The columns the zoom's x and y ranges apply to
                (default: ``x_column`` and ``y_column``).
            max_points: Send at most this many points, those with the largest
                ``z_column`` values. Render-time only.
            **kwargs: Additional configuration options.
        """
        if mode not in ("stems", "lines"):
            raise ValueError(f"mode must be 'stems' or 'lines', got {mode!r}")
        self._x_column = x_column
        self._y_column = y_column
        self._z_column = z_column
        self._mode = mode
        self._series_column = series_column
        self._series_names = series_names or {}
        self._series_name_template = series_name_template
        self._series_colors = series_colors or {}
        self._color = color
        self._trace_column = trace_column
        self._highlight = dict(highlight or {})
        self._highlight_name = highlight_name
        self._highlight_color = highlight_color
        self._title = title
        self._selection_titles = selection_titles or {}
        self._x_label = x_label or x_column
        self._y_label = y_label or y_column
        self._z_label = z_label or z_column
        self._y_dtick = y_dtick
        self._camera_eye = camera_eye
        self._aspect_ratio = aspect_ratio
        self._camera_center = camera_center
        self._show_legend = show_legend
        self._svg_filename = svg_filename
        if export_format not in ("svg", "png"):
            raise ValueError(
                f"export_format must be 'svg' or 'png', got {export_format!r}"
            )
        self._title_bold = title_bold
        self._border = border
        self._export_format = export_format

        # Render-time options, kept out of the cache config (see core/render_options.py)
        self._set_render_options(
            image_format=image_format,
        )
        # Render-time too: the region shown follows another plot's zoom
        if zoom_columns is not None and len(zoom_columns) != 2:
            raise ValueError("zoom_columns needs an x and a y column")
        if max_points is not None and max_points < 1:
            raise ValueError("max_points must be at least 1")
        self._zoom_identifier = zoom_identifier
        self._zoom_columns = tuple(zoom_columns) if zoom_columns else None
        self._max_points = max_points

        super().__init__(
            cache_id=cache_id,
            data=data,
            data_path=data_path,
            filters=filters,
            filter_defaults=filter_defaults,
            interactivity=interactivity,
            cache_path=cache_path,
            regenerate_cache=regenerate_cache,
            x_column=x_column,
            y_column=y_column,
            z_column=z_column,
            mode=mode,
            series_column=series_column,
            series_names=series_names,
            series_name_template=series_name_template,
            series_colors=series_colors,
            color=color,
            trace_column=trace_column,
            highlight=highlight,
            highlight_name=highlight_name,
            highlight_color=highlight_color,
            title=title,
            selection_titles=selection_titles,
            x_label=x_label,
            y_label=y_label,
            z_label=z_label,
            y_dtick=y_dtick,
            camera_eye=camera_eye,
            aspect_ratio=aspect_ratio,
            camera_center=camera_center,
            show_legend=show_legend,
            svg_filename=svg_filename,
            title_bold=title_bold,
            border=border,
            export_format=export_format,
            **kwargs,
        )

    def _get_cache_config(self) -> dict[str, Any]:
        return {
            "x_column": self._x_column,
            "y_column": self._y_column,
            "z_column": self._z_column,
            "mode": self._mode,
            "series_column": self._series_column,
            "series_names": self._series_names,
            "series_name_template": self._series_name_template,
            "series_colors": self._series_colors,
            "color": self._color,
            "trace_column": self._trace_column,
            "title": self._title,
            "selection_titles": self._selection_titles,
            "x_label": self._x_label,
            "y_label": self._y_label,
            "z_label": self._z_label,
            "y_dtick": self._y_dtick,
            "camera_eye": self._camera_eye,
            **({"aspect_ratio": self._aspect_ratio} if self._aspect_ratio else {}),
            **({"camera_center": self._camera_center} if self._camera_center else {}),
            "show_legend": self._show_legend,
            "svg_filename": self._svg_filename,
            # Only when set, so caches built without them keep their hash
            **({"title_bold": False} if not self._title_bold else {}),
            **(
                {
                    "highlight": self._highlight,
                    "highlight_name": self._highlight_name,
                    "highlight_color": self._highlight_color,
                }
                if self._highlight
                else {}
            ),
            **({"border": False} if not self._border else {}),
            **(
                {"export_format": self._export_format}
                if self._export_format != "svg"
                else {}
            ),
        }

    def _restore_cache_config(self, config: dict[str, Any]) -> None:
        self._x_column = config.get("x_column", "x")
        self._y_column = config.get("y_column", "y")
        self._z_column = config.get("z_column", "z")
        self._mode = config.get("mode", "stems")
        self._series_column = config.get("series_column")
        self._series_names = config.get("series_names") or {}
        self._series_name_template = config.get("series_name_template")
        self._series_colors = config.get("series_colors") or {}
        self._color = config.get("color", "#3366CC")
        self._trace_column = config.get("trace_column")
        self._highlight = dict(config.get("highlight") or {})
        self._highlight_name = config.get("highlight_name", "Selected")
        self._highlight_color = config.get("highlight_color", "#ff7501")
        self._title = config.get("title")
        self._selection_titles = config.get("selection_titles") or {}
        self._x_label = config.get("x_label", self._x_column)
        self._y_label = config.get("y_label", self._y_column)
        self._z_label = config.get("z_label", self._z_column)
        self._y_dtick = config.get("y_dtick")
        self._camera_eye = config.get("camera_eye")
        self._aspect_ratio = config.get("aspect_ratio")
        self._camera_center = config.get("camera_center")
        self._show_legend = config.get("show_legend", True)
        self._svg_filename = config.get("svg_filename")
        self._title_bold = config.get("title_bold", True)
        self._border = config.get("border", True)
        self._export_format = config.get("export_format", "svg")

    def _validate_mappings(self) -> None:
        super()._validate_mappings()
        columns = self._raw_data.collect_schema().names()
        for name, column in (
            ("x_column", self._x_column),
            ("y_column", self._y_column),
            ("z_column", self._z_column),
            ("series_column", self._series_column),
            ("trace_column", self._trace_column),
            *(("highlight", column) for column in self._highlight.values()),
        ):
            if column is not None and column not in columns:
                raise ValueError(
                    f"{name} '{column}' not found in data. Available columns: {columns}"
                )

    def get_state_dependencies(self) -> list[str]:
        deps = list(self._filters.keys()) if self._filters else []
        for identifier in self._highlight:
            if identifier not in deps:
                deps.append(identifier)
        if self._zoom_identifier and self._zoom_identifier not in deps:
            deps.append(self._zoom_identifier)
        return deps

    def _preprocess(self) -> None:
        data = self._raw_data
        # Cluster rows by filter value for predicate pushdown. The sort is stable,
        # so the point order of every trace is kept.
        if self._filters:
            data = data.sort(list(self._filters.values()), maintain_order=True)
        self._preprocessed_data["data"] = data

    def _get_vue_component_name(self) -> str:
        return "Plotly3D"

    def _get_data_key(self) -> str:
        return "plotData"

    def _columns(self) -> list[str]:
        columns = [self._x_column, self._y_column, self._z_column]
        for column in [
            self._series_column,
            self._trace_column,
            *(self._filters or {}).values(),
            *self._highlight.values(),
        ]:
            if column is not None and column not in columns:
                columns.append(column)
        return columns

    def _prepare_vue_data(self, state: dict[str, Any]) -> dict[str, Any]:
        data = self._preprocessed_data.get("data")
        if data is None:
            data = self._raw_data
        list_columns = self._list_columns()
        data = self._in_zoom(data, state, list_columns)
        df_pandas, data_hash = filter_and_collect_cached(
            data,
            self._filters,
            state,
            columns=self._columns(),
            filter_defaults=self._filter_defaults,
        )
        # List columns hold one entity's points per row (e.g. every peak of one
        # mass); spread them into one row per point now that only the selected
        # rows are left.
        if list_columns and len(df_pandas) > 0:
            df_pandas = df_pandas.explode(list_columns, ignore_index=True)
            df_pandas = df_pandas.dropna(subset=[self._x_column]).astype(
                {
                    c: "float64"
                    for c in (self._x_column, self._y_column, self._z_column)
                    if c in list_columns
                }
            )
        if self._max_points is not None and len(df_pandas) > self._max_points:
            # Most intense first would reorder traces: keep the original order
            keep = df_pandas[self._z_column].nlargest(self._max_points).index
            df_pandas = df_pandas.loc[sorted(keep)].reset_index(drop=True)
            data_hash = f"{data_hash}:top{self._max_points}"
        if not self._highlight:
            return {"plotData": df_pandas, "_hash": data_hash}
        # Split off the highlighted points; they are drawn as a trace of their own
        mask = None
        selected = []
        for identifier, column in self._highlight.items():
            value = state.get(identifier)
            if value is None:
                continue
            selected.append((identifier, value))
            match = df_pandas[column] == value
            mask = match if mask is None else (mask | match)
        if mask is None or len(df_pandas) == 0:
            highlighted = df_pandas.iloc[0:0]
        else:
            highlighted = df_pandas[mask]
            df_pandas = df_pandas[~mask]
        return {
            "plotData": df_pandas.reset_index(drop=True),
            "highlightData": {
                "x": highlighted[self._x_column].astype("float64").tolist(),
                "y": highlighted[self._y_column].astype("float64").tolist(),
                "z": highlighted[self._z_column].astype("float64").tolist(),
            },
            "_hash": f"{data_hash}:{selected!r}",
        }

    def _in_zoom(
        self, data: pl.LazyFrame, state: dict[str, Any], list_columns: list[str]
    ) -> pl.LazyFrame:
        """The points inside the zoom stored under ``zoom_identifier``."""
        if not self._zoom_identifier:
            return data
        zoom = normalize_zoom(state.get(self._zoom_identifier))
        if zoom is None:
            return data
        x_col, y_col = self._zoom_columns or (self._x_column, self._y_column)
        condition = None
        for axis, column in (("x", x_col), ("y", y_col)):
            if axis not in zoom or column in list_columns:
                continue
            lo, hi = zoom[axis]
            inside = pl.col(column).is_between(lo, hi)
            condition = inside if condition is None else condition & inside
        return data if condition is None else data.filter(condition)

    def _list_columns(self) -> list[str]:
        """Columns of the cached data that hold lists of points."""
        data = self._preprocessed_data.get("data")
        if data is None:
            data = self._raw_data
        if data is None:
            return []
        schema = data.collect_schema()
        return [
            column
            for column in self._columns()
            if column in schema.names() and isinstance(schema[column], pl.List)
        ]

    def _get_component_args(self) -> dict[str, Any]:
        args: dict[str, Any] = {
            "componentType": self._get_vue_component_name(),
            "xColumn": self._x_column,
            "yColumn": self._y_column,
            "zColumn": self._z_column,
            "mode": self._mode,
            "seriesColumn": self._series_column,
            "seriesNames": [[k, v] for k, v in self._series_names.items()],
            "seriesNameTemplate": self._series_name_template,
            "seriesColors": self._series_colors,
            "color": self._color,
            "traceColumn": self._trace_column,
            "title": self._title or "",
            # Lists keep the priority order of selection_titles through JSON
            "selectionTitles": [[k, v] for k, v in self._selection_titles.items()],
            "xLabel": self._x_label,
            "yLabel": self._y_label,
            "zLabel": self._z_label,
            "yDtick": self._y_dtick,
            "cameraEye": self._camera_eye,
            **({"aspectRatio": self._aspect_ratio} if self._aspect_ratio else {}),
            **({"cameraCenter": self._camera_center} if self._camera_center else {}),
            "showLegend": self._show_legend,
        }
        if self._highlight:
            args["highlight"] = self._highlight
            args["highlightName"] = self._highlight_name
            args["highlightColor"] = self._highlight_color
        if self._svg_filename:
            args["svgFilename"] = self._svg_filename
        if not self._title_bold:
            args["titleBold"] = False
        if not self._border:
            args["border"] = False
        # export_format='png' (older API) asks for PNG unless image_format is set
        legacy = "png" if self._export_format == "png" else None
        args.update(image_format_args(self._image_format or legacy))
        return args
