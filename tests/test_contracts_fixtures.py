"""The Python binding of the view protocol agrees with the shared fixtures.

The same fixtures are checked by js/packages/contracts/test, so a change to one
binding that the other does not follow fails one of the two suites.
"""

import json
from pathlib import Path

import pytest

from openms_insight.contracts import (
    ProtocolError,
    validate_to_engine,
    validate_to_view,
)

FIXTURES = Path(__file__).parent.parent / "js" / "packages" / "contracts" / "fixtures"
VALIDATORS = {"to-view": validate_to_view, "to-engine": validate_to_engine}


def _cases(validity: str) -> list:
    return [
        pytest.param(direction, path, id=f"{direction}/{path.stem}")
        for direction in VALIDATORS
        for path in sorted((FIXTURES / direction / validity).glob("*.json"))
    ]


def test_fixtures_exist():
    for direction in VALIDATORS:
        for validity in ("valid", "invalid"):
            assert list((FIXTURES / direction / validity).glob("*.json"))


@pytest.mark.parametrize(("direction", "path"), _cases("valid"))
def test_valid_fixture_passes(direction, path):
    message = json.loads(path.read_text())
    assert VALIDATORS[direction](message) is message


@pytest.mark.parametrize(("direction", "path"), _cases("invalid"))
def test_invalid_fixture_fails(direction, path):
    message = json.loads(path.read_text())
    with pytest.raises(ProtocolError):
        VALIDATORS[direction](message)


def test_contracts_import_only_the_standard_library():
    package = Path(__file__).parent.parent / "openms_insight" / "contracts"
    for source in package.glob("*.py"):
        for line in source.read_text().splitlines():
            if line.startswith(("import ", "from ")):
                module = line.split()[1]
                assert (
                    module == "__future__"
                    or module.startswith(".")
                    or (module.split(".")[0] in {"base64", "binascii", "typing"})
                ), f"{source.name}: {line}"
                assert module not in {"..", "..core", "..rendering"}
