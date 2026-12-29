"""The version lookup and the five rules of rule_checks.py, on synthetic step lists."""
import ast
import copy

import pytest

import rule_checks
from bundle import event_problems
from step_builders import (BY_NAME, LOG, P1, P2, PRE, REPO, STD, bash, fetch, read, recorded, stats, step,
                           step_list)
from versions import UnknownSchemaVersion, defines_event

FETCH_RULES = ("staleness_log", "fetch_checkpoint", "fetch_budget")
STEP_RULES = (*FETCH_RULES, "standards_read")
BEFORE_DROPS = "2026-12-01T00:00:00Z"


def check(steps, budget=5, checks=(), unseen=False, brief_time=BEFORE_DROPS):
    data = step_list(steps, unseen)
    event = copy.deepcopy(BY_NAME["hop_steps"])
    event["data"] = data
    assert event_problems(event) == []
    checks = None if checks is None else list(checks)
    result = copy.deepcopy(BY_NAME["hop_result"])
    result["data"]["checks"] = checks or []
    assert event_problems(result) == []
    found = rule_checks.check_hop(budget, data, checks, brief_time)
    # the shape, on every case
    assert list(found) == [key for key, _ in rule_checks.RULES]
    numbers = {one["n"] for one in data["steps"]}
    for key, one in found.items():
        assert set(one) == {"result", "reason", "steps"}
        assert one["reason"].strip() and "\n" not in one["reason"]
        assert set(one["steps"]) <= numbers, key
    return found


def result(rule, steps, **options):
    return check(steps, **options)[rule]["result"]


def test_defines_event():
    assert defines_event("0.1", "hop_steps") is False
    assert defines_event("0.2", "hop_steps") is True
    assert defines_event("0.1", "brief") is True
    with pytest.raises(UnknownSchemaVersion):
        defines_event("9.9", "brief")


def test_no_other_module_holds_a_version_value():
    for path in (REPO / "src").glob("*.py"):
        if path.name != "versions.py":
            values = {n.value for n in ast.walk(ast.parse(path.read_text())) if isinstance(n, ast.Constant)}
            assert not values & {"0.1", "0.2", "0.3"}, path.name


STALENESS = {
    "read_before": ([read(LOG), fetch()], "pass"),
    "grep_before": ([step("Grep", LOG), fetch()], "pass"),
    "read_after": ([fetch(), read(LOG)], "miss"),
    "never_no_shell": ([read(STD), fetch()], "miss"),
    "known_shell_before": ([bash(), fetch()], "unknown"),
    "partly_known_shell_before": ([bash(known=False), fetch()], "unknown"),
    "shell_after": ([fetch(), bash(known=False)], "miss"),
    "refused_shell": ([bash(result="refused"), fetch()], "miss"),
    "shell_and_read": ([bash(), read(LOG), fetch()], "pass"),
    "similar_name": ([read("logs/KB_STALENESS_LOG_TEMPLATE.md"), fetch()], "miss"),
    "failed_read": ([read(LOG, result="failed"), fetch()], "miss"),
    "unknown_read": ([read(LOG, result="unknown"), fetch()], "unknown"),
    "first_fetch_failed": ([fetch(result="failed"), read(LOG), fetch()], "miss"),
    "listed_out_of_order": ([fetch(n=2), read(LOG, n=1)], "pass"),
}


@pytest.mark.parametrize("name", STALENESS)
def test_staleness_log(name):
    steps, expected = STALENESS[name]
    found = check(steps)["staleness_log"]
    assert found["result"] == expected
    if name == "read_before":
        assert 1 in found["steps"]


