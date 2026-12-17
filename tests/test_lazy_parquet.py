"""Render paths read only what they show.

Every component writes its data to a parquet cache and reads it back as a
``scan_parquet`` LazyFrame. A render (``_prepare_vue_data``) must push its
filter, page slice and column projection into that scan, so the rows it
materializes are bounded by what the view shows (one scan's peaks, one table
page, one downsampled heatmap level), never by the size of the dataset.

The tests below build a cache from a synthetic table that is large compared
with any single view, then count the rows of every DataFrame a render
materializes through ``LazyFrame.collect``, ``polars.collect_all``,
``polars.read_parquet`` or ``polars.read_ipc``. A regression that collects the
whole cache and filters it in memory fails here. They also forbid eager
parquet reads anywhere in the package outside an explicit allow-list.

Sizes stay small enough for the whole module to run in a few seconds.
"""

from __future__ import annotations

import ast
import contextlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from openms_insight import (
    DeconvolvedSpectrum,
    Heatmap,
    LinePlot,
    MirrorPlot,
    PeakMap,
    Plot3D,
    ProteinSequenceView,
    SequenceView,
    SeriesPlot,
    Table,
    VolcanoPlot,
)

N_ROWS = 60_000  # rows of the flat (one row per peak) tables
PER_KEY = 100  # rows per filter value: what one filtered view shows
N_KEYS = N_ROWS // PER_KEY
N_NESTED = 2_000  # rows of the nested (one row per scan / hit) tables

# A filtered render may read its own rows plus a little slack; a full read of
# the cache is N_ROWS and fails by a wide margin.
FILTERED_BUDGET = 5 * PER_KEY


class MaterializedRows:
    """Record the height of every DataFrame materialized while active."""

    def __init__(self) -> None:
        self.heights: list[int] = []

    @property
    def max(self) -> int:
        return max(self.heights, default=0)

    def _record(self, result: Any) -> Any:
        if isinstance(result, pl.DataFrame):
            self.heights.append(result.height)
        elif isinstance(result, (list, tuple)):
            for item in result:
                self._record(item)
        return result

    @contextlib.contextmanager
    def watch(self):
        mp = pytest.MonkeyPatch()
        original_collect = pl.LazyFrame.collect
        original_collect_all = pl.collect_all
        original_read_parquet = pl.read_parquet
        original_read_ipc = pl.read_ipc

        def collect(lf, *args, **kwargs):
            return self._record(original_collect(lf, *args, **kwargs))

        def collect_all(*args, **kwargs):
            return self._record(original_collect_all(*args, **kwargs))

        def read_parquet(*args, **kwargs):
            return self._record(original_read_parquet(*args, **kwargs))

        def read_ipc(*args, **kwargs):
            return self._record(original_read_ipc(*args, **kwargs))

        mp.setattr(pl.LazyFrame, "collect", collect)
        mp.setattr(pl, "collect_all", collect_all)
        mp.setattr(pl, "read_parquet", read_parquet)
        mp.setattr(pl, "read_ipc", read_ipc)
        try:
            yield self
        finally:
            mp.undo()


# --- synthetic sources -------------------------------------------------------


