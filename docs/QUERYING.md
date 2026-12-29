# Querying the store

This guide is for a script, or a Claude session, that reads the harness-evals store to check a report figure or to back a proposed change with evidence. The tables are described in `docs/STORE_SCHEMA.md`, and the event fields in `contracts/trace.v0.1.schema.json`, `contracts/trace.v0.2.schema.json` and `contracts/trace.v0.3.schema.json`: each event row's `schema_version` says which one applies.

## Ground rules

- **Read only.** The store is derived data. `rebuild` recreates it from the bundles, so never write to it.
- **Cite `event_id`s.** An `event_id` holds across exports and rebuilds, but a line number is only a position in one export. Every figure in the report lists the `event_id`s it came from, and every query below returns them.
- **A null is unknown, not zero.** In the trace, a metric that could not be measured is `null` (for example, a hop run rebuilt after its transcript was gone). Keep it apart from a real `0`: count the known values next to every sum, as the queries below do.
- **Task-level events have no worker.** Most gates, and every correction, rule change and outcome, have `hop` NULL. They belong to the task, not to a worker.
- **`outcome.claims_fixed` is not a number to add up.** It is a band (`0`, `1-3`, `4+`) or a count, as written. `correction.claims_fixed` is a count or null, and it can be summed.
- **Fix counts depend on the schema version.** `claims_fixed` exists only in schema 0.1 events. From schema 0.2 there are `unsupported_claims_fixed`, `deliverable_faults_fixed` and `process_errors_fixed` instead, each a count or null: in both `correction` and `outcome` in 0.2, and only in `correction` from 0.3. Keep them in separate columns and totals. Never add the three together to compare with `claims_fixed`, and never split `claims_fixed` among them: the 0.1 count mixes the kinds that 0.2 separates. Since `json_extract` gives NULL both for a missing field and for a JSON null, count the events that carry a field with `count(json_type(data, '$.<field>'))`, or select `schema_version` next to it.
- **Orchestrator sessions and step lists (from schema 0.2).** An `orchestrator_run` event (`hop` NULL) is one orchestrator session: the fields of a `hop_run` plus `step_list`. A `hop_steps` event (`hop` set) is the step list of one hop. Both are stored. The report uses `hop_steps` for the rule checks (below) and does not show `orchestrator_run`. The results file (below) uses both.
- **`hop_run.tokens` is an object per model name.** Each model's value holds `input`, `output`, `cache_read` and `cache_creation`, any of which can be null. `tokens` itself is null when unknown.

## Opening the store

The default store is `data/harness_evals.sqlite` under the repo root. If it is missing, build it with `uv run python src/cli.py rebuild <bundles_dir>`.

**From a script or a session, read-only.** Opening with `mode=ro` makes any write fail:

```python
import sqlite3

con = sqlite3.connect("file:data/harness_evals.sqlite?mode=ro", uri=True)
con.row_factory = sqlite3.Row
for row in con.execute("SELECT event_id, event, hop FROM events WHERE task_id = ? ORDER BY line",
                       ("example-task",)):
    print(dict(zip(row.keys(), row)))
con.close()
```

The same thing as one shell command from the repo root:

```
uv run python -c "import sqlite3; con = sqlite3.connect('file:data/harness_evals.sqlite?mode=ro', uri=True); print(con.execute('SELECT event, COUNT(*) FROM events GROUP BY event').fetchall())"
```

**Through the code.** With `src/` on the path, `store.Store(path).query(sql, parameters)` (from `src/store.py`) returns a list of dicts. `Store` creates an empty store when the file is missing, and opens it for writing, so check that the file exists first, and use the read-only form above when you only read. The report reads through `Store.report_inputs()`.

Always pass values as `?` parameters; never paste them into the SQL text.

## Reading JSON fields

`events.data` is the event's `data` object as JSON text. SQLite's JSON functions read it in place:

