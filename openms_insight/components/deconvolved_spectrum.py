"""Deconvolved spectrum component: masses, their charge-state peaks and sequence tags."""

from typing import Any

import polars as pl

from ..core.base import BaseComponent
from ..core.measure import DEFAULT_MEASURE_TOLERANCE
from ..core.registry import register_component
from ..core.tag_ladder import ladder_steps
from ..preprocessing.filtering import filter_and_collect_cached

# What each view draws and what it is called
VIEWS: dict[str, dict[str, str]] = {
    "deconvolved": {"title": "Deconvolved Spectrum", "x_label": "Monoisotopic Mass"},
    "annotated": {"title": "Annotated Spectrum", "x_label": "m/z"},
    "ladder": {
        "title": "Deconvolved Spectrum with Sequence Tag",
        "x_label": "Monoisotopic Mass",
    },
}


@register_component("deconvolved_spectrum")
class DeconvolvedSpectrum(BaseComponent):
    """
    Spectrum plot for charge-state deconvolution results.

    One row of data per spectrum, with list columns: the deconvolved masses and
    their intensities, the raw peaks, and for each mass the raw peaks assigned to
    it (its signal peaks). The selected mass is an index into the mass list of the
    selected spectrum, held in ``mass_identifier``.

    Views:

    - ``'deconvolved'``: the masses as sticks; the selected mass is highlighted and
      labelled with its value. Clicking a mass selects it.
    - ``'annotated'``: the raw peaks; the signal peaks of the selected mass are
      highlighted and each charge state is labelled ``z=N`` at the intensity
      weighted mean m/z of its peaks. A toolbar toggle highlights the signal peaks
      of every mass.
    - ``'ladder'``: the masses, with a sequence tag drawn as a ladder: the tag's
      masses are highlighted and labelled, and arrows between consecutive masses
      carry the residue explaining the gap (hover: the mass difference). Clicking
      a ladder mass switches to its raw peaks as in ``'annotated'``; a back button
      returns. Set the tag at render time with :meth:`set_ladder`.

    With ``fragment_matches_identifier`` set to the identifier a
    ``ProteinSequenceView`` writes its matched fragment ions to, every view
    marks those ions on the spectrum the sequence view matched: the matched
    masses (and in the m/z views their signal peaks) are coloured by the end
    of the sequence they cover (N-terminal a/b/c, C-terminal x/y/z, internal)
    and labelled with the ion's name. The marks follow the sequence view: an
    edited sequence or modification, another ion type or tolerance redraws
    them. A toolbar toggle hides them.

    In the m/z views, :meth:`set_envelope` adds the theoretical isotope envelope
    of the selected mass as open circles on its raw peaks, so the fit of the
    observed peaks can be judged by eye.

    All views share the annotation toggle, the same zoom rules (the
    view fits the highlighted masses and narrows until their labels no longer
    overlap) and SVG export.

    Example:
        spectrum = DeconvolvedSpectrum(
            cache_id="deconv_spectrum",
            data=spectra,  # one row per scan, list columns
            filters={"scan": "scan_idx"},
            mass_identifier="mass",
            view="deconvolved",
        )
        spectrum(key="spectrum", state_manager=state_manager)
    """

    _supports_stepper = True

    _component_type: str = "deconvolved_spectrum"
    _render_features = (
        "measure",
        "measure_residues",
        "peak_labels",
        "image_format",
        "keep_zoom",
        "top_peak_labels",
        "zoom_identifier",
        "x_markers",
    )
    # One row holds a whole spectrum: keep row groups small so that selecting a
    # spectrum reads a few spectra rather than a large slice of the run.
    _parquet_row_group_size = 64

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
        view: str = "deconvolved",
        mass_identifier: str | None = None,
        mass_column: str = "masses",
        mass_intensity_column: str = "intensities",
        peak_mz_column: str | None = "peak_mz",
        peak_intensity_column: str | None = "peak_intensity",
        signal_column: str | None = "signal_peaks",
        title: str | None = None,
        styling: dict[str, Any] | None = None,
        config: dict[str, Any] | None = None,
        svg_filename: str = "spectrum",
        drilldown_title: str | None = None,
        measure: bool = True,
        measure_tolerance: float = DEFAULT_MEASURE_TOLERANCE,
        measure_residues: dict[str, float] | None = None,
        peak_labels: bool = True,
        image_format: str | None = None,
        keep_zoom: bool = False,
        top_peak_labels: int = 10,
        show_top_peak_labels: bool = False,
        fragment_matches_identifier: str | None = None,
        zoom_identifier: str | None = None,
        x_markers: dict[str, float] | list[dict[str, Any]] | None = None,
        x_marker_tolerance: float | None = None,
        **kwargs,
    ):
        """
        Initialize the DeconvolvedSpectrum component.

        Args:
            cache_id: Unique identifier for this component's cache (MANDATORY).
            data: Polars LazyFrame, one row per spectrum (see column arguments).
            data_path: Path to a parquet file with the data.
            filters: Mapping of identifier names to column names, normally
                selecting one spectrum, e.g. {'scan': 'scan_idx'}.
            filter_defaults: Default values for filters when state is None.
            interactivity: Not used; clicks set ``mass_identifier``.
            cache_path: Base path for cache storage.
            regenerate_cache: Rebuild the cache even if a matching one exists.
            view: 'deconvolved', 'annotated' or 'ladder' (see class docstring).
            mass_identifier: Selection identifier holding the index of the
                selected mass within the spectrum's mass list. None disables
                mass selection.
            mass_column: List column with the deconvolved masses.
            mass_intensity_column: List column with the mass intensities.
            peak_mz_column: List column with the raw peak m/z values. Needed for
                'annotated' and for drilling down in 'ladder'.
            peak_intensity_column: List column with the raw peak intensities.
            signal_column: List column with, per mass, the list of its signal
                peaks as [peak index, m/z, intensity, charge]. The m/z values
                must equal the raw peak m/z values they refer to.
            title: Plot title (default: the view's title).
            drilldown_title: Title while a ladder view shows the raw peaks of a
                mass (default: "Annotated Spectrum").
            styling: Colour overrides: highlightColor, selectedColor,
                unhighlightedColor, highlightHiddenColor, the fragment ion
                colours nTermColor, cTermColor and internalColor, and annotationColors
                (massButton, selectedMassButton, sequenceArrow,
                selectedSequenceArrow, background, buttonHover).
            config: Label layout overrides: xPosScalingFactor (27.5),
                xPosScalingThreshold (30).
            svg_filename: File name (without extension) of the image download;
                the extension follows the image format.
            measure: Show a "Measure" button in the mode bar (default True;
                False hides it). In measure mode, clicking two masses draws a
                bracket labelled with their difference ("Δmass 128.095 ≈ K"),
                matched to amino-acid residue masses as a neutral mass (1+
                only). Between raw peaks (the 'annotated' view, or a ladder
                drill-down) the difference is m/z and matched at 1+ and 2+. Esc
                cancels a half-finished measurement, clicking a label removes it
                and "Clear measurements" removes all; they are cleared when
                other data is plotted and are part of the image download. With
                measure mode off, clicks select masses as before. Render-time
                only: not part of the cache.
            measure_tolerance: Residue matching tolerance in Da per point
                (default 0.02); a difference matches within twice this.
            measure_residues: Extra named masses to match besides the 20
                standard residues, e.g. ``{"M(Oxidation)": 147.0354}``.
            peak_labels: Show a "Label peaks" button in the plot toolbar
                (default True; False hides it). In label mode, clicking a mass
                (or a raw peak) opens a text box for your own label (Enter
                keeps it, Esc closes); clicking a label changes it, and an
                empty text removes it. Labels are kept per spectrum while the
                plot is on the page and are included in the image download.
                Render-time only: not part of the cache.
            image_format: Format of the image download: 'svg', 'png', 'jpeg'
                or 'webp'. None (default) follows
                ``openms_insight.set_image_format()`` (default 'svg') when the
                component is drawn. Render-time only: not part of the cache.
            keep_zoom: Start with the zoom pinned (default False). The pin
                button in the mode bar keeps the zoomed x range when the plot
                gets new data, e.g. when another spectrum is selected; unpinned,
                each new spectrum is shown in full. Double-click still resets
                the zoom. Render-time only: not part of the cache.
            top_peak_labels: How many of the most intense peaks in view the
                "Label top peaks" button in the mode bar labels with their
                mass or m/z (default 10, at most 200; 0 removes the button). Peaks
                that carry an annotation or a fragment-ion label keep only that. The
                labels are placed again on every zoom, leaving out any that
                would overlap. Render-time only: not part of the cache.
            show_top_peak_labels: Start with those labels shown (default
                False). Render-time only: not part of the cache.
            fragment_matches_identifier: Identifier a ``ProteinSequenceView``
                writes its matched fragment ions to (its
                ``fragment_matches_identifier``). The ions are marked when the
                ``spectrum`` they were matched on equals this spectrum's value
                of its first filter column (or when either is unknown), so give
                the sequence view that column as ``spectrum_key_column``.
                Render-time only: not part of the cache.
            zoom_identifier: State identifier the plot keeps its zoom under,
                ``{"x": [lo, hi], "y": [lo, hi]}`` (default None: the zoom stays
                in the browser). The plot reports its ranges there after a zoom
                or pan and zooms to a value set there, e.g. by a saved view.
                Render-time only: not part of the cache.
            x_markers: Positions on the x axis (mass, or m/z in the raw-peak
                views) to mark, as ``{label: x}`` or a list of ``{'x', 'label',
                'color'}`` dicts (default None). Each gets a dotted guide in
                its own colour and its label; a Markers button hides them.
                Render-time only: not part of the cache.
            x_marker_tolerance: With a number (x units), the most intense
                mass or peak within it of a marker gets a dot and the marker's
                label (default None: guides only). Render-time only: not part
                of the cache.
            **kwargs: Additional configuration options.
        """
        if view not in VIEWS:
            raise ValueError(f"view must be one of {list(VIEWS)}, got {view!r}")
        self._view = view
        self._mass_identifier = mass_identifier
        self._mass_column = mass_column
        self._mass_intensity_column = mass_intensity_column
        self._peak_mz_column = peak_mz_column
        self._peak_intensity_column = peak_intensity_column
        self._signal_column = signal_column
        self._title = title
        self._styling = styling or {}
        self._plot_config = config or {}
        self._svg_filename = svg_filename
        self._drilldown_title = drilldown_title
        # Sequence tag drawn in the 'ladder' view (set per render, not cached)
        self._ladder: dict[str, Any] | None = None
        # Theoretical isotope envelope of one mass (set per render, not cached)
        self._envelope: dict[str, Any] | None = None
        # Isolation window marked in the m/z views (set per render, not cached)
        self._isolation_window: dict[str, float] | None = None
        # Groups of raw peaks coloured and labelled (set per render, not cached)
        self._peak_groups: list[dict[str, Any]] | None = None
        self._peak_group_legend: list[dict[str, str]] | None = None
        self._peak_group_identifier: str | None = None
        self._peak_group_selected_color: str | None = None

        # Render-time options, kept out of the cache config (see core/render_options.py)
        self._set_render_options(
            measure=measure,
            measure_tolerance=measure_tolerance,
            measure_residues=measure_residues,
            peak_labels=peak_labels,
            image_format=image_format,
            keep_zoom=keep_zoom,
            top_peak_labels=top_peak_labels,
            show_top_peak_labels=show_top_peak_labels,
            zoom_identifier=zoom_identifier,
            x_markers=x_markers,
            x_marker_tolerance=x_marker_tolerance,
        )

        # Render-time option, kept out of the cache config
        self._fragment_matches_identifier = fragment_matches_identifier

        super().__init__(
            cache_id=cache_id,
            data=data,
            data_path=data_path,
            filters=filters,
            filter_defaults=filter_defaults,
            interactivity=interactivity,
            cache_path=cache_path,
            regenerate_cache=regenerate_cache,
            view=view,
            mass_identifier=mass_identifier,
            mass_column=mass_column,
            mass_intensity_column=mass_intensity_column,
            peak_mz_column=peak_mz_column,
            peak_intensity_column=peak_intensity_column,
            signal_column=signal_column,
            title=title,
            styling=styling,
            config=config,
            svg_filename=svg_filename,
            drilldown_title=drilldown_title,
            **kwargs,
        )

    def _get_cache_config(self) -> dict[str, Any]:
        return {
            "view": self._view,
            "mass_identifier": self._mass_identifier,
            "mass_column": self._mass_column,
            "mass_intensity_column": self._mass_intensity_column,
            "peak_mz_column": self._peak_mz_column,
            "peak_intensity_column": self._peak_intensity_column,
            "signal_column": self._signal_column,
            "title": self._title,
            "styling": self._styling,
            "plot_config": self._plot_config,
            "svg_filename": self._svg_filename,
            # Only when set, so caches built without it keep their hash
            **(
                {"drilldown_title": self._drilldown_title}
                if self._drilldown_title
                else {}
            ),
        }

    def _restore_cache_config(self, config: dict[str, Any]) -> None:
        self._view = config.get("view", "deconvolved")
        self._mass_identifier = config.get("mass_identifier")
        self._mass_column = config.get("mass_column", "masses")
        self._mass_intensity_column = config.get("mass_intensity_column", "intensities")
        self._peak_mz_column = config.get("peak_mz_column")
        self._peak_intensity_column = config.get("peak_intensity_column")
        self._signal_column = config.get("signal_column")
        self._title = config.get("title")
        self._styling = config.get("styling") or {}
        self._plot_config = config.get("plot_config") or {}
        self._svg_filename = config.get("svg_filename", "spectrum")
        self._drilldown_title = config.get("drilldown_title")
        self._ladder = None
        self._envelope = None
        self._isolation_window = None
        self._peak_groups = None
        self._peak_group_legend = None
        self._peak_group_identifier = None
        self._peak_group_selected_color = None

    def _data_columns(self) -> list[str]:
        """Columns this view draws from (filter columns are added separately)."""
        columns = [self._mass_column, self._mass_intensity_column]
        if self._view != "deconvolved":
            columns += [
                c
                for c in (
                    self._peak_mz_column,
                    self._peak_intensity_column,
                    self._signal_column,
                )
                if c is not None
            ]
        return columns

    def _validate_mappings(self) -> None:
        super()._validate_mappings()
        if self._view != "deconvolved" and (
            self._peak_mz_column is None or self._peak_intensity_column is None
        ):
            raise ValueError(
                f"view '{self._view}' needs peak_mz_column and peak_intensity_column"
            )
        columns = self._raw_data.collect_schema().names()
        for column in self._data_columns():
            if column not in columns:
                raise ValueError(
                    f"Column '{column}' not found in data. Available columns: {columns}"
                )

    def _preprocess(self) -> None:
        data = self._raw_data
        keep = list(dict.fromkeys(self._data_columns() + list(self._filters.values())))
        data = data.select(keep)
        if self._filters:
            data = data.sort(list(self._filters.values()), maintain_order=True)
        self._preprocessed_data["data"] = data

    def _get_vue_component_name(self) -> str:
        return "PlotlyDeconvolvedSpectrum"

    def _get_data_key(self) -> str:
        return "plotData"

    def get_state_dependencies(self) -> list[str]:
        # The mass selection only changes highlighting, which Vue does: it must
        # not invalidate the data payload.
        return list(self._filters.keys())

    def _prepare_vue_data(self, state: dict[str, Any]) -> dict[str, Any]:
        data = self._preprocessed_data.get("data")
        if data is None:
            data = self._raw_data
        columns = list(
            dict.fromkeys(self._data_columns() + list(self._filters.values()))
        )
        df_pandas, data_hash = filter_and_collect_cached(
            data,
            self._filters,
            state,
            columns=columns,
            filter_defaults=self._filter_defaults,
        )
        # One spectrum is drawn: the first row left after filtering
        return {"plotData": df_pandas.head(1), "_hash": data_hash}

    def set_ladder(
        self,
        masses: list[float] | None,
        sequence: str = "",
        selected_index: int | None = None,
        key: Any = None,
    ) -> "DeconvolvedSpectrum":
        """
        Set the sequence tag drawn in the 'ladder' view for the next render.

        Args:
            masses: The tag's masses, as they appear in the spectrum's mass list
                (matched within 1e-5 Da). None or empty clears the ladder.
            sequence: The tag's residues, N- to C-terminal. Each gap between
                neighbouring masses is labelled with the residues its mass
                accounts for: one residue per gap for the usual tag (read
                backwards along the masses unless they clearly run forwards),
                several where a gap spans more (a long tag with fragments
                missing). Gaps the residues do not account for stay unlabelled.
            selected_index: Residue of the tag to emphasise (0-based along
                ``sequence``), or None; the gap holding it is emphasised.
            key: Identifies the tag. When it changes, the plot leaves a drilled
                down m/z view and clears the mass selection.

        Returns:
            Self for method chaining.
        """
        if not masses:
            self._ladder = None
        else:
            masses = [float(m) for m in masses]
            sequence = sequence or ""
            steps = ladder_steps(masses, sequence)
            selected_gap = None
            if steps is not None and selected_index is not None:
                selected_gap = next(
                    (
                        gap
                        for gap, (start, end) in enumerate(steps)
                        if start <= selected_index < end
                    ),
                    None,
                )
            self._ladder = {
                "masses": masses,
                "sequence": sequence,
                "selectedIndex": selected_index,
                "key": key,
                # The residues of each gap (masses[i] to masses[i + 1])
                "labels": (
                    [sequence[start:end] for start, end in steps]
                    if steps is not None
                    else [""] * (len(masses) - 1)
                ),
                "selectedGap": selected_gap,
            }
        return self

    def set_envelope(
        self,
        mass_index: int | None,
        peaks: list[dict[str, Any]] | None,
    ) -> "DeconvolvedSpectrum":
        """
        Set the theoretical isotope envelope drawn for the next render.

        The m/z views ('annotated', and 'ladder' drilled down to a mass) draw
        the peaks as open circles while the mass at ``mass_index`` is selected,
        and only once the zoom puts neighbouring isotopes of a peak's charge
        (1.00235 / charge m/z apart, or the nearest other peak without a
        charge) at least 8 pixels apart.

        Args:
            mass_index: Index of the mass in the spectrum's mass list (the value
                ``mass_identifier`` holds when it is selected). None clears the
                envelope.
            peaks: One dict per theoretical peak with ``mz`` and ``intensity``,
                and optionally ``charge`` and ``isotope`` (shown on hover).
                None or empty clears the envelope.

        Returns:
            Self for method chaining.
        """
        if mass_index is None or not peaks:
            self._envelope = None
            return self
        envelope: dict[str, Any] = {
            "massIndex": int(mass_index),
            "mzs": [float(p["mz"]) for p in peaks],
            "intensities": [float(p["intensity"]) for p in peaks],
        }
        for key, name in (("charge", "charges"), ("isotope", "isotopes")):
            if all(p.get(key) is not None for p in peaks):
                envelope[name] = [int(p[key]) for p in peaks]
        self._envelope = envelope
        return self

    def set_isolation_window(
        self,
        lower_mz: float | None,
        upper_mz: float | None = None,
        target_mz: float | None = None,
    ) -> "DeconvolvedSpectrum":
        """
        Mark an isolation window in the m/z views for the next render.

        The window is shaded from ``lower_mz`` to ``upper_mz``, with a dashed
        line at ``target_mz`` when given. Use it on a precursor (MS1) spectrum
        to show the m/z range isolated for a fragmentation spectrum. It is
        drawn in the m/z views only: ``'annotated'``, and ``'ladder'`` drilled
        down to a mass.

        Args:
            lower_mz: Lower edge of the window. None clears the window.
            upper_mz: Upper edge of the window.
            target_mz: Isolation target, or None.

        Returns:
            Self for method chaining.
        """
        if lower_mz is None or upper_mz is None or not upper_mz > lower_mz:
            self._isolation_window = None
        else:
            self._isolation_window = {
                "lower": float(lower_mz),
                "upper": float(upper_mz),
            }
            if target_mz is not None:
                self._isolation_window["target"] = float(target_mz)
        return self

    def set_peak_groups(
        self,
        groups: list[dict[str, Any]] | None,
        legend: list[tuple[str, str]] | None = None,
        identifier: str | None = None,
        selected_color: str | None = None,
    ) -> "DeconvolvedSpectrum":
        """
        Colour and label groups of raw peaks in the m/z views for the next render.

        A group is typically the charge states of one mass. Each group is a dict:

        - ``mzs``: m/z of its peaks; each is matched to the nearest drawn peak
          within 10 ppm. Groups may share peaks: a shared peak takes the
          colour of the first group, or of the selected one.
        - ``label``: text above the tallest peak of the group in view, or
          above its ``anchor_mz`` peak.
        - ``color``: colour of its peaks and label.
        - ``charges`` (optional): charge of each peak, written above the other
          peaks and after the label.
        - ``hover`` (optional): read-out of the group's peaks, else the label.
        - ``image`` (optional): a picture above the label, as an image URL or
          a ``data:`` URI (an SVG, for example).
        - ``anchor_mz`` (optional): the peak that carries the label and the
          picture while it is in view, instead of the tallest one.
        - ``id`` (optional): what a click on the group writes to
          ``identifier``; its position in the list when left out.

        A label that would overlap another one is lifted above it, with a
        dotted line down to its peak; one that no longer fits below the top of
        the plot is left out until the user zooms in. With ``identifier``, a
        click on a peak or a label of a group selects it (a click on a peak
        several groups share steps through them, a click on the selected
        group clears it); the selected group is drawn thicker and the others
        are dimmed. The groups are drawn while the annotations
        are shown, in ``'annotated'`` and in ``'ladder'`` drilled down.

        Args:
            groups: The groups. None or an empty list clears them.
            legend: ``(label, color)`` pairs drawn as swatches above the plot,
                saying what the colours mean.
            identifier: Selection identifier a click on a group sets to its
                ``id``. The group whose ``id`` it holds is shown selected.
            selected_color: Colour of the selected group's peaks and label in
                place of its own. With it, the other groups keep their colour
                instead of being dimmed, so every group stays highlighted and
                the selected one stands out by its colour.

        Returns:
            Self for method chaining.
        """
        cleaned: list[dict[str, Any]] = []
        for group in groups or []:
            mzs = [float(mz) for mz in group.get("mzs") or []]
            if not mzs:
                continue
            entry: dict[str, Any] = {
                "mzs": mzs,
                "label": str(group.get("label", "")),
                "color": str(group.get("color", "#E4572E")),
            }
            charges = group.get("charges")
            if charges is not None:
                if len(charges) != len(mzs):
                    raise ValueError("a peak group needs one charge per m/z")
                entry["charges"] = [None if z is None else int(z) for z in charges]
            for key in ("hover", "image"):
                if group.get(key):
                    entry[key] = str(group[key])
            if group.get("anchor_mz") is not None:
                entry["anchorMz"] = float(group["anchor_mz"])
            group_id = group.get("id", len(cleaned))
            entry["id"] = (
                group_id if isinstance(group_id, (int, str)) else str(group_id)
            )
            cleaned.append(entry)
        self._peak_groups = cleaned or None
        self._peak_group_legend = (
            [{"label": str(label), "color": str(color)} for label, color in legend]
            if legend and cleaned
            else None
        )
        self._peak_group_identifier = identifier if cleaned else None
        self._peak_group_selected_color = (
            str(selected_color) if selected_color and cleaned else None
        )
        return self

    def set_fragment_matches_identifier(
        self, identifier: str | None
    ) -> "DeconvolvedSpectrum":
        """Mark the fragment ions a ``ProteinSequenceView`` writes to ``identifier``.

        Not cached, so a view loaded from its cache can set it per render.
        See ``fragment_matches_identifier`` in the constructor.

        Returns:
            Self for method chaining.
        """
        self._fragment_matches_identifier = identifier
        return self

    def _get_component_args(self) -> dict[str, Any]:
        view = VIEWS[self._view]
        args: dict[str, Any] = {
            "componentType": self._get_vue_component_name(),
            "view": self._view,
            "title": self._title or view["title"],
            "massIdentifier": self._mass_identifier,
            "massColumn": self._mass_column,
            "massIntensityColumn": self._mass_intensity_column,
            "peakMzColumn": self._peak_mz_column,
            "peakIntensityColumn": self._peak_intensity_column,
            "signalColumn": self._signal_column,
            "styling": self._styling,
            "config": self._plot_config,
            "svgFilename": self._svg_filename,
            "ladder": self._ladder,
        }
        if self._envelope:
            args["envelope"] = self._envelope
        if self._drilldown_title:
            args["drilldownTitle"] = self._drilldown_title
        # Only when set, so the args of other callers stay as they were
        if self._isolation_window:
            args["isolationWindow"] = self._isolation_window
        if self._peak_groups:
            args["peakGroups"] = self._peak_groups
            if self._peak_group_legend:
                args["peakGroupLegend"] = self._peak_group_legend
            if self._peak_group_identifier:
                args["peakGroupIdentifier"] = self._peak_group_identifier
            if self._peak_group_selected_color:
                args["peakGroupSelectedColor"] = self._peak_group_selected_color
        if self._fragment_matches_identifier:
            args["fragmentMatchesIdentifier"] = self._fragment_matches_identifier
            # The spectrum is told apart by its first filter column, which is
            # always among the data sent to Vue
            args["spectrumKeyColumn"] = next(iter(self._filters.values()), None)
        args.update(self._render_option_args())
        return args
