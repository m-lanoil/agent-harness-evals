"""validate: manifest, events, completeness, ordering and exit codes, on synthetic bundles."""
import json

import pytest

import cli
from bundle import check_bundle

REPORT = ("output/example/report.md", "a1" * 32)
REPORT_AFTER = ("output/example/report.md", "3f" * 32)
BRIEF = ("output/example/brief.md", "3f" * 32)


def errors(check):
    return [p.text for p in check.errors]


def warnings(check):
    return [p.text for p in check.warnings]


def clone(event, suffix, **changes):
    copy = json.loads(json.dumps(event))
    copy["event_id"] = f"{event['event_id']}-{suffix}"
    copy.update(changes)
    return copy


def validate(folder):
    return cli.main(["validate", str(folder)])


# --- clean bundle and exit codes ---------------------------------------------

def test_clean_bundle_has_no_problems(make_bundle):
    check = check_bundle(make_bundle())
    assert check.problems == []
    assert len(check.events) == 9
    assert len(check.refs) == 5
    assert len(check.texts) == 3
    assert check.recorded == []


def test_clean_bundle_exits_0(make_bundle, capsys):
    assert validate(make_bundle()) == 0
    assert "example-task: 0 error(s), 0 warning(s), 0 recorded ref(s)" in capsys.readouterr().out


def test_not_a_directory_exits_2(tmp_path):
    assert validate(tmp_path / "no-such-bundle") == 2


def test_no_bundle_argument_exits_2():
    with pytest.raises(SystemExit):
        cli.main(["validate"])


def test_unknown_command_exits_2():
    with pytest.raises(SystemExit):
        cli.main(["export"])


# --- (a) manifest ------------------------------------------------------------

def test_manifest_not_json(make_bundle):
    folder = make_bundle()
    (folder / "manifest.json").write_text("{not json", encoding="utf-8")
    assert "manifest.json is not UTF-8 JSON" in errors(check_bundle(folder))
    assert validate(folder) == 1


def test_manifest_missing(make_bundle):
    folder = make_bundle()
    (folder / "manifest.json").unlink()
    assert "manifest.json is missing" in errors(check_bundle(folder))


@pytest.mark.parametrize("key", ["schema_version", "task_id", "event_count", "events_by_type", "artifacts"])
def test_manifest_field_relied_on_is_required(make_bundle, edit_manifest, key):
    folder = make_bundle()
    edit_manifest(folder, lambda manifest: manifest.pop(key))
    assert any(key in text for text in errors(check_bundle(folder)))
    assert validate(folder) == 1


def test_manifest_unknown_schema_version_is_named(make_bundle):
    folder = make_bundle(manifest_changes={"schema_version": "0.9"})
    assert any("'0.9'" in text for text in errors(check_bundle(folder)))


# --- (b) events --------------------------------------------------------------

def test_line_not_json(make_bundle, events):
    lines = [json.dumps(event) for event in events]
    lines[3] = "{oops"
    assert "events.jsonl line 4 is not JSON" in errors(check_bundle(make_bundle(events, lines=lines)))


def test_empty_line(make_bundle, events):
    lines = [json.dumps(event) for event in events]
    lines.insert(2, "")
    assert "events.jsonl line 3 is empty" in errors(check_bundle(make_bundle(events, lines=lines)))


def test_event_failing_the_schema_names_line_and_field(make_bundle, events):
    events[4]["data"]["decision"] = "maybe"
    found = errors(check_bundle(make_bundle(events)))
    assert any(text.startswith("events.jsonl line 5: data/decision: failed") for text in found)
    assert not any("maybe" in text for text in found)


def test_event_with_unknown_schema_version_is_named(make_bundle, events):
    events[2]["schema_version"] = "0.9"
    assert ("events.jsonl line 3: unknown schema_version '0.9' (known: 0.1, 0.2, 0.3)"
            in errors(check_bundle(make_bundle(events))))


