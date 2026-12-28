"""Store and report on a store that holds a schema 0.1 bundle and a schema 0.2 bundle.

old-task is the 0.1 fixture (events old-task-1 .. old-task-9: 6 correction, 8 outcome).
new-task is the 0.2 fixture (events new-task-1 .. new-task-11: 4 hop_steps,
6 orchestrator_run, 8 correction, 10 outcome). Synthetic bundles only.
"""
import json

import cli
import report
import store

OLD, NEW = "old-task", "new-task"
V0_2_COUNTS = ("unsupported_claims_fixed", "deliverable_faults_fixed", "process_errors_fixed")
HEADINGS = {
    "# Harness eval report", "## How to read this report", f"## Task `{NEW}`", f"## Task `{OLD}`",
    "### Hop runs", "### Tokens by model", "### Gates", "### Corrections", "### Outcome",
    "### Late events", "### Rule checks", "## Rule checks", "### Rule checks by rule",
    "### Rule checks by worker", "## Per worker", "### Hop runs by worker", "### Tokens by worker", "### Gates by worker",
}


def mixed_store(tmp_path, make_bundle, make_bundle_v0_2, events, events_v0_2, moved_to_task):
    db = tmp_path / "store.sqlite"
    old = make_bundle(moved_to_task(events, OLD))
    new = make_bundle_v0_2(moved_to_task(events_v0_2, NEW))
    assert cli.main(["ingest", str(old), str(new), "--db", str(db)]) == 0
    return db


def built(db, task_id=None):
    with store.Store(db) as opened:
        return report.build(opened.report_inputs(task_id))


def query(db, sql, parameters=()):
    with store.Store(db) as opened:
        return opened.query(sql, parameters)


# --- store -------------------------------------------------------------------

def test_both_versions_are_ingested_side_by_side(make_bundle, make_bundle_v0_2, events, events_v0_2,
                                                 moved_to_task, tmp_path):
    db = mixed_store(tmp_path, make_bundle, make_bundle_v0_2, events, events_v0_2, moved_to_task)
    with store.Store(db) as opened:
        # the two fixtures' synthetic artifacts have the same texts, so they are stored once
        assert opened.counts() == {"meta": 1, "bundles": 2, "events": 20, "artifacts": 3, "refs": 10,
                                   "hop_workers": 2}
    bundles = query(db, "SELECT task_id, schema_version FROM bundles ORDER BY task_id")
    assert [(r["task_id"], r["schema_version"]) for r in bundles] == [(NEW, "0.2"), (OLD, "0.1")]
    per_version = query(db, "SELECT task_id, schema_version, COUNT(*) AS n FROM events "
                            "GROUP BY task_id, schema_version ORDER BY task_id")
    assert [(r["task_id"], r["schema_version"], r["n"]) for r in per_version] == [
        (NEW, "0.2", 11), (OLD, "0.1", 9)]


def test_new_event_types_are_stored_like_the_others(make_bundle, make_bundle_v0_2, events, events_v0_2,
                                                    moved_to_task, tmp_path):
    db = mixed_store(tmp_path, make_bundle, make_bundle_v0_2, events, events_v0_2, moved_to_task)
    rows = query(db, "SELECT line, event_id, event, hop, schema_version, data FROM events "
                     "WHERE event IN ('hop_steps', 'orchestrator_run') ORDER BY line")
    assert [(r["line"], r["event_id"], r["event"], r["hop"], r["schema_version"]) for r in rows] == [
        (4, f"{NEW}-4", "hop_steps", 1, "0.2"), (6, f"{NEW}-6", "orchestrator_run", None, "0.2")]
    assert json.loads(rows[0]["data"]) == events_v0_2[3]["data"]
    assert json.loads(rows[1]["data"]) == events_v0_2[5]["data"]

    with store.Store(db) as opened:
        hop_1 = opened.query(store.EXAMPLE_QUERIES["events_of_hop"], (NEW, 1))
        assert [row["event"] for row in hop_1] == [
            "brief", "hop_run", "hop_steps", "hop_result", "gate", "correction", "rule_change"]
        runs = opened.query(store.EXAMPLE_QUERIES["orchestrator_runs_of_task"], (NEW,))
        assert opened.query(store.EXAMPLE_QUERIES["orchestrator_runs_of_task"], (OLD,)) == []
    step_list = events_v0_2[5]["data"]["step_list"]
    assert [(r["event_id"], r["step_count"], r["complete"]) for r in runs] == [
        (f"{NEW}-6", step_list["step_count"], "true" if step_list["complete"] else "false")]


