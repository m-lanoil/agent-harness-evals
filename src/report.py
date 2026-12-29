"""The harness eval report: totals per task and per worker, as Markdown.

Figures come from the hop_run, gate, correction and outcome events in the store. The
worker of a hop is the worker named in that hop's brief (the hop_workers table). A null
value is unknown, not zero: totals add only the known values and say how many they cover.
Every figure is printed next to the event_ids it was computed from.

Corrections and outcomes carry fix counts that differ by schema version: schema 0.1 has
claims_fixed; from schema 0.2 there are unsupported_claims_fixed, deliverable_faults_fixed
and process_errors_fixed. From schema 0.3 only corrections carry them. Each is kept, totalled
and shown on its own, only for the events that carry it; one is never converted into another.

From schema 0.3 a correction also names the instruction behind the fault, how that
instruction failed, and whether context pressure caused the fault. These are shown as
recorded, only for the corrections that carry them.

The rule checks (src/rule_checks.py) are computed here, from the brief, hop_steps and
hop_result events, each time the report is made; the store does not hold their results.
"""
import rule_checks
import store
from bundle import late_events
from versions import defines_event

METRICS = (
    ("cost_usd", "Cost (USD)", "sum"),
    ("turns", "Turns", "sum"),
    ("tool_calls", "Tool calls", "sum"),
    ("mcp_calls", "MCP calls", "sum"),
    ("duration_s", "Duration (s)", "sum"),
    ("peak_context_pct", "Peak context (%)", "max"),
)
TOKEN_FIELDS = (
    ("input", "Input"),
    ("output", "Output"),
    ("cache_read", "Cache read"),
    ("cache_creation", "Cache creation"),
)
DECISIONS = ("approved", "revised", "rejected")
# Fix counts of correction and outcome events. claims_fixed is schema 0.1; the other three
# are from schema 0.2, which splits the kinds that claims_fixed mixes. From schema 0.3 an
# outcome has none of them.
FIX_COUNTS = (
    ("claims_fixed", "Claims fixed"),
    ("unsupported_claims_fixed", "Unsupported claims fixed"),
    ("deliverable_faults_fixed", "Deliverable faults fixed"),
    ("process_errors_fixed", "Process errors fixed"),
)
# What a correction says about the origin of its fault, from schema 0.3.
FAULT_FIELDS = ("instruction", "instruction_fault", "context_verdict")
RESULT_LABELS = {
    rule_checks.PASS: "pass",
    rule_checks.MISS: "miss",
    rule_checks.UNKNOWN: "unknown",
    rule_checks.NOT_APPLICABLE: "not applicable",
}
NOT_CARRIED = "—"
NO_BRIEF = "(no brief)"
NO_HOP = "(no hop)"


class NoSuchTask(Exception):
    """The store holds no task, or not the task asked for."""


def total(values, how="sum"):
    """Combine values, skipping None. Returns {"value", "known", "null"}.

    value is the sum of the known values (the largest one when how is "max"), or None when
    no value is known. known and null count the values that were and were not None."""
    known = [value for value in values if value is not None]
    if not known:
        combined = None
    elif how == "max":
        combined = max(known)
    else:
        combined = sum(known)
    return {"value": combined, "known": len(known), "null": len(values) - len(known)}


def worker_index(rows):
    """{(task_id, hop): worker} from hop_workers rows. validate allows one brief per hop."""
    return {(row["task_id"], row["hop"]): row["worker"] for row in rows}


def worker_of(workers, task_id, hop):
    """The worker of a hop, NO_BRIEF if the hop has no brief, None for a task-level event."""
    if hop is None:
        return None
    return workers.get((task_id, hop), NO_BRIEF)


def run_row(event, workers):
    data = event["data"]
    row = {
        "event_id": event["event_id"],
        "task_id": event["task_id"],
        "line": event["line"],
        "hop": event["hop"],
        "fidelity": event["fidelity"],
        "worker": worker_of(workers, event["task_id"], event["hop"]) or NO_HOP,
        "tokens": data["tokens"],
    }
    for field, _, _ in METRICS:
        row[field] = data[field]
    return row


