"""Importing the enrichment module must not import mygene or plotly.express.

Together they take about half a second to import, and only fetching
annotations and drawing the bar chart need them; a page that builds a term
index from annotations it already holds should not pay for them."""

import subprocess
import sys


def test_enrichment_import_leaves_mygene_and_plotly_express_out():
    code = (
        "import sys\n"
        "import openms_insight.analysis.enrichment as e\n"
        "assert hasattr(e, 'go_term_index')\n"
        "print('mygene' in sys.modules, 'plotly.express' in sys.modules)\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout.split()
    assert out == ["False", "False"]
