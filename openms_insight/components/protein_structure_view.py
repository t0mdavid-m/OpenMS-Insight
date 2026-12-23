"""Protein structure view: fragment evidence of a sequence on its 3D structure."""

import hashlib
import json
from collections.abc import Callable
from typing import Any

import polars as pl

from ..core.registry import register_component
from .protein_sequence_view import ProteinSequenceView

STRUCTURE_STATUSES = ("ok", "loading", "missing", "unavailable")


@register_component("protein_structure_view")
class ProteinStructureView(ProteinSequenceView):
    """
    3D structure of a protein, coloured by the fragment evidence of a sequence entry.

    Takes the same data as ``ProteinSequenceView`` (one row per sequence entry
    with its spectrum) and draws the entry's fragmentation sites on a structure
    (PDB or mmCIF) with 3Dmol.js: one residue per terminal ion, in the sequence
    view's colours (a/x green, b/y blue, c/z red), and both cleavage sites of
    each annotated internal fragment. Modified residues carry the sequence
    view's dotted pattern and a label, residues outside
    ``start_position``..``end_position`` are not shown. The
    sequence is aligned to the structure's chains, so structures with their
    own residue numbering work too. Clicking a residue sets ``aa_identifier``,
    so residue selection is shared with a sequence view.

    The structure itself is given per render with ``set_structure()``, since
    where it comes from (a database download, an upload) is up to the app.
    With a handler set by ``on_structure_action()``, the view has buttons to
    upload a structure file for the entry and to remove an uploaded one; the
    app stores them. A structure that lists ``sources`` (e.g. a predicted
    model and experimental entries of the protein) gets a selector to switch
    between them; the handler is told which one was picked.

    Example:
        view = ProteinStructureView(
            cache_id="structure_view",
            data=identifications,
            filters={"protein": "hit_index"},
            aa_identifier="aa",
        )
        view.set_structure({"status": "ok", "format": "pdb", "data": pdb_text,
                            "accession": "P60844", "label": "AlphaFold DB model"})
        view(key="structure_view", state_manager=state_manager)
    """

    _component_type: str = "protein_structure_view"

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
        mass_column: str | None = "masses",
        aa_identifier: str | None = None,
        fragment_identifier: str | None = None,
        settings: dict[str, Any] | None = None,
        title: str | None = "Structure View",
        empty_message: str = "Select an entry to show its structure.",
        viewer_height: int = 480,
        float_precision: str = "float64",
        image_format: str | None = None,
        svg_filename: str | None = None,
        **kwargs,
    ):
        """
        Initialize the ProteinStructureView component.

        Args:
            cache_id: Unique identifier for this component's cache (MANDATORY).
            data: Polars LazyFrame, one row per sequence entry (see
                ``ProteinSequenceView``).
            data_path: Path to a parquet file with the data.
            filters: Mapping of identifier names to column names selecting the
                entry to show, e.g. {'protein': 'hit_index'}.
            filter_defaults: Default values for filters when state is None.
            interactivity: Not used; clicks set ``aa_identifier``.
            cache_path: Base path for cache storage.
            regenerate_cache: Rebuild the cache even if a matching one exists.
            mass_column: List column with the spectrum's deconvolved masses,
                matched against the theoretical fragment masses when the entry
                has no ``annotated_fragments``.
            aa_identifier: Identifier holding the selected residue (0-based).
            fragment_identifier: Identifier holding a fragment selected in a
                ``ProteinSequenceView`` (its ``fragment_identifier``): its
                cleavage sites are marked, the rest of the protein faded and
                the view centred on it.
            settings: Fragment settings as for ``ProteinSequenceView``
                (``tolerance``, ``tolerance_unit``, ``ion_types``,
                ``fragmentation``).
            title: Title above the view (None: no title).
            empty_message: Shown while no entry is selected.
            viewer_height: Height of the 3D viewer in pixels.
            float_precision: Masses are compared at ppm level, so they are kept
                as Float64 by default.
            image_format: Format of the image download (the 3D scene
                has no vector form: 'svg' saves a PNG): 'svg', 'png', 'jpeg'
                or 'webp'. None (default) follows
                ``openms_insight.set_image_format()`` (default 'svg') when the
                component is drawn. Render-time only: not part of the cache.
            svg_filename: File name (without extension) of the image
                download (default: the title). Render-time only: not part of
                the cache.
            **kwargs: Additional configuration options.
        """
        self._empty_message = empty_message
        # Render-time: the name of the image download (default: the accession)
        self._structure_filename = svg_filename
        self._viewer_height = viewer_height
        # Structure shown with the next render (set per render, not cached)
        self._structure: dict[str, Any] | None = None
        # Handler of uploads and removals (set per render, not cached)
        self._structure_handler: Callable[[dict[str, Any]], Any] | None = None
        # Further entries drawn on other chains (set per render, not cached)
        self._partners: list[dict[str, Any]] = []
        super().__init__(
            cache_id=cache_id,
            data=data,
            data_path=data_path,
            filters=filters,
            filter_defaults=filter_defaults,
            interactivity=interactivity,
            cache_path=cache_path,
            regenerate_cache=regenerate_cache,
            mass_column=mass_column,
            precursor_mass_column=None,
            aa_identifier=aa_identifier,
            fragment_identifier=fragment_identifier,
            settings=settings,
            title=title,
            float_precision=float_precision,
            empty_message=empty_message,
            viewer_height=viewer_height,
            image_format=image_format,
            **kwargs,
        )

    def _get_cache_config(self) -> dict[str, Any]:
        config = super()._get_cache_config()
        config["empty_message"] = self._empty_message
        config["viewer_height"] = self._viewer_height
        return config

    def _restore_cache_config(self, config: dict[str, Any]) -> None:
        super()._restore_cache_config(config)
        self._empty_message = config.get(
            "empty_message", "Select an entry to show its structure."
        )
        self._viewer_height = config.get("viewer_height", 480)
        self._structure = None
        self._structure_handler = None
        self._partners = []

    def _get_vue_component_name(self) -> str:
        return "ProteinStructureView"

    def set_structure(self, structure: dict[str, Any] | None) -> "ProteinStructureView":
        """
        Structure to show with the next render.

        Args:
            structure: None (nothing to show yet) or a dict with ``status``:
                'ok' with ``format`` ('pdb' or 'cif') and ``data`` (the file's
                text); 'loading' while the structure is being fetched, drawn as
                a loading bar with ``message`` (what is loading) and
                ``progress`` (0 to 1; leave it out when the size is not known
                yet, for a bar that runs without end); or 'missing' /
                'unavailable' with a ``message`` shown in its place. Optional: ``accession`` (names the PNG download),
                ``label`` (source line below the viewer), ``url`` (links the
                label), ``source`` ('upload' shows the remove button),
                ``upload_error`` (why the last upload was rejected),
                ``sources`` (structures to switch between: a list of
                {'id', 'label', 'subtitle'?}, shown as a selector when it has
                two or more) and ``source_id`` (the id of the one shown).

        Returns:
            Self for method chaining.
        """
        if structure is not None:
            status = structure.get("status")
            if status not in STRUCTURE_STATUSES:
                raise ValueError(
                    f"structure status must be one of {STRUCTURE_STATUSES}, got {status!r}"
                )
            if status == "ok" and structure.get("format") not in ("pdb", "cif"):
                raise ValueError(
                    "a structure with status 'ok' needs format 'pdb' or 'cif'"
                )
            progress = structure.get("progress")
            if (
                status == "loading"
                and progress is not None
                and not (isinstance(progress, (int, float)) and 0 <= progress <= 1)
            ):
                raise ValueError(
                    "a loading structure's progress must be between 0 and 1"
                )
            sources = structure.get("sources")
            if sources is not None and not all(
                isinstance(s, dict) and s.get("id") and s.get("label") for s in sources
            ):
                raise ValueError("every structure source needs an 'id' and a 'label'")
        self._structure = structure
        return self

    def set_partners(
        self, partners: list[dict[str, Any]] | None
    ) -> "ProteinStructureView":
        """
        Further entries of the data to draw on other chains of the structure
        with the next render, e.g. the other proteins of a complex that were
        identified from the same spectrum.

        Each partner's sequence is aligned to the chains the selected entry
        does not take, and the chains it maps to are coloured by its own
        fragment evidence, as the entry's chains are. Partners that match no
        chain stay grey, like any other chain.

        Args:
            partners: None or a list of {'where': {column: value, ...},
                'label': str}: ``where`` picks the partner's row of the data
                (the first one matching every column; the columns must be
                among the filter, sequence or spectrum columns), ``label``
                names it in the hover text and legend.

        Returns:
            Self for method chaining.
        """
        checked: list[dict[str, Any]] = []
        for partner in partners or []:
            where = partner.get("where") if isinstance(partner, dict) else None
            if not isinstance(where, dict) or not where:
                raise ValueError("every partner needs a non-empty 'where' mapping")
            checked.append(
                {"where": dict(where), "label": str(partner.get("label") or "")}
            )
        self._partners = checked
        return self

    def _partner_row(self, where: dict[str, Any]) -> dict[str, Any] | None:
        data = self._preprocessed_data.get("data")
        if data is None:
            data = self._raw_data
        if data is None:
            return None
        if isinstance(data, pl.DataFrame):
            data = data.lazy()
        columns = data.collect_schema().names()
        for column, value in where.items():
            if column not in columns:
                return None
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            data = data.filter(pl.col(column) == value)
        rows = data.head(1).collect().to_dicts()
        return rows[0] if rows else None

    def _partner_payload(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for partner in self._partners:
            row = self._partner_row(partner["where"])
            if row is None:
                continue
            sequence_data, spectrum_data = self._row_payload(row)
            if sequence_data is None:
                continue
            out.append(
                {
                    "label": partner["label"],
                    "sequenceData": sequence_data,
                    "spectrumData": spectrum_data,
                }
            )
        return out

    def on_structure_action(
        self, handler: Callable[[dict[str, Any]], Any] | None
    ) -> "ProteinStructureView":
        """
        Let the user upload a structure file for the entry, remove an
        uploaded one, or switch between the structure's ``sources``, from
        the view.

        Args:
            handler: Called once per action with {'op': 'upload', 'accession',
                'name', 'data'} (the file's text), {'op': 'remove',
                'accession'} or {'op': 'source', 'accession', 'source'} (the
                id of the picked source); ``accession`` is the shown
                structure's. Returns
                True if the page should rerun to show the result (e.g. the
                stored file, or an ``upload_error`` for ``set_structure``).
                None: no upload or remove buttons.

        Returns:
            Self for method chaining.
        """
        self._structure_handler = handler
        return self

    def _handle_event(self, event: dict[str, Any]) -> bool:
        if self._structure_handler is None or event.get("type") != "structure":
            return False
        action = {
            k: event[k]
            for k in ("op", "accession", "name", "data", "source")
            if k in event
        }
        return bool(self._structure_handler(action))

    def _get_render_key(self) -> str | None:
        # The structure's text can be large: hash its identity, not the text
        structure = self._structure
        if structure is None and not self._partners:
            return None
        key: dict[str, Any] = {"partners": self._partners}
        if structure is not None:
            text = structure.get("data") or ""
            key["structure"] = {
                **{k: v for k, v in structure.items() if k != "data"},
                "data": hashlib.md5(text.encode()).hexdigest(),
            }
        return hashlib.md5(
            json.dumps(key, sort_keys=True, default=str).encode()
        ).hexdigest()

    def _prepare_vue_data(self, state: dict[str, Any]) -> dict[str, Any]:
        data = super()._prepare_vue_data(state)
        data["structure"] = self._structure
        partners = self._partner_payload()
        data["partners"] = partners
        data["_hash"] = hashlib.md5(
            json.dumps(
                [data["_hash"], self._get_render_key(), partners],
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest()
        return data

    def _get_component_args(self) -> dict[str, Any]:
        args = super()._get_component_args()
        args.update(
            {
                "emptyMessage": self._empty_message,
                "viewerHeight": self._viewer_height,
                "structureUploads": self._structure_handler is not None,
            }
        )
        # The sequence view's default name ("sequence") does not fit a structure
        args.pop("svgFilename", None)
        if self._structure_filename:
            args["svgFilename"] = self._structure_filename
        return args
