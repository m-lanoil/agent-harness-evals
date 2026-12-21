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
PINNED_SCHEMA_SHA256 = "e471df549e184a9457fe5966c11a5d52f89f008633ad7f5b25af8c25c028cf0e"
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
    assert len(VALID) == 6
    assert len(INVALID) == 76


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