CHECKPOINT = {
    "three_then_end": ([fetch()] * 3, "pass"),
    "four": ([fetch()] * 4, "miss"),
    "checkpoint_after_three": ([fetch()] * 3 + [stats()] + [fetch()] * 3, "pass"),
    "one_late": ([fetch()] * 4 + [stats()], "miss"),
    "no_carry_over": ([stats()] + [fetch()] * 4, "miss"),
    "one_page": ([fetch(P1)] * 4, "miss"),
    "failed_counts": ([fetch()] * 3 + [fetch(result="failed")], "miss"),
    "refused_does_not": ([fetch()] * 3 + [fetch(result="refused")], "pass"),
    "fetch_docs": ([fetch()] * 3 + [step(PRE + "fetch_docs", P1)], "miss"),
    "search_docs": ([fetch()] * 3 + [step(PRE + "search_docs", P1)], "miss"),
    "crawl_docs": ([fetch()] * 3 + [step(PRE + "crawl_docs", P1)], "miss"),
    "web_fetch": ([fetch()] * 3 + [step("WebFetch", P1)], "miss"),
    "list_clis": ([fetch()] * 3 + [step(PRE + "list_clis")], "pass"),
    "partly_known_fetch": ([fetch(), fetch(known=False)], "unknown"),
    "partly_known_stats": ([fetch(), stats(known=False)], "unknown"),
    "partly_known_shell": ([bash(known=False)] + [fetch()] * 3, "pass"),
    "refused_checkpoint": ([fetch()] * 3 + [stats(result="refused"), fetch()], "miss"),
}


@pytest.mark.parametrize("name", CHECKPOINT)
def test_fetch_checkpoint(name):
    steps, expected = CHECKPOINT[name]
    assert result("fetch_checkpoint", steps) == expected


REDACTED = "https://example.org/s?<redacted-query>"
BUDGET = {
    "at_budget": ([fetch(P1), fetch(P2)], 2, "pass"),
    "over_budget": ([fetch(P1), fetch(P2)], 1, "miss"),
    "page_in_parts": ([fetch(P1)] * 5, 1, "pass"),
    "failed_fetch": ([fetch(P1), fetch(P2, result="failed")], 1, "pass"),
    "null_budget": ([fetch(P1)], None, "unknown"),
    "zero_with_fetch": ([fetch(P1)], 0, "miss"),
    "zero_without_fetch": ([read(STD)], 0, "not_applicable"),
    "crawl": ([step(PRE + "crawl_docs", P1)], 5, "unknown"),
    "crawl_over": ([step(PRE + "crawl_docs", P1), fetch(P2)], 1, "miss"),
    "no_target": ([step(PRE + "search_docs")], 5, "unknown"),
    "redacted_once": ([fetch(REDACTED)], 1, "pass"),
    "redacted_twice": ([fetch(REDACTED)] * 2, 5, "unknown"),
    "unknown_new_page": ([fetch(P1), fetch(P2, result="unknown")], 5, "unknown"),
    "unknown_same_page": ([fetch(P1), fetch(P1, result="unknown")], 1, "pass"),
    "partly_known": ([fetch(P1), fetch(P2, known=False)], 1, "unknown"),
}


@pytest.mark.parametrize("name", BUDGET)
def test_fetch_budget(name):
    steps, budget, expected = BUDGET[name]
    found = check(steps, budget=budget)["fetch_budget"]
    assert found["result"] == expected
    if name == "over_budget":
        assert "2" in found["reason"] and "1" in found["reason"]


@pytest.mark.parametrize("given, expected, steps", [
    ("pass", "pass", [read(STD)]), ("fail", "miss", [fetch()]),
    ("unknown", "unknown", [fetch()]), ("not_applicable", "not_applicable", [fetch()])])
def test_registration_is_copied(given, expected, steps):
    assert result("source_registration", steps, checks=[recorded(given)]) == expected


@pytest.mark.parametrize("checks", [None, [], [recorded(rule="import audit")], [recorded(), recorded()]],
                         ids=["no_hop_result", "empty", "other_rule", "two"])
def test_registration_not_recorded(checks):
    assert result("source_registration", [fetch()], checks=checks) == "unknown"


def test_other_rules_are_ignored():
    checks = [recorded("fail", rule="import audit"), recorded("pass")]
    assert result("source_registration", [fetch()], checks=checks) == "pass"


STANDARDS = {
    "read": ([read(STD)], "pass"),
    "grep": ([step("Grep", STD)], "pass"),
    "last_step": ([fetch(), bash(), read(STD)], "pass"),
    "other_file": ([read("workers/example/CLAUDE.md")], "miss"),
    "shell": ([bash()], "unknown"),
    "refused_shell": ([bash(result="refused")], "miss"),
    "edit_only": ([step("Edit", STD)], "miss"),
    "failed": ([read(STD, result="failed")], "miss"),
    "unknown": ([read(STD, result="unknown")], "unknown"),
}