def token_totals(runs):
    """Token totals per model and field, over the runs whose tokens are recorded.

    Returns {"models": {model: {field: total}}, "recorded": n, "null_event_ids": [...]}.
    A run whose tokens object has no entry for a model did not use that model, so it is
    not counted for that model at all. A run whose tokens are null is unknown for every
    model and is listed in null_event_ids."""
    recorded = [run["tokens"] for run in runs if run["tokens"] is not None]
    models = sorted({model for tokens in recorded for model in tokens})
    return {
        "models": {
            model: {
                field: total([tokens[model][field] for tokens in recorded if model in tokens])
                for field, _ in TOKEN_FIELDS
            }
            for model in models
        },
        "recorded": len(recorded),
        "null_event_ids": [run["event_id"] for run in runs if run["tokens"] is None],
    }


def summarise_runs(runs):
    """Totals over hop_run rows: {"count", "metrics": {field: total}, "tokens", "event_ids"}."""
    return {
        "count": len(runs),
        "metrics": {field: total([run[field] for run in runs], how) for field, _, how in METRICS},
        "tokens": token_totals(runs),
        "event_ids": [run["event_id"] for run in runs],
    }


def fix_counts(data):
    """{field: value} for the FIX_COUNTS fields that data carries, as written."""
    return {field: data[field] for field, _ in FIX_COUNTS if field in data}


def fault_fields(data):
    """{field: value} for the FAULT_FIELDS that a correction's data carries, as written."""
    return {field: data[field] for field in FAULT_FIELDS if field in data}


def fix_totals(corrections):
    """{field: total} per FIX_COUNTS field, over only the corrections that carry it."""
    return {field: total([c["counts"][field] for c in corrections if field in c["counts"]])
            for field, _ in FIX_COUNTS}


def carried_fields(rows):
    """The FIX_COUNTS entries that at least one row carries, in FIX_COUNTS order."""
    return [(field, label) for field, label in FIX_COUNTS if any(field in r["counts"] for r in rows)]


def summarise_gates(gates):
    """{"count", "by_decision": {decision: [event_ids]}}, with every decision in DECISIONS."""
    by_decision = {decision: [] for decision in DECISIONS}
    for gate in gates:
        by_decision.setdefault(gate["decision"], []).append(gate["event_id"])
    return {"count": len(gates), "by_decision": by_decision}


def late_event_rows(order):
    """{task_id: [{"event_id", "line", "text"}]} of the late events, from the order rows."""
    by_task = {}
    for event in order:
        by_task.setdefault(event["task_id"], []).append((event["line"], event))
    found = {}
    for task_id, rows in by_task.items():
        event_ids = {line: event["event_id"] for line, event in rows}
        found[task_id] = [{"event_id": event_ids[line], "line": line, "text": text}
                          for line, text in late_events(rows)]
    return found


def check_hops(hop_events):
    """One entry per hop that has a brief: its worker, its rule check results and the
    event_ids they were computed from."""
    by_hop = {}
    for event in hop_events:
        if event["hop"] is not None:
            by_hop.setdefault((event["task_id"], event["hop"]), {})[event["event"]] = event
    hops = []
    for (task_id, hop), found in sorted(by_hop.items()):
        brief = found.get("brief")
        if brief is None:
            continue
        step_list, hop_result = found.get("hop_steps"), found.get("hop_result")
        if defines_event(brief["schema_version"], "hop_steps"):
            results = rule_checks.check_hop(
                brief["data"]["fetch_budget"],
                step_list["data"] if step_list else None,
                hop_result["data"]["checks"] if hop_result else None,
                brief["ts"],
            )
        else:
            results = {key: rule_checks.outcome(
                rule_checks.NOT_APPLICABLE,
                f"Schema {brief['schema_version']} records no step lists.",
            ) for key, _ in rule_checks.RULES}
        hops.append({
            "task_id": task_id,
            "hop": hop,
            "worker": brief["data"]["worker"],
            "results": results,
            "event_ids": [event["event_id"] for event in (brief, step_list, hop_result) if event],
        })
    return hops