- `json_extract(data, '$.cost_usd')` returns an SQL value: a number, text, or NULL. It returns NULL both for a JSON `null` and for a missing field. Within one schema version the contract requires every field, so NULL means the trace holds `null`. Across versions a field can be missing (the fix counts above, or the instruction fields of a correction before 0.3), so check `json_type` or `schema_version` there.
- `json_type(data, '$.tokens')` returns `'null'`, `'object'`, `'integer'`, `'real'`, `'text'` and so on, and SQL NULL when the field is missing. Use it to find nulls explicitly.
- `json_each(data, '$.tokens')` is a table with one row per model (columns `key` and `value`). Keep only rows where `json_type(data, '$.tokens') = 'object'`: on a `null` it returns that one null element as a row.
- `data ->> '$.decision'` is a shorter form of `json_extract` for one value.

Aggregates and nulls:
- `count(x)` counts the non-NULL values, so `count(x)` is the "known" count and `count(*) - count(x)` the null count.
- `sum(x)` adds the non-NULL values and returns NULL when none is known. Use it, and **not** `total(x)`, which returns `0.0` when nothing is known and so turns "unknown" into zero.
- `max(x)` gives the highest non-NULL value.
- `group_concat(event_id, ', ')` lists the ids behind a figure, in no fixed order.

Floating-point sums such as cost can differ from a hand sum in the last digits. The report rounds cost to cents and duration to tenths of a second.

## The report's figures in SQL

These queries are `FIGURE_QUERIES` in `src/store.py`. `tests/test_report.py` checks that they give the same figures as the report, and `tests/test_real_bundles.py` checks them against known totals of real bundles, which are kept locally in `data/known_totals.json`. The `task_*` queries take one parameter, a `task_id`.

To run one from Python:

```python
import store  # run with src/ on the path, e.g. PYTHONPATH=src
with store.Store("data/harness_evals.sqlite") as opened:
    rows = opened.query(store.FIGURE_QUERIES["task_hop_run_totals"], ("example-task",))
```

### Hop runs of a task (the report's "Hop runs" rows)

```sql
SELECT e.hop, w.worker, e.fidelity, e.event_id,
       json_extract(e.data, '$.cost_usd') AS cost_usd,
       json_extract(e.data, '$.turns') AS turns,
       json_extract(e.data, '$.tool_calls') AS tool_calls,
       json_extract(e.data, '$.mcp_calls') AS mcp_calls,
       json_extract(e.data, '$.duration_s') AS duration_s,
       json_extract(e.data, '$.peak_context_pct') AS peak_context_pct
FROM events e
LEFT JOIN hop_workers w ON w.task_id = e.task_id AND w.hop = e.hop
WHERE e.task_id = ? AND e.event = 'hop_run'
ORDER BY e.hop, e.line
```

`worker` is NULL when the hop has no brief; the report prints `(no brief)`. A hop has at most one brief (`BUNDLE_CHECKS.md`), so there is one row per hop.

### Hop run totals of a task (the report's "Total" row)

```sql
SELECT count(*) AS hop_runs,
       sum(json_extract(data, '$.cost_usd')) AS cost_usd,
       count(json_extract(data, '$.cost_usd')) AS cost_usd_known,
       sum(json_extract(data, '$.turns')) AS turns,
       count(json_extract(data, '$.turns')) AS turns_known,
       sum(json_extract(data, '$.tool_calls')) AS tool_calls,
       count(json_extract(data, '$.tool_calls')) AS tool_calls_known,
       sum(json_extract(data, '$.mcp_calls')) AS mcp_calls,
       count(json_extract(data, '$.mcp_calls')) AS mcp_calls_known,
       sum(json_extract(data, '$.duration_s')) AS duration_s,
       count(json_extract(data, '$.duration_s')) AS duration_s_known,
       max(json_extract(data, '$.peak_context_pct')) AS peak_context_pct,
       count(json_extract(data, '$.peak_context_pct')) AS peak_context_pct_known,
       group_concat(event_id, ', ') AS event_ids
FROM events
WHERE task_id = ? AND event = 'hop_run'
```