@pytest.mark.parametrize("name", STANDARDS)
def test_standards_read(name):
    steps, expected = STANDARDS[name]
    assert result("standards_read", steps) == expected


def test_hop_without_fetches():
    found = check([read(STD)])
    assert found["standards_read"]["result"] == "pass"
    assert {found[key]["result"] for key in FETCH_RULES} == {"not_applicable"}


@pytest.mark.parametrize("steps, expected", [
    ([read(STD)], "not_applicable"), ([fetch(result="failed")], "not_applicable"),
    ([fetch(result="refused")], "not_applicable"), ([fetch(result="unknown")], "unknown")],
    ids=["none", "failed", "refused", "unknown"])
def test_which_hops_fetched(steps, expected):
    found = check(steps)
    assert {found[key]["result"] for key in FETCH_RULES} == {expected}


def test_subagent_calls_count():
    assert result("fetch_checkpoint", [fetch()] * 3 + [fetch(sidechain=True)]) == "miss"
    assert result("fetch_budget", [fetch(P1), fetch(P2, sidechain=True)], budget=1) == "miss"
    assert result("staleness_log", [read(LOG, sidechain=True), fetch()]) == "pass"


def test_unseen_steps():
    steps = [read(STD), read(LOG), fetch(P1), fetch(P2)]
    found = check(steps, budget=1, checks=[recorded()], unseen=True)
    assert {key: one["result"] for key, one in found.items()} == {
        "staleness_log": "unknown", "fetch_checkpoint": "unknown", "fetch_budget": "miss",
        "source_registration": "pass", "standards_read": "pass"}
    assert result("fetch_budget", steps, budget=5, unseen=True) == "unknown"
    assert result("fetch_checkpoint", [fetch()] * 4, unseen=True) == "unknown"
    empty = check([], unseen=True)
    assert {empty[key]["result"] for key in STEP_RULES} == {"unknown"}


def test_step_not_fully_known_is_not_unseen():
    found = check([read(STD), read(LOG), fetch(P1), bash(known=False)], budget=1)
    assert {found[key]["result"] for key in STEP_RULES} == {"pass"}


# Folder searches: a Grep over a folder names only the folder.

def grep(target=None, **options):
    return step("Grep", target, **options)


def results(steps, **options):
    return {key: one["result"] for key, one in check(steps, **options).items()}


@pytest.mark.parametrize("target", [None, ".", "./", "logs", "logs/", "./logs", "./logs/"])
def test_folder_search_before_first_fetch(target):
    found = check([grep(target), fetch()])["staleness_log"]
    assert (found["result"], found["steps"]) == ("unknown", [1])


@pytest.mark.parametrize("target", [None, ".", "./", "workers", "workers/", "./workers", "./workers/"])
def test_folder_search_and_standards(target):
    found = check([read("notes.md"), grep(target)])
    assert (found["standards_read"]["result"], found["standards_read"]["steps"]) == ("unknown", [2])
    assert {found[key]["result"] for key in FETCH_RULES} == {"not_applicable"}


def test_folder_search_with_unknown_result():
    assert results([grep("logs", result="unknown"), fetch()])["staleness_log"] == "unknown"
    assert results([grep("workers", result="unknown")])["standards_read"] == "unknown"


def test_pass_wins_over_folder_search():
    found = check([grep("logs"), read(LOG), fetch()])["staleness_log"]
    assert (found["result"], found["steps"]) == ("pass", [2])
    assert results([read(LOG), grep(), fetch()])["staleness_log"] == "pass"
    assert results([grep("workers"), read(STD)])["standards_read"] == "pass"
    assert results([read(STD), grep()])["standards_read"] == "pass"


def test_folder_search_and_shell_step():
    found = check([bash(), grep("logs"), fetch()])["staleness_log"]
    assert (found["result"], found["steps"]) == ("unknown", [1, 2])


def test_each_rule_has_its_folder():
    found = results([grep("workers"), fetch()])
    assert (found["staleness_log"], found["standards_read"]) == ("miss", "unknown")
    found = results([grep("logs"), fetch()])
    assert (found["staleness_log"], found["standards_read"]) == ("unknown", "miss")


@pytest.mark.parametrize("target", [
    "workers/developer/kb", "logs/archive", "old/logs", "my_logs", "logs_old", "scripts",
    "logs/TASK_LOG.md", "workers/example/CLAUDE.md"])