# --- report: build -----------------------------------------------------------

def test_fix_counts_stay_apart(make_bundle, make_bundle_v0_2, events, events_v0_2, moved_to_task, tmp_path):
    db = mixed_store(tmp_path, make_bundle, make_bundle_v0_2, events, events_v0_2, moved_to_task)
    tasks = {task["task_id"]: task for task in built(db)["tasks"]}
    assert list(tasks) == [NEW, OLD]
    old, new = tasks[OLD], tasks[NEW]
    nothing = {"value": None, "known": 0, "null": 0}

    assert [c["counts"] for c in old["corrections"]] == [{"claims_fixed": 1}]
    assert old["fixed"] == {"claims_fixed": {"value": 1, "known": 1, "null": 0},
                            **{field: nothing for field in V0_2_COUNTS}}
    assert [o["counts"] for o in old["outcomes"]] == [{"claims_fixed": "1-3"}]

    assert [c["counts"] for c in new["corrections"]] == [
        {"unsupported_claims_fixed": 0, "deliverable_faults_fixed": 1, "process_errors_fixed": 0}]
    assert new["fixed"] == {
        "claims_fixed": nothing,
        "unsupported_claims_fixed": {"value": 0, "known": 1, "null": 0},
        "deliverable_faults_fixed": {"value": 1, "known": 1, "null": 0},
        "process_errors_fixed": {"value": 0, "known": 1, "null": 0},
    }
    assert [o["counts"] for o in new["outcomes"]] == [
        {"unsupported_claims_fixed": 0, "deliverable_faults_fixed": 1, "process_errors_fixed": 0}]


def test_hop_runs_of_both_versions_count_alike(make_bundle, make_bundle_v0_2, events, events_v0_2,
                                               moved_to_task, tmp_path):
    db = mixed_store(tmp_path, make_bundle, make_bundle_v0_2, events, events_v0_2, moved_to_task)
    report_data = built(db)
    tasks = {task["task_id"]: task for task in report_data["tasks"]}
    assert tasks[OLD]["run_totals"]["metrics"]["turns"] == {"value": 13, "known": 1, "null": 0}
    assert tasks[NEW]["run_totals"]["metrics"]["turns"] == {"value": 5, "known": 1, "null": 0}
    developer = {w["worker"]: w for w in report_data["workers"]}["developer"]
    assert developer["runs"]["event_ids"] == [f"{NEW}-3", f"{OLD}-3"]
    assert developer["runs"]["metrics"]["turns"] == {"value": 18, "known": 2, "null": 0}


def test_figure_queries_agree_with_the_report_on_fix_counts(make_bundle, make_bundle_v0_2, events,
                                                            events_v0_2, moved_to_task, tmp_path):
    db = mixed_store(tmp_path, make_bundle, make_bundle_v0_2, events, events_v0_2, moved_to_task)
    tasks = {task["task_id"]: task for task in built(db)["tasks"]}
    for task_id, task in tasks.items():
        row = query(db, store.FIGURE_QUERIES["task_correction_totals"], (task_id,))[0]
        assert row["corrections"] == len(task["corrections"])
        for field, _ in report.FIX_COUNTS:
            result = task["fixed"][field]
            assert (row[f"{field}_events"], row[field], row[f"{field}_known"]) == (
                result["known"] + result["null"], result["value"], result["known"]), (task_id, field)
    outcomes = {r["event_id"]: r for r in
                query(db, store.FIGURE_QUERIES["task_outcomes"], (NEW,))
                + query(db, store.FIGURE_QUERIES["task_outcomes"], (OLD,))}
    assert outcomes[f"{OLD}-8"]["schema_version"] == "0.1"
    assert [outcomes[f"{OLD}-8"][field] for field in V0_2_COUNTS] == [None, None, None]
    assert outcomes[f"{OLD}-8"]["claims_fixed"] == "1-3"
    assert outcomes[f"{NEW}-10"]["schema_version"] == "0.2"
    assert outcomes[f"{NEW}-10"]["claims_fixed"] is None
    assert [outcomes[f"{NEW}-10"][field] for field in V0_2_COUNTS] == [0, 1, 0]


