# Store schema

One SQLite file, `data/harness_evals.sqlite` by default (`--db` to change it). It is ignored by git.

The store is **derived data**. `python src/cli.py rebuild <bundles_dir>` deletes it and loads it again from the bundles, so never edit it by hand and never treat it as the only copy of anything. All database access is in `src/store.py`. To query it from a script, use `Store(path).query(sql, parameters)`, which returns a list of dicts, or open the file with any SQLite client, read-only.

Every event is keyed by its `event_id`. Cite `event_id`s, not line numbers or row ids: line numbers are positions within one export, and an `event_id` holds across exports and rebuilds.

The store holds bundles of schema 0.1, 0.2 and 0.3 side by side, in the same tables. A bundle has one schema version (see `docs/BUNDLE_CHECKS.md`), and every event row carries its own `schema_version`. Schema 0.2 and 0.3 added no table and no column: their new events and fields live in `events.data` like all others. The store format stays `1`.

## Tables

### `meta`
| Column | Type | Meaning |
|---|---|---|
| `key` | TEXT PK | `store_format` |
| `value` | TEXT | `1`. A store with another format is refused; run `rebuild`. |

### `bundles`: one row per ingested bundle
| Column | Type | Meaning |
|---|---|---|
| `task_id` | TEXT PK | The manifest's `task_id`. |
| `bundle_format` | INTEGER | Manifest `bundle_format` (not checked). |
| `schema_version` | TEXT | Manifest `schema_version` (`0.1`, `0.2` or `0.3`). Every event of the bundle has the same one. |
| `topic` | TEXT | Manifest `topic`. |
| `exported_at` | TEXT | Manifest `exported_at` (UTC, ISO 8601). |
| `harness_commit` | TEXT | Manifest `harness_commit`: the producing repo's commit at export. |
| `harness_dirty` | INTEGER | Manifest `harness_dirty`, 0/1. |
| `event_count` | INTEGER | Manifest `event_count`. |
| `events_by_type` | TEXT (JSON) | Manifest `events_by_type`. |
| `manifest` | TEXT (JSON) | The whole manifest (sorted keys), including `sources`, `denylist`, `cross_check`. |
| `manifest_sha256` | TEXT | sha256 of `manifest.json`'s bytes. A later ingest of the same task must match it. |
| `bundle_dir` | TEXT | Name of the bundle folder (not its full path). After `exchange` this is the delivery number, such as `2`. |
| `ingested_at` | TEXT | UTC time of the first ingest, `YYYY-MM-DDTHH:MM:SSZ`. A repeat ingest does not change it. |

### `events`: one row per event
| Column | Type | Meaning |
|---|---|---|
| `event_id` | TEXT PK | The event's id. |
| `task_id` | TEXT | Joins to `bundles.task_id`. |
| `line` | INTEGER | 1-based line in `events.jsonl` (export order). |
| `schema_version` | TEXT | The event's `schema_version`. It tells which schema file defines `data`. |
| `event` | TEXT | `task_opened`, `brief`, `hop_run`, `hop_result`, `gate`, `correction`, `rule_change`, `outcome`, `archived` (every version); `hop_steps`, `orchestrator_run` (from v0.2). |
| `hop` | INTEGER | Hop number, NULL for task-level events. Always set for `hop_steps`, always NULL for `orchestrator_run`. |
| `ts` | TEXT | Event time as written (UTC; `Z` or `+00:00`; fractional seconds possible). Compare as times, not text, when precision differs. |
| `harness_commit`, `harness_dirty` | TEXT, INTEGER | Event header values (`harness_dirty` 0/1). |
| `mode`, `source`, `fidelity` | TEXT | Event header values. `fidelity` is `recorded` or `reconstructed`. |
| `data` | TEXT (JSON) | The event's `data` object, sorted keys, no spaces. Field meanings are in the schema of the row's `schema_version`: `contracts/trace.v0.1.schema.json`, `contracts/trace.v0.2.schema.json` or `contracts/trace.v0.3.schema.json`. |

Fix counts differ by version, in `data` of `correction` and `outcome` events. Schema 0.1 has `claims_fixed` (a count or null in a correction; a band `0`, `1-3`, `4+` or a count in an outcome). From schema 0.2 there are instead `unsupported_claims_fixed`, `deliverable_faults_fixed` and `process_errors_fixed`, each a count or null; from schema 0.3 only a correction has them. An event carries only its own version's fields. They are stored as written and never converted: the 0.1 count mixes the kinds that 0.2 splits, so it cannot be divided among them, and adding the three would give a number that 0.1 events never recorded.

Schema 0.2 also adds `context` to `hop_run`, `checks` to `hop_result`, and `fault_at` and `needed_info_at` to `correction`. A `hop_steps` event's `data` is a step list. An `orchestrator_run` event's `data` has the fields of a `hop_run` plus a `step_list`. All of these stay inside `data`.

Schema 0.3 adds three fields to `correction`, each of which can be null: `instruction` (an object with the `path` of a rule file and the `heading` of a section in it), `instruction_fault` (`not_followed`, `wrong`, `missing` or `none`) and `context_verdict` (`likely`, `possible` or `ruled_out`). Its `outcome` has only five fields: `date`, `error_cost`, `used_as_deliverable`, `eval_result` and `harness_issues`. These stay inside `data` too. Older corrections are stored as written, without the new fields.

