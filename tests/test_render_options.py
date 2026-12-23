"""Shared render-time options (core/render_options.py): one table for all components.

Contract tests over every component: each feature a component lists is a
constructor argument, reaches Vue, leaves the cache alone, and an option of a
feature the component lacks warns instead of being stored silently.
"""

import inspect
import json
import warnings

import pytest
from component_cases import COMPONENT_CASES, COMPONENT_IDS, build_kwargs

from openms_insight import (
    DeconvolvedSpectrum,
    MirrorPlot,
    ProteinStructureView,
    SequenceView,
)
from openms_insight.core.registry import list_registered_components
from openms_insight.core.render_options import (
    OPTION_FEATURE,
    RENDER_FEATURES,
)

COMPONENT_CLASSES = sorted(
    set(list_registered_components().values()), key=lambda cls: cls.__name__
)

# A value other than the default for each option, and a Vue key it shows in
VALUES = {
    "image_format": ("png", "imageFormat"),
    "measure": (False, "measure"),
    "measure_tolerance": (0.05, None),
    "measure_residues": ({"X": 100.0}, None),
    "zoom_identifier": ("zoom@view", "zoomIdentifier"),
    "keep_zoom": (True, "keepZoom"),
    "relative_intensity": (True, "relativeIntensity"),
    "peak_labels": (False, "peakLabels"),
    "top_peak_labels": (5, "topPeakLabels"),
    "show_top_peak_labels": (True, "showTopPeakLabels"),
    "x_markers": ({"a": 100.0}, "xMarkers"),
    "x_marker_tolerance": (0.5, "xMarkerTolerance"),
    "window_identifier": ("window", "windowIdentifier"),
    "window_tolerance": ("10 ppm", None),
    "usi": ("mzspec:PXD000561:run:scan:{scan}", "usi"),
}


@pytest.fixture
def make(mock_streamlit, temp_cache_dir, request):
    def _make(case, cache_id="render", **overrides):
        ComponentClass, data_fixture, extra_kwargs, fixture_kwargs = case
        kwargs = build_kwargs(request, extra_kwargs, fixture_kwargs)
        kwargs.update(overrides)
        return ComponentClass(
            cache_id=f"{ComponentClass.__name__}_{cache_id}",
            data=request.getfixturevalue(data_fixture),
            cache_path=str(temp_cache_dir),
            **kwargs,
        )

    return _make


def test_every_option_has_a_test_value():
    assert set(VALUES) == set(OPTION_FEATURE)


@pytest.mark.parametrize("cls", COMPONENT_CLASSES, ids=lambda c: c.__name__)
def test_listed_features_are_constructor_arguments(cls):
    """A listed feature is taken by name, so that IDEs and docs show it."""
    parameters = inspect.signature(cls.__init__).parameters
    for name in cls._render_features:
        assert name in RENDER_FEATURES
        for option in RENDER_FEATURES[name].options:
            assert option in parameters, f"{cls.__name__} lacks {option}"


@pytest.mark.parametrize("cls", COMPONENT_CLASSES, ids=lambda c: c.__name__)
def test_every_image_download_takes_a_file_name(cls):
    if "image_format" in cls._render_features:
        assert "svg_filename" in inspect.signature(cls.__init__).parameters


@pytest.mark.parametrize("case", COMPONENT_CASES, ids=COMPONENT_IDS)
def test_options_reach_vue_and_leave_the_cache(make, case):
    cls = case[0]
    options = {
        option: VALUES[option][0]
        for name in cls._render_features
        for option in RENDER_FEATURES[name].options
    }
    plain = make(case, cache_id="same")
    with open(plain._get_manifest_path()) as f:
        generation = json.load(f)["cache_generation"]
    configured = make(case, cache_id="same", **options)
    with open(configured._get_manifest_path()) as f:
        assert json.load(f)["cache_generation"] == generation
    assert plain._compute_config_hash() == configured._compute_config_hash()
    args = configured._get_component_args()
    for option, (_value, key) in VALUES.items():
        if option in options and key is not None:
            assert key in args, f"{cls.__name__}: {option} -> {key}"


@pytest.mark.parametrize("case", COMPONENT_CASES, ids=COMPONENT_IDS)
def test_options_of_missing_features_warn(make, case):
    cls = case[0]
    missing = cls._unsupported(OPTION_FEATURE)
    if not missing:
        pytest.skip(f"{cls.__name__} offers every shared option")
    option = missing[0]
    with pytest.warns(UserWarning, match=f"does not support '{option}'"):
        make(case, cache_id="warn", **{option: VALUES[option][0]})


@pytest.mark.parametrize("case", COMPONENT_CASES, ids=COMPONENT_IDS)
def test_supported_options_do_not_warn(make, case):
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        make(case, cache_id="quiet")


