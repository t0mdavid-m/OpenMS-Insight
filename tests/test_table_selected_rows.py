"""Tests for ``Table.selected_rows``: the picked row read from the cache.

An app that draws something from the row picked in a large table (the spectrum
of a PSM) reads it from the table's cache instead of keeping the whole table
in memory.
"""

import polars as pl
import pytest

from openms_insight import Table


@pytest.fixture
def psm_data() -> pl.LazyFrame:
    n_rows = 300
    return pl.LazyFrame(
        {
            "id_idx": list(range(n_rows)),
            "psm": [f"run{i % 3}:{i}" for i in range(n_rows)],
            "protein": [f"P{i % 7}" for i in range(n_rows)],
            "scan": [1000 + i for i in range(n_rows)],
            "hidden_meta": [f"meta_{i}" for i in range(n_rows)],
        }
    )


def _table(tmp, data, **kwargs) -> Table:
    return Table(
        cache_id="selected_rows_table",
        data=data,
        cache_path=str(tmp),
        column_definitions=[{"field": "psm", "title": "PSM"}],
        index_field="id_idx",
        **({"interactivity": {"psm": "psm"}} | kwargs),
    )


def test_selected_row_from_cache_only(mock_streamlit, temp_cache_dir, psm_data):
    _table(temp_cache_dir, psm_data)
    # Loaded from the cache, without the data
    table = Table(cache_id="selected_rows_table", cache_path=str(temp_cache_dir))
    rows = table.selected_rows({"psm": "run2:41"})
    assert rows.height == 1
    # Every cached column, also those the table does not show
    assert rows.row(0, named=True)["scan"] == 1041
    assert rows.row(0, named=True)["hidden_meta"] == "meta_41"


def test_nothing_selected_is_empty(mock_streamlit, temp_cache_dir, psm_data):
    table = _table(temp_cache_dir, psm_data)
    rows = table.selected_rows({})
    assert rows.height == 0
    assert "scan" in rows.columns
    assert table.selected_rows({"psm": "missing"}).height == 0


def test_identifier_required_with_several(mock_streamlit, temp_cache_dir, psm_data):
    table = _table(
        temp_cache_dir, psm_data, interactivity={"psm": "psm", "protein": "protein"}
    )
    with pytest.raises(ValueError):
        table.selected_rows({"psm": "run0:0"})
    rows = table.selected_rows({"protein": "P3"}, identifier="protein")
    assert set(rows["protein"]) == {"P3"}
    assert rows.height == len([i for i in range(300) if i % 7 == 3])
    with pytest.raises(ValueError):
        table.selected_rows({}, identifier="scan")