def count_results(hops):
    """[{"key", "counts": {result: number of hops}}], one per rule."""
    return [{
        "key": key,
        "counts": {result: sum(1 for hop in hops if hop["results"][key]["result"] == result)
                   for result in rule_checks.RESULTS},
    } for key, _ in rule_checks.RULES]


def summarise_rule_checks(hops):
    workers = sorted({hop["worker"] for hop in hops})
    return {
        "hops": hops,
        "rules": count_results(hops),
        "workers": [{"worker": worker,
                     "rules": count_results([hop for hop in hops if hop["worker"] == worker])}
                    for worker in workers],
    }


def build(inputs):
    """The report's figures from Store.report_inputs(). Without "hop_events" and "order"
    there are no rule checks and no late events."""
    workers = worker_index(inputs["workers"])
    tasks = {row["task_id"]: {"row": row, "runs": [], "gates": [], "corrections": [], "outcomes": []}
             for row in inputs["tasks"]}
    for event in inputs["events"]:
        task = tasks.get(event["task_id"])
        if task is None:
            continue
        data = event["data"]
        if event["event"] == "hop_run":
            task["runs"].append(run_row(event, workers))
        elif event["event"] == "gate":
            task["gates"].append({
                "event_id": event["event_id"],
                "hop": event["hop"],
                "decision": data["decision"],
                "worker": worker_of(workers, event["task_id"], event["hop"]),
            })
        elif event["event"] == "correction":
            task["corrections"].append({
                "event_id": event["event_id"],
                "hop": event["hop"],
                "counts": fix_counts(data),
                "fault": fault_fields(data),
            })
        elif event["event"] == "outcome":
            task["outcomes"].append({
                "event_id": event["event_id"],
                "date": data["date"],
                "counts": fix_counts(data),
            })

    late = late_event_rows(inputs.get("order", []))
    report_tasks = []
    for task in tasks.values():
        runs = sorted(task["runs"], key=lambda run: (run["hop"] is None, run["hop"] or 0, run["line"]))
        report_tasks.append({
            "task_id": task["row"]["task_id"],
            "topic": task["row"]["topic"],
            "exported_at": task["row"]["exported_at"],
            "event_count": task["row"]["event_count"],
            "runs": runs,
            "run_totals": summarise_runs(runs),
            "gates": summarise_gates(task["gates"]),
            "hop_gates": sum(1 for gate in task["gates"] if gate["hop"] is not None),
            "corrections": task["corrections"],
            "fixed": fix_totals(task["corrections"]),
            "outcomes": task["outcomes"],
            "late_events": late.get(task["row"]["task_id"], []),
        })

    all_runs = [run for task in report_tasks for run in task["runs"]]
    all_gates = [gate for task in tasks.values() for gate in task["gates"]]
    hop_gates = [gate for gate in all_gates if gate["worker"] is not None]
    names = sorted({run["worker"] for run in all_runs} | {gate["worker"] for gate in hop_gates})
    by_worker = [{
        "worker": name,
        "runs": summarise_runs([run for run in all_runs if run["worker"] == name]),
        "gates": summarise_gates([gate for gate in hop_gates if gate["worker"] == name]),
    } for name in names]
    return {
        "tasks": report_tasks,
        "workers": by_worker,
        "task_level": {
            "gates": len(all_gates) - len(hop_gates),
            "corrections": sum(len(task["corrections"]) for task in report_tasks),
            "outcomes": sum(len(task["outcomes"]) for task in report_tasks),
        },
        "rule_checks": summarise_rule_checks(check_hops(inputs.get("hop_events", []))),
    }


def number(value, field=None):
    """value as report text: "unknown" for None, money to cents, seconds to tenths."""
    if value is None:
        return "unknown"
    if field == "cost_usd":
        return f"{value:,.2f}"
    if field == "duration_s":
        return f"{value:,.1f}"
    if field == "peak_context_pct":
        return f"{value:.2f}"
    return f"{value:,}"


