"""The figures of the results file, compared with the trace events and with the report."""
import pytest

import report
import results
import step_builders as sb
import store
from event_builders import ev, hop, number, of, opened, sound

NONE = {"value": None, "known": 0, "null": 0, "event_ids": []}


def built_report(ex):
    with store.Store(ex.db) as db:
        return report.build(db.report_inputs())


def plain(total):
    return {k: total[k] for k in ("value", "known", "null")}


def rich(version):
    fixes = ([{"claims_fixed": 2}, {"claims_fixed": None}, {"claims_fixed": 3}] if version == "0.1" else
             [{"unsupported_claims_fixed": 1, "deliverable_faults_fixed": None}, {"process_errors_fixed": 4}, {}])
    return [opened(version), *hop(1, version, cost=1.25), *hop(2, version, cost=None), *hop(3, version, cost=0.1),
            ev("gate", version, hop=1, decision="approved"), ev("gate", version, hop=2, decision="revised"),
            ev("gate", version, hop=None, decision="rejected"), ev("gate", version, hop=None, decision="approved"),
            *[ev("correction", version, hop=None, **fix) for fix in fixes]]


def test_totals_equal_the_reports(ex):
    made = {v: number(f"t{v}", rich(v)) for v in ("0.1", "0.2")}
    for v, events in made.items():
        ex.deliver(f"t{v}", 1, events)
    assert ex.run() == 0
    tasks = ex.tasks()
    for shown in built_report(ex)["tasks"]:
        task, events = tasks[shown["task_id"]], made[shown["task_id"][1:]]
        assert plain(task["worker_cost_usd"]) == shown["run_totals"]["metrics"]["cost_usd"]
        assert task["worker_cost_usd"]["event_ids"] == of(events, "hop_run")
        assert task["gates"]["count"] == shown["gates"]["count"] == 4
        assert {d: g["event_ids"] for d, g in task["gates"]["by_decision"].items()} == shown["gates"]["by_decision"]
        assert all(g["count"] == len(g["event_ids"]) for g in task["gates"]["by_decision"].values())
        assert {f: plain(t) for f, t in task["fix_counts"].items()} == {
            f: plain(t) for f, t in shown["fixed"].items()}
        for field, found in task["fix_counts"].items():
            assert found["event_ids"] == [e["event_id"] for e in events
                                          if e["event"] == "correction" and field in e["data"]]
        assert len(task["corrections"]) == 3
        assert [c["event_id"] for c in task["corrections"]] == of(events, "correction")


def test_unknown_is_not_zero(ex):
    mixed = number("mixed", [opened(), *hop(1, cost=None), *hop(2, cost=0), *hop(3, cost=1.5)])
    unknown = number("unknown", [opened(), *hop(1, cost=None)])
    ex.deliver("mixed", 1, mixed)
    ex.deliver("unknown", 1, unknown)
    ex.deliver("without", 1, number("without", [opened()]))
    assert ex.run() == 0
    tasks = ex.tasks()
    assert tasks["mixed"]["worker_cost_usd"] == {"value": 1.5, "known": 2, "null": 1, "event_ids": of(mixed, "hop_run")}
    assert tasks["unknown"]["worker_cost_usd"] == {"value": None, "known": 0, "null": 1,
                                                   "event_ids": of(unknown, "hop_run")}
    assert tasks["without"]["worker_cost_usd"] == NONE
    assert [h["cost_usd"] for h in tasks["mixed"]["hops"]] == [None, 0, 1.5]


def test_decisions_with_no_gate(ex):
    ex.deliver("one", 1, number("one", [opened(), ev("gate", hop=None, decision="approved")]))
    ex.deliver("zero", 1, number("zero", [opened()]))
    assert ex.run() == 0
    empty = {"count": 0, "event_ids": []}
    one, zero = ex.tasks()["one"]["gates"], ex.tasks()["zero"]["gates"]
    assert one == {"count": 1, "by_decision": {"approved": {"count": 1, "event_ids": ["one-2"]},
                                               "revised": empty, "rejected": empty}}
    assert zero == {"count": 0, "by_decision": {"approved": empty, "revised": empty, "rejected": empty}}


def test_orchestrator_cost_apart(ex):
    events = number("new", [opened(), *hop(1, cost=1), *hop(2, cost=2),
                            ev("orchestrator_run", cost_usd=10, compacted=True, peak_context_pct=91.5),
                            ev("orchestrator_run", cost_usd=None, compacted=None, peak_context_pct=None),
                            ev("orchestrator_run", cost_usd=5, compacted=False, peak_context_pct=3)])
    ex.deliver("new", 1, events)
    ex.deliver("old", 1, sound("old", "0.1"))
    assert ex.run() == 0
    new, old = ex.tasks()["new"], ex.tasks()["old"]
    ids = of(events, "orchestrator_run")
    assert plain(new["worker_cost_usd"]) == {"value": 3, "known": 2, "null": 0}
    assert new["orchestrator_cost_usd"] == {"value": 15, "known": 2, "null": 1, "event_ids": ids}
    assert [(s["event_id"], s["cost_usd"], s["peak_context_pct"], s["compacted"])
            for s in new["orchestrator_sessions"]] == [
        (ids[0], 10, 91.5, True), (ids[1], None, None, None), (ids[2], 5, 3, False)]
    assert old["orchestrator_cost_usd"] == NONE and old["orchestrator_sessions"] == []


