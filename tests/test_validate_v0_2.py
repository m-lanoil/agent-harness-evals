"""validate on schema 0.2: the fixtures, the new event types' ordering, refs at any depth, and
events whose schema_version is not the manifest's. Synthetic bundles only.

The 0.2 fixture's events, by line: 1 task_opened, 2 brief, 3 hop_run, 4 hop_steps,
5 hop_result, 6 orchestrator_run, 7 gate, 8 correction, 9 rule_change, 10 outcome, 11 archived.
"""
import json
from pathlib import Path

import pytest

import bundle
import cli
from bundle import check_bundle, event_problems

CONTRACTS = Path(__file__).resolve().parent.parent / "contracts"
FIXTURES_V0_2 = CONTRACTS / "fixtures" / "v0.2"
VALID = sorted((FIXTURES_V0_2 / "valid").glob("*.jsonl"))
INVALID = sorted((FIXTURES_V0_2 / "invalid").glob("*.jsonl"))
REF_FIELDS = {"brief_ref", "output_ref", "deliverable_ref", "self_critique_ref", "before_ref", "after_ref"}
UNMAPPED = {"path": "output/example/unmapped.md", "sha256": "ee" * 32}


def errors(check):
    return [p.text for p in check.errors]


def warnings(check):
    return [p.text for p in check.warnings]


def clone(event, suffix, **changes):
    copy = json.loads(json.dumps(event))
    copy["event_id"] = f"{event['event_id']}-{suffix}"
    copy.update(changes)
    return copy


def text_lines(path):
    return [line for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]


def validate(folder):
    return cli.main(["validate", str(folder)])


# --- clean bundle ------------------------------------------------------------

def test_clean_0_2_bundle_has_no_problems(make_bundle_v0_2, capsys):
    folder = make_bundle_v0_2()
    check = check_bundle(folder)
    assert check.problems == []
    assert len(check.events) == 11
    assert len(check.refs) == 5
    assert len(check.texts) == 3
    assert validate(folder) == 0
    assert "example-task: 0 error(s), 0 warning(s), 0 recorded ref(s)" in capsys.readouterr().out


# --- the 0.2 fixtures through validate ---------------------------------------

def test_fixture_sets_are_present():
    assert len(VALID) == 6
    assert len(INVALID) == 76


@pytest.mark.parametrize("path", VALID)
def test_every_valid_0_2_fixture_line_validates(path):
    for number, line in enumerate(text_lines(path), start=1):
        assert event_problems(json.loads(line)) == [], f"{path.name} line {number}"


@pytest.mark.parametrize("path", INVALID)
def test_every_invalid_0_2_fixture_is_rejected_by_validate(make_bundle_v0_2, events_v0_2, path):
    (line,) = text_lines(path)
    assert event_problems(json.loads(line))
    lines = [json.dumps(event) for event in events_v0_2] + [line]
    folder = make_bundle_v0_2(events_v0_2, lines=lines)
    assert any(text.startswith("events.jsonl line 12: ") for text in errors(check_bundle(folder)))
    assert validate(folder) == 1


# --- (b) schema_version must equal the manifest's -----------------------------

def test_0_1_event_in_a_0_2_bundle_is_an_error(make_bundle_v0_2, events_v0_2, events):
    # a gate's data is the same in 0.1 and 0.2, so the 0.1 gate passes its own schema
    events_v0_2[6] = events[4]
    check = check_bundle(make_bundle_v0_2(events_v0_2))
    assert errors(check) == ["events.jsonl line 7: schema_version '0.1' is not the manifest's '0.2'"]


def test_0_2_events_under_a_0_1_manifest_are_errors(make_bundle, events_v0_2):
    check = check_bundle(make_bundle(events_v0_2))
    mismatched = [text for text in errors(check) if "is not the manifest's '0.1'" in text]
    assert len(mismatched) == 11


def test_unknown_manifest_version_does_not_add_a_mismatch_per_event(make_bundle_v0_2):
    found = errors(check_bundle(make_bundle_v0_2(manifest_changes={"schema_version": "0.9"})))
    assert found == ["manifest.json: unknown schema_version '0.9' (known: 0.1, 0.2, 0.3)"]


# --- (c) refs ----------------------------------------------------------------

def schema_ref_fields(node):
    """Every property name ending in _ref anywhere in a schema."""
    found = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                found |= {name for name in value if name.endswith("_ref")}
            found |= schema_ref_fields(value)
    elif isinstance(node, list):
        for value in node:
            found |= schema_ref_fields(value)
    return found


def test_the_tests_below_cover_every_ref_the_0_2_schema_allows():
    schema = json.loads((CONTRACTS / "trace.v0.2.schema.json").read_text(encoding="utf-8"))
    assert schema_ref_fields(schema) == REF_FIELDS


@pytest.mark.parametrize("index,field,line", [
    (1, "brief_ref", 2), (1, "output_ref", 2),
    (4, "deliverable_ref", 5), (4, "self_critique_ref", 5),
    (7, "before_ref", 8), (7, "after_ref", 8),
])
def test_every_0_2_ref_must_be_in_the_artifact_map(make_bundle_v0_2, events_v0_2, index, field, line):
    edited = json.loads(json.dumps(events_v0_2))
    edited[index]["data"][field] = dict(UNMAPPED)
    # the manifest is computed from the unedited events, so the edited ref is not mapped
    folder = make_bundle_v0_2(events_v0_2, lines=[json.dumps(event) for event in edited])
    assert errors(check_bundle(folder)) == [
        f"events.jsonl line {line}: {field} {UNMAPPED['path']} (sha256 {UNMAPPED['sha256']}) "
        "is not in the manifest's artifact map"]