The report's "171 (5 of 6 known)" is `turns` (171), `turns_known` (5) and `hop_runs` (6).

### Tokens of a task by model (the report's "Tokens by model")

```sql
SELECT m.key AS model,
       count(*) AS hop_runs,
       sum(json_extract(m.value, '$.input')) AS input,
       count(json_extract(m.value, '$.input')) AS input_known,
       sum(json_extract(m.value, '$.output')) AS output,
       count(json_extract(m.value, '$.output')) AS output_known,
       sum(json_extract(m.value, '$.cache_read')) AS cache_read,
       count(json_extract(m.value, '$.cache_read')) AS cache_read_known,
       sum(json_extract(m.value, '$.cache_creation')) AS cache_creation,
       count(json_extract(m.value, '$.cache_creation')) AS cache_creation_known,
       group_concat(e.event_id, ', ') AS event_ids
FROM events e, json_each(e.data, '$.tokens') AS m
WHERE e.task_id = ? AND e.event = 'hop_run' AND json_type(e.data, '$.tokens') = 'object'
GROUP BY m.key
ORDER BY m.key
```

`hop_runs` counts the runs that used the model. A run that did not use a model is not an unknown for it. The runs whose whole `tokens` is null:

```sql
SELECT event_id
FROM events
WHERE task_id = ? AND event = 'hop_run' AND json_type(data, '$.tokens') = 'null'
ORDER BY line
```

### Gates of a task by decision (the report's "Gates")

```sql
SELECT json_extract(data, '$.decision') AS decision,
       count(*) AS gates,
       count(hop) AS at_a_hop,
       group_concat(event_id, ', ') AS event_ids
FROM events
WHERE task_id = ? AND event = 'gate'
GROUP BY json_extract(data, '$.decision')
ORDER BY json_extract(data, '$.decision')
```

A decision with no gates has no row. The report prints it with a count of 0. `at_a_hop` counts gates with a hop; the rest are task-level.

### Corrections of a task (the report's "Corrections")

```sql
SELECT count(*) AS corrections,
       count(json_type(data, '$.claims_fixed')) AS claims_fixed_events,
       sum(json_extract(data, '$.claims_fixed')) AS claims_fixed,
       count(json_extract(data, '$.claims_fixed')) AS claims_fixed_known,
       count(json_type(data, '$.unsupported_claims_fixed')) AS unsupported_claims_fixed_events,
       sum(json_extract(data, '$.unsupported_claims_fixed')) AS unsupported_claims_fixed,
       count(json_extract(data, '$.unsupported_claims_fixed')) AS unsupported_claims_fixed_known,
       count(json_type(data, '$.deliverable_faults_fixed')) AS deliverable_faults_fixed_events,
       sum(json_extract(data, '$.deliverable_faults_fixed')) AS deliverable_faults_fixed,
       count(json_extract(data, '$.deliverable_faults_fixed')) AS deliverable_faults_fixed_known,
       count(json_type(data, '$.process_errors_fixed')) AS process_errors_fixed_events,
       sum(json_extract(data, '$.process_errors_fixed')) AS process_errors_fixed,
       count(json_extract(data, '$.process_errors_fixed')) AS process_errors_fixed_known,
       group_concat(event_id, ', ') AS event_ids
FROM events
WHERE task_id = ? AND event = 'correction'
```

For each count, `<field>_events` is how many corrections carry the field (the schema 0.1 ones for `claims_fixed`, those from 0.2 on for the other three), `<field>_known` how many of those hold a number, and `<field>` their sum. The report's "Claims fixed, added up: 2 (1 of 2 known)" is `claims_fixed` (2), `claims_fixed_known` (1) and `claims_fixed_events` (2). A count with `_events` 0 is left out of the report. When only some corrections carry it, the report adds "from n of the m corrections". A task's bundle has one schema version, so within one task this happens only if the store was built from rows by hand; across tasks it is normal.

