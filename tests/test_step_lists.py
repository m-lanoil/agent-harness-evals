"""Subagent turns and step lists in the results: the values, the refusals, the queries, the schema."""
import copy
import json
import re

import pytest
from jsonschema import Draft202012Validator

import cli
import store
from conftest import REPO, write_bundle
from event_builders import BASE, ev, hop, number, opened, sound

SCHEMA = json.loads((REPO / "contracts/results.v0.1.schema.json").read_text())
VALIDATOR = Draft202012Validator(SCHEMA)
LISTED = {"complete": False, "incomplete_reasons": ["step_not_fully_known"], "step_count": 3,
          "not_fully_known_count": 2, "unknown_reasons": {"no_record": 2, "overlapping": 1}}
SEVERAL = [[], ["overlapping", "left_process"], ["overlapping"], ["no_record", "no_record"]]


def recorded(reasons, incomplete=None, **changes):
    """A recorded step list with one step per entry of reasons; an empty entry is a known step."""
    data = copy.deepcopy(BASE["0.2"]["hop_steps"]["data"])
    unknown = sum(bool(why) for why in reasons)
    if incomplete is None:
        incomplete = ["step_not_fully_known"] if unknown else []
    data.update(steps=[{**data["steps"][0], "n": n, "tool_use_id": f"toolu_{n}", "fully_known": not why,
                        "unknown_reasons": why} for n, why in enumerate(reasons, start=1)],
                step_count=len(reasons), not_fully_known_count=unknown,
                incomplete_reasons=incomplete, complete=not incomplete)
    return {**data, **changes}


def with_lists(task_id, hop_list=None, session_list=None):
    """A task with one hop and one orchestrator session, which hold the given lists."""
    session = {"step_list": session_list} if session_list else {}
    return number(task_id, [opened(), ev("brief", hop=1), ev("hop_run", hop=1),
                            ev("hop_steps", hop=1, **(hop_list or {})), ev("orchestrator_run", **session)])


@pytest.mark.parametrize("version", ["0.1", "0.2", "0.3"])
def test_unknown_turns_are_not_zero(ex, version):
    events = [opened(version)]
    for n, turns in enumerate((0, None, 9), start=1):
        events += [ev("brief", version, hop=n), ev("hop_run", version, hop=n, subagent_turns=turns)]
    events.append(ev("brief", version, hop=4))
    if version != "0.1":
        events += [ev("orchestrator_run", version, subagent_turns=turns) for turns in (0, None, 4)]
    ex.deliver("t", 1, number("t", events))
    assert ex.run() == 0
    task = ex.tasks()["t"]
    assert [h["subagent_turns"] for h in task["hops"]] == [0, None, 9, None]
    assert [s["subagent_turns"] for s in task["orchestrator_sessions"]] == ([] if version == "0.1" else [0, None, 4])


def test_no_step_list_is_null(ex):
    ex.deliver("old", 1, sound("old", "0.1"))
    ex.deliver("t", 1, number("t", [opened(), ev("brief", hop=1), ev("hop_run", hop=1), *hop(2)]))
    assert ex.run() == 0
    assert [h["step_list"] for h in ex.tasks()["old"]["hops"]] == [None]
    without, listed = ex.tasks()["t"]["hops"]
    assert without["step_list"] is None and listed["step_list"]["step_count"] == 4


@pytest.mark.parametrize("data, expected", [
    (recorded([[], []]), (True, [], 2, 0, {})),
    (recorded(SEVERAL, ["step_not_fully_known", "missing_transcript"]),
     (False, ["step_not_fully_known", "missing_transcript"], 4, 3, {"left_process": 1, "no_record": 1, "overlapping": 2})),
    (recorded([], ["missing_transcript"]), (False, ["missing_transcript"], 0, 0, {})),
    (recorded([[], []], step_count=5), (True, [], 5, 0, {})),
], ids=["complete", "several_reasons", "only_missing_steps", "step_count_as_recorded"])
def test_step_list_and_queries(ex, data, expected):
    ex.deliver("t", 1, with_lists("t", data, data))
    assert ex.run() == 0
    task = ex.tasks()["t"]
    for entry in (task["hops"][0], task["orchestrator_sessions"][0]):
        assert entry["step_list"] == dict(zip(LISTED, expected))
        assert list(entry["step_list"]["unknown_reasons"]) == sorted(expected[4])
    with store.Store(ex.db) as db:
        lists, reasons, turns = (db.query(store.EXAMPLE_QUERIES[name], ("t",)) for name in
                                 ("step_lists_of_task", "unknown_reasons_of_task", "subagent_turns_of_task"))
    assert [row["event"] for row in lists] == ["hop_steps", "orchestrator_run"]
    for row in lists:
        assert (row["complete"] == "true", json.loads(row["incomplete_reasons"]), row["step_count"],
                row["not_fully_known_count"]) == expected[:4]
        assert {r["reason"]: r["steps"] for r in reasons if r["event_id"] == row["event_id"]} == expected[4]
    assert [(row["event"], row["subagent_turns"]) for row in turns] == [("hop_run", 0), ("orchestrator_run", 0)]


