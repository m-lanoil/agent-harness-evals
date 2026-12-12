"""The pinned contract: the schema copy is unchanged and the fixtures behave as labelled."""
import hashlib
import json
from pathlib import Path

import pytest

from harness_lab.bundle import event_problems

CONTRACTS = Path(__file__).resolve().parent.parent / "contracts"
PINNED_SCHEMA_SHA256 = "d440495642f3d6227e0aaf568d5b704b7446f692ad4675a8d40f4a3fb3e30956"
VALID = sorted((CONTRACTS / "fixtures" / "valid").glob("*.jsonl"))
INVALID = sorted((CONTRACTS / "fixtures" / "invalid").glob("*.jsonl"))


def parsed_lines(path):
    text = path.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.split("\n") if line.strip()]


def test_schema_is_the_pinned_copy():
    data = (CONTRACTS / "trace.v0.1.schema.json").read_bytes()
    assert hashlib.sha256(data).hexdigest() == PINNED_SCHEMA_SHA256


def test_fixture_sets_are_present():
    assert len(VALID) == 3
    assert len(INVALID) == 24


@pytest.mark.parametrize("path", VALID)
def test_every_line_of_a_valid_fixture_validates(path):
    events = parsed_lines(path)
    assert events
    for number, event in enumerate(events, start=1):
        assert event_problems(event) == [], f"{path.name} line {number}"


@pytest.mark.parametrize("path", INVALID)
def test_every_invalid_fixture_is_rejected(path):
    events = parsed_lines(path)
    assert events
    assert any(event_problems(event) for event in events), path.name
