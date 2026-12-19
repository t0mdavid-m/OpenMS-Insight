"""Table `row_bars`: columns of a group drawn as bars scaled per row."""

from __future__ import annotations

import polars as pl
import pytest

from openms_insight import Table


def _table(cache_dir, cache_id, **kwargs):
    return Table(
        cache_id=cache_id,
        data=pl.LazyFrame(
            {"id": [1, 2], "a": [1.0, 4.0], "b": [2.0, None], "c": [0.5, 1.0]}
        ),
        cache_path=str(cache_dir),
        index_field="id",
        pagination=False,
        **kwargs,
    )


def test_off_by_default(mock_streamlit, temp_cache_dir):
    args = _table(temp_cache_dir, "plain")._get_component_args()

    assert "rowBars" not in args


def test_groups_reach_args(mock_streamlit, temp_cache_dir):
    table = _table(
        temp_cache_dir,
        "bars",
        row_bars=[
            {"fields": ["a", "b"], "colors": "#123456", "faint": ["b"]},
            {"fields": ["c"], "colors": {"c": "red"}, "values": False},
        ],
    )

    assert table._get_component_args()["rowBars"] == [
        {
            "fields": ["a", "b"],
            "colors": {"a": "#123456", "b": "#123456"},
            "faint": ["b"],
        },
        {"fields": ["c"], "colors": {"c": "red"}, "values": False},
    ]


def test_display_only_so_cache_is_shared(mock_streamlit, temp_cache_dir):
    _table(temp_cache_dir, "shared")
    reloaded = Table(
        cache_id="shared",
        cache_path=str(temp_cache_dir),
        row_bars=[{"fields": ["a", "b"]}],
    )

    assert reloaded._get_component_args()["rowBars"] == [{"fields": ["a", "b"]}]


@pytest.mark.parametrize(
    "row_bars",
    [
        [{"fields": []}],
        [{"fields": "a"}],
        [{"fields": ["a"]}, {"fields": ["a", "b"]}],
        [{"fields": ["a"], "colors": {"b": "red"}}],
        [{"fields": ["a"], "faint": ["b"]}],
        [{"fields": ["a"], "colors": 3}],
        ["a"],
    ],
)
def test_rejects_bad_groups(mock_streamlit, temp_cache_dir, row_bars):
    with pytest.raises(ValueError):
        _table(temp_cache_dir, "bad", row_bars=row_bars)