### The instruction behind each correction (the report's list under "Corrections")

```sql
SELECT event_id, schema_version, hop, ts,
       json_extract(data, '$.instruction.path') AS path,
       json_extract(data, '$.instruction.heading') AS heading,
       json_extract(data, '$.instruction_fault') AS instruction_fault,
       json_extract(data, '$.context_verdict') AS context_verdict
FROM events
WHERE task_id = ? AND event = 'correction'
ORDER BY line
```

One row per correction, in bundle order. The last four columns are from schema 0.3. For an older correction they are NULL because the fields do not exist, and the report shows no line for it. For a `0.3` row, NULL in `instruction_fault` means not known (the report prints **unknown**), and NULL in `context_verdict` means not assessed. `path` and `heading` are both NULL when no instruction is named. `none` in `instruction_fault` is a recorded answer: no instruction was behind the fault.

### Outcome of a task (the report's "Outcome")

```sql
SELECT event_id, schema_version,
       json_extract(data, '$.date') AS date,
       json_extract(data, '$.claims_fixed') AS claims_fixed,
       json_extract(data, '$.unsupported_claims_fixed') AS unsupported_claims_fixed,
       json_extract(data, '$.deliverable_faults_fixed') AS deliverable_faults_fixed,
       json_extract(data, '$.process_errors_fixed') AS process_errors_fixed
FROM events
WHERE task_id = ? AND event = 'outcome'
ORDER BY line
```

Show `claims_fixed` as it is written; do not sum it. For a `0.1` row the other three columns are NULL because the fields do not exist, and for a `0.2` row `claims_fixed` is NULL for the same reason. A `0.3` outcome has no fix counts at all, so all four are NULL; its corrections have them. Only in a column the row's version has does NULL mean "not recorded". The report prints `—` for a field the version lacks and `unknown` for a recorded null. When no outcome of the task has fix counts, it leaves the columns out and says so.

### Hop runs per worker, across all tasks (the report's "Hop runs by worker")

```sql
SELECT w.worker,
       count(*) AS hop_runs,
       sum(json_extract(e.data, '$.cost_usd')) AS cost_usd,
       count(json_extract(e.data, '$.cost_usd')) AS cost_usd_known,
       sum(json_extract(e.data, '$.turns')) AS turns,
       count(json_extract(e.data, '$.turns')) AS turns_known,
       sum(json_extract(e.data, '$.tool_calls')) AS tool_calls,
       count(json_extract(e.data, '$.tool_calls')) AS tool_calls_known,
       sum(json_extract(e.data, '$.mcp_calls')) AS mcp_calls,
       count(json_extract(e.data, '$.mcp_calls')) AS mcp_calls_known,
       sum(json_extract(e.data, '$.duration_s')) AS duration_s,
       count(json_extract(e.data, '$.duration_s')) AS duration_s_known,
       max(json_extract(e.data, '$.peak_context_pct')) AS peak_context_pct,
       count(json_extract(e.data, '$.peak_context_pct')) AS peak_context_pct_known,
       group_concat(e.event_id, ', ') AS event_ids
FROM events e
JOIN hop_workers w ON w.task_id = e.task_id AND w.hop = e.hop
WHERE e.event = 'hop_run'
GROUP BY w.worker
ORDER BY w.worker
```

To match a `report --task <id>` run, add `AND e.task_id = ?`. This join leaves out hop runs whose hop has no brief; the report instead shows those runs under `(no brief)`.

### Hop-level gates per worker (the report's "Gates by worker")

```sql
SELECT w.worker,
       json_extract(e.data, '$.decision') AS decision,
       count(*) AS gates,
       group_concat(e.event_id, ', ') AS event_ids
FROM events e
JOIN hop_workers w ON w.task_id = e.task_id AND w.hop = e.hop
WHERE e.event = 'gate'
GROUP BY w.worker, json_extract(e.data, '$.decision')
ORDER BY w.worker, json_extract(e.data, '$.decision')
```