def test_event_of_another_known_version_than_the_manifest_is_an_error(make_bundle, events):
    # a gate's data is the same in 0.1 and 0.2, so this event passes the 0.2 schema
    events[4]["schema_version"] = "0.2"
    check = check_bundle(make_bundle(events))
    assert errors(check) == ["events.jsonl line 5: schema_version '0.2' is not the manifest's '0.1'"]


def test_event_without_schema_version(make_bundle, events):
    del events[2]["schema_version"]
    assert "events.jsonl line 3: no schema_version" in errors(check_bundle(make_bundle(events)))


def test_task_id_must_equal_the_manifests(make_bundle):
    found = errors(check_bundle(make_bundle(manifest_changes={"task_id": "other-task"})))
    assert "events.jsonl line 1: task_id 'example-task' is not the manifest's 'other-task'" in found


def test_event_ids_are_unique(make_bundle, events):
    events[5]["event_id"] = events[4]["event_id"]
    found = errors(check_bundle(make_bundle(events)))
    assert f"events.jsonl line 6: event_id {events[4]['event_id']} repeats line 5" in found


@pytest.mark.parametrize("index,name", [(1, "brief"), (2, "hop_run"), (3, "hop_result")])
def test_a_second_hop_event_of_a_hop_is_an_error(make_bundle, events, index, name):
    events.insert(index + 1, clone(events[index], "again"))
    folder = make_bundle(events)
    assert errors(check_bundle(folder)) == [
        f"events.jsonl line {index + 2}: {name} of hop 1 repeats line {index + 1}"]
    assert validate(folder) == 1


def test_a_second_reconstructed_hop_run_is_an_error_not_a_warning(make_bundle, events):
    events[2]["fidelity"] = "reconstructed"
    events.insert(3, clone(events[2], "again"))
    check = check_bundle(make_bundle(events))
    assert errors(check) == ["events.jsonl line 4: hop_run of hop 1 repeats line 3"]
    assert warnings(check) == []


def test_a_null_hop_has_one_hop_run_too(make_bundle, events):
    events[2]["hop"] = None
    events.insert(3, clone(events[2], "again"))
    found = errors(check_bundle(make_bundle(events)))
    assert "events.jsonl line 4: hop_run of hop null repeats line 3" in found


def test_event_count_must_match(make_bundle):
    found = errors(check_bundle(make_bundle(manifest_changes={"event_count": 10})))
    assert "events.jsonl has 9 line(s); the manifest's event_count is 10" in found


def test_events_by_type_must_match(make_bundle, edit_manifest):
    folder = make_bundle()
    edit_manifest(folder, lambda manifest: manifest["events_by_type"].update(gate=2))
    assert "events.jsonl has 1 gate event(s); events_by_type says 2" in errors(check_bundle(folder))


# --- (c) completeness --------------------------------------------------------

def artifact_file(folder, key):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    entry = next(e for e in manifest["artifacts"] if (e["path"], e["sha256"]) == key)
    return folder / entry["artifact"]


def test_mapped_artifact_must_exist(make_bundle):
    folder = make_bundle()
    artifact_file(folder, BRIEF).unlink()
    assert any(text.endswith("does not exist") for text in errors(check_bundle(folder)))


def test_artifact_sha256_must_equal_its_name(make_bundle):
    folder = make_bundle()
    target = artifact_file(folder, BRIEF)
    target.write_bytes(b"edited after export\n")
    assert f"artifacts/{target.name}: its sha256 does not equal its name" in errors(check_bundle(folder))


def test_every_ref_must_be_in_the_artifact_map(make_bundle, edit_manifest):
    folder = make_bundle()

    def drop_brief(manifest):
        manifest["artifacts"] = [e for e in manifest["artifacts"] if (e["path"], e["sha256"]) != BRIEF]

    edit_manifest(folder, drop_brief)
    check = check_bundle(folder)
    assert any(text.startswith("events.jsonl line 2: brief_ref output/example/brief.md")
               for text in errors(check))
    assert any("is not in the manifest's artifact map" in text for text in warnings(check))


