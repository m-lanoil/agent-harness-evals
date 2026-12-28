"""Checks against real export bundles. Skipped unless HARNESS_EVALS_BUNDLES_DIR names the
directory that holds one folder per bundle (the exporter's export/ directory)."""
import json
import os
import shutil
from pathlib import Path

import pytest

import cli
import report
import store
from bundle import check_bundle

BUNDLES_ENV = "HARNESS_EVALS_BUNDLES_DIR"
BUNDLES_DIR = os.environ.get(BUNDLES_ENV)

pytestmark = pytest.mark.skipif(
    not BUNDLES_DIR, reason=f"set {BUNDLES_ENV} to the directory holding the export bundles"
)

# Expected totals per task_id, checked by hand. They describe local bundles, so the file is not in git.
KNOWN_FILE = Path(__file__).resolve().parent.parent / "data" / "known_totals.json"
KNOWN = json.loads(KNOWN_FILE.read_text(encoding="utf-8")) if KNOWN_FILE.is_file() else {}
needs_known = pytest.mark.skipif(not KNOWN, reason="data/known_totals.json is missing")


def bundle_dirs():
    found, _ = cli.find_bundles(BUNDLES_DIR)
    return found


def test_every_bundle_validates_without_errors():
    folders = bundle_dirs()
    assert folders
    for folder in folders:
        check = check_bundle(folder)
        assert [str(p) for p in check.errors] == [], folder.name


@needs_known
def test_known_bundles_have_the_expected_counts():
    for folder in bundle_dirs():
        if folder.name in KNOWN:
            check = check_bundle(folder)
            assert len(check.events) == KNOWN[folder.name]["events"], folder.name
            assert len(check.texts) == KNOWN[folder.name]["artifacts"], folder.name
            version = KNOWN[folder.name].get("schema_version", "0.1")
            assert check.manifest["schema_version"] == version, folder.name
            assert {event["schema_version"] for _, event in check.events} == {version}, folder.name


def test_rebuild_loads_every_event_and_is_repeatable(tmp_path):
    db = tmp_path / "store.sqlite"
    assert cli.main(["rebuild", BUNDLES_DIR, "--db", str(db)]) == 0
    with store.Store(db) as opened:
        first = opened.counts()
        stored = opened.query("SELECT task_id, event_count FROM bundles ORDER BY task_id")
        per_task = opened.query("SELECT task_id, COUNT(*) AS n FROM events GROUP BY task_id ORDER BY task_id")
    assert [(row["task_id"], row["event_count"]) for row in stored] == [
        (row["task_id"], row["n"]) for row in per_task]
    assert cli.main(["rebuild", BUNDLES_DIR, "--db", str(db)]) == 0
    with store.Store(db) as opened:
        assert opened.counts() == first


def rebuilt_store(tmp_path):
    db = tmp_path / "store.sqlite"
    assert cli.main(["rebuild", BUNDLES_DIR, "--db", str(db)]) == 0
    return db


def known_tasks(db):
    with store.Store(db) as opened:
        stored = {row["task_id"] for row in opened.query("SELECT task_id FROM bundles")}
    return [task_id for task_id in KNOWN if task_id in stored]


@needs_known
def test_store_holds_the_known_totals(tmp_path):
    db = rebuilt_store(tmp_path)
    tasks = known_tasks(db)
    assert tasks
    with store.Store(db) as opened:
        for task_id in tasks:
            known = KNOWN[task_id]
            by_type = opened.query(
                "SELECT event, COUNT(*) AS n FROM events WHERE task_id = ? GROUP BY event", (task_id,))
            assert {row["event"]: row["n"] for row in by_type} == known["by_type"], task_id
            hops = opened.query(
                "SELECT COUNT(DISTINCT hop) AS n FROM events WHERE task_id = ?", (task_id,))
            assert hops[0]["n"] == known["hops"], task_id
            artifacts = opened.query(
                "SELECT COUNT(DISTINCT r.artifact_sha256) AS n FROM refs r "
                "JOIN events e ON e.event_id = r.event_id WHERE e.task_id = ?", (task_id,))
            assert artifacts[0]["n"] == known["artifacts"], task_id