def total_cell(result, field=None):
    """A total as report text, with "(k of n known)" when some values were null."""
    known, null = result["known"], result["null"]
    if known == 0 and null == 0:
        return "none"
    if known == 0:
        return f"unknown (0 of {null} known)"
    text = number(result["value"], field)
    if null:
        text += f" ({known} of {known + null} known)"
    return text


def id_list(event_ids):
    return ", ".join(f"`{event_id}`" for event_id in event_ids) or "none"


def plural(count, word):
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def row(cells):
    return "| " + " | ".join(str(cell) for cell in cells) + " |"


def table(header, rows):
    return [row(header), row(["---"] * len(header)), *[row(cells) for cells in rows]]


def metric_total_cells(totals):
    """One total cell per METRICS entry; a "max" total that has a value reads "highest ..."."""
    cells = []
    for field, _, how in METRICS:
        result = totals["metrics"][field]
        cell = total_cell(result, field)
        cells.append(f"highest {cell}" if how == "max" and result["known"] else cell)
    return cells


def render_runs(task):
    lines = ["### Hop runs", ""]
    runs, totals = task["runs"], task["run_totals"]
    if not runs:
        return lines + ["No `hop_run` events.", ""]
    lines += [
        f"{plural(len(runs), 'hop run')}. Each row is one `hop_run` event. The Total row adds the "
        "known values; for peak context it gives the highest.",
        "",
    ]
    header = ["Hop", "Worker", "Fidelity", *[label for _, label, _ in METRICS], "event_id"]
    rows = [[
        "—" if run["hop"] is None else run["hop"],
        run["worker"],
        run["fidelity"],
        *[number(run[field], field) for field, _, _ in METRICS],
        f"`{run['event_id']}`",
    ] for run in runs]
    rows.append(["**Total**", "", "", *metric_total_cells(totals), ""])
    return lines + table(header, rows) + [""]


TOKEN_HEADER = ["Model", *[label for _, label in TOKEN_FIELDS]]


def token_rows(totals):
    """One row per model: the model, then a total cell per TOKEN_FIELDS entry."""
    return [[model, *[total_cell(fields[field]) for field, _ in TOKEN_FIELDS]]
            for model, fields in totals["tokens"]["models"].items()]


def token_note(totals):
    """How many of the hop runs have tokens recorded, and the ids of those that do not."""
    tokens = totals["tokens"]
    note = f"tokens recorded for {tokens['recorded']} of {totals['count']} hop runs"
    if tokens["null_event_ids"]:
        note += f"; unknown for {id_list(tokens['null_event_ids'])}"
    return note


def render_tokens(totals):
    note = token_note(totals)
    lines = ["From the same hop runs: " + note + ".", ""]
    rows = token_rows(totals)
    if not rows:
        return lines
    return lines + table(TOKEN_HEADER, rows) + [""]


def render_gates(task):
    gates = task["gates"]
    lines = ["### Gates", ""]
    if not gates["count"]:
        return lines + ["No `gate` events.", ""]
    counts = ", ".join(f"{len(ids)} {decision}" for decision, ids in gates["by_decision"].items())
    task_level = gates["count"] - task["hop_gates"]
    lines += [f"{plural(gates['count'], 'gate')}: {counts}. {task['hop_gates']} at a hop, "
              f"{task_level} task-level.", ""]
    for decision, ids in gates["by_decision"].items():
        lines.append(f"- **{decision}** ({len(ids)}): {id_list(ids)}")
    return lines + [""]


def fault_line(correction):
    """One bullet with the FAULT_FIELDS of a correction that carries them."""
    fault = correction["fault"]
    instruction = fault["instruction"]
    where = f", `{instruction['path']}`, section \"{instruction['heading']}\"" if instruction else ""
    return (f"- `{correction['event_id']}`: instruction fault "
            f"**{fault['instruction_fault'] or 'unknown'}**{where}. "
            f"Context verdict: **{fault['context_verdict'] or 'not assessed'}**.")


