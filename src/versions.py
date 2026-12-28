"""Which schema file checks which trace schema_version, and which results_version.

Adding a trace version means adding one entry to SCHEMA_FILES and its schema file under
contracts/. Nothing else dispatches on the version. The results format has its own versions
and its own table.
"""
import json
from pathlib import Path

from jsonschema.validators import Draft202012Validator

# src/versions.py -> repo root
CONTRACTS_DIR = Path(__file__).resolve().parents[1] / "contracts"

SCHEMA_FILES = {
    "0.1": "trace.v0.1.schema.json",
    "0.2": "trace.v0.2.schema.json",
    "0.3": "trace.v0.3.schema.json",
}

# The format of the eval results, and the version that is written.
RESULTS_VERSION = "0.1"
RESULTS_SCHEMA_FILES = {
    "0.1": "results.v0.1.schema.json",
}

_validators = {}


class UnknownSchemaVersion(ValueError):
    """A schema_version that has no entry in the table."""

    def __init__(self, version, known):
        self.version = version
        super().__init__(f"unknown schema_version {version!r} (known: {', '.join(sorted(known))})")


def validator_for(version, table=None, contracts_dir=None):
    """The validator for version; raise UnknownSchemaVersion if the table has no entry."""
    table = SCHEMA_FILES if table is None else table
    contracts_dir = CONTRACTS_DIR if contracts_dir is None else Path(contracts_dir)
    if not isinstance(version, str) or version not in table:
        raise UnknownSchemaVersion(version, table)
    schema_file = contracts_dir / table[version]
    key = str(schema_file)
    if key not in _validators:
        schema = json.loads(schema_file.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        _validators[key] = Draft202012Validator(schema)
    return _validators[key]


def defines_event(version, name):
    """Whether version's schema has an event called name; raise UnknownSchemaVersion as above."""
    return name in validator_for(version).schema["properties"]["event"]["enum"]