@needs_known
def test_report_gives_the_known_totals(tmp_path):
    db = rebuilt_store(tmp_path)
    with store.Store(db) as opened:
        built = report.build(opened.report_inputs())
    tasks = {task["task_id"]: task for task in built["tasks"]}
    for task_id in known_tasks(db):
        known, task = KNOWN[task_id], tasks[task_id]
        totals = task["run_totals"]
        assert totals["count"] == known["by_type"]["hop_run"], task_id
        nulls = len(known["null_hop_runs"])
        for field, value in known["known_sums"].items():
            assert totals["metrics"][field] == {
                "value": value, "known": totals["count"] - nulls, "null": nulls}, (task_id, field)
        assert totals["tokens"]["null_event_ids"] == known["null_hop_runs"], task_id
        assert {d: len(ids) for d, ids in task["gates"]["by_decision"].items()} == known["gates"], task_id
        assert task["hop_gates"] == known["hop_gates"], task_id
        assert len(task["corrections"]) == known["corrections"], task_id
        assert [o["counts"] for o in task["outcomes"]] == known["outcome_counts"], task_id
        for field, value in known.get("fixed", {}).items():
            assert task["fixed"][field]["value"] == value, (task_id, field)
        assert {run["worker"] for run in task["runs"]} == {"developer"}, task_id


@needs_known
def test_figure_queries_give_the_known_totals(tmp_path):
    db = rebuilt_store(tmp_path)
    with store.Store(db) as opened:
        for task_id in known_tasks(db):
            known = KNOWN[task_id]
            gates = opened.query(store.FIGURE_QUERIES["task_gates_by_decision"], (task_id,))
            assert {row["decision"]: row["gates"] for row in gates} == {
                decision: n for decision, n in known["gates"].items() if n}, task_id
            totals = opened.query(store.FIGURE_QUERIES["task_hop_run_totals"], (task_id,))[0]
            for field, value in known["known_sums"].items():
                assert totals[field] == value, (task_id, field)
                assert totals[f"{field}_known"] == totals["hop_runs"] - len(known["null_hop_runs"])
            unknown = opened.query(store.FIGURE_QUERIES["task_tokens_unknown"], (task_id,))
            assert [row["event_id"] for row in unknown] == known["null_hop_runs"], task_id
            corrections = opened.query(store.FIGURE_QUERIES["task_correction_totals"], (task_id,))[0]
            assert corrections["corrections"] == known["corrections"], task_id
            for field, value in known.get("fixed", {}).items():
                assert corrections[field] == value, (task_id, field)


def test_report_command_runs_on_the_real_store(tmp_path):
    db = rebuilt_store(tmp_path)
    out = tmp_path / "eval_report.md"
    assert cli.main(["report", "--db", str(db), "--out", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    for task_id in known_tasks(db):
        assert f"## Task `{task_id}`" in text


@needs_known
def test_store_holds_bundles_of_both_versions(tmp_path):
    db = rebuilt_store(tmp_path)
    with store.Store(db) as opened:
        versions = {row["schema_version"] for row in opened.query("SELECT schema_version FROM bundles")}
        stored = {row["task_id"] for row in opened.query("SELECT task_id FROM bundles")}
    expected = {KNOWN[task_id].get("schema_version", "0.1") for task_id in KNOWN if task_id in stored}
    assert expected <= versions


def test_exchange_gives_the_figures_of_the_report(ex):
    folders = bundle_dirs()
    for folder in folders:
        shutil.copytree(folder, ex.traces / folder.name / "1")
    assert ex.run() == 0
    tasks = ex.tasks()
    assert set(tasks) == {folder.name for folder in folders}
    with store.Store(ex.db) as opened:
        inputs = opened.report_inputs()
    checked = {(h["task_id"], h["hop"]): h["results"] for h in report.check_hops(inputs["hop_events"])}
    for shown in report.build(inputs)["tasks"]:
        task_id = shown["task_id"]
        task, cost = tasks[task_id], shown["run_totals"]["metrics"]["cost_usd"]
        assert {key: task["worker_cost_usd"][key] for key in cost} == cost, task_id
        assert {d: gates["event_ids"] for d, gates in task["gates"]["by_decision"].items()} == (
            shown["gates"]["by_decision"]), task_id
        assert {field: {key: total[key] for key in ("value", "known", "null")}
                for field, total in task["fix_counts"].items()} == shown["fixed"], task_id
        for hop in task["hops"]:
            if hop["rules"]:
                expected = checked[(task_id, hop["hop"])]
                assert {key: (rule["result"], rule["steps"]) for key, rule in hop["rules"].items()} == {
                    key: (rule["result"], rule["steps"]) for key, rule in expected.items()}, task_id