def test_date(ex):
    events = number("dated", [opened(), ev("outcome", date="2026-01-05"), ev("outcome", date="2026-01-09"),
                              ev("outcome", head={"ts": "2026-01-08T02:00:00Z"}, date="2026-01-07")])
    ex.deliver("dated", 1, events)
    ex.deliver("undated", 1, number("undated", [opened()]))
    assert ex.run() == 0
    assert ex.tasks()["dated"]["date"] == {"value": "2026-01-07", "event_ids": [events[-1]["event_id"]]}
    assert ex.tasks()["undated"]["date"] == {"value": None, "event_ids": []}


def test_time_and_commit_are_the_briefs(ex):
    events = [opened(), ev("gate", hop=1), *hop(1, worker="researcher")]
    for n, event in enumerate(events[1:]):
        event.update(ts=f"2026-01-0{n + 1}T00:00:00Z", harness_commit=str(n) * 40,
                     harness_dirty=event["event"] == "brief")
    ex.deliver("t", 1, number("t", events))
    assert ex.run() == 0
    [entry] = ex.tasks()["t"]["hops"]
    assert (entry["time"], entry["harness_commit"], entry["harness_dirty"], entry["worker"]) == (
        "2026-01-02T00:00:00.000000Z", "1" * 40, True, "researcher")


def test_time_order_across_tasks(ex):
    times = {"a": "2026-01-02T03:04:05Z", "b": "2026-01-02T03:04:05.5Z",
             "c": "2026-01-02T03:04:05.123456789+00:00", "d": "2026-01-02T03:04:04.999Z"}
    for name, ts in times.items():
        events = [opened(), *hop(1)]
        events[1]["ts"] = ts
        ex.deliver(name, 1, number(name, events))
    assert ex.run() == 0
    shown = {name: task["hops"][0]["time"][-10:] for name, task in ex.tasks().items()}
    assert shown == {"a": "05.000000Z", "b": "05.500000Z", "c": "05.123456Z", "d": "04.999000Z"}
    full = {task["hops"][0]["time"]: name for name, task in ex.tasks().items()}
    assert [full[t] for t in sorted(full)] == ["d", "a", "c", "b"]


def test_rules_equal_the_reports(ex):
    messy = "Two  spaces\nand a\r\n line   break."
    hops = [
        {"steps": [sb.read(sb.LOG), sb.read(sb.STD), sb.fetch()], "checks": [sb.recorded(reason=messy, steps=[3])]},
        {"steps": [sb.fetch(), sb.fetch(sb.P2)], "budget": 1},
        {"steps": [sb.bash(), sb.fetch()], "unseen": True, "checks": [sb.recorded("unknown")]},
        {"steps": [sb.read("x.md")], "checks": [sb.recorded("not_applicable")]},
        {"steps": [sb.fetch()]},
    ]
    events = sb.task("new", hops)
    events = [e for e in events if not (e["event"] == "hop_steps" and e["hop"] == 5)]
    ex.deliver("new", 1, events)
    ex.deliver("old", 1, sound("old", "0.1"))
    assert ex.run() == 0
    with store.Store(ex.db) as db:
        expected = {(h["task_id"], h["hop"]): h["results"] for h in report.check_hops(db.report_inputs()["hop_events"])}
    seen, count = set(), 0
    for task_id, task in ex.tasks().items():
        for entry in task["hops"]:
            count += 1
            want = expected[(task_id, entry["hop"])]
            assert set(entry["rules"]) == set(want) and len(want) == 5
            for key, rule in entry["rules"].items():
                assert (rule["result"], rule["steps"]) == (want[key]["result"], want[key]["steps"])
                assert rule["reason"] == " ".join(want[key]["reason"].split())
                seen.add(rule["result"])
    assert count == len(expected) == 6
    assert seen == {"pass", "miss", "unknown", "not_applicable"}
    new = ex.tasks()["new"]["hops"]
    assert new[0]["rules"]["source_registration"]["reason"] == "Two spaces and a line break."
    assert {r["result"] for r in ex.tasks()["old"]["hops"][0]["rules"].values()} == {"not_applicable"}
    assert new[4]["events"]["hop_steps"] is None
    assert all(new[4]["rules"][k]["result"] == "unknown" for k in new[4]["rules"] if k != "source_registration")