Task-level gates (`hop` NULL) never match the join, so they are left out here, as in the report.

## Rule checks

For each hop, the report says whether five harness rules were followed. The results are computed in `src/rule_checks.py` when the report or the results file is made, **not in SQL**, and are not stored. The two queries at the end of this section return the recorded input, to check a result by hand.

A result is one of:
- **pass**: the trace shows the rule was followed.
- **miss**: the trace shows it was not. A miss does not by itself mean the worker was wrong. For a rule that is often missed, the decision is to fix the worker, change the rule, or drop it.
- **unknown**: the trace cannot settle it.
- **not applicable**: the rule does not apply to the hop.

Terms:
- **Hop**: a non-null `hop` that has a `brief`. If the schema version has no `hop_steps` event (0.1), all five rules are not applicable. If the version has it but the hop's event is absent, every rule except source registration is unknown.
- **Ran**: a step whose `result` is not `refused`. Refused steps are ignored everywhere. Steps are taken in order of `n`, and subagent steps (`sidechain`) count with the hop's own.
- **Names a file**: the last path segment of `target` equals the file name exactly.
- **Searches the folder of a file**: a `Grep` step with the result `succeeded` or `unknown` whose `target` is null (the repo root), `.`, or the folder that holds the file: `logs` for `KB_STALENESS_LOG.md`, `workers` for `WORKER_STANDARDS.md`. A leading `./` and trailing `/` are ignored.
- **Unseen steps**: `incomplete_reasons` holds anything except `step_not_fully_known`, such as `missing_transcript`, so steps may be absent from the list.
- **Fetch calls**: `fetch_url`, `fetch_docs`, `search_docs` and `crawl_docs`, each with the prefix `mcp__docs_fetcher__`, and `WebFetch`.

The staleness log, checkpoint and budget rules apply when a fetch call succeeded. When none did, they are unknown if a fetch call has the result `unknown` or there are unseen steps, and otherwise not applicable.

The harness dropped two of the rules on 2026-12-29: the staleness log at 20:20:18 UTC and the fetch checkpoint at 20:29:57 UTC (`DROPPED` in `src/rule_checks.py`). A hop whose brief was recorded at that time or later has the result not applicable for the dropped rule, whatever its steps show. Earlier hops are still checked against it, since it was in force then.

For each rule, the first line that matches decides:

| Rule (key) | Result |
|---|---|
| Staleness log consulted (`staleness_log`) | 1. Unseen steps: unknown. 2. Before the first fetch call that ran, a step that succeeded names `KB_STALENESS_LOG.md`: pass. 3. Before it, a step with the result `unknown` names the log, a step with `reads_recorded` false ran, or a step searches the folder of the log: unknown. 4. Miss. |
| Fetch checkpoint (`fetch_checkpoint`) | 1. Unseen steps, or a fetch or `get_fetch_stats` step that is not fully known: unknown. 2. More than 3 fetch calls in a row, failed ones included, with no `get_fetch_stats` between them: miss. 3. Pass. |
| Fetch budget (`fetch_budget`) | 1. The brief's `fetch_budget` is null, or a fetch step is not fully known: unknown. 2. The distinct targets of successful fetch calls exceed the budget: miss. 3. The number of pages is not certain: unknown. 4. Pass. |
| Source registration (`source_registration`) | Copied from the one `hop_result` check whose `rule` is `source registration`: `fail` becomes miss, the rest keep their meaning. No `hop_result`, no such check, or more than one: unknown. |
| Standards read (`standards_read`) | 1. A `Read` or `Grep` that succeeded names `WORKER_STANDARDS.md`: pass. 2. Unseen steps, or a step with the result `unknown` names it, or a step with `reads_recorded` false ran, or a step searches the folder of the standards file: unknown. 3. Miss. |