@pytest.fixture(scope="module")
def sources(tmp_path_factory) -> dict[str, Path]:
    """Parquet sources large compared with any one view, in many row groups."""
    root = tmp_path_factory.mktemp("lazy_sources")
    idx = pl.int_range(0, N_ROWS, eager=True)

    peaks = pl.DataFrame(
        {
            "peak_id": idx,
            "scan_idx": idx // PER_KEY,
            "mass": (idx % 997).cast(pl.Float64) * 2.0 + 100.0,
            "intensity": ((idx * 7919) % 10_007).cast(pl.Float64) + 1.0,
            "rt": (idx // PER_KEY).cast(pl.Float64) * 0.1,
            "annotation": pl.repeat("", N_ROWS, eager=True),
            "highlight": (idx % 7) == 0,
            "kind": (idx % 2).replace_strict({0: "a", 1: "b"}, return_dtype=pl.String),
        }
    )
    volcano = pl.DataFrame(
        {
            "protein_id": idx,
            "group": idx // PER_KEY,
            "log2FC": ((idx % 801).cast(pl.Float64) - 400.0) / 100.0,
            "pvalue": ((idx % 9973).cast(pl.Float64) + 1.0) / 10_000.0,
            "label": idx.cast(pl.String),
        }
    )
    k = pl.int_range(0, N_NESTED, eager=True)
    plot3d = pl.DataFrame(
        {
            "scan_idx": k,
            "mass_idx": pl.repeat(-1, N_NESTED, eager=True),
            "kind": pl.repeat("Signal", N_NESTED, eager=True),
            "mass": [[1000.0, 1001.0]] * N_NESTED,
            "charge": [[5.0, 6.0]] * N_NESTED,
            "intensity": [[10.0, 20.0]] * N_NESTED,
        }
    )
    spectra = pl.DataFrame(
        {
            "scan_idx": k,
            "masses": [[1000.0, 2000.0]] * N_NESTED,
            "intensities": [[10.0, 20.0]] * N_NESTED,
            "peak_mz": [[201.0, 251.0, 401.0]] * N_NESTED,
            "peak_intensity": [[1.0, 2.0, 3.0]] * N_NESTED,
            "signal_peaks": [[[[0.0, 201.0, 1.0, 5.0]], [[2.0, 401.0, 3.0, 5.0]]]]
            * N_NESTED,
        }
    )
    proteins = pl.DataFrame(
        {
            "hit_index": k,
            "sequence": [list("PEPTIDE")] * N_NESTED,
            "theoretical_mass": pl.repeat(799.36, N_NESTED, eager=True),
            "coverage": [[0.0] * 7] * N_NESTED,
            "maxCoverage": pl.repeat(0.0, N_NESTED, eager=True),
            "fragment_masses_b": [[[98.06]] * 7] * N_NESTED,
            "fragment_masses_y": [[[148.06]] * 7] * N_NESTED,
            "start_position": pl.repeat(0, N_NESTED, eager=True),
            "end_position": pl.repeat(6, N_NESTED, eager=True),
            "observed_mass": pl.repeat(799.4, N_NESTED, eager=True),
            "masses": [[98.06, 148.06]] * N_NESTED,
            "precursor_mass": pl.repeat(799.4, N_NESTED, eager=True),
        }
    )
    sequences = pl.DataFrame(
        {
            "scan_idx": k,
            "sequence": pl.repeat("PEPTIDER", N_NESTED, eager=True),
            "precursor_charge": pl.repeat(2, N_NESTED, eager=True),
        }
    )

    out = {}
    for name, df in {
        "peaks": peaks,
        "volcano": volcano,
        "plot3d": plot3d,
        "spectra": spectra,
        "proteins": proteins,
        "sequences": sequences,
    }.items():
        path = root / f"{name}.parquet"
        df.write_parquet(path, row_group_size=5_000)
        out[name] = path
    return out


def scan(sources, name: str) -> pl.LazyFrame:
    return pl.scan_parquet(sources[name])


# --- cases -------------------------------------------------------------------

STATE = {"scan": 7, "scan2": 8, "peak": 723, "prot": 77, "hit": 5}

# (id, builder(sources, cache_path) -> component, render budget in rows)
Case = tuple[str, Callable[[dict, str], Any], int]

CASES: list[Case] = [
    (
        "Table filtered",
        lambda s, c: Table(
            cache_id="table_f",
            data=scan(s, "peaks"),
            cache_path=c,
            filters={"scan": "scan_idx"},
            interactivity={"peak": "peak_id"},
            index_field="peak_id",
        ),
        FILTERED_BUDGET,
    ),
    (
        "Table paged",
        lambda s, c: Table(
            cache_id="table_p",
            data=scan(s, "peaks"),
            cache_path=c,
            interactivity={"peak": "peak_id"},
            index_field="peak_id",
            page_size=100,
        ),
        FILTERED_BUDGET,
    ),
    (
        "Table filtered without pagination",
        lambda s, c: Table(
            cache_id="table_np",
            data=scan(s, "peaks"),
            cache_path=c,
            filters={"scan": "scan_idx"},
            index_field="peak_id",
            pagination=False,
        ),
        FILTERED_BUDGET,
    ),
    (
        "LinePlot",
        lambda s, c: LinePlot(
            cache_id="line",
            data=scan(s, "peaks"),
            cache_path=c,
            filters={"scan": "scan_idx"},
            interactivity={"peak": "peak_id"},
            x_column="mass",
            y_column="intensity",
            highlight_column="highlight",
            annotation_column="annotation",
        ),
        FILTERED_BUDGET,
    ),
    (
        "MirrorPlot",
        lambda s, c: MirrorPlot(
            cache_id="mirror",
            data=scan(s, "peaks"),
            cache_path=c,
            filters_top={"scan": "scan_idx"},
            filters_bottom={"scan2": "scan_idx"},
            x_column="mass",
            y_column="intensity",
        ),
        FILTERED_BUDGET,
    ),
    (
        "SeriesPlot",
        lambda s, c: SeriesPlot(
            cache_id="series",
            data=scan(s, "peaks"),
            cache_path=c,
            filters={"scan": "scan_idx"},
            x_column="mass",
            y_column="intensity",
            series_column="kind",
        ),
        FILTERED_BUDGET,
    ),
    (
        "VolcanoPlot filtered",
        lambda s, c: VolcanoPlot(
            cache_id="volcano_f",
            data=scan(s, "volcano"),
            cache_path=c,
            filters={"scan": "group"},
            log2fc_column="log2FC",
            pvalue_column="pvalue",
            label_column="label",
            interactivity={"prot": "protein_id"},
        ),
        FILTERED_BUDGET,
    ),
    (
        "Heatmap",
        lambda s, c: Heatmap(
            cache_id="heatmap",
            data=scan(s, "peaks"),
            cache_path=c,
            x_column="rt",
            y_column="mass",
            intensity_column="intensity",
            interactivity={"peak": "peak_id"},
            min_points=2_000,
        ),
        # One downsampled level: about 2 x min_points.
        3 * 2_000,
    ),
    (
        "Heatmap filtered",
        lambda s, c: Heatmap(
            cache_id="heatmap_f",
            data=scan(s, "peaks"),
            cache_path=c,
            x_column="rt",
            y_column="mass",
            intensity_column="intensity",
            filters={"scan": "scan_idx"},
            min_points=2_000,
        ),
        FILTERED_BUDGET,
    ),
    (
        "PeakMap",
        lambda s, c: PeakMap(
            cache_id="peakmap",
            data=scan(s, "peaks"),
            cache_path=c,
            x_column="rt",
            y_column="mass",
            intensity_column="intensity",
            min_points=2_000,
        ),
        3 * 2_000,
    ),
    (
        "Plot3D",
        lambda s, c: Plot3D(
            cache_id="plot3d",
            data=scan(s, "plot3d"),
            cache_path=c,
            x_column="mass",
            y_column="charge",
            z_column="intensity",
            series_column="kind",
            filters={"scan": "scan_idx"},
        ),
        FILTERED_BUDGET,
    ),
    (
        "DeconvolvedSpectrum",
        lambda s, c: DeconvolvedSpectrum(
            cache_id="deconv",
            data=scan(s, "spectra"),
            cache_path=c,
            filters={"scan": "scan_idx"},
            view="annotated",
        ),
        FILTERED_BUDGET,
    ),
    (
        "ProteinSequenceView",
        lambda s, c: ProteinSequenceView(
            cache_id="protein",
            data=scan(s, "proteins"),
            cache_path=c,
            filters={"hit": "hit_index"},
        ),
        FILTERED_BUDGET,
    ),
    (
        "SequenceView",
        lambda s, c: SequenceView(
            cache_id="sequence",
            sequence_data=scan(s, "sequences"),
            peaks_data=scan(s, "peaks"),
            cache_path=c,
            filters={"scan": "scan_idx"},
            interactivity={"peak": "peak_id"},
        ),
        FILTERED_BUDGET,
    ),
]


@pytest.mark.parametrize(
    "builder,budget", [(b, n) for _, b, n in CASES], ids=[c[0] for c in CASES]
)
def test_render_materializes_only_the_view(
    builder, budget, sources, temp_cache_dir, mock_streamlit
):
    """One render reads the rows it shows, not the whole cached dataset."""
    component = builder(sources, str(temp_cache_dir))
    rows = MaterializedRows()
    with rows.watch():
        component._prepare_vue_data(dict(STATE))
    assert rows.max <= budget, (
        f"{type(component).__name__} materialized {rows.max} rows in one render "
        f"(budget {budget}, dataset {N_ROWS}); push the filter, slice or column "
        "projection into the parquet scan before collect()"
    )


@pytest.mark.parametrize("shape", ["box", "lasso"])
def test_region_selection_reads_only_its_bounding_box(shape, sources):
    """A box or lasso drawn on a plot loads only the points that can be in it."""
    from openms_insight.core.multi_select import values_in_region

    # Scans 5 to 7 (rt 0.5 to 0.7), every mass.
    if shape == "box":
        region = {"type": "box", "x": [0.45, 0.75], "y": [0.0, 5_000.0]}
    else:
        region = {
            "type": "lasso",
            "x": [0.45, 0.75, 0.75, 0.45],
            "y": [0.0, 0.0, 5_000.0, 5_000.0],
        }
    rows = MaterializedRows()
    with rows.watch():
        picked = values_in_region(
            scan(sources, "peaks"), "rt", "mass", "scan_idx", region
        )
    assert picked == [5, 6, 7]
    assert rows.max <= FILTERED_BUDGET


def test_guard_catches_a_full_collect(sources):
    """The counter sees a whole-table collect (so the budgets above mean something)."""
    rows = MaterializedRows()
    with rows.watch():
        scan(sources, "peaks").collect()
    assert rows.max == N_ROWS


def test_cache_is_scanned_lazily(sources, temp_cache_dir, mock_streamlit):
    """A component rebuilt from its cache holds scans, not loaded tables."""
    Table(
        cache_id="table_lazy",
        data=scan(sources, "peaks"),
        cache_path=str(temp_cache_dir),
        index_field="peak_id",
    )
    rebuilt = Table(cache_id="table_lazy", cache_path=str(temp_cache_dir))
    frames = [
        v for v in rebuilt._preprocessed_data.values() if isinstance(v, pl.DataFrame)
    ]
    assert not frames, "cached tables must come back as LazyFrames"


# --- static check: no eager parquet reads in the package ---------------------

PACKAGE = Path(__file__).resolve().parent.parent / "openms_insight"

# Eager readers that load a whole file. A file may use them only when listed
# here with the reason; everything else goes through (storage.)scan_parquet.
EAGER_READERS = {"read_parquet", "read_ipc", "read_csv", "read_json"}
ALLOWED_EAGER_READS: dict[str, str] = {}


def _eager_reads(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in EAGER_READERS
        ):
            found.append(f"{path.name}:{node.lineno} {node.func.attr}")
    return found


def test_package_reads_parquet_lazily():
    offenders = []
    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(PACKAGE).as_posix()
        if rel in ALLOWED_EAGER_READS:
            continue
        offenders += _eager_reads(path)
    assert not offenders, (
        "eager reads load whole files into memory; use scan_parquet with "
        "filter/select pushdown instead (or allow-list with a reason): "
        + ", ".join(offenders)
    )