@pytest.mark.parametrize("case", COMPONENT_CASES, ids=COMPONENT_IDS)
def test_svg_filename_reaches_vue(make, case):
    cls = case[0]
    if "image_format" not in cls._render_features:
        pytest.skip(f"{cls.__name__} has no image download")
    args = make(case, cache_id="name", svg_filename="figure")._get_component_args()
    assert args["svgFilename"] == "figure"


def test_bad_value_raises_through_the_table(make):
    case = next(c for c in COMPONENT_CASES if c[0] is DeconvolvedSpectrum)
    with pytest.raises(ValueError, match="peak_labels must be True or False"):
        make(case, cache_id="bad", peak_labels="yes")


def test_sequence_view_uses_the_same_table():
    assert SequenceView._render_features == ("image_format",)


def test_structure_view_download_name(
    mock_streamlit, temp_cache_dir, sample_protein_sequence_data
):
    def build(cache_id, **kwargs):
        return ProteinStructureView(
            cache_id=cache_id,
            data=sample_protein_sequence_data,
            filters={"protein": "hit_index"},
            cache_path=str(temp_cache_dir),
            **kwargs,
        )

    # Without one the view names the file after the accession shown
    assert "svgFilename" not in build("plain")._get_component_args()
    named = build("named", svg_filename="structure")
    assert named._get_component_args()["svgFilename"] == "structure"


def _mirror(temp_cache_dir, data, **overrides):
    options = {
        "cache_id": "mirror_markers",
        "data": data,
        "cache_path": str(temp_cache_dir),
        "filters_top": {"spectrum_top": "scan_id"},
        "filters_bottom": {"spectrum_bottom": "scan_id"},
        "x_column": "mass",
        "y_column": "intensity",
    }
    options.update(overrides)
    return MirrorPlot(**options)


def test_mirror_plot_x_markers(mock_streamlit, temp_cache_dir, sample_lineplot_data):
    plain = _mirror(temp_cache_dir, sample_lineplot_data)
    assert "xMarkers" not in plain._get_component_args()
    marked = _mirror(
        temp_cache_dir,
        sample_lineplot_data,
        x_markers={"b": 300.0, "a": 200.0},
        x_marker_tolerance=0.5,
    )
    args = marked._get_component_args()
    assert args["xMarkers"] == [
        {"x": 200.0, "label": "a"},
        {"x": 300.0, "label": "b"},
    ]
    assert args["xMarkerTolerance"] == 0.5
    assert plain._compute_config_hash() == marked._compute_config_hash()


# --- Selection parity: PCAPlot multi_select, ClusteredHeatmap clicks --------


def _pca(request, temp_cache_dir, cache_id="pca_multi", **kwargs):
    from openms_insight import PCAPlot

    return PCAPlot(
        cache_id=cache_id,
        data=request.getfixturevalue("sample_quantification_data"),
        metadata=request.getfixturevalue("sample_quantification_metadata"),
        cache_path=str(temp_cache_dir),
        **kwargs,
    )


def test_pca_multi_select(mock_streamlit, temp_cache_dir, request):
    plain = _pca(request, temp_cache_dir)
    assert "multiSelect" not in plain._get_component_args()
    picked = _pca(request, temp_cache_dir, multi_select={"samples": "sample_id"})
    assert picked._get_component_args()["multiSelect"] == {"samples": "sample_id"}
    # Render-time: the same cache
    assert plain._compute_config_hash() == picked._compute_config_hash()


def test_pca_multi_select_checks_the_column(mock_streamlit, temp_cache_dir, request):
    with pytest.raises(ValueError, match="multi_select column 'nope'"):
        _pca(request, temp_cache_dir, multi_select={"samples": "nope"})


def _clustered(request, temp_cache_dir, cache_id="clustered_click", **kwargs):
    from openms_insight import ClusteredHeatmap

    return ClusteredHeatmap(
        cache_id=cache_id,
        data=request.getfixturevalue("sample_quantification_data_complete"),
        id_col="feature",
        metadata=request.getfixturevalue("sample_quantification_metadata"),
        cache_path=str(temp_cache_dir),
        **kwargs,
    )


def test_clustered_heatmap_click_selection(mock_streamlit, temp_cache_dir, request):
    plain = _clustered(request, temp_cache_dir, cache_id="plain")
    assert plain._get_component_args()["interactivity"] == {}
    clicked = _clustered(
        request,
        temp_cache_dir,
        interactivity={"feature": "feature", "sample": "sample_id"},
    )
    args = clicked._get_component_args()
    assert args["interactivity"] == {"feature": "feature", "sample": "sample_id"}
    assert args["sampleIdField"] == "sample_id"
    assert clicked.get_interactivity_identifiers() == ["feature", "sample"]


def test_clustered_heatmap_click_column_must_be_row_or_sample(
    mock_streamlit, temp_cache_dir, request
):
    with pytest.raises(ValueError, match="selects a row or a column"):
        _clustered(request, temp_cache_dir, interactivity={"x": "s1"})
