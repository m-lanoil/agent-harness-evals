"""What schema 0.3 adds to a correction, and its shorter outcome, in every command.

Synthetic bundles only.
"""
import pytest

import cli
import report
import store
from conftest import write_bundle
from event_builders import ev, number, opened, sound

RULE = {"path": "rules/example.md", "heading": "Example section"}
ODD = {"path": "rules/odd.md", "heading": "The `x` | y"}
FAULTS = [(RULE, "not_followed", "likely"), (ODD, "wrong", "possible"), (RULE, "missing", "ruled_out"),
          (None, "none", None), (None, None, None)]
FIELDS = ("instruction", "instruction_fault", "context_verdict")
LATEST_FIRST = [f"2026-12-01T{hour}:00:00Z" for hour in (14, 13, 12, 11, 10)]


def corrected(task_id):
    return number(task_id, [
        opened("0.3"),
        *[ev("correction", "0.3", head={"ts": ts}, **dict(zip(FIELDS, fault)))
          for ts, fault in zip(LATEST_FIRST, FAULTS)],
        ev("outcome", "0.3")])


@pytest.fixture
def delivered(ex):
    ex.deliver("new", 1, corrected("new"))
    ex.deliver("mid", 1, sound("mid", "0.2"))
    ex.deliver("old", 1, sound("old", "0.1"))
    assert ex.run() == 0
    return ex


def query(ex, name, task_id):
    with store.Store(ex.db) as db:
        return [dict(row) for row in db.query(store.FIGURE_QUERIES[name], (task_id,))]


def test_results_list_each_correction_in_bundle_order(delivered):
    found = delivered.tasks()["new"]["corrections"]
    assert found == [
        {"event_id": f"new-{n}", "time": ts.replace("Z", ".000000Z"), **dict(zip(FIELDS, fault))}
        for n, (ts, fault) in enumerate(zip(LATEST_FIRST, FAULTS), start=2)]


@pytest.mark.parametrize("task_id", ["mid", "old"])
def test_older_corrections_have_null_in_the_new_fields(delivered, task_id):
    [entry] = delivered.tasks()[task_id]["corrections"]
    assert [entry[field] for field in FIELDS] == [None, None, None]
    assert "instruction fault" not in report.report_text(delivered.db, task_id).split("## Task")[1]


def test_no_typed_text_of_a_correction_or_outcome_in_the_results(ex):
    ex.deliver("new", 1, number("new", [
        opened("0.3"),
        ev("correction", "0.3", what_was_wrong="typed", how_found="typed", cause="typed"),
        ev("outcome", "0.3", error_cost="typed", used_as_deliverable="typed", eval_result="typed",
           harness_issues="typed")]))
    assert ex.run() == 0
    assert "typed" not in ex.file.read_text(encoding="utf-8")


def test_query_agrees_with_the_results(delivered):
    for task_id, task in delivered.tasks().items():
        rows = query(delivered, "task_corrections", task_id)
        assert [(r["event_id"], r["path"], r["heading"], r["instruction_fault"], r["context_verdict"])
                for r in rows] == [
            (c["event_id"], (c["instruction"] or {}).get("path"), (c["instruction"] or {}).get("heading"),
             c["instruction_fault"], c["context_verdict"]) for c in task["corrections"]]


def test_report_shows_the_fault_of_each_correction(delivered):
    text = report.report_text(delivered.db, "new")
    assert [line for line in text.splitlines() if line.startswith("- `new-")] == [
        '- `new-2`: instruction fault **not_followed**, `rules/example.md`, section "Example section". '
        "Context verdict: **likely**.",
        '- `new-3`: instruction fault **wrong**, `rules/odd.md`, section "The `x` | y". '
        "Context verdict: **possible**.",
        '- `new-4`: instruction fault **missing**, `rules/example.md`, section "Example section". '
        "Context verdict: **ruled_out**.",
        "- `new-5`: instruction fault **none**. Context verdict: **not assessed**.",
        "- `new-6`: instruction fault **unknown**. Context verdict: **not assessed**."]


def test_outcome_without_fix_counts(delivered):
    text = report.report_text(delivered.db, "new")
    assert ("This trace schema version records no fix counts in the outcome, only in corrections.\n\n"
            "| event_id | Date |\n") in text
    [row] = query(delivered, "task_outcomes", "new")
    assert row["date"] == "2026-12-01"
    assert [row[field] for field, _ in report.FIX_COUNTS] == [None] * 4


def test_every_command_accepts_0_3(make_bundle_v0_3, bundles_dir, tmp_path):
    folder, db = str(make_bundle_v0_3()), str(tmp_path / "s.sqlite")
    assert cli.main(["validate", folder]) == 0
    assert cli.main(["ingest", folder, "--db", db]) == 0
    assert cli.main(["rebuild", str(bundles_dir), "--db", db]) == 0
    assert cli.main(["report", "--db", db]) == 0


def test_absolute_path_is_refused_without_printing_the_path(ex, tmp_path, capsys):
    events = number("bad", [opened("0.3"), ev("correction", "0.3", instruction={**RULE, "path": "/private/x.md"},
                                             instruction_fault="wrong")])
    folder = write_bundle(tmp_path / "bad", events, manifest_changes={"schema_version": "0.3"})
    assert cli.main(["validate", str(folder)]) == 1
    said = "".join(capsys.readouterr())
    assert "line 2" in said and "/private/x.md" not in said
    ex.deliver("bad", 1, events)
    ex.deliver("good", 1, sound("good", "0.3"))
    assert ex.run() == 1
    assert ex.coverage()["bad"]["status"] == "refused"
    assert set(ex.tasks()) == {"good"}