@pytest.mark.parametrize("status", ["missing", "changed", "not_text"])
def test_recorded_statuses_are_not_errors(make_bundle, capsys, status):
    folder = make_bundle(statuses={REPORT_AFTER: status})
    check = check_bundle(folder)
    assert check.errors == []
    assert [(r.event_id, r.field, r.status) for r in check.recorded] == [
        ("00000000-0000-5000-8000-000000000006", "after_ref", status)
    ]
    assert validate(folder) == 0
    assert f"recorded: after_ref of event_id 00000000-0000-5000-8000-000000000006 is {status}" in (
        capsys.readouterr().out)


def test_unknown_artifact_status_is_an_error(make_bundle, edit_manifest):
    folder = make_bundle()
    edit_manifest(folder, lambda manifest: manifest["artifacts"][0].update(status="lost"))
    assert "manifest.json artifacts[0]: unknown status 'lost'" in errors(check_bundle(folder))


def test_unlisted_artifact_file_is_a_warning(make_bundle):
    folder = make_bundle()
    (folder / "artifacts" / "stray").write_bytes(b"x")
    check = check_bundle(folder)
    assert check.errors == []
    assert "artifacts/stray is not in the manifest's artifact map" in warnings(check)
    assert validate(folder) == 0


# --- (d) ordering ------------------------------------------------------------

def test_task_opened_not_first_is_a_warning(make_bundle, events):
    events[0], events[1] = events[1], events[0]
    folder = make_bundle(events, name="example-task")
    check = check_bundle(folder)
    assert check.errors == []
    assert warnings(check) == ["ordering: line 2 task_opened is not the first event (line 1 is brief)"]
    assert validate(folder) == 0


def test_task_opened_not_first_and_reconstructed_is_a_warning(make_bundle, events):
    events[0]["fidelity"] = "reconstructed"
    events[0], events[1] = events[1], events[0]
    folder = make_bundle(events, name="example-task")
    check = check_bundle(folder)
    assert check.errors == []
    assert warnings(check) == ["ordering: line 2 task_opened is not the first event (line 1 is brief) "
                               "(involves a reconstructed event)"]
    assert validate(folder) == 0


def test_no_task_opened_is_an_error(make_bundle, events):
    found = errors(check_bundle(make_bundle(events[1:], name="example-task")))
    assert "ordering: there is no task_opened event" in found


def test_hop_run_before_its_brief_is_a_warning(make_bundle, events):
    events[1], events[2] = events[2], events[1]
    check = check_bundle(make_bundle(events))
    assert check.errors == []
    assert warnings(check) == ["ordering: line 2 hop_run of hop 1 comes before that hop's brief (line 3)"]


def test_reconstructed_hop_run_before_its_brief_is_a_warning(make_bundle, events):
    events[2]["fidelity"] = "reconstructed"
    events[1], events[2] = events[2], events[1]
    check = check_bundle(make_bundle(events))
    assert check.errors == []
    assert len(check.warnings) == 1


def test_hop_events_without_a_brief_are_errors(make_bundle, events):
    del events[1]
    found = errors(check_bundle(make_bundle(events)))
    assert "ordering: line 2 hop_run of hop 1 has no brief" in found
    assert "ordering: line 3 hop_result of hop 1 has no brief" in found


def test_archived_not_last_is_an_error(make_bundle, events):
    archived = events.pop()
    events.insert(7, archived)
    found = errors(check_bundle(make_bundle(events)))
    assert "ordering: line 8 archived is not the last event (1 event(s) follow, the first at line 9)" in found


def test_ordering_is_per_hop_and_outcome_need_not_be_last(make_bundle, events):
    task_opened, brief, hop_run, hop_result, gate, correction, rule_change, outcome, _ = events
    brief_2 = clone(brief, "h2", hop=2)
    hop_run_2 = clone(hop_run, "h2", hop=2)
    hop_result_2 = clone(hop_result, "h2", hop=2)
    hop_run["fidelity"] = "reconstructed"
    ordered = [task_opened, brief, brief_2, hop_run_2, hop_result_2, hop_result,
               gate, rule_change, outcome, correction, hop_run]
    check = check_bundle(make_bundle(ordered))
    assert check.problems == []