# --- report: text ------------------------------------------------------------

def test_report_runs_on_the_mixed_store(make_bundle, make_bundle_v0_2, events, events_v0_2,
                                        moved_to_task, tmp_path):
    db = mixed_store(tmp_path, make_bundle, make_bundle_v0_2, events, events_v0_2, moved_to_task)
    text = report.report_text(db)
    assert {line for line in text.splitlines() if line.startswith("#")} == HEADINGS
    assert "1 correction. Claims fixed, added up: 1." in text
    assert "| `old-task-6` | 1 | 1 |" in text
    assert "| `old-task-8` | 2026-12-01 | `1-3` |" in text
    assert ("1 correction. Unsupported claims fixed, added up: 0. Deliverable faults fixed, added up: 1. "
            "Process errors fixed, added up: 0.") in text
    assert "| event_id | Hop | Unsupported claims fixed | Deliverable faults fixed | Process errors fixed |" in text
    assert "| `new-task-8` | 1 | 0 | 1 | 0 |" in text
    assert "| event_id | Date | Unsupported claims fixed | Deliverable faults fixed | Process errors fixed |" in text
    assert "| `new-task-10` | 2026-12-01 | 0 | 1 | 0 |" in text
    # hop_steps is cited by the rule checks; orchestrator_run is stored but not reported
    assert f"`{NEW}-4`" in text
    assert f"`{NEW}-6`" not in text


def test_report_runs_on_a_store_with_only_0_2(make_bundle_v0_2, events_v0_2, moved_to_task, tmp_path):
    db = tmp_path / "store.sqlite"
    folder = make_bundle_v0_2(moved_to_task(events_v0_2, NEW))
    assert cli.main(["ingest", str(folder), "--db", str(db)]) == 0
    text = report.report_text(db)
    assert f"## Task `{NEW}`" in text
    assert "Claims fixed, added up" not in text
    assert cli.main(["report", "--db", str(db)]) == 0


def test_one_task_with_both_kinds_shows_each_only_where_recorded():
    # validate refuses a bundle that mixes versions, so build() gets the rows directly
    def event(line, kind, data):
        return {"task_id": "t", "line": line, "event_id": f"e-{line}", "event": kind, "hop": None,
                "fidelity": "recorded", "data": data}

    rows = {
        "tasks": [{"task_id": "t", "topic": None, "exported_at": None, "event_count": 4}],
        "events": [
            event(1, "correction", {"claims_fixed": 3}),
            event(2, "correction", {"unsupported_claims_fixed": 1, "deliverable_faults_fixed": None,
                                    "process_errors_fixed": 2}),
            event(3, "outcome", {"date": "2026-12-01", "claims_fixed": "4+"}),
            event(4, "outcome", {"date": "2026-12-02", "unsupported_claims_fixed": 2,
                                 "deliverable_faults_fixed": 0, "process_errors_fixed": None}),
        ],
        "workers": [],
    }
    built_report = report.build(rows)
    fixed = built_report["tasks"][0]["fixed"]
    assert fixed["claims_fixed"] == {"value": 3, "known": 1, "null": 0}
    assert fixed["deliverable_faults_fixed"] == {"value": None, "known": 0, "null": 1}
    text = report.render(built_report, "rows")
    assert ("2 corrections. Claims fixed, added up: 3, from 1 of the 2 corrections. "
            "Unsupported claims fixed, added up: 1, from 1 of the 2 corrections. "
            "Deliverable faults fixed, added up: unknown (0 of 1 known), from 1 of the 2 corrections. "
            "Process errors fixed, added up: 2, from 1 of the 2 corrections.") in text
    assert "| `e-1` | — | 3 | — | — | — |" in text
    assert "| `e-2` | — | — | 1 | unknown | 2 |" in text
    assert "| `e-3` | 2026-12-01 | `4+` | — | — | — |" in text
    assert "| `e-4` | 2026-12-02 | — | 2 | 0 | unknown |" in text