def render_corrections(task):
    corrections = task["corrections"]
    lines = ["### Corrections", ""]
    if not corrections:
        return lines + ["No `correction` events.", ""]
    fields = carried_fields(corrections)
    sentences = [f"{plural(len(corrections), 'correction')}."]
    for field, label in fields:
        carriers = sum(1 for c in corrections if field in c["counts"])
        sentence = f"{label}, added up: {total_cell(task['fixed'][field])}"
        if carriers < len(corrections):
            sentence += f", from {carriers} of the {len(corrections)} corrections"
        sentences.append(sentence + ".")
    lines += [" ".join(sentences), ""]
    rows = [[f"`{c['event_id']}`", "—" if c["hop"] is None else c["hop"],
             *[number(c["counts"][field]) if field in c["counts"] else NOT_CARRIED
               for field, _ in fields]]
            for c in corrections]
    lines += table(["event_id", "Hop", *[label for _, label in fields]], rows) + [""]
    faults = [fault_line(c) for c in corrections if c["fault"]]
    return lines + (faults + [""] if faults else [])


def outcome_cell(counts, field):
    """claims_fixed as written (a band or a count); any other fix count as a number."""
    if field not in counts:
        return NOT_CARRIED
    if field == "claims_fixed":
        return f"`{counts[field]}`"
    return number(counts[field])


def render_outcomes(task):
    outcomes = task["outcomes"]
    lines = ["### Outcome", ""]
    if not outcomes:
        return lines + ["No `outcome` event.", ""]
    fields = carried_fields(outcomes)
    notes = []
    if any(field == "claims_fixed" for field, _ in fields):
        notes.append("Claims fixed is shown as written: a band (`0`, `1-3`, `4+`) or a count. "
                     "It is not added up.")
    if any(field != "claims_fixed" for field, _ in fields):
        notes.append("Unsupported claims, deliverable faults and process errors fixed are counts, "
                     "shown as recorded. They are not added up.")
    if not fields:
        notes.append("This trace schema version records no fix counts in the outcome, "
                     "only in corrections.")
    lines += [" ".join(notes), ""]
    rows = [[f"`{o['event_id']}`", o["date"], *[outcome_cell(o["counts"], field) for field, _ in fields]]
            for o in outcomes]
    return lines + table(["event_id", "Date", *[label for _, label in fields]], rows) + [""]


def render_late_events(task):
    lines = ["### Late events", ""]
    if not task["late_events"]:
        return lines + ["No late events.", ""]
    lines += ["Events that are out of order in the export. "
              "`validate` gives the same warnings.", ""]
    return lines + [f"- {late['text']}: `{late['event_id']}`" for late in task["late_events"]] + [""]


def render_hop_checks(hops):
    """The rule checks of one task: a row per hop, then a line per miss and per unknown."""
    lines = ["### Rule checks", ""]
    if not hops:
        return lines + ["No hop with a `brief`.", ""]
    header = ["Hop", "Worker", *[label for _, label in rule_checks.RULES], "event_ids"]
    rows = [[hop["hop"], hop["worker"],
             *[RESULT_LABELS[hop["results"][key]["result"]] for key, _ in rule_checks.RULES],
             id_list(hop["event_ids"])] for hop in hops]
    lines += table(header, rows) + [""]
    notes = []
    for hop in hops:
        for key, label in rule_checks.RULES:
            found = hop["results"][key]
            if found["result"] not in (rule_checks.MISS, rule_checks.UNKNOWN):
                continue
            steps = ", ".join(str(n) for n in found["steps"]) or "none"
            notes.append(f"- Hop {hop['hop']}, {label}: **{RESULT_LABELS[found['result']]}**. "
                         f"{' '.join(found['reason'].split())} Steps: {steps}. "
                         f"Events: {id_list(hop['event_ids'])}.")
    return lines + (notes + [""] if notes else [])


def misses_cell(counts):
    """The misses against the hops whose result is known, as "3 of 5 known"."""
    misses = counts[rule_checks.MISS]
    return f"{misses} of {misses + counts[rule_checks.PASS]} known"


def count_cells(counts):
    return [misses_cell(counts), *[counts[result] for result in rule_checks.RESULTS]]