The number of pages is not certain when there are unseen steps, a crawl succeeded (the trace names only its start page), a successful fetch call has a null target, two or more successful calls share a target containing `<redacted-` (they may be different pages), or a fetch call with the result `unknown` has a target that is not already counted.

What a shell step read is never recorded (`reads_recorded` is false), so any shell step that ran and could have read a file leaves that answer unknown, even when `fully_known` is true: that field covers what a step changed. Pages fetched by a shell command are not seen at all.

A search over a whole folder never gives a pass, because the trace does not show whether the file was among those searched. A search whose target is redacted, or that names the folder by an absolute path, is not recognised and can still end in a miss.

### Steps of a task's hops

```sql
SELECT e.hop, e.event_id,
       json_extract(s.value, '$.n') AS n,
       json_extract(s.value, '$.tool') AS tool,
       json_extract(s.value, '$.target') AS target,
       json_extract(s.value, '$.result') AS result,
       json_extract(s.value, '$.sidechain') AS sidechain,
       json_extract(s.value, '$.fully_known') AS fully_known,
       json_extract(s.value, '$.reads_recorded') AS reads_recorded
FROM events e, json_each(e.data, '$.steps') AS s
WHERE e.task_id = ? AND e.event = 'hop_steps'
ORDER BY e.hop, n
```

`sidechain`, `fully_known` and `reads_recorded` are 0 or 1.

### Recorded checks of a task's hops

```sql
SELECT e.hop, e.event_id,
       json_extract(c.value, '$.rule') AS rule,
       json_extract(c.value, '$.result') AS result,
       json_extract(c.value, '$.reason') AS reason
FROM events e, json_each(e.data, '$.checks') AS c
WHERE e.task_id = ? AND e.event = 'hop_result'
ORDER BY e.hop, e.line, c.key
```

A schema 0.1 task has no rows in either query. Neither query shows whether a hop has unseen steps; for that, read `$.incomplete_reasons` of its `hop_steps` event.

## The results file

`exchange` writes `results/eval_results.json` for the harness (`contracts/EXCHANGE.md`). It also leaves the store it computed the file from, at `--db`, so any `event_id` in the file can be looked up there with the queries under "Looking up an event". A later `rebuild`, `ingest` or `exchange` can change that store: compare `bundles.manifest_sha256` with the task's `manifest_sha256` in `coverage` to be sure it is the same bundle.

The figures that the report shows too come from the same functions, so the queries above give them. The report does not show orchestrator sessions, subagent turns or how much of a step list is known; their queries are under "Looking up an event":

| In the results | Query |
|---|---|
| `worker_cost_usd` | `task_hop_run_totals`: `cost_usd` and `cost_usd_known`; `null` is `hop_runs` less the known |
| a hop's `cost_usd`, `peak_context_pct` | `task_hop_runs` |
| `gates` | `task_gates_by_decision` |
| `corrections` | `task_corrections`: one entry per row, in the same order; `time` is `ts` with six decimals |
| `fix_counts` | `task_correction_totals`: `known` is `<field>_known`; `null` is `<field>_events` less the known |
| `date` | `task_outcomes`: the last row |
| `orchestrator_cost_usd`, `orchestrator_sessions` | `orchestrator_runs_of_task` (below): add up `cost_usd`. The report does not show these. |
| `subagent_turns` of a hop or an orchestrator session | `subagent_turns_of_task` (below): the row of its `hop_run` or `orchestrator_run`. The report does not show it. |
| `step_list` of a hop or an orchestrator session | `step_lists_of_task` (below): the row of its `hop_steps` or `orchestrator_run`. The report does not show it. |
| `unknown_reasons` in a `step_list` | `unknown_reasons_of_task` (below): `steps` per `reason`; empty if the list has no row. The report does not show it. |
| a hop's `rules` | not in SQL: the rule checks above |

