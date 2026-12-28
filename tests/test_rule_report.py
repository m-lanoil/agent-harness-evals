"""Late events and rule checks from bundle to report, on synthetic bundles."""
import json
import re

import pytest

import cli
import report
import rule_checks
import store
from bundle import check_bundle
from step_builders import LOG, P1, P2, STD, bash, fetch, read, recorded, task

STEP_RULES = ("staleness_log", "fetch_checkpoint", "fetch_budget", "standards_read")


def ingest(db, *folders):
    return cli.main(["ingest", *map(str, folders), "--db", str(db)])


def inputs(db, task_id=None):
    with store.Store(db) as opened:
        return opened.report_inputs(task_id)


def query(db, sql, parameters=()):
    with store.Store(db) as opened:
        return opened.query(sql, parameters)


def warnings_of(folder):
    found = check_bundle(folder)
    assert [p.text for p in found.errors] == []
    return [p.text for p in found.warnings]


def section(text, heading):
    """The lines from a heading to the next heading of the same or a higher level."""
    level = len(heading.split(" ")[0])
    lines = text.splitlines()
    start = lines.index(heading)
    for end in range(start + 1, len(lines)):
        if re.match(rf"#{{1,{level}}} ", lines[end]):
            return "\n".join(lines[start:end]).rstrip()
    return "\n".join(lines[start:]).rstrip()


def late_task_opened(events):
    gate = events.pop(next(i for i, e in enumerate(events) if e["event"] == "gate"))
    return [gate, *events]


def test_task_opened_late(make_bundle_v0_2, events_v0_2, tmp_path):
    folder, db = make_bundle_v0_2(late_task_opened(events_v0_2)), tmp_path / "s.sqlite"
    assert warnings_of(folder) == ["ordering: line 2 task_opened is not the first event (line 1 is gate)"]
    assert cli.main(["validate", str(folder)]) == 0
    assert ingest(db, folder) == 0
    assert len(query(db, "SELECT * FROM bundles")) == 1


def brief_late(events, after):
    events.insert(after, events.pop(1))
    return events


def test_brief_after_its_hops_events(make_bundle, make_bundle_v0_2, events, events_v0_2,
                                     moved_to_task, tmp_path):
    new = make_bundle_v0_2(moved_to_task(brief_late(events_v0_2, 3), "new"))
    old = make_bundle(moved_to_task(brief_late(events, 2), "old"))
    assert warnings_of(new) == [
        "ordering: line 2 hop_run of hop 1 comes before that hop's brief (line 4)",
        "ordering: line 3 hop_steps of hop 1 comes before that hop's brief (line 4)"]
    assert warnings_of(old) == ["ordering: line 2 hop_run of hop 1 comes before that hop's brief (line 3)"]
    assert ingest(tmp_path / "s.sqlite", new, old) == 0


def test_reconstructed_ending(make_bundle, events):
    moved = brief_late(events, 2)
    moved[1]["fidelity"] = "reconstructed"
    found = warnings_of(make_bundle(moved))
    assert len(found) == 1 and found[0].endswith("(involves a reconstructed event)")


def refused(folder, db):
    assert check_bundle(folder).errors
    assert cli.main(["validate", str(folder)]) == 1
    assert ingest(db, folder) == 1
    assert query(db, "SELECT * FROM bundles") == []


@pytest.mark.parametrize("case", ["no_task_opened", "hop_without_brief", "after_archived"])
def test_still_refused(case, make_bundle_v0_2, events_v0_2, tmp_path):
    events = events_v0_2
    if case == "no_task_opened":
        events = events[1:]
    elif case == "hop_without_brief":
        extra = json.loads(json.dumps([e for e in events if e["event"] in ("hop_run", "hop_result")]))
        for number, event in enumerate(extra):
            event.update(hop=2, event_id=f"extra-{number}")
        events = events[:-1] + extra + events[-1:]
    else:
        events = [e for e in events if e["event"] != "gate"] + [e for e in events if e["event"] == "gate"]
    refused(make_bundle_v0_2(events), tmp_path / "s.sqlite")


