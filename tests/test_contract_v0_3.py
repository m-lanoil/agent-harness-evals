"""Contract v0.3: the schema copy is unchanged and the fixtures behave as labelled.

The fixtures are checked against the schema file itself, not through versions.py.
"""
import hashlib
import json
from pathlib import Path

import pytest
from jsonschema.validators import Draft202012Validator

from event_builders import ev

CONTRACTS = Path(__file__).resolve().parent.parent / "contracts"
SCHEMA = CONTRACTS / "trace.v0.3.schema.json"
PINNED_SCHEMA_SHA256 = "60a553912d546e84d6da7ce5ec77d8b5f9f1ccc8600d72f6419bc91172b46121"
VALID = sorted((CONTRACTS / "fixtures" / "v0.3" / "valid").glob("*.jsonl"))
INVALID = sorted((CONTRACTS / "fixtures" / "v0.3" / "invalid").glob("*.jsonl"))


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
    assert len(INVALID) == 43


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


def test_the_rest_of_the_schema_is_that_of_0_2():
    old, new = (json.loads((CONTRACTS / f"trace.v{version}.schema.json").read_text(encoding="utf-8"))
                for version in ("0.2", "0.3"))
    assert set(new["$defs"]) - set(old["$defs"]) == {"instruction_or_null"}
    del new["$defs"]["instruction_or_null"]
    for schema in (old, new):
        del schema["title"], schema["properties"]["schema_version"]
        del schema["$defs"]["correction"], schema["$defs"]["outcome"]
    assert new == old


INSTRUCTION = {"path": "rules/example.md", "heading": "Example section"}


@pytest.mark.parametrize("fault", ["not_followed", "wrong", "missing", "none", None])
@pytest.mark.parametrize("instruction", [INSTRUCTION, None])
@pytest.mark.parametrize("verdict", ["likely", "possible", "ruled_out", None])
def test_instruction_and_fault_are_tied(validator, fault, instruction, verdict):
    event = ev("correction", "0.3", instruction=instruction, instruction_fault=fault, context_verdict=verdict)
    sound = (instruction is not None) == (fault not in ("none", None))
    assert len(problems(validator, event)) == (0 if sound else 1)


@pytest.mark.parametrize("field,value", [
    ("path", "CLAUDE.md"), ("path", "rules/a b.md"), ("path", ".hidden/x.md"), ("path", "a/..b.md"),
    ("path", "<redacted-path>"), ("heading", "#1 rule"), ("heading", "C# notes"), ("heading", "The `x` | y")])
def test_unusual_paths_and_headings_are_accepted(validator, field, value):
    event = ev("correction", "0.3", instruction={**INSTRUCTION, field: value}, instruction_fault="wrong")
    assert problems(validator, event) == []
