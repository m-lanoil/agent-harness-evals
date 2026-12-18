"""The eval report's arithmetic, null handling and command, on synthetic bundles.

The bundle built here has three hops. Hop 1 (developer) has the fixture's full hop_run.
Hop 2 (researcher) has a hop_run with some values null. Hop 3 (developer) has a
reconstructed hop_run whose values are all null. There are two hop-level gates, two
task-level gates, two corrections (one with claims_fixed null) and one outcome. Every
float used adds up exactly in binary, so the totals can be compared with ==.
"""
import json
from pathlib import Path

import cli
import report
import store

TASK = "report-task"
VALID = Path(__file__).resolve().parent.parent / "contracts" / "fixtures" / "valid"


def fixture_lines(name):
    text = (VALID / name).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.split("\n") if line.strip()]


def null_hop_run_data():
    return fixture_lines("hop_run_reconstructed.jsonl")[0]["data"]


def report_events(task_id=TASK):
    """The synthetic task described in the module docstring, in a valid file order."""
    base = {event["event"]: event for event in fixture_lines("one_of_each_event.jsonl")}
    events = []

    def add(kind, hop, data_changes=None, data=None, fidelity="recorded"):
        event = json.loads(json.dumps(base[kind]))
        event["task_id"] = task_id
        event["event_id"] = f"{task_id}-{len(events) + 1:02d}"
        event["hop"] = hop
        event["fidelity"] = fidelity
        if data is not None:
            event["data"] = data
        event["data"].update(data_changes or {})
        events.append(event)

    add("task_opened", None)
    add("brief", 1, {"worker": "developer"})
    add("hop_run", 1)
    add("brief", 2, {"worker": "researcher"})
    add("hop_run", 2, {
        "cost_usd": 0.25, "turns": 7, "tool_calls": 5, "mcp_calls": None, "duration_s": 89.5,
        "peak_context_pct": 9.5,
        "tokens": {
            "example-model": {"input": 10, "output": None, "cache_read": 100, "cache_creation": 0},
            "other-model": {"input": 1, "output": 2, "cache_read": 3, "cache_creation": 4},
        },
    })
    add("brief", 3, {"worker": "developer"})
    add("hop_run", 3, data=null_hop_run_data(), fidelity="reconstructed")
    add("gate", 1, {"decision": "approved"})
    add("gate", 2, {"decision": "revised"})
    add("gate", None, {"decision": "approved"})
    add("gate", None, {"decision": "rejected"})
    add("correction", None, {"claims_fixed": 2})
    add("correction", None, {"claims_fixed": None})
    add("outcome", None, {"claims_fixed": "1-3"})
    add("archived", None)
    return events


def ids(*numbers, task_id=TASK):
    return [f"{task_id}-{number:02d}" for number in numbers]


def store_with(tmp_path, make_bundle, *task_ids):
    db = tmp_path / "store.sqlite"
    folders = [make_bundle(report_events(task_id)) for task_id in task_ids or (TASK,)]
    assert cli.main(["ingest", *[str(folder) for folder in folders], "--db", str(db)]) == 0
    return db


def built(db, task_id=None):
    with store.Store(db) as opened:
        return report.build(opened.report_inputs(task_id))


# total(): the null rules

def test_total_of_nothing():
    assert report.total([]) == {"value": None, "known": 0, "null": 0}


def test_total_of_only_nulls_is_unknown_not_zero():
    assert report.total([None, None]) == {"value": None, "known": 0, "null": 2}


def test_total_adds_known_values_and_counts_nulls():
    assert report.total([1, None, 2]) == {"value": 3, "known": 2, "null": 1}


def test_total_max():
    assert report.total([4.2, None, 9.5], "max") == {"value": 9.5, "known": 2, "null": 1}


def test_zero_is_known():
    assert report.total([0, None]) == {"value": 0, "known": 1, "null": 1}


def test_total_cell_text():
    assert report.total_cell(report.total([])) == "none"
    assert report.total_cell(report.total([None])) == "unknown (0 of 1 known)"
    assert report.total_cell(report.total([3, None, 4])) == "7 (2 of 3 known)"
    assert report.total_cell(report.total([1234567])) == "1,234,567"
    assert report.total_cell(report.total([0.75, 0.25]), "cost_usd") == "1.00"
    assert report.total_cell(report.total([210.5, 89.5]), "duration_s") == "300.0"


# build(): one task