A hop without a `hop_run` or a `hop_steps` event has no row in the matching query, and null in the file. Costs are not rounded in the file. A hop's `time`, `harness_commit` and `harness_dirty` are the `ts` and header values of its `brief` event; the file writes every time with six decimals.

## Looking up an event

**One event by id:**

```sql
SELECT task_id, line, event, hop, fidelity, ts, data FROM events WHERE event_id = ?
```

**The artifact text behind the event's refs** (briefs, deliverables, before/after files):

```sql
SELECT r.field, r.path, r.status, a.text FROM refs r
LEFT JOIN artifacts a ON a.sha256 = r.artifact_sha256
WHERE r.event_id = ?
```

**Orchestrator sessions of a task** (from schema 0.2; parameter: task_id; `EXAMPLE_QUERIES["orchestrator_runs_of_task"]` in `src/store.py`):

```sql
SELECT line, event_id, ts,
       json_extract(data, '$.cost_usd') AS cost_usd,
       json_extract(data, '$.step_list.step_count') AS step_count,
       json_type(data, '$.step_list.complete') AS complete
FROM events
WHERE task_id = ? AND event = 'orchestrator_run'
ORDER BY line
```

`complete` is the text `'true'` or `'false'`. An incomplete step list is not scored; its `incomplete_reasons` say why. The rule checks are the one exception: they score each rule of a hop separately, and give unknown only where a step that is not known could change the answer.

**Subagent turns of a task** (parameter: task_id; `EXAMPLE_QUERIES["subagent_turns_of_task"]`):

```sql
SELECT line, event_id, event, hop,
       json_extract(data, '$.subagent_turns') AS subagent_turns
FROM events
WHERE task_id = ? AND event IN ('hop_run', 'orchestrator_run')
ORDER BY line
```

One row per hop run and orchestrator session. NULL means not known; 0 is a recorded count.

**Step lists of a task** (from schema 0.2; parameter: task_id; `EXAMPLE_QUERIES["step_lists_of_task"]`):

```sql
SELECT line, event_id, event, hop,
       json_type(step_list, '$.complete') AS complete,
       json_extract(step_list, '$.incomplete_reasons') AS incomplete_reasons,
       json_extract(step_list, '$.step_count') AS step_count,
       json_extract(step_list, '$.not_fully_known_count') AS not_fully_known_count
FROM (SELECT line, event_id, event, hop,
             CASE event WHEN 'hop_steps' THEN data ELSE json_extract(data, '$.step_list') END AS step_list
      FROM events
      WHERE task_id = ? AND event IN ('hop_steps', 'orchestrator_run'))
ORDER BY line
```

One row per `hop_steps` event and orchestrator session, with the values as recorded. `complete` is `'true'` or `'false'`, and `incomplete_reasons` is JSON text. A list can be incomplete with a `not_fully_known_count` of 0, because steps may be missing from it.

**Why steps are not fully known** (from schema 0.2; parameter: task_id; `EXAMPLE_QUERIES["unknown_reasons_of_task"]`):

```sql
SELECT e.line, e.event_id, e.event, e.hop, r.value AS reason, count(DISTINCT s.key) AS steps
FROM events e,
     json_each(e.data, CASE e.event WHEN 'hop_steps' THEN '$.steps' ELSE '$.step_list.steps' END) AS s,
     json_each(s.value, '$.unknown_reasons') AS r
WHERE e.task_id = ? AND e.event IN ('hop_steps', 'orchestrator_run')
GROUP BY e.event_id, r.value
ORDER BY e.line, r.value
```

One row per step list and reason. `steps` counts the steps that carry the reason. A step can carry several reasons, so the rows of one list can add up to more than its `not_fully_known_count`. A list with no such step has no row.

**Everything in one hop** (the brief, run, step list (from schema 0.2), result and any hop-level gates):

```sql
SELECT line, event_id, event, fidelity, ts FROM events
WHERE task_id = ? AND hop = ? ORDER BY line
```
