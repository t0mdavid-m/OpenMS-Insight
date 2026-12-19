"""Render-time options shared by the components: one table, one code path.

Many components offer the same view options -- the image download format, the
measure tool, the zoom kept in the state, peak labels, x markers and so on.
They have three things in common:

* they only change what the view draws, so they are kept on the component and
  never enter its cache configuration (changing one never rebuilds a cache);
* each is checked the same way wherever it is offered (``core/<option>.py``);
* each becomes the same Vue arguments wherever it is offered.

This module holds them in one table. A component lists the *features* its view
implements in ``_render_features`` and hands the values it received to
:meth:`RenderOptions._set_render_options`, which checks them and keeps each as
``self._<name>``. :meth:`RenderOptions._render_option_args` turns all of them
into Vue arguments. An option given to a component whose view lacks it draws a
warning (see :func:`unsupported_options`); before, it was stored silently in the
component's configuration, where it did nothing. It is still stored there, so
that existing caches stay valid.

Adding an option to another component is then: add the feature to its
``_render_features``, take the argument, pass it to ``_set_render_options`` and
implement it in the Vue view.
"""

from __future__ import annotations

import os
import warnings
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, TypeVar

from .image_format import image_format_args, validate_image_format
from .keep_zoom import keep_zoom_args, validate_keep_zoom
from .measure import (
    measure_args,
    validate_measure,
    validate_measure_residues,
    validate_measure_tolerance,
)
from .mz_window import (
    mz_window_args,
    validate_window_identifier,
    validate_window_tolerance,
)
from .peak_labels import peak_label_args, validate_peak_labels
from .top_peak_labels import (
    top_peak_label_args,
    validate_show_top_peak_labels,
    validate_top_peak_labels,
)
from .user_annotations import AnnotationStore
from .usi import usi_args, validate_usi
from .x_markers import validate_x_marker_tolerance, validate_x_markers, x_marker_args
from .zoom import validate_zoom_identifier, zoom_args

_Component = TypeVar("_Component", bound="RenderOptions")


@dataclass(frozen=True)
class RenderFeature:
    """One view feature: the arguments it takes and the Vue arguments it sends.

    Attributes:
        options: Argument name -> check. The check returns the value to keep
            (as ``self._<name>``) or raises ``ValueError``.
        args: Builds the Vue arguments from the kept values, in the order of
            ``options``.
    """

    options: dict[str, Callable[[Any], Any]]
    args: Callable[..., dict[str, Any]]


#: Every shared render-time feature, by name.
RENDER_FEATURES: dict[str, RenderFeature] = {
    # Image download format (core/image_format.py)
    "image_format": RenderFeature(
        {"image_format": lambda v: validate_image_format(v, allow_none=True)},
        image_format_args,
    ),
    # Measure button (core/measure.py)
    "measure": RenderFeature({"measure": validate_measure}, measure_args),
    # Residue matching of a measured difference, on m/z and mass axes
    "measure_residues": RenderFeature(
        {
            "measure_tolerance": validate_measure_tolerance,
            "measure_residues": validate_measure_residues,
        },
        # Sent with "measure" (see _render_option_args): only while measuring
        lambda tolerance, residues: {},
    ),
    # The zoom kept in the shared state (core/zoom.py)
    "zoom_identifier": RenderFeature(
        {"zoom_identifier": validate_zoom_identifier}, zoom_args
    ),
    # "Pin zoom" button of the spectrum views (core/keep_zoom.py)
    "keep_zoom": RenderFeature({"keep_zoom": validate_keep_zoom}, keep_zoom_args),
    # Your own labels on peaks (core/peak_labels.py)
    "peak_labels": RenderFeature(
        {"peak_labels": validate_peak_labels}, peak_label_args
    ),
    # "Label top peaks" button (core/top_peak_labels.py)
    "top_peak_labels": RenderFeature(
        {
            "top_peak_labels": validate_top_peak_labels,
            "show_top_peak_labels": validate_show_top_peak_labels,
        },
        top_peak_label_args,
    ),
    # Labelled vertical markers at x positions (core/x_markers.py)
    "x_markers": RenderFeature(
        {
            "x_markers": validate_x_markers,
            "x_marker_tolerance": validate_x_marker_tolerance,
        },
        x_marker_args,
    ),
    # Shaded m/z window from the shared state (core/mz_window.py)
    "mz_window": RenderFeature(
        {
            "window_identifier": validate_window_identifier,
            "window_tolerance": validate_window_tolerance,
        },
        mz_window_args,
    ),
    # Copy-USI button (core/usi.py)
    "usi": RenderFeature({"usi": validate_usi}, usi_args),
}

#: Argument name -> the feature it belongs to.
OPTION_FEATURE: dict[str, str] = {
    option: name
    for name, feature in RENDER_FEATURES.items()
    for option in feature.options
}


def unsupported_options(features: Iterable[str], options: Iterable[str]) -> list[str]:
    """The shared render options among ``options`` that ``features`` lack."""
    offered = set(features)
    return [
        option
        for option in options
        if option in OPTION_FEATURE and OPTION_FEATURE[option] not in offered
    ]


