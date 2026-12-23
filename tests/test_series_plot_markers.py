"""SeriesPlot's x markers and shaded x window: render-time options, not part of the cache."""

import json

import polars as pl
import pytest

from openms_insight import SeriesPlot


@pytest.fixture
def chromatogram() -> pl.LazyFrame:
    return pl.LazyFrame(
        {
            "scan": [1, 2, 3],
            "rt": [1.0, 2.0, 3.0],
            "tic": [10.0, 30.0, 20.0],
        }
    )


def _plot(data, cache_dir, cache_id="chrom", **kwargs) -> SeriesPlot:
    return SeriesPlot(
        cache_id=cache_id,
        data=data,
        x_column="rt",
        y_column="tic",
        mode="lines",
        cache_path=str(cache_dir),
        **kwargs,
    )


def test_off_by_default(mock_streamlit, temp_cache_dir, chromatogram):
    args = _plot(chromatogram, temp_cache_dir)._get_component_args()
    assert "xMarkers" not in args
    assert "windowIdentifier" not in args


def test_markers_sorted_by_x(mock_streamlit, temp_cache_dir, chromatogram):
    args = _plot(
        chromatogram,
        temp_cache_dir,
        x_markers=[{"x": 2.5, "label": "MS2", "color": "red"}, {"x": 1.5}],
    )._get_component_args()
    assert args["xMarkers"] == [
        {"x": 1.5, "label": ""},
        {"x": 2.5, "label": "MS2", "color": "red"},
    ]
    assert args["xMarkerTolerance"] is None


def test_bad_markers_raise(mock_streamlit, temp_cache_dir, chromatogram):
    with pytest.raises(ValueError, match="x marker"):
        _plot(chromatogram, temp_cache_dir, x_markers=[{"x": "late"}])


def test_window(mock_streamlit, temp_cache_dir, chromatogram):
    args = _plot(
        chromatogram, temp_cache_dir, window_identifier="heatmap_zoom"
    )._get_component_args()
    assert args["windowIdentifier"] == "heatmap_zoom"
    assert (args["windowTolerance"], args["windowToleranceUnit"]) == (0.01, "Da")
    with pytest.raises(ValueError, match="window_identifier"):
        _plot(chromatogram, temp_cache_dir, cache_id="bad", window_identifier="")


def test_not_part_of_the_cache(mock_streamlit, temp_cache_dir, chromatogram):
    off = _plot(chromatogram, temp_cache_dir, cache_id="same")
    with open(off._get_manifest_path()) as f:
        before = json.load(f)
    on = _plot(
        chromatogram,
        temp_cache_dir,
        cache_id="same",
        x_markers={"Spectrum": 2.0},
        window_identifier="heatmap_zoom",
    )
    with open(on._get_manifest_path()) as f:
        after = json.load(f)
    assert before == after
    assert "marker" not in json.dumps(after).lower()
    assert "window" not in json.dumps(after)