def test_late_and_broken(make_bundle_v0_2, events_v0_2, tmp_path):
    events = late_task_opened(events_v0_2)
    events.append(events.pop(next(i for i, e in enumerate(events) if e["event"] == "outcome")))
    folder = make_bundle_v0_2(events)
    found = check_bundle(folder)
    assert len(found.warnings) == 1 and "task_opened" in found.warnings[0].text
    assert len(found.errors) == 1 and "archived" in found.errors[0].text
    refused(folder, tmp_path / "s.sqlite")


HOPS_A = [
    {"worker": "developer", "steps": [read(STD), read(LOG), fetch(P1)]},
    {"worker": "developer", "steps": [read(STD), fetch(P1), fetch(P2)], "budget": 1,
     "checks": [recorded("fail", reason="Synthetic: one page is not registered.", steps=[3])]},
    {"worker": "researcher", "steps": [bash(), fetch(P1)], "checks": []},
]

HOPS_B = [
    {"worker": "researcher", "steps": [bash(), *[fetch(P1)] * 4]},
    {"worker": "developer", "steps": [read("notes.md")], "checks": [recorded("not_applicable")]},
]


@pytest.fixture
def two_tasks(make_bundle_v0_2, tmp_path):
    db = tmp_path / "two.sqlite"
    assert ingest(db, make_bundle_v0_2(task("task-a", HOPS_A)), make_bundle_v0_2(task("task-b", HOPS_B))) == 0
    return db


def test_counts_add_up(two_tasks):
    checks = report.build(inputs(two_tasks))["rule_checks"]
    assert [(h["task_id"], h["hop"]) for h in checks["hops"]] == [
        ("task-a", 1), ("task-a", 2), ("task-a", 3), ("task-b", 1), ("task-b", 2)]
    assert [w["worker"] for w in checks["workers"]] == ["developer", "researcher"]
    for position, (key, _) in enumerate(rule_checks.RULES):
        rule = checks["rules"][position]
        assert rule["key"] == key
        for name in rule_checks.RESULTS:
            recount = sum(h["results"][key]["result"] == name for h in checks["hops"])
            per_worker = sum(w["rules"][position]["counts"][name] for w in checks["workers"])
            assert rule["counts"][name] == recount == per_worker
    staleness = checks["rules"][0]["counts"]
    assert staleness == {"pass": 1, "miss": 1, "unknown": 2, "not_applicable": 1}
    only = report.build(inputs(two_tasks, "task-b"))["rule_checks"]["hops"]
    assert {h["task_id"] for h in only} == {"task-b"} and len(only) == 2


def test_schema_0_1(make_bundle, tmp_path):
    db = tmp_path / "s.sqlite"
    assert ingest(db, make_bundle()) == 0
    checks = report.build(inputs(db))["rule_checks"]
    assert len(checks["hops"]) == 1
    assert {r["result"] for r in checks["hops"][0]["results"].values()} == {"not_applicable"}
    assert all(r["counts"]["miss"] == r["counts"]["unknown"] == 0 for r in checks["rules"])


def test_no_step_list(make_bundle_v0_2, events_v0_2, tmp_path):
    db = tmp_path / "s.sqlite"
    assert ingest(db, make_bundle_v0_2([e for e in events_v0_2 if e["event"] != "hop_steps"])) == 0
    results = report.build(inputs(db))["rule_checks"]["hops"][0]["results"]
    assert {results[key]["result"] for key in STEP_RULES} == {"unknown"}
    assert results["source_registration"]["result"] == "pass"


def test_task_without_hops(make_bundle_v0_2, events_v0_2, tmp_path):
    db = tmp_path / "s.sqlite"
    assert ingest(db, make_bundle_v0_2([e for e in events_v0_2 if e["event"] in ("task_opened", "gate")])) == 0
    assert report.build(inputs(db))["rule_checks"]["hops"] == []
    assert "## Task `example-task`" in report.report_text(db)


