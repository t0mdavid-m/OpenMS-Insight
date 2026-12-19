"""
Streamlit Vue Components - Interactive visualization components for Streamlit.

This package provides reusable, interactive Streamlit components backed by Vue.js
visualizations with cross-component selection state management.
"""

from .components.clustered_heatmap import ClusteredHeatmap
from .components.deconvolved_spectrum import DeconvolvedSpectrum
from .components.heatmap import Heatmap
from .components.lineplot import LinePlot
from .components.mirrorplot import MirrorPlot
from .components.oligomer_table import OligomerTable
from .components.pca import PCAPlot
from .components.peak_map import PeakMap
from .components.plot3d import Plot3D
from .components.protein_sequence_view import (
    ProteinSequenceView,
    pyopenms_modification_library,
)
from .components.protein_structure_view import ProteinStructureView
from .components.sequenceview import SequenceView, SequenceViewResult
from .components.series_plot import SeriesPlot
from .components.table import Table
from .components.volcanoplot import VolcanoPlot
from .core.base import BaseComponent
from .core.cache import CacheMissError
from .core.image_format import IMAGE_FORMATS, get_image_format, set_image_format
from .core.multi_select import ALL
from .core.registry import get_component_class, register_component
from .core.state import StateManager
from .core.user_annotations import AnnotationStore, annotate_views

# Streamlit host functions, imported on first use so that the engine imports
# without Streamlit (ADR 0002).
_STREAMLIT_EXPORTS = (
    "clear_component_annotations",
    "defer_reruns",
    "get_component_annotations",
    "save_pending_annotations",
)


def __getattr__(name: str) -> object:
    if name in _STREAMLIT_EXPORTS:
        from .rendering import bridge

        return getattr(bridge, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__version__ = "0.7.15"

__all__ = [
    # Core
    "BaseComponent",
    "StateManager",
    "register_component",
    "get_component_class",
    "CacheMissError",
    "ALL",
    # Components
    "Table",
    "LinePlot",
    "Heatmap",
    "PeakMap",
    "ClusteredHeatmap",
    "VolcanoPlot",
    "SequenceView",
    "SequenceViewResult",
    "MirrorPlot",
    "PCAPlot",
    "SeriesPlot",
    "Plot3D",
    "DeconvolvedSpectrum",
    "ProteinSequenceView",
    "pyopenms_modification_library",
    "ProteinStructureView",
    "OligomerTable",
    # Utilities
    "AnnotationStore",
    "annotate_views",
    "get_component_annotations",
    "clear_component_annotations",
    "defer_reruns",
    "save_pending_annotations",
    "set_image_format",
    "get_image_format",
    "IMAGE_FORMATS",
]