def test_task_hop_run_totals(make_bundle, tmp_path):
    task = built(store_with(tmp_path, make_bundle))["tasks"][0]
    totals = task["run_totals"]
    assert totals["count"] == 3
    assert totals["event_ids"] == ids(3, 5, 7)
    metrics = totals["metrics"]
    assert metrics["cost_usd"] == {"value": 1.0, "known": 2, "null": 1}
    assert metrics["turns"] == {"value": 20, "known": 2, "null": 1}
    assert metrics["tool_calls"] == {"value": 14, "known": 2, "null": 1}
    assert metrics["mcp_calls"] == {"value": 2, "known": 1, "null": 2}
    assert metrics["duration_s"] == {"value": 300.0, "known": 2, "null": 1}
    assert metrics["peak_context_pct"] == {"value": 9.5, "known": 2, "null": 1}


def test_hop_runs_take_the_worker_of_their_hops_brief(make_bundle, tmp_path):
    task = built(store_with(tmp_path, make_bundle))["tasks"][0]
    assert [(run["hop"], run["worker"], run["fidelity"]) for run in task["runs"]] == [
        (1, "developer", "recorded"), (2, "researcher", "recorded"), (3, "developer", "reconstructed")]


def test_tokens_per_model_with_nulls(make_bundle, tmp_path):
    tokens = built(store_with(tmp_path, make_bundle))["tasks"][0]["run_totals"]["tokens"]
    assert tokens["recorded"] == 2
    assert tokens["null_event_ids"] == ids(7)
    example = tokens["models"]["example-model"]
    assert example["input"] == {"value": 50, "known": 2, "null": 0}
    assert example["output"] == {"value": 5000, "known": 1, "null": 1}
    assert example["cache_read"] == {"value": 300100, "known": 2, "null": 0}
    assert example["cache_creation"] == {"value": 20000, "known": 2, "null": 0}
    # hop 1 did not use other-model: that is not an unknown value
    assert tokens["models"]["other-model"]["input"] == {"value": 1, "known": 1, "null": 0}


def test_gates_by_decision(make_bundle, tmp_path):
    task = built(store_with(tmp_path, make_bundle))["tasks"][0]
    assert task["gates"] == {"count": 4, "by_decision": {
        "approved": ids(8, 10), "revised": ids(9), "rejected": ids(11)}}
    assert task["hop_gates"] == 2


def test_corrections_and_outcome(make_bundle, tmp_path):
    task = built(store_with(tmp_path, make_bundle))["tasks"][0]
    assert [c["event_id"] for c in task["corrections"]] == ids(12, 13)
    assert [c["counts"] for c in task["corrections"]] == [{"claims_fixed": 2}, {"claims_fixed": None}]
    assert task["fixed"] == {
        "claims_fixed": {"value": 2, "known": 1, "null": 1},
        # schema 0.1 events do not carry the 0.2 counts: nothing, not unknown
        "unsupported_claims_fixed": {"value": None, "known": 0, "null": 0},
        "deliverable_faults_fixed": {"value": None, "known": 0, "null": 0},
        "process_errors_fixed": {"value": None, "known": 0, "null": 0},
    }
    assert task["outcomes"] == [{"event_id": ids(14)[0], "date": "2026-12-01", "counts": {"claims_fixed": "1-3"}}]


def test_per_worker_totals(make_bundle, tmp_path):
    workers = {w["worker"]: w for w in built(store_with(tmp_path, make_bundle))["workers"]}
    assert sorted(workers) == ["developer", "researcher"]
    developer, researcher = workers["developer"], workers["researcher"]
    assert developer["runs"]["event_ids"] == ids(3, 7)
    assert developer["runs"]["metrics"]["cost_usd"] == {"value": 0.75, "known": 1, "null": 1}
    assert researcher["runs"]["metrics"]["mcp_calls"] == {"value": None, "known": 0, "null": 1}
    assert developer["gates"]["by_decision"] == {"approved": ids(8), "revised": [], "rejected": []}
    assert researcher["gates"]["by_decision"] == {"approved": [], "revised": ids(9), "rejected": []}


def test_task_level_events_have_no_worker(make_bundle, tmp_path):
    report_data = built(store_with(tmp_path, make_bundle))
    assert report_data["task_level"] == {"gates": 2, "corrections": 2, "outcomes": 1}