def test_find_refs_walks_nested_objects_and_lists():
    ref = {"path": "output/example/nested.md", "sha256": "ab" * 32}
    data = {"brief_ref": ref, "output_ref": None,
            "outer": {"items": [{"count": 1}, {"inner_ref": ref, "empty_ref": None}]}}
    assert bundle.find_refs(data) == [("brief_ref", ref), ("outer.items[1].inner_ref", ref)]


def test_find_refs_skips_what_is_not_a_ref():
    changed_file = {"path": "src/example.py", "sha256": "ab" * 32}
    data = {
        "step_list": {"steps": [{"changes": {"added": [changed_file], "changed": [changed_file],
                                             "deleted": [], "generated": [], "uncredited": []}}]},
        "tokens": {"model_ref": {"input": 1, "output": 2, "cache_read": 0, "cache_creation": 0}},
    }
    assert bundle.find_refs(data) == []


def test_find_refs_on_every_0_2_valid_fixture_finds_only_the_schema_refs():
    for path in VALID:
        for line in text_lines(path):
            for field, _ in bundle.find_refs(json.loads(line)["data"]):
                assert field in REF_FIELDS, (path.name, field)


def test_a_nested_ref_is_checked_against_the_map(tmp_path):
    ref = {"path": "output/example/nested.md", "sha256": "ab" * 32}
    event = {"event_id": "nested-1", "data": {"outer": {"items": [{"inner_ref": ref}]}}}

    check = bundle.BundleCheck(tmp_path)
    check.events = [(3, event)]
    bundle.check_refs(check, {})
    assert errors(check) == [
        f"events.jsonl line 3: outer.items[0].inner_ref {ref['path']} (sha256 {ref['sha256']}) "
        "is not in the manifest's artifact map"]

    check = bundle.BundleCheck(tmp_path)
    check.events = [(3, event)]
    bundle.check_refs(check, {(ref["path"], ref["sha256"]): ("exported", "cd" * 32)})
    assert check.errors == []
    assert [(r.event_id, r.field, r.status, r.artifact) for r in check.refs] == [
        ("nested-1", "outer.items[0].inner_ref", "exported", "cd" * 32)]


# --- (d) ordering: hop_steps -------------------------------------------------

def test_hop_steps_before_its_brief_is_a_warning(make_bundle_v0_2, events_v0_2):
    events_v0_2.insert(1, events_v0_2.pop(3))
    check = check_bundle(make_bundle_v0_2(events_v0_2))
    assert check.errors == []
    assert warnings(check) == ["ordering: line 2 hop_steps of hop 1 comes before that hop's brief (line 3)"]


def test_reconstructed_hop_steps_before_its_brief_is_a_warning(make_bundle_v0_2, events_v0_2):
    events_v0_2[3]["fidelity"] = "reconstructed"
    events_v0_2.insert(1, events_v0_2.pop(3))
    folder = make_bundle_v0_2(events_v0_2)
    check = check_bundle(folder)
    assert check.errors == []
    assert warnings(check) == ["ordering: line 2 hop_steps of hop 1 comes before that hop's brief "
                               "(line 3) (involves a reconstructed event)"]
    assert validate(folder) == 0


def test_hop_steps_without_a_brief_is_an_error(make_bundle_v0_2, events_v0_2):
    events_v0_2[3]["hop"] = 2
    found = errors(check_bundle(make_bundle_v0_2(events_v0_2)))
    assert found == ["ordering: line 4 hop_steps of hop 2 has no brief"]


def test_hop_steps_need_not_follow_its_hop_run(make_bundle_v0_2, events_v0_2):
    events_v0_2[2], events_v0_2[3] = events_v0_2[3], events_v0_2[2]
    assert check_bundle(make_bundle_v0_2(events_v0_2)).problems == []


# --- (b) one brief, hop_run, hop_steps and hop_result per hop -----------------

@pytest.mark.parametrize("index,name", [(1, "brief"), (2, "hop_run"), (3, "hop_steps"), (4, "hop_result")])
def test_a_second_0_2_hop_event_of_a_hop_is_an_error(make_bundle_v0_2, events_v0_2, index, name):
    events_v0_2.insert(index + 1, clone(events_v0_2[index], "again"))
    folder = make_bundle_v0_2(events_v0_2)
    assert errors(check_bundle(folder)) == [
        f"events.jsonl line {index + 2}: {name} of hop 1 repeats line {index + 1}"]
    assert validate(folder) == 1


# --- (d) ordering: orchestrator_run ------------------------------------------

def test_orchestrator_run_may_come_anywhere_between_task_opened_and_archived(make_bundle_v0_2, events_v0_2):
    task_opened, brief, hop_run, hop_steps, hop_result, orchestrator_run, *rest = events_v0_2
    *middle, archived = rest
    early = clone(orchestrator_run, "early")
    late = clone(orchestrator_run, "late")
    ordered = [task_opened, early, brief, orchestrator_run, hop_run, hop_steps, hop_result, *middle,
               late, archived]
    assert check_bundle(make_bundle_v0_2(ordered)).problems == []


def test_orchestrator_run_before_task_opened_is_a_warning(make_bundle_v0_2, events_v0_2):
    events_v0_2.insert(0, events_v0_2.pop(5))
    check = check_bundle(make_bundle_v0_2(events_v0_2))
    assert check.errors == []
    assert warnings(check) == ["ordering: line 2 task_opened is not the first event (line 1 is orchestrator_run)"]


def test_orchestrator_run_after_archived_is_an_error(make_bundle_v0_2, events_v0_2):
    events_v0_2.append(events_v0_2.pop(5))
    found = errors(check_bundle(make_bundle_v0_2(events_v0_2)))
    assert found == ["ordering: line 10 archived is not the last event (1 event(s) follow, the first at line 11)"]