BAD_LISTS = {
    "typed_text": ("unknown_reasons", recorded([["SECRET typed text"]])),
    "line_break": ("unknown_reasons", recorded([["secret\n"]])),
    "empty": ("unknown_reasons", recorded([[""]])),
    "incomplete_reason": ("incomplete_reasons", recorded([], ["SECRET typed text"])),
    "count_too_low": ("not_fully_known_count", recorded([["no_record"]], not_fully_known_count=0)),
    "count_too_high": ("not_fully_known_count", recorded([["no_record"]], not_fully_known_count=2)),
}


@pytest.mark.parametrize("place", ["hop_list", "session_list"])
@pytest.mark.parametrize("case", BAD_LISTS)
def test_a_list_that_cannot_be_copied_is_refused(ex, tmp_path, capsys, case, place):
    field, data = BAD_LISTS[case]
    events = with_lists("bad", **{place: data})
    ex.deliver("bad", 1, sound("bad"))
    folder = ex.deliver("bad", 2, events)
    ex.deliver("good", 1, sound("good"))
    assert ex.run() == 1
    out = capsys.readouterr()
    entry = ex.coverage()["bad"]
    assert (entry["delivery"], entry["status"]) == (2, "refused")
    line = 4 if place == "hop_list" else 5
    assert f"line {line}: {field} of {events[line - 1]['event']}" in entry["reason"]
    assert list(ex.tasks()) == ["good"]
    assert "secret" not in (ex.file.read_text() + out.out + out.err).lower()
    db = str(tmp_path / "other.sqlite")
    assert cli.main(["validate", str(folder)]) == 0
    assert cli.main(["ingest", str(folder), "--db", db]) == 0
    assert cli.main(["report", "--db", db]) == 0
    folder = write_bundle(tmp_path / "all" / "bad", events, manifest_changes={"schema_version": "0.2"})
    assert cli.main(["rebuild", str(folder.parent), "--db", db]) == 0


def schema_errors(place, **changes):
    data = json.loads((REPO / "contracts/fixtures/results/v0.1/valid/evaluated_and_refused.json").read_text())
    next(t for t in data["tasks"] if t[place])[place][0]["step_list"] = {**LISTED, **changes}
    return len(list(VALIDATOR.iter_errors(data)))


@pytest.mark.parametrize("place", ["hops", "orchestrator_sessions"])
def test_schema_reason_codes(place):
    for code in ("no_record", "code_2", "x"):
        assert schema_errors(place, incomplete_reasons=[code]) == 0
        assert schema_errors(place, unknown_reasons={code: 2}) == 0
    for code in ("", "Missing", "two words", "a-b", "é", "a\n", "a\nb", "a\r", "\n"):
        assert schema_errors(place, incomplete_reasons=[code]) == 1, repr(code)
        assert schema_errors(place, unknown_reasons={code: 2}) == 1, repr(code)


@pytest.mark.parametrize("doc", ["docs/QUERYING.md", "docs/STORE_SCHEMA.md"])
def test_documented_queries_are_the_codes(doc):
    blocks = {re.sub(r"\s+", "", block) for block in re.findall(r"```sql\n(.*?)```", (REPO / doc).read_text(), re.S)}
    for name in ("subagent_turns_of_task", "step_lists_of_task", "unknown_reasons_of_task"):
        assert re.sub(r"\s+", "", store.EXAMPLE_QUERIES[name]) in blocks, name