def test_report_text(two_tasks):
    text = report.report_text(two_tasks)
    built = report.build(inputs(two_tasks))
    labels = dict(rule_checks.RULES)
    for hop in built["rule_checks"]["hops"]:
        part = section(section(text, f"## Task `{hop['task_id']}`"), "### Rule checks")
        cells = [hop["results"][key]["result"].replace("_", " ") for key in labels]
        assert f"| {hop['hop']} | {hop['worker']} | {' | '.join(cells)} |" in part
        for key, found in hop["results"].items():
            lines = [l for l in part.splitlines() if l.startswith(f"- Hop {hop['hop']}, {labels[key]}:")]
            if found["result"] in ("miss", "unknown"):
                assert len(lines) == 1 and " ".join(found["reason"].split()) in lines[0]
                wanted = hop["event_ids"][2 if key == "source_registration" else 1]
                assert f"`{wanted}`" in lines[0]
            else:
                assert lines == []
    summary = section(text, "## Rule checks")
    by_rule = section(text, "### Rule checks by rule")
    by_worker = section(text, "### Rule checks by worker")
    assert "| Staleness log consulted | 1 of 2 known | 1 | 1 | 2 | 1 |" in by_rule
    assert not any("of 4" in line for line in by_rule.splitlines() if "Staleness" in line)
    assert "| researcher | Staleness log consulted | 0 of 0 known | 0 | 0 | 2 | 0 |" in by_worker
    assert "| developer | Staleness log consulted | 1 of 2 known | 1 | 1 | 0 | 1 |" in by_worker
    assert "miss does not by itself mean the worker was wrong" in summary
    for decision in ("fix the worker", "change the rule", "drop it"):
        assert decision in summary


def test_no_known_result(make_bundle_v0_2, tmp_path):
    db = tmp_path / "s.sqlite"
    assert ingest(db, make_bundle_v0_2(task("one", [{"steps": [bash(), fetch()]}]))) == 0
    row = next(l for l in section(report.report_text(db), "### Rule checks by rule").splitlines()
               if l.startswith("| Staleness"))
    assert row == "| Staleness log consulted | 0 of 0 known | 0 | 0 | 1 | 0 |"


def test_reason_cannot_break_the_layout(make_bundle_v0_2, tmp_path):
    db = tmp_path / "s.sqlite"
    hop = {"steps": [read(STD)], "checks": [recorded("fail", reason="first | part\nsecond | part")]}
    assert ingest(db, make_bundle_v0_2(task("one", [hop]))) == 0
    text = report.report_text(db)
    width = None
    for line in text.splitlines():
        if not line.startswith("|"):
            width = None
            continue
        width = width or line.count("|")
        assert line.count("|") == width, line
    assert any("first | part second | part" in line for line in text.splitlines())


def test_late_events_in_the_report(make_bundle, make_bundle_v0_2, events, events_v0_2,
                                   moved_to_task, tmp_path):
    db = tmp_path / "s.sqlite"
    rebuilt = brief_late(json.loads(json.dumps(events)), 2)
    rebuilt[1]["fidelity"] = "reconstructed"
    copies = lambda: json.loads(json.dumps(events_v0_2))
    folders = {
        "t1": make_bundle_v0_2(moved_to_task(late_task_opened(copies()), "t1")),
        "t2": make_bundle_v0_2(moved_to_task(brief_late(copies(), 3), "t2")),
        "t2-old": make_bundle(moved_to_task(brief_late(json.loads(json.dumps(events)), 2), "t2-old")),
        "t3": make_bundle(moved_to_task(rebuilt, "t3")),
        "clean": make_bundle_v0_2(moved_to_task(copies(), "clean")),
    }
    assert ingest(db, *folders.values()) == 0
    text = report.report_text(db)
    for built in report.build(inputs(db))["tasks"]:
        task_id = built["task_id"]
        late = built["late_events"]
        assert [one["text"] for one in late] == warnings_of(folders[task_id])
        assert (late == []) == (task_id == "clean")
        part = section(section(text, f"## Task `{task_id}`"), "### Late events")
        assert ("No late events." in part) == (task_id == "clean")
        for one in late:
            assert one["event_id"] == f"{task_id}-{one['line']}"
            assert one["text"] in part and f"`{one['event_id']}`" in part


def test_step_and_recorded_check_queries(make_bundle, make_bundle_v0_2, events, events_v0_2,
                                         moved_to_task, tmp_path):
    db = tmp_path / "s.sqlite"
    assert ingest(db, make_bundle(moved_to_task(events, "old")),
                  make_bundle_v0_2(moved_to_task(events_v0_2, "new"))) == 0
    for name, new in (("task_steps", 4), ("task_recorded_checks", 1)):
        assert len(query(db, store.FIGURE_QUERIES[name], ("new",))) == new
        assert query(db, store.FIGURE_QUERIES[name], ("old",)) == []