def render_rule_checks(checks):
    lines = [
        "## Rule checks",
        "",
        "The results of the hops above, per rule and per worker. **A miss does not by itself mean "
        "the worker was wrong.** For each rule that is often missed there is one decision to make: "
        "fix the worker, change the rule, or drop it.",
        "",
    ]
    hops = checks["hops"]
    if not hops:
        return lines + ["No hop with a `brief`.", ""]
    labels = dict(rule_checks.RULES)
    header = ["Misses", *[RESULT_LABELS[result].capitalize() for result in rule_checks.RESULTS]]

    lines += ["### Rule checks by rule", ""]
    lines += table(["Rule", *header],
                   [[labels[rule["key"]], *count_cells(rule["counts"])] for rule in checks["rules"]])
    lines += ["", "The events behind the misses:", ""]
    for key, label in rule_checks.RULES:
        ids = [event_id for hop in hops if hop["results"][key]["result"] == rule_checks.MISS
               for event_id in hop["event_ids"]]
        lines.append(f"- **{label}**: {id_list(ids)}")

    lines += ["", "### Rule checks by worker", ""]
    lines += table(["Worker", "Rule", *header],
                   [[worker["worker"], labels[rule["key"]], *count_cells(rule["counts"])]
                    for worker in checks["workers"] for rule in worker["rules"]])
    lines += ["", "The events of each worker's hops:", ""]
    for worker in checks["workers"]:
        ids = [event_id for hop in hops if hop["worker"] == worker["worker"]
               for event_id in hop["event_ids"]]
        lines.append(f"- **{worker['worker']}**: {id_list(ids)}")
    return lines + [""]


def render_task(task, hops):
    exported = task["exported_at"] or "unknown"
    lines = [
        f"## Task `{task['task_id']}`",
        "",
        f"Topic `{task['topic'] or 'unknown'}`. Bundle exported {exported}; "
        f"{task['event_count']} events in the store.",
        "",
    ]
    lines += render_runs(task)
    if task["runs"]:
        lines += ["### Tokens by model", ""] + render_tokens(task["run_totals"])
    lines += render_gates(task)
    lines += render_corrections(task)
    lines += render_outcomes(task)
    lines += render_late_events(task)
    lines += render_hop_checks(hops)
    return lines


def render_workers(report):
    level = report["task_level"]
    lines = [
        "## Per worker",
        "",
        "Hop runs and hop-level gates, joined to the worker named in the same hop's `brief`, "
        "across every task in this report. Task-level events (no hop) have no worker and are "
        f"counted per task only, above: {plural(level['gates'], 'gate')}, "
        f"{plural(level['corrections'], 'correction')} and {plural(level['outcomes'], 'outcome')}.",
        "",
    ]
    workers = report["workers"]
    if not workers:
        return lines + ["No hop runs or hop-level gates.", ""]

    lines += ["### Hop runs by worker", ""]
    header = ["Worker", "Hop runs", *[label for _, label, _ in METRICS]]
    rows = [[w["worker"], w["runs"]["count"], *metric_total_cells(w["runs"])] for w in workers]
    lines += table(header, rows) + [""]
    lines += [f"- **{w['worker']}**: {id_list(w['runs']['event_ids'])}" for w in workers] + [""]

    lines += ["### Tokens by worker", ""]
    notes, rows = [], []
    for w in workers:
        if w["runs"]["count"]:
            notes.append(f"- **{w['worker']}**: {token_note(w['runs'])}.")
            rows += [[w["worker"], *cells] for cells in token_rows(w["runs"])]
    if rows:
        lines += table(["Worker", *TOKEN_HEADER], rows) + [""]
    lines += notes + [""]

    lines += ["### Gates by worker", ""]
    header = ["Worker", "Gates", *[decision.capitalize() for decision in DECISIONS]]
    rows = [[w["worker"], w["gates"]["count"],
             *[len(w["gates"]["by_decision"][decision]) for decision in DECISIONS]] for w in workers]
    lines += table(header, rows) + [""]
    for w in workers:
        ids = [event_id for decision_ids in w["gates"]["by_decision"].values() for event_id in decision_ids]
        lines.append(f"- **{w['worker']}**: {id_list(ids)}")
    return lines + [""]


