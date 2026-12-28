"""Version dispatch: one table from schema_version to schema file."""
import json

import pytest

import versions
from bundle import event_problems


def test_table_holds_0_1_to_0_3():
    assert versions.SCHEMA_FILES == {"0.1": "trace.v0.1.schema.json", "0.2": "trace.v0.2.schema.json",
                                     "0.3": "trace.v0.3.schema.json"}


def test_known_version_gives_a_validator(events):
    validator = versions.validator_for("0.1")
    assert validator.is_valid(events[0])


def test_0_2_gives_the_0_2_validator(events, events_v0_2):
    validator = versions.validator_for("0.2")
    assert all(validator.is_valid(event) for event in events_v0_2)
    assert not validator.is_valid(events[0])


@pytest.mark.parametrize("version", ["0.4", "1.0", None, 1])
def test_unknown_version_is_an_error_naming_it(version):
    with pytest.raises(versions.UnknownSchemaVersion) as raised:
        versions.validator_for(version)
    assert repr(version) in str(raised.value)


def test_event_with_unknown_version_names_it(events):
    events[0]["schema_version"] = "0.9"
    assert event_problems(events[0]) == ["unknown schema_version '0.9' (known: 0.1, 0.2, 0.3)"]


def test_each_event_is_checked_against_its_own_version(events, events_v0_2):
    assert all(event_problems(event) == [] for event in events + events_v0_2)
    hop_run_0_1 = events[2]
    hop_run_0_1["schema_version"] = "0.2"
    assert "data: failed 'required'" in event_problems(hop_run_0_1)


def test_a_new_version_needs_only_a_table_entry_and_a_schema_file(tmp_path, events):
    schema = json.loads((versions.CONTRACTS_DIR / "trace.v0.1.schema.json").read_text(encoding="utf-8"))
    schema["properties"]["schema_version"] = {"const": "9.9"}
    (tmp_path / "trace.v9.9.schema.json").write_text(json.dumps(schema), encoding="utf-8")
    table = {**versions.SCHEMA_FILES, "9.9": "trace.v9.9.schema.json"}

    event = events[0]
    event["schema_version"] = "9.9"
    assert versions.validator_for("9.9", table=table, contracts_dir=tmp_path).is_valid(event)
    assert not versions.validator_for("0.1", table=table).is_valid(event)