def test_a_hop_without_a_brief():
    # validate refuses a bundle whose recorded hop_run has no brief, so build() gets the
    # rows that Store.report_inputs() would return directly
    events = [event for event in report_events() if not (event["event"] == "brief" and event["hop"] == 2)]
    rows = {
        "tasks": [{"task_id": TASK, "topic": None, "exported_at": None, "event_count": len(events)}],
        "events": [{"task_id": e["task_id"], "line": number, "event_id": e["event_id"], "event": e["event"],
                    "hop": e["hop"], "fidelity": e["fidelity"], "data": e["data"]}
                   for number, e in enumerate(events, start=1)],
        "workers": [{"task_id": TASK, "hop": e["hop"], "worker": e["data"]["worker"]}
                    for e in events if e["event"] == "brief"],
    }
    built_report = report.build(rows)
    assert [run["worker"] for run in built_report["tasks"][0]["runs"]] == ["developer", report.NO_BRIEF, "developer"]
    assert {w["worker"] for w in built_report["workers"]} == {"developer", report.NO_BRIEF}
    assert f"| 2 | {report.NO_BRIEF} | recorded |" in report.render(built_report, "rows")


# build(): several tasks

def test_per_worker_adds_up_across_tasks_and_task_filters(make_bundle, tmp_path):
    db = store_with(tmp_path, make_bundle, "task-a", "task-b")
    both = built(db)
    assert [task["task_id"] for task in both["tasks"]] == ["task-a", "task-b"]
    developer = {w["worker"]: w for w in both["workers"]}["developer"]
    assert developer["runs"]["count"] == 4
    assert developer["runs"]["metrics"]["turns"] == {"value": 26, "known": 2, "null": 2}
    one = built(db, "task-b")
    assert [task["task_id"] for task in one["tasks"]] == ["task-b"]
    assert {w["worker"]: w for w in one["workers"]}["developer"]["runs"]["event_ids"] == ids(
        3, 7, task_id="task-b")


# FIGURE_QUERIES (docs/QUERYING.md) give the same figures

def figure(db, name, *parameters):
    with store.Store(db) as opened:
        return opened.query(store.FIGURE_QUERIES[name], parameters)


def id_set(text):
    return set(text.split(", ")) if text else set()


def test_figure_queries_for_hop_runs(make_bundle, tmp_path):
    db = store_with(tmp_path, make_bundle)
    rows = figure(db, "task_hop_runs", TASK)
    assert [(r["hop"], r["worker"], r["event_id"]) for r in rows] == [
        (1, "developer", ids(3)[0]), (2, "researcher", ids(5)[0]), (3, "developer", ids(7)[0])]
    assert rows[2]["cost_usd"] is None
    totals = figure(db, "task_hop_run_totals", TASK)[0]
    assert totals["hop_runs"] == 3
    assert (totals["cost_usd"], totals["cost_usd_known"]) == (1.0, 2)
    assert (totals["turns"], totals["turns_known"]) == (20, 2)
    assert (totals["tool_calls"], totals["tool_calls_known"]) == (14, 2)
    assert (totals["mcp_calls"], totals["mcp_calls_known"]) == (2, 1)
    assert (totals["duration_s"], totals["duration_s_known"]) == (300.0, 2)
    assert (totals["peak_context_pct"], totals["peak_context_pct_known"]) == (9.5, 2)
    assert id_set(totals["event_ids"]) == set(ids(3, 5, 7))


def test_figure_queries_for_tokens(make_bundle, tmp_path):
    db = store_with(tmp_path, make_bundle)
    models = {row["model"]: row for row in figure(db, "task_tokens_by_model", TASK)}
    assert sorted(models) == ["example-model", "other-model"]
    example = models["example-model"]
    assert example["hop_runs"] == 2
    assert (example["input"], example["input_known"]) == (50, 2)
    assert (example["output"], example["output_known"]) == (5000, 1)
    assert (example["cache_read"], example["cache_creation"]) == (300100, 20000)
    assert models["other-model"]["hop_runs"] == 1
    assert [row["event_id"] for row in figure(db, "task_tokens_unknown", TASK)] == ids(7)


