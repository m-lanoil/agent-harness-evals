"""The results schema and its fixtures, the exchange rules, and the docs of the command."""
import json
import re

import pytest
from jsonschema import Draft202012Validator

import cli
import report
import rule_checks
from conftest import REPO

SCHEMA = json.loads((REPO / "contracts/results.v0.1.schema.json").read_text())
FIXTURES = REPO / "contracts/fixtures/results/v0.1"
VALID = sorted((FIXTURES / "valid").glob("*.json"))
INVALID = sorted((FIXTURES / "invalid").glob("*.json"))
VALIDATOR = Draft202012Validator(SCHEMA)


def load(name):
    return json.loads((FIXTURES / "valid" / f"{name}.json").read_text())


def errors(data):
    return list(VALIDATOR.iter_errors(data))


def test_schema_and_fixtures():
    Draft202012Validator.check_schema(SCHEMA)
    assert VALID and INVALID
    for path in VALID:
        assert errors(json.loads(path.read_text())) == [], path.name
    for path in INVALID:
        assert len(errors(json.loads(path.read_text()))) == 1, path.name
    files = [json.loads(path.read_text()) for path in VALID]
    assert {"0.1", "0.2"} <= {t["schema_version"] for f in files for t in f["tasks"]}
    assert any(c["status"] == "refused" for f in files for c in f["coverage"])
    assert any(f["tasks"] == [] and f["coverage"] and
               all(c["status"] == "refused" for c in f["coverage"]) for f in files)


CASES = {
    "refused_no_reason": lambda d: d["coverage"][2].update(reason=None),
    "evaluated_reason": lambda d: d["coverage"][0].update(reason="x"),
    "evaluated_no_hash": lambda d: d["coverage"][0].update(manifest_sha256=None),
    "known_0_value_0": lambda d: d["tasks"][0]["worker_cost_usd"].update(known=0, value=0),
    "known_1_value_null": lambda d: d["tasks"][0]["worker_cost_usd"].update(known=1, value=None),
    "commit_null_dirty_false": lambda d: d.update(harness_evals_commit=None, harness_evals_dirty=False),
    "commit_set_dirty_null": lambda d: d.update(harness_evals_commit="a" * 40, harness_evals_dirty=None),
    "extra_file": lambda d: d.update(extra=1),
    "extra_task": lambda d: d["tasks"][0].update(extra=1),
    "extra_hop": lambda d: d["tasks"][0]["hops"][0].update(extra=1),
    "extra_rule": lambda d: first_rules(d)["staleness_log"].update(extra=1),
    "total_without_null": lambda d: d["tasks"][0]["worker_cost_usd"].pop("null"),
    "time_without_decimals": lambda d: d["tasks"][0]["hops"][0].update(time="2026-01-02T03:04:05Z"),
    "delivery_0": lambda d: d["coverage"][0].update(delivery=0),
}


def first_rules(data):
    return next(h["rules"] for t in data["tasks"] for h in t["hops"] if h["rules"])


@pytest.mark.parametrize("name", CASES)
def test_ties(name):
    data = load("evaluated_and_refused")
    assert errors(data) == []
    CASES[name](data)
    assert errors(data)


def test_refused_without_hash_is_accepted():
    data = load("evaluated_and_refused")
    data["coverage"][2]["manifest_sha256"] = None
    assert errors(data) == []


def test_schema_and_code_agree():
    defs = SCHEMA["$defs"]
    rules = defs["hop"]["properties"]["rules"]
    assert set(rules["properties"]) == set(rules["required"]) == {k for k, _ in rule_checks.RULES}
    assert set(defs["rule_result"]["properties"]["result"]["enum"]) == set(rule_checks.RESULTS)
    decisions = defs["task"]["properties"]["gates"]["properties"]["by_decision"]
    assert set(decisions["properties"]) == set(decisions["required"]) == set(report.DECISIONS)
    fixes = defs["task"]["properties"]["fix_counts"]
    assert set(fixes["properties"]) == set(fixes["required"]) == {k for k, _ in report.FIX_COUNTS}


def test_exchange_rules():
    text = (REPO / "contracts/EXCHANGE.md").read_text()
    for words in ("traces/", "results/", "eval_results.json", "The harness writes only under `traces/`",
                  "harness-evals writes only under `results/`", "hidden name", "rename", "whole number from 1",
                  "no leading zero", "highest number counts", "never changes", "replaced as a whole",
                  "schema_version", "results_version", "frozen", "Null is unknown", "`known`", "six decimals"):
        assert words in text, words
    assert re.search(r"(never|not)[^.]*(older|earlier)|(older|earlier)[^.]*(never|not)", text)
    assert "~" not in text
    assert not re.search(r"(?<![\w>.])/(Users|home|tmp|var|private)\b", text)


def test_docs_describe_the_command(capsys):
    for name in ("README.md", "CLAUDE.md", "docs/QUERYING.md", "docs/STORE_SCHEMA.md", "docs/BUNDLE_CHECKS.md"):
        assert "exchange" in (REPO / name).read_text(), name
    assert "does not use `orchestrator_run` yet" not in (REPO / "docs/QUERYING.md").read_text()
    with pytest.raises(SystemExit) as stop:
        cli.main(["exchange", "--help"])
    assert stop.value.code == 0
    out = capsys.readouterr().out
    assert "--dir" in out and "--db" in out and "HARNESS_EXCHANGE_DIR" in out
