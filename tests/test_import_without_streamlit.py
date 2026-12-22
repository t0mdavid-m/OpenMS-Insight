"""The engine imports and runs without Streamlit (ADR 0002).

Run in a subprocess in which ``import streamlit`` fails, so that the Streamlit
the test environment has installed cannot hide an import.
"""

import subprocess
import sys
import textwrap

import pytest

SCRIPT = textwrap.dedent(
    """
    import sys

    class _Block:
        def find_spec(self, name, path=None, target=None):
            if name == "streamlit" or name.startswith("streamlit."):
                raise ImportError("streamlit blocked")
            return None

    sys.meta_path.insert(0, _Block())

    import polars as pl

    import openms_insight
    from openms_insight import StateManager, Table
    from openms_insight.contracts import validate_to_engine
    from openms_insight.core.session import use_session_store

    store = {}
    with use_session_store(store):
        manager = StateManager()
        manager.set_selection("spectrum", 1)
        openms_insight.set_image_format("png")
        assert openms_insight.get_image_format() == "png"

    table = Table(
        cache_id="no_streamlit_table",
        cache_path=sys.argv[1],
        data=pl.LazyFrame({"scan_id": [1, 2, 3], "rt": [1.0, 2.0, 3.0]}),
        interactivity={"spectrum": "scan_id"},
    )
    assert table._cache_exists()
    validate_to_engine({"type": "request", "view": "no_streamlit_table"})

    # Streamlit-only code names the extra to install instead of failing with a
    # bare "No module named 'streamlit'".
    hint = 'pip install "openms-insight[streamlit]"'

    def fails_with_hint(call):
        try:
            call()
        except ImportError as e:
            assert hint in str(e), str(e)
        else:
            raise AssertionError(f"{call} ran without Streamlit")

    fails_with_hint(lambda: openms_insight.defer_reruns)
    fails_with_hint(table)  # drawn outside a host's session store
    fails_with_hint(StateManager)

    assert "streamlit" not in sys.modules
    assert store["svc_state"]["selections"] == {"spectrum": 1}
    print("ok")
    """
)


def test_engine_imports_and_runs_without_streamlit(tmp_path):
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("ok")


def test_streamlit_exports_still_resolve():
    pytest.importorskip("streamlit")
    import openms_insight
    from openms_insight.rendering import bridge

    assert openms_insight.defer_reruns is bridge.defer_reruns
    assert openms_insight.get_component_annotations is bridge.get_component_annotations
    assert (
        openms_insight.clear_component_annotations is bridge.clear_component_annotations
    )