def test_figure_queries_for_gates_corrections_and_outcomes(make_bundle, tmp_path):
    db = store_with(tmp_path, make_bundle)
    gates = {row["decision"]: row for row in figure(db, "task_gates_by_decision", TASK)}
    assert {d: (r["gates"], r["at_a_hop"]) for d, r in gates.items()} == {
        "approved": (2, 1), "revised": (1, 1), "rejected": (1, 0)}
    assert id_set(gates["approved"]["event_ids"]) == set(ids(8, 10))
    corrections = figure(db, "task_correction_totals", TASK)[0]
    assert (corrections["corrections"], corrections["claims_fixed"], corrections["claims_fixed_known"]) == (2, 2, 1)
    assert corrections["claims_fixed_events"] == 2
    for field in ("unsupported_claims_fixed", "deliverable_faults_fixed", "process_errors_fixed"):
        assert (corrections[f"{field}_events"], corrections[field], corrections[f"{field}_known"]) == (0, None, 0)
    outcomes = figure(db, "task_outcomes", TASK)
    assert [(r["event_id"], r["schema_version"], r["claims_fixed"]) for r in outcomes] == [(ids(14)[0], "0.1", "1-3")]


def test_figure_queries_per_worker(make_bundle, tmp_path):
    db = store_with(tmp_path, make_bundle)
    runs = {row["worker"]: row for row in figure(db, "worker_hop_runs")}
    assert (runs["developer"]["hop_runs"], runs["developer"]["cost_usd"], runs["developer"]["cost_usd_known"]) == (2, 0.75, 1)
    assert (runs["researcher"]["mcp_calls"], runs["researcher"]["mcp_calls_known"]) == (None, 0)
    assert id_set(runs["developer"]["event_ids"]) == set(ids(3, 7))
    gates = [(r["worker"], r["decision"], r["gates"]) for r in figure(db, "worker_gates")]
    assert gates == [("developer", "approved", 1), ("researcher", "revised", 1)]


# render() and the command

def test_report_text_shows_every_figure_with_its_ids(make_bundle, tmp_path):
    text = report.report_text(store_with(tmp_path, make_bundle))
    assert text.startswith("# Harness eval report\n")
    for event_id in ids(3, 5, 7, 8, 9, 10, 11, 12, 13, 14):
        assert f"`{event_id}`" in text
    assert "| **Total** |  |  | 1.00 (2 of 3 known) | 20 (2 of 3 known) | 14 (2 of 3 known) | " \
           "2 (1 of 3 known) | 300.0 (2 of 3 known) | highest 9.50 (2 of 3 known) |  |" in text
    assert "| 3 | developer | reconstructed | unknown | unknown | unknown | unknown | unknown | unknown |" in text
    assert "| example-model | 50 | 5,000 (1 of 2 known) | 300,100 | 20,000 |" in text
    assert f"tokens recorded for 2 of 3 hop runs; unknown for `{ids(7)[0]}`" in text
    assert "4 gates: 2 approved, 1 revised, 1 rejected. 2 at a hop, 2 task-level." in text
    assert "2 corrections. Claims fixed, added up: 2 (1 of 2 known)." in text
    assert "| event_id | Hop | Claims fixed |" in text
    assert "| `1-3` |" in text
    assert "Unsupported claims fixed" not in text.split("### Corrections")[1]
    assert "| researcher | 1 | 0.25 | 7 | 5 | unknown (0 of 1 known) | 89.5 | highest 9.50 |" in text


def test_report_command_to_stdout(make_bundle, tmp_path, capsys):
    db = store_with(tmp_path, make_bundle)
    capsys.readouterr()
    assert cli.main(["report", "--db", str(db)]) == 0
    assert capsys.readouterr().out == report.report_text(db)


def test_report_command_to_a_file(make_bundle, tmp_path):
    db = store_with(tmp_path, make_bundle)
    out = tmp_path / "reports" / "eval.md"
    assert cli.main(["report", "--db", str(db), "--task", TASK, "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == report.report_text(db, TASK)


def test_report_without_a_store_exits_2_and_creates_nothing(tmp_path):
    db = tmp_path / "missing.sqlite"
    assert cli.main(["report", "--db", str(db)]) == 2
    assert not db.exists()


def test_report_on_an_unknown_task_exits_2(make_bundle, tmp_path):
    db = store_with(tmp_path, make_bundle)
    assert cli.main(["report", "--db", str(db), "--task", "no-such-task"]) == 2


def test_report_on_an_empty_store_exits_2(tmp_path):
    db = tmp_path / "empty.sqlite"
    store.Store(db).close()
    assert cli.main(["report", "--db", str(db)]) == 2


def test_report_on_a_file_that_is_not_a_store_exits_2(tmp_path):
    db = tmp_path / "notes.txt"
    db.write_text("not a database\n", encoding="utf-8")
    assert cli.main(["report", "--db", str(db)]) == 2
    assert db.read_text(encoding="utf-8") == "not a database\n"
