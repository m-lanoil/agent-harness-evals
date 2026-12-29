"""The eval results for the harness, as one JSON-ready dict in the results format.

The format is the results schema in contracts/. The figures that the report also shows are
computed by its own functions, so the two cannot disagree. As in the report, a null is
unknown, not zero, and every figure keeps the event_ids it came from. No free text typed into
the trace is copied, with two exceptions: the path and heading that name the instruction behind
a correction, and the reason codes of a step list, which step_list_faults keeps to short codes.
"""
import math
import re
from collections import Counter

import report
from versions import RESULTS_SCHEMA_FILES, RESULTS_VERSION, validator_for

EVALUATED = "evaluated"
REFUSED = "refused"
HOP_EVENTS = ("brief", "hop_run", "hop_steps", "hop_result")
RUN_EVENTS = ("hop_run", "orchestrator_run")
# The numbers copied from a run that need not be whole, so the trace schema lets NaN through.
RUN_NUMBERS = ("cost_usd", "peak_context_pct")
# The same rule as reason_code in the results schema. Use fullmatch: $ allows a final line break.
REASON_CODE = re.compile(r"[a-z0-9_]+")


class InvalidResults(ValueError):
    """The results do not follow their own schema."""


def one_line(text):
    return " ".join(text.split())


def utc_text(ts):
    """A trace time as UTC with exactly six decimals, so that text order is time order.

    The trace schema allows only UTC, written Z or +00:00, with up to nine decimals."""
    seconds, _, decimals = ts.removesuffix("Z").removesuffix("+00:00").partition(".")
    return f"{seconds}.{decimals[:6]:0<6}Z"


def coverage_entry(task_id, delivery, manifest_sha256, reason=None):
    """The coverage of one task: evaluated without a reason, refused with one."""
    return {
        "task_id": task_id,
        "delivery": delivery,
        "manifest_sha256": manifest_sha256,
        "status": EVALUATED if reason is None else REFUSED,
        "reason": None if reason is None else one_line(reason),
    }


def not_finite(rows):
    """[(line, event name, field)] of every NaN or Infinity that the results would copy.

    rows is [(line, event)]. JSON has no such numbers, so one would keep the whole file from
    being written."""
    return [(line, event["event"], field)
            for line, event in rows if event["event"] in RUN_EVENTS
            for field in RUN_NUMBERS
            if isinstance(event["data"][field], float) and not math.isfinite(event["data"][field])]


def recorded_step_list(event):
    """The step list that a hop_steps or orchestrator_run event holds; None for other events."""
    if event["event"] == "hop_steps":
        return event["data"]
    if event["event"] == "orchestrator_run":
        return event["data"]["step_list"]
    return None


def step_list_faults(rows):
    """[(line, event name, field, fault)] of every step list that the results cannot copy.

    rows is [(line, event)]. The trace schema allows any text as a reason, and does not compare
    not_fully_known_count with the steps. The fault never quotes the reason, which may be typed text."""
    faults = []
    for line, event in rows:
        step_list = recorded_step_list(event)
        if step_list is None:
            continue
        reasons = {
            "incomplete_reasons": step_list["incomplete_reasons"],
            "unknown_reasons": [reason for step in step_list["steps"] for reason in step["unknown_reasons"]],
        }
        for field, found in reasons.items():
            if not all(REASON_CODE.fullmatch(reason) for reason in found):
                faults.append((line, event["event"], field, "holds a reason that is not a short code"))
        if step_list["not_fully_known_count"] != sum(not step["fully_known"] for step in step_list["steps"]):
            faults.append((line, event["event"], "not_fully_known_count",
                           "is not the number of steps that are not fully known"))
    return faults


def ids(events):
    return [event["event_id"] for event in events]


def counted(event_ids):
    return {"count": len(event_ids), "event_ids": event_ids}


def cost_total(runs):
    return {**report.total([run["data"]["cost_usd"] for run in runs]), "event_ids": ids(runs)}


def task_date(outcomes):
    if not outcomes:
        return {"value": None, "event_ids": []}
    return {"value": outcomes[-1]["data"]["date"], "event_ids": ids(outcomes[-1:])}


def task_workers(briefs):
    by_worker = {}
    for brief in briefs:
        by_worker.setdefault(brief["data"]["worker"], []).append(brief["event_id"])
    return [{"worker": worker, "event_ids": by_worker[worker]} for worker in sorted(by_worker)]


def task_gates(gates):
    summary = report.summarise_gates(
        [{"event_id": gate["event_id"], "decision": gate["data"]["decision"]} for gate in gates])
    return {
        "count": summary["count"],
        "by_decision": {decision: counted(event_ids)
                        for decision, event_ids in summary["by_decision"].items()},
    }


def correction_entry(event):
    """One correction. The fault fields are null if its trace schema version has none."""
    return {
        "event_id": event["event_id"],
        "time": utc_text(event["ts"]),
        **dict.fromkeys(report.FAULT_FIELDS),
        **report.fault_fields(event["data"]),
    }