### `artifacts`: one row per exported artifact
| Column | Type | Meaning |
|---|---|---|
| `sha256` | TEXT PK | sha256 of the cleaned artifact bytes (the bundle file name). |
| `text` | TEXT | The cleaned text. |
| `size_bytes` | INTEGER | UTF-8 size of `text`. |

### `refs`: one row per non-null `*_ref` of an event
| Column | Type | Meaning |
|---|---|---|
| `event_id` | TEXT | Joins to `events.event_id`. |
| `field` | TEXT | The ref field, e.g. `brief_ref`, `deliverable_ref`, `before_ref`. A ref nested below the top of `data` would be named by its key path, e.g. `outer.items[2].inner_ref`; no schema version has one. |
| `path` | TEXT | The ref's path (repo-relative or `<redacted-path>`). |
| `sha256` | TEXT | The ref's sha256 (the original file, before cleaning). |
| `status` | TEXT | Manifest status: `exported`, `missing`, `changed` or `not_text`. |
| `artifact_sha256` | TEXT | Joins to `artifacts.sha256` when `exported`, else NULL. |

Primary key (`event_id`, `field`).

### `hop_workers`: the worker of each brief, for per-worker joins
| Column | Type | Meaning |
|---|---|---|
| `brief_event_id` | TEXT PK | The `brief` event. |
| `task_id` | TEXT | Its task. |
| `hop` | INTEGER | Its hop. |
| `worker` | TEXT | `data.worker` of the brief. |

A hop has at most one brief (`BUNDLE_CHECKS.md`), so a join on (`task_id`, `hop`) returns at most one row.

## Example queries

These are `EXAMPLE_QUERIES` in `src/store.py`, and a test runs them.

**Events of one hop, in export order** (parameters: task_id, hop):

```sql
SELECT line, event_id, event, fidelity, ts FROM events
WHERE task_id = ? AND hop = ? ORDER BY line
```

Task-level events have `hop IS NULL`. `hop = ?` with a NULL parameter matches nothing.

**Gates of one task** (parameter: task_id):

```sql
SELECT line, event_id, hop, ts, data FROM events
WHERE task_id = ? AND event = 'gate' ORDER BY line
```

`data` is JSON text: `{"decision": ..., "gate": ..., "note": ...}`. Parse it with `json.loads` in Python.

**Orchestrator sessions of one task** (from schema 0.2; parameter: task_id):

```sql
SELECT line, event_id, ts,
       json_extract(data, '$.cost_usd') AS cost_usd,
       json_extract(data, '$.step_list.step_count') AS step_count,
       json_type(data, '$.step_list.complete') AS complete
FROM events WHERE task_id = ? AND event = 'orchestrator_run' ORDER BY line
```

`complete` is `'true'` or `'false'`. A 0.1 task has no rows.

**Subagent turns of one task** (parameter: task_id):

```sql
SELECT line, event_id, event, hop,
       json_extract(data, '$.subagent_turns') AS subagent_turns
FROM events
WHERE task_id = ? AND event IN ('hop_run', 'orchestrator_run')
ORDER BY line
```

One row per hop run and orchestrator session. NULL means not known; 0 is a recorded count.

**Step lists of one task** (from schema 0.2; parameter: task_id):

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

**Why steps are not fully known** (from schema 0.2; parameter: task_id):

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

**Worker of each hop_run** (one join):

```sql
SELECT e.event_id, e.hop, w.worker FROM events e
JOIN hop_workers w ON w.task_id = e.task_id AND w.hop = e.hop
WHERE e.event = 'hop_run'
```

**Artifact text behind each ref of one event** (parameter: event_id):

```sql
SELECT r.field, r.path, r.status, a.text FROM refs r
LEFT JOIN artifacts a ON a.sha256 = r.artifact_sha256
WHERE r.event_id = ?
```

The eval report reads through `Store.report_inputs()` (`REPORT_QUERIES` in `store.py`) and adds no table. Besides the events behind its totals, it reads each hop's `brief`, `hop_steps` and `hop_result` for the rule checks, and the order of all events for the list of late events. The results of both are computed when the report is made and are not stored. `docs/QUERYING.md` holds the SQL behind each report figure (`FIGURE_QUERIES`).

The eval results (`exchange`) are read through `Store.results_inputs()` (`RESULTS_QUERIES`) and add no table either. They are computed in `src/results.py` and kept only in the results file.

## Ingest rules
- A bundle with any check error is refused (see `docs/BUNDLE_CHECKS.md`).
- A bundle is written in one transaction. A conflict rolls the whole bundle back.
- Ingesting the same bundle again inserts and changes nothing.
- An `event_id` already stored with different content (any column, including `line`) is an error that names the id.
- A `task_id` already stored from a different `manifest.json` is refused. A re-export replaces a bundle, so run `rebuild`.
- `rebuild` skips hidden folders and any folder whose name is not its manifest's `task_id`, such as the exporter's `<task_id>.replaced-<time>` copies. It refuses to delete a `--db` file that is not a harness-evals store. With no bundle in the directory it stops before touching the store.
- `exchange` replaces the store as `rebuild` does, with the highest delivery of each task in the exchange folder (`contracts/EXCHANGE.md`). Bundles that are not in that folder are gone from the store afterwards; use `--db` to keep the two apart. It also stops before touching the store when there is no delivery.