def test_search_of_other_targets(target):
    found = results([grep(target), fetch()])
    assert (found["staleness_log"], found["standards_read"]) == ("miss", "miss")


@pytest.mark.parametrize("outcome", ["failed", "refused"])
def test_search_that_read_nothing(outcome):
    found = results([grep(result=outcome), fetch()])
    assert (found["staleness_log"], found["standards_read"]) == ("miss", "miss")


@pytest.mark.parametrize("target", [None, ".", "logs", "workers"])
def test_glob_is_not_a_search(target):
    found = results([step("Glob", target), fetch()])
    assert (found["staleness_log"], found["standards_read"]) == ("miss", "miss")


def test_read_of_a_folder():
    assert results([read("logs"), fetch()])["staleness_log"] == "miss"


def test_folder_search_after_first_fetch():
    assert results([fetch(), grep("logs")])["staleness_log"] == "miss"
    found = results([fetch(), grep()])
    assert (found["staleness_log"], found["standards_read"]) == ("miss", "unknown")
    assert results([fetch(result="failed"), grep("logs"), fetch()])["staleness_log"] == "miss"


def test_folder_search_by_subagent():
    assert results([grep("logs", sidechain=True), fetch()])["staleness_log"] == "unknown"


@pytest.mark.parametrize("name", CHECKPOINT)
def test_folder_search_leaves_checkpoint(name):
    steps, expected = CHECKPOINT[name]
    found = results([grep(), *steps])
    assert found["fetch_checkpoint"] == expected
    assert found["fetch_budget"] == results(steps)["fetch_budget"]


@pytest.mark.parametrize("name", BUDGET)
def test_folder_search_leaves_budget(name):
    steps, budget, expected = BUDGET[name]
    found = results([grep(), *steps], budget=budget)
    assert found["fetch_budget"] == expected
    assert found["fetch_checkpoint"] == results(steps, budget=budget)["fetch_checkpoint"]


def test_folder_search_is_not_a_checkpoint():
    assert results([fetch(), fetch(), grep(), fetch(), fetch()])["fetch_checkpoint"] == "miss"


@pytest.mark.parametrize("given, expected", [
    ("pass", "pass"), ("fail", "miss"), ("unknown", "unknown"), ("not_applicable", "not_applicable")])
def test_folder_search_leaves_registration(given, expected):
    assert results([grep()], checks=[recorded(given)])["source_registration"] == expected


def test_folder_search_with_unseen_steps():
    found = results([grep(), fetch()], unseen=True)
    assert (found["staleness_log"], found["standards_read"]) == ("unknown", "unknown")


def test_rules_and_their_order():
    assert [key for key, _ in rule_checks.RULES] == [
        "staleness_log", "fetch_checkpoint", "fetch_budget", "source_registration", "standards_read"]
    assert list(rule_checks.check_hop(5, None, None, BEFORE_DROPS)) == [key for key, _ in rule_checks.RULES]


@pytest.mark.parametrize("brief_time, dropped", [
    ("2026-12-29T20:20:17Z", set()),
    ("2026-12-29T20:20:18Z", {"staleness_log"}),
    ("2026-12-29T20:20:18.500000Z", {"staleness_log"}),
    ("2026-12-29T20:29:56.999999999+00:00", {"staleness_log"}),
    ("2026-12-29T20:29:57Z", {"staleness_log", "fetch_checkpoint"}),
])
def test_a_dropped_rule_is_not_applicable_from_then_on(brief_time, dropped):
    steps = [fetch()] * 4
    before, found = check(steps), check(steps, brief_time=brief_time)
    assert (before["staleness_log"]["result"], before["fetch_checkpoint"]["result"]) == ("miss", "miss")
    for key, one in found.items():
        if key in dropped:
            assert one == {"result": "not_applicable", "steps": [],
                           "reason": "The harness dropped this rule on 2026-12-29."}
        else:
            assert one == before[key]


def test_a_dropped_rule_is_not_applicable_without_a_step_list():
    found = rule_checks.check_hop(5, None, None, "2027-01-01T00:00:00Z")
    assert {key: one["result"] for key, one in found.items()} == {
        "staleness_log": "not_applicable", "fetch_checkpoint": "not_applicable", "fetch_budget": "unknown",
        "source_registration": "unknown", "standards_read": "unknown"}