def task_fix_counts(corrections):
    rows = [{"event_id": event["event_id"], "counts": report.fix_counts(event["data"])}
            for event in corrections]
    return {field: {**total, "event_ids": [row["event_id"] for row in rows if field in row["counts"]]}
            for field, total in report.fix_totals(rows).items()}


def rule_results(checked):
    return {key: {"result": found["result"], "reason": one_line(found["reason"]), "steps": found["steps"]}
            for key, found in checked["results"].items()}


def step_list_summary(step_list):
    """How much of a recorded step list is not fully known, or None if there is no list.

    unknown_reasons counts steps: one that names a reason twice counts once for it."""
    if step_list is None:
        return None
    steps_with = Counter(reason for step in step_list["steps"] for reason in set(step["unknown_reasons"]))
    return {
        "complete": step_list["complete"],
        "incomplete_reasons": step_list["incomplete_reasons"],
        "step_count": step_list["step_count"],
        "not_fully_known_count": step_list["not_fully_known_count"],
        "unknown_reasons": dict(sorted(steps_with.items())),
    }


def hop_entry(hop, found, checked):
    """One hop. found is {event name: event}; checked is its report.check_hops entry, or None."""
    brief = found.get("brief") if hop is not None else None
    run = found.get("hop_run")
    return {
        "hop": hop,
        "worker": brief["data"]["worker"] if brief else None,
        "time": utc_text(brief["ts"]) if brief else None,
        "harness_commit": brief["harness_commit"] if brief else None,
        "harness_dirty": bool(brief["harness_dirty"]) if brief else None,
        "cost_usd": run["data"]["cost_usd"] if run else None,
        "peak_context_pct": run["data"]["peak_context_pct"] if run else None,
        "compacted": run["data"]["compacted"] if run else None,
        "subagent_turns": run["data"]["subagent_turns"] if run else None,
        "step_list": step_list_summary(found["hop_steps"]["data"] if "hop_steps" in found else None),
        "rules": rule_results(checked) if checked else None,
        "events": {name: found[name]["event_id"] if name in found else None for name in HOP_EVENTS},
    }


def task_hops(events):
    """One entry per hop number with a brief or a hop_run, then one for a hop_run without a
    number. validate allows one event of each HOP_EVENTS type per hop."""
    by_hop = {}
    for event in events:
        if event["event"] in HOP_EVENTS:
            by_hop.setdefault(event["hop"], {})[event["event"]] = event
    checked = {entry["hop"]: entry for entry in report.check_hops(events)}
    numbers = sorted(hop for hop, found in by_hop.items()
                     if hop is not None and ("brief" in found or "hop_run" in found))
    if "hop_run" in by_hop.get(None, {}):
        numbers.append(None)
    return [hop_entry(hop, by_hop[hop], checked.get(hop)) for hop in numbers]


def orchestrator_session(event):
    data = event["data"]
    return {
        "event_id": event["event_id"],
        "time": utc_text(event["ts"]),
        "cost_usd": data["cost_usd"],
        "peak_context_pct": data["peak_context_pct"],
        "compacted": data["compacted"],
        "subagent_turns": data["subagent_turns"],
        "step_list": step_list_summary(data["step_list"]),
    }


def build_task(bundle, events):
    """The results of one task from its events, in file order."""
    def of(name):
        return [event for event in events if event["event"] == name]

    return {
        "task_id": bundle["task_id"],
        "schema_version": bundle["schema_version"],
        "date": task_date(of("outcome")),
        "workers": task_workers(of("brief")),
        "gates": task_gates(of("gate")),
        "corrections": [correction_entry(event) for event in of("correction")],
        "fix_counts": task_fix_counts(of("correction")),
        "worker_cost_usd": cost_total(of("hop_run")),
        "orchestrator_cost_usd": cost_total(of("orchestrator_run")),
        "hops": task_hops(events),
        "orchestrator_sessions": [orchestrator_session(event) for event in of("orchestrator_run")],
    }


def build(inputs, coverage, made_at, commit, dirty):
    """The results from Store.results_inputs() and the coverage entries.

    made_at is a time in the form utc_text gives. commit and dirty are those of this repo,
    both None if git cannot tell."""
    by_task = {bundle["task_id"]: [] for bundle in inputs["bundles"]}
    for event in inputs["events"]:
        by_task[event["task_id"]].append(event)
    return {
        "results_version": RESULTS_VERSION,
        "made_at": made_at,
        "harness_evals_commit": commit,
        "harness_evals_dirty": dirty,
        "coverage": sorted(coverage, key=lambda entry: entry["task_id"]),
        "tasks": [build_task(bundle, by_task[bundle["task_id"]])
                  for bundle in sorted(inputs["bundles"], key=lambda bundle: bundle["task_id"])],
    }


def check(data):
    """Raise InvalidResults if data breaks the schema of its results_version."""
    validator = validator_for(data.get("results_version"), table=RESULTS_SCHEMA_FILES)
    problems = []
    for error in validator.iter_errors(data):
        where = "/".join(str(part) for part in error.absolute_path) or "(file)"
        problems.append(f"{where}: failed '{error.validator}'")
    if problems:
        raise InvalidResults("; ".join(sorted(problems)))