HOW_TO_READ = [
    "## How to read this report",
    "",
    "- The totals come from four kinds of trace event. A `hop_run` is one worker run: its cost, "
    "turns, tool and MCP calls, duration, peak context and tokens. A `gate` is a decision on the "
    "work: approved, revised or rejected. A `correction` is a fix made after a deliverable was "
    "handed over. An `outcome` is the task's track-record row.",
    "- The worker of a hop is the worker named in that hop's `brief`. `(no brief)` means the hop "
    "has no brief in the trace.",
    "- **unknown** means the trace holds no value, for example for a hop run rebuilt after its "
    "transcript was gone. Unknown is not zero. Totals add only the known values and say "
    "\"(5 of 6 known)\" when some are missing.",
    "- Peak context is the highest value seen, not a sum.",
    "- Fix counts depend on the trace schema version. Schema 0.1 records one count, claims "
    "fixed. From schema 0.2 it is split into unsupported claims, deliverable faults and process "
    "errors fixed. From schema 0.3 an outcome has no fix counts; only corrections do. "
    "Each is added up only over the events that record it, and they are never added together, "
    "because the 0.1 count mixes the kinds that 0.2 keeps apart. `—` means the event's schema "
    "version has no such count.",
    "- From schema 0.3, each correction says which instruction was behind the fault: a rule file "
    "and a section. The instruction fault is **not_followed** (the text was right but was not "
    "followed), **wrong** (the text was followed and led to the fault), **missing** (the text "
    "should have covered this and did not), **none** (looked at, and no instruction was behind "
    "it) or **unknown**. The context verdict says whether context pressure caused the fault: "
    "**likely**, **possible** (assessed but not settled), **ruled_out** or **not assessed**.",
    "- Orchestrator sessions (`orchestrator_run`), from schema 0.2, are in the store but not in "
    "this report. Hop-run figures cover worker hops only.",
    "- The rule checks read each hop's `brief`, step list (`hop_steps`) and `hop_result`. **pass** "
    "means the trace shows the rule was followed, and **miss** that it was not. **unknown** means "
    "the trace cannot settle it. **not applicable** means the rule does not apply to the hop, for "
    "example a fetch rule when no page was fetched, or that the hop's schema version (0.1) has no "
    "step lists. Misses are counted against the known results, pass and miss, only.",
    "- What a shell command reads is not recorded, and a search (`Grep`) over a whole folder names "
    "only the folder. When one of them could have read the file a rule asks for, the result is "
    "unknown. Pages fetched by a shell command are not seen, so the fetch rules "
    "do not count them.",
    "- Every figure sits next to the `event_id`s it was computed from. `docs/QUERYING.md` shows "
    "how to look up any of them, and how to recompute each figure in SQL.",
    "",
]


def render(report, source):
    """The report as Markdown text. source names the store it was read from."""
    tasks = report["tasks"]
    names = id_list([task["task_id"] for task in tasks])
    lines = [
        "# Harness eval report",
        "",
        f"Read from the harness-evals store `{source}`. {plural(len(tasks), 'task')}: {names}.",
        "",
        *HOW_TO_READ,
    ]
    for task in tasks:
        lines += render_task(task, [hop for hop in report["rule_checks"]["hops"]
                                    if hop["task_id"] == task["task_id"]])
    lines += render_rule_checks(report["rule_checks"])
    lines += render_workers(report)
    return "\n".join(lines).rstrip("\n") + "\n"


def report_text(db_path, task_id=None):
    """The report for every task in the store at db_path, or only task_id.

    Raise NoSuchTask if there is nothing to report."""
    with store.Store(db_path) as opened:
        inputs = opened.report_inputs(task_id)
    if not inputs["tasks"]:
        if task_id is None:
            raise NoSuchTask("the store holds no task; run ingest or rebuild first")
        raise NoSuchTask(f"task {task_id} is not in the store")
    return render(build(inputs), str(db_path))
