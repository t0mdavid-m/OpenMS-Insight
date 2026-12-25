"""adjust_fdr_lazy leaves out rows that have no p-value (null or NaN)."""

import numpy as np
import polars as pl
import pytest

from openms_insight.analysis.statistics import adjust_fdr_lazy


def _bh(p):
    """Benjamini-Hochberg by hand, in the order given."""
    p = np.asarray(p, dtype=float)
    n = len(p)
    order = np.argsort(p, kind="stable")
    ranked = p[order] * n / np.arange(1, n + 1)
    ranked = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty(n)
    out[order] = np.clip(ranked, 0, 1)
    return out


P = [0.01, 0.04, 0.03, 0.2, 0.5, 0.9]


def _adjust(values, strategy):
    df = pl.DataFrame({"id": list(range(len(values))), "p-value": values})
    return adjust_fdr_lazy(df.lazy(), strategy=strategy).collect()


def _same(got, expected):
    got = np.asarray(got, dtype=float)
    expected = np.asarray(expected, dtype=float)
    assert np.array_equal(np.isnan(got), np.isnan(expected))
    ok = ~np.isnan(expected)
    assert np.allclose(got[ok], expected[ok])


NAN = float("nan")


# Untested rows at the start, in the middle and at the end.
LAYOUTS = {
    "nan_middle": [0.01, NAN, 0.04, 0.03, NAN, 0.2, 0.5, 0.9],
    "nan_first": [NAN, 0.01, 0.04, 0.03, 0.2, 0.5, 0.9],
    "nan_last": [0.01, 0.04, 0.03, 0.2, 0.5, 0.9, NAN],
    "null_middle": [0.01, None, 0.04, 0.03, None, 0.2, 0.5, 0.9],
    "null_and_nan": [None, 0.01, NAN, 0.04, 0.03, 0.2, 0.5, 0.9, None],
}


def _expected_bh(values):
    tested = [v for v in values if v is not None and not np.isnan(v)]
    adj = iter(_bh(tested))
    return [np.nan if v is None or np.isnan(v) else next(adj) for v in values]


def _expected_bonferroni(values):
    n = sum(1 for v in values if v is not None and not np.isnan(v))
    return [np.nan if v is None or np.isnan(v) else min(1.0, v * n) for v in values]


def _missing_kept(values, got):
    for v, g in zip(values, got, strict=True):
        if v is None:
            assert g is None
        elif np.isnan(v):
            assert g is not None and np.isnan(g)


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_bh_counts_only_tested_rows(layout):
    values = LAYOUTS[layout]
    out = _adjust(values, "BH")
    assert out["id"].to_list() == list(range(len(values)))
    got = out["p-adj"].to_list()
    _missing_kept(values, got)
    tested_got = [
        g for v, g in zip(values, got, strict=True) if v is not None and not np.isnan(v)
    ]
    tested_exp = [
        e
        for v, e in zip(values, _expected_bh(values), strict=True)
        if v is not None and not np.isnan(v)
    ]
    _same(tested_got, tested_exp)


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_bonferroni_counts_only_tested_rows(layout):
    values = LAYOUTS[layout]
    out = _adjust(values, "Bonferroni")
    got = out["p-adj"].to_list()
    _missing_kept(values, got)
    tested_got = [
        g for v, g in zip(values, got, strict=True) if v is not None and not np.isnan(v)
    ]
    tested_exp = [
        e
        for v, e in zip(values, _expected_bonferroni(values), strict=True)
        if v is not None and not np.isnan(v)
    ]
    _same(tested_got, tested_exp)


EXPECTED_P = _bh(P)


@pytest.mark.parametrize("strategy", ["BH", "Bonferroni"])
def test_complete_p_values_are_unchanged(strategy):
    out = _adjust(P, strategy)
    expected = EXPECTED_P if strategy == "BH" else np.clip(np.array(P) * len(P), 0, 1)
    _same(out["p-adj"].to_list(), expected)


NO_TESTED = {"all_nan": [NAN, NAN, NAN], "all_null": [None, None, None], "empty": []}


@pytest.mark.parametrize("strategy", ["BH", "Bonferroni"])
@pytest.mark.parametrize("case", sorted(NO_TESTED))
def test_no_tested_rows(strategy, case):
    values = NO_TESTED[case]
    out = _adjust(values, strategy)
    assert out.height == len(values)
    _missing_kept(values, out["p-adj"].to_list())


def test_bh_with_ties_and_untested_rows():
    values = [0.02, NAN, 0.02, 0.5, None, 0.02, 0.7]
    out = _adjust(values, "BH")
    got = out["p-adj"].to_list()
    _missing_kept(values, got)
    exp = _expected_bh(values)
    tested = [i for i, v in enumerate(values) if v is not None and not np.isnan(v)]
    _same([got[i] for i in tested], [exp[i] for i in tested])