def test_fix_counts_never_merged(ex):
    old = number("old", [opened("0.1"), ev("correction", "0.1", claims_fixed=2), ev("correction", "0.1", claims_fixed=None)])
    new = number("new", [opened(), ev("correction", unsupported_claims_fixed=1, deliverable_faults_fixed=0,
                                      process_errors_fixed=None)])
    ex.deliver("old", 1, old)
    ex.deliver("new", 1, new)
    ex.deliver("none", 1, number("none", [opened()]))
    assert ex.run() == 0
    tasks = ex.tasks()
    fresh = ("unsupported_claims_fixed", "deliverable_faults_fixed", "process_errors_fixed")
    assert tasks["old"]["fix_counts"] == {
        "claims_fixed": {"value": 2, "known": 1, "null": 1, "event_ids": ["old-2", "old-3"]}, **{f: NONE for f in fresh}}
    assert tasks["new"]["fix_counts"] == {
        "claims_fixed": NONE,
        "unsupported_claims_fixed": {"value": 1, "known": 1, "null": 0, "event_ids": ["new-2"]},
        "deliverable_faults_fixed": {"value": 0, "known": 1, "null": 0, "event_ids": ["new-2"]},
        "process_errors_fixed": {"value": None, "known": 0, "null": 1, "event_ids": ["new-2"]}}
    assert tasks["none"]["corrections"] == []
    assert all(total == NONE for total in tasks["none"]["fix_counts"].values())


def test_incomplete_hops(ex):
    rebuilt = {"fidelity": "reconstructed"}
    events = number("t", [opened(), ev("brief", hop=1), *hop(2, cost=1),
                          ev("hop_run", hop=7, head=rebuilt, cost_usd=2),
                          ev("hop_run", hop=None, head=rebuilt, cost_usd=4)])
    ex.deliver("t", 1, events)
    assert ex.run() == 0
    task = ex.tasks()["t"]
    hops = task["hops"]
    assert [h["hop"] for h in hops] == [1, 2, 7, None]
    first, _, seventh, last = hops
    assert first["worker"] and first["time"] and first["harness_commit"] and first["rules"]
    assert [first[k] for k in ("cost_usd", "peak_context_pct", "compacted")] == [None] * 3
    assert first["events"]["hop_run"] is None
    briefless = ("worker", "time", "harness_commit", "harness_dirty", "rules")
    assert seventh["cost_usd"] == 2 and [seventh[k] for k in briefless] == [None] * 5
    assert seventh["events"]["brief"] is None
    assert last["cost_usd"] == 4 and [last[k] for k in briefless] == [None] * 5
    total = task["worker_cost_usd"]
    assert sum(h["cost_usd"] for h in hops if h["cost_usd"] is not None) == total["value"] == 7
    assert sum(h["events"]["hop_run"] is not None for h in hops) == total["known"] + total["null"]
    results.check(ex.read())


def test_task_with_no_hops(ex):
    ex.deliver("t", 1, number("t", [opened(), ev("orchestrator_run", cost_usd=2.5), ev("outcome")]))
    assert ex.run() == 0
    task = ex.tasks()["t"]
    assert ex.coverage()["t"]["status"] == "evaluated"
    assert task["workers"] == [] and task["hops"] == []
    assert task["worker_cost_usd"] == NONE
    assert plain(task["orchestrator_cost_usd"]) == {"value": 2.5, "known": 1, "null": 0}


def test_workers(ex):
    events = number("t", [opened(), *hop(1, worker="b"), *hop(2, worker="a"), *hop(3, worker="b")])
    ex.deliver("t", 1, events)
    assert ex.run() == 0
    one, two, three = of(events, "brief")
    assert ex.tasks()["t"]["workers"] == [{"worker": "a", "event_ids": [two]}, {"worker": "b", "event_ids": [one, three]}]


@pytest.mark.parametrize("version", ["0.1", "0.2"])
def test_no_typed_free_text(ex, version):
    events = sound("t", version)
    typed = {"task_opened": ("goal", "consumer", "task_type", "topic", "baseline"), "gate": ("gate", "note"),
             "correction": ("what_was_wrong", "how_found", "cause"), "archived": ("reason",),
             "outcome": ("task_type", "worker_chain", "baseline", "baseline_estimate_note", "how_found",
                         "used_as_deliverable", "human_touchpoints", "handed_off", "extension_needed", "recurrence",
                         "error_cost", "owner_time_note", "eval_result", "harness_issues")}
    for event in events:
        for field in typed.get(event["event"], ()):
            assert field in event["data"]
            event["data"][field] = f"MARKER_{event['event']}_{field}".upper()
        if event["event"] == "hop_result":
            event["data"]["gaps"] = ["MARKER_GAP"]
    ex.deliver("t", 1, events, {"topic": "MARKER_TOPIC"})
    assert ex.run() == 0
    assert list(ex.tasks()) == ["t"]
    assert "MARKER_" not in ex.file.read_text()