def offers(cls: type, option: str) -> bool:
    """Whether a component class takes the shared render option ``option``."""
    return OPTION_FEATURE[option] in getattr(
        cls, "_render_features", ()
    ) or option in getattr(cls, "_own_render_options", ())


def components_with(option: str) -> list[str]:
    """Names of the registered components that take the render option ``option``."""
    from .registry import list_registered_components

    return sorted(
        cls.__name__
        for cls in set(list_registered_components().values())
        if offers(cls, option)
    )


class RenderOptions:
    """Mixin: keeps a component's shared render-time options and their Vue args."""

    #: The shared render features (keys of RENDER_FEATURES) the view implements.
    _render_features: tuple[str, ...] = ()
    #: Shared option names the component implements in its own way instead
    #: (Heatmap's zoom_identifier picks the resolution of its data, so it is
    #: part of its cache configuration).
    _own_render_options: tuple[str, ...] = ()

    #: Where what people mark on the view is kept (core/user_annotations.py)
    _annotation_store: AnnotationStore | bool | None = None
    _annotation_scope: Any = None
    _annotation_author: str | None = None

    def set_annotation_store(
        self: _Component,
        store: AnnotationStore | str | os.PathLike[str] | bool | None,
        scope: Any = None,
        author: str | None = None,
    ) -> _Component:
        """Let people annotate this view, and keep what they mark in ``store``.

        The view then offers a right-click menu on its plot (a label on a
        point, a note, a line, a range, a box) and notes on the view as a
        whole, inline and in full screen. Everything marked is saved at once
        and shown again whenever the view shows the same data: the values of
        its filters name the document, so each spectrum keeps its own labels.

        Render-time only, like ``set_help``: call it before rendering, on every
        run. It is not part of the cache configuration.

        Args:
            store: An ``AnnotationStore``, or the folder of one. ``None``:
                no store of its own, so the view is annotated only where it is
                drawn inside ``annotate_views``. ``False``: not there either.
            scope: The folder inside the store for this view: a name or a list
                of names, e.g. ``[dataset, "spectrum"]``. Views given the same
                scope share their annotations. Default: the cache id.
            author: Who is marking, stored with each new item (default
                ``"user"``).
        """
        if store is True:
            raise ValueError("set_annotation_store: name a store or its folder")
        if store and not isinstance(store, AnnotationStore):
            store = AnnotationStore(store)
        self._annotation_store = store
        self._annotation_scope = scope
        self._annotation_author = author
        return self

    @classmethod
    def _unsupported(cls, options: Iterable[str]) -> list[str]:
        own = set(cls._own_render_options)
        return [
            o
            for o in unsupported_options(cls._render_features, options)
            if o not in own
        ]

    @classmethod
    def _unsupported_message(cls, option: str) -> str:
        offered_by = components_with(option)
        return f"{cls.__name__} does not support {option!r}" + (
            f" (offered by {', '.join(offered_by)})" if offered_by else ""
        )

    @classmethod
    def _check_render_options(cls, options: Iterable[str]) -> None:
        """Raise for a shared render option this component's view lacks."""
        missing = cls._unsupported(options)
        if missing:
            raise ValueError(cls._unsupported_message(missing[0]))

    @classmethod
    def _warn_unsupported_render_options(
        cls, options: Iterable[str], stacklevel: int = 4
    ) -> None:
        """Warn for shared render options this view lacks (they have no effect)."""
        for option in cls._unsupported(options):
            warnings.warn(
                cls._unsupported_message(option) + "; it has no effect",
                UserWarning,
                stacklevel=stacklevel,
            )

    def _set_render_options(self, **values: Any) -> None:
        """Check the given render options and keep each as ``self._<name>``.

        Every option of the component's features must be given (with the
        component's own default), so that each one is checked in one place.
        """
        self._check_render_options(values)
        for name in self._render_features:
            for option, check in RENDER_FEATURES[name].options.items():
                if option not in values:
                    raise TypeError(
                        f"{type(self).__name__}: render option {option!r} "
                        "was not passed to _set_render_options"
                    )
                setattr(self, f"_{option}", check(values[option]))

    def _render_option_args(self) -> dict[str, Any]:
        """The Vue arguments of every shared render feature of this component."""
        args: dict[str, Any] = {}
        for name in self._render_features:
            if name == "measure":
                # Tolerance and residues go with the measure flag (measure_args)
                residues = "measure_residues" in self._render_features
                args.update(
                    measure_args(
                        self._measure,  # type: ignore[attr-defined]
                        self._measure_tolerance if residues else None,  # type: ignore[attr-defined]
                        self._measure_residues if residues else None,  # type: ignore[attr-defined]
                    )
                )
                continue
            feature = RENDER_FEATURES[name]
            args.update(
                feature.args(*(getattr(self, f"_{o}") for o in feature.options))
            )
        return args
