# Querying the store

This guide is for a script, or a Claude session, that reads the harness-lab store to check a report figure or to back a proposed change with evidence. The tables are described in `docs/STORE_SCHEMA.md`, and the event fields in `contracts/trace.v0.1.schema.json`.

## Ground rules

- **Read only.** The store is derived data. `rebuild` recreates it from the bundles, so never write to it.
- **Cite `event_id`s.** An `event_id` holds across exports and rebuilds, but a line number is only a position in one export. Every figure in the report lists the `event_id`s it came from, and every query below returns them.
- **A null is unknown, not zero.** In the trace, a metric that could not be measured is `null` (for example, a hop run rebuilt after its transcript was gone). Keep it apart from a real `0`: count the known values next to every sum, as the queries below do.
- **Task-level events have no worker.** Most gates, and every correction, rule change and outcome, have `hop` NULL. They belong to the task, not to a worker.
- **`outcome.claims_fixed` is not a number to add up.** It is a band (`0`, `1-3`, `4+`) or a count, as written. `correction.claims_fixed` is a count or null, and it can be summed.
- **`hop_run.tokens` is an object per model name.** Each model's value holds `input`, `output`, `cache_read` and `cache_creation`, any of which can be null. `tokens` itself is null when unknown.

## Opening the store

The default store is `data/harness_lab.sqlite` under the repo root. If it is missing, build it with `uv run python src/cli.py rebuild <bundles_dir>`.

**From a script or a session, read-only.** Opening with `mode=ro` makes any write fail:

```python
import sqlite3

con = sqlite3.connect("file:data/harness_lab.sqlite?mode=ro", uri=True)
con.row_factory = sqlite3.Row
for row in con.execute("SELECT event_id, event, hop FROM events WHERE task_id = ? ORDER BY line",
                       ("example-task",)):
    print(dict(zip(row.keys(), row)))
con.close()
```

The same thing as one shell command from the repo root:

```
uv run python -c "import sqlite3; con = sqlite3.connect('file:data/harness_lab.sqlite?mode=ro', uri=True); print(con.execute('SELECT event, COUNT(*) FROM events GROUP BY event').fetchall())"
```

**Through the code.** With `src/` on the path, `store.Store(path).query(sql, parameters)` (from `src/store.py`) returns a list of dicts. `Store` creates an empty store when the file is missing, and opens it for writing, so check that the file exists first, and use the read-only form above when you only read. The report reads through `Store.report_inputs()`.

Always pass values as `?` parameters; never paste them into the SQL text.

## Reading JSON fields

`events.data` is the event's `data` object as JSON text. SQLite's JSON functions read it in place:

- `json_extract(data, '$.cost_usd')` returns an SQL value: a number, text, or NULL. It returns NULL both for a JSON `null` and for a missing field. The contract requires every field, so here NULL means the trace holds `null`.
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

These queries are `FIGURE_QUERIES` in `src/store.py`. `tests/test_report.py` checks that they give the same figures as the report, and `tests/test_real_bundles.py` checks them against the known totals of the real bundles. The `task_*` queries take one parameter, a `task_id`.

To run one from Python:

```python
import store  # run with src/ on the path, e.g. PYTHONPATH=src
with store.Store("data/harness_lab.sqlite") as opened:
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

`worker` is NULL when the hop has no brief; the report prints `(no brief)`. A hop with two briefs gives two rows here, while the report shows one row with both workers (`a + b`).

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
       sum(json_extract(data, '$.claims_fixed')) AS claims_fixed,
       count(json_extract(data, '$.claims_fixed')) AS claims_fixed_known,
       group_concat(event_id, ', ') AS event_ids
FROM events
WHERE task_id = ? AND event = 'correction'
```

### Outcome of a task (the report's "Outcome")

```sql
SELECT event_id,
       json_extract(data, '$.date') AS date,
       json_extract(data, '$.claims_fixed') AS claims_fixed
FROM events
WHERE task_id = ? AND event = 'outcome'
ORDER BY line
```

Show `claims_fixed` as it is written; do not sum it.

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

To match a `report --task <id>` run, add `AND e.task_id = ?`. This join leaves out hop runs whose hop has no brief, and counts a run twice when its hop has two briefs. The report instead shows those runs under `(no brief)` and `a + b`. Today every hop has exactly one brief.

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

**Everything in one hop** (the brief, run, result and any hop-level gates):

```sql
SELECT line, event_id, event, fidelity, ts FROM events
WHERE task_id = ? AND hop = ? ORDER BY line
```
