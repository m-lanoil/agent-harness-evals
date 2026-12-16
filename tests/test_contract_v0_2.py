"""Contract v0.2: the schema copy is unchanged and the fixtures behave as labelled.

The fixtures are checked against the schema file itself, not through versions.py.
"""
import hashlib
import json
from pathlib import Path

import pytest
from jsonschema.validators import Draft202012Validator

CONTRACTS = Path(__file__).resolve().parent.parent / "contracts"
SCHEMA = CONTRACTS / "trace.v0.2.schema.json"
PINNED_SCHEMA_SHA256 = "8cf01b8613c41620a1f8f0535522744e6308eaf1d6298d4114d95fda58a588aa"
VALID = sorted((CONTRACTS / "fixtures" / "v0.2" / "valid").glob("*.jsonl"))
INVALID = sorted((CONTRACTS / "fixtures" / "v0.2" / "invalid").glob("*.jsonl"))


@pytest.fixture(scope="module")
def validator():
    return Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))


def parsed_lines(path):
    text = path.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.split("\n") if line.strip()]


def problems(validator, event):
    return [error.message for error in validator.iter_errors(event)]


def test_schema_is_the_pinned_copy():
    assert hashlib.sha256(SCHEMA.read_bytes()).hexdigest() == PINNED_SCHEMA_SHA256


def test_schema_is_valid():
    Draft202012Validator.check_schema(json.loads(SCHEMA.read_text(encoding="utf-8")))


def test_fixture_sets_are_present():
    assert len(VALID) == 5
    assert len(INVALID) == 75


@pytest.mark.parametrize("path", VALID)
def test_every_line_of_a_valid_fixture_validates(validator, path):
    events = parsed_lines(path)
    assert events
    for number, event in enumerate(events, start=1):
        assert problems(validator, event) == [], f"{path.name} line {number}"


@pytest.mark.parametrize("path", INVALID)
def test_every_invalid_fixture_is_rejected_for_one_reason(validator, path):
    events = parsed_lines(path)
    assert len(events) == 1, path.name
    found = problems(validator, events[0])
    assert len(found) == 1, f"{path.name}: {found}"
