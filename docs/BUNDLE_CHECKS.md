# Bundle checks

`python src/cli.py validate <bundle>...` checks export bundles and writes nothing. `ingest`, `rebuild` and `exchange` run the same checks first and refuse a bundle with errors. The code is `src/bundle.py`.

A bundle is a directory written by the producing repo's exporter:

```
<task_id>/
├── manifest.json
├── events.jsonl     one event per line, in export order
└── artifacts/       one file per exported artifact, named by the sha256 of its bytes
```

## Exit codes

| Code | Meaning |
|---|---|
| 0 | No errors. Warnings and recorded refs may be printed. |
| 1 | At least one check failed (or, for `ingest`/`rebuild`/`exchange`, a bundle was refused). `exchange` still writes the results of the other tasks. Also 1 if `exchange` could not read a task folder or could not write the results. |
| 2 | Bad invocation: unknown command, missing argument, a bundle path that is not a directory, a `--db` file that is not a harness-evals store, a `rebuild` directory with no bundle, or, for `exchange`, no folder given, a folder without `traces/`, no delivery in it, or a `--db` file inside it. |

## Output

One line per finding, prefixed with the bundle's folder name (for `exchange`, `<task_id>/<n>`):

```
<bundle>: error: <text>
<bundle>: warning: <text>
<bundle>: recorded: <field> of event_id <id> is <status> (<path>)
<bundle>: <n> error(s), <n> warning(s), <n> recorded ref(s)
```

Schema failures name the line, the field path and the failed keyword, never the value.

`exchange` also refuses a sound bundle whose manifest's `task_id` is not the name of its task folder, or in which `cost_usd` or `peak_context_pct` of a `hop_run` or `orchestrator_run` is NaN or Infinity. It refuses two faults in a step list as well (the data of a `hop_steps`, or the `step_list` of an `orchestrator_run`), because the results file copies from it:
- a reason in `incomplete_reasons` or in a step's `unknown_reasons` that is not a short code: one or more of `a-z`, `0-9` and `_`, and nothing else;
- a `not_fully_known_count` that is not the number of steps with `fully_known` false.

The error names the line, the field and the event, never the reason itself. The trace contract allows all of these, so the other commands accept them. `contracts/EXCHANGE.md` says which deliveries `exchange` checks.

## Manifest fields relied on

The manifest has no schema. Its layout is defined by the producer's exporter (`scripts/export_trace.py`, bundle format 1). These are the only fields the checks rely on. Each must be present with the type shown, or validation fails:

| Field | Type | Used for |
|---|---|---|
| `schema_version` | string with an entry in the version table (`src/versions.py`: `0.1`, `0.2`, `0.3`) | An unknown version is an error that names it. Every event's `schema_version` must equal it. |
| `task_id` | non-empty string | Every event's `task_id` must equal it. It is also the store key of the bundle. |
| `event_count` | integer ≥ 0 | Must equal the number of lines in `events.jsonl`. |
| `events_by_type` | object of event name → integer ≥ 0 | Must equal the count of each `event` value in `events.jsonl`. |
| `artifacts` | list of `{path, sha256, status, artifact}` | The artifact map (see below). |

The store also copies `bundle_format`, `topic`, `exported_at`, `harness_commit` and `harness_dirty` when present, and the whole manifest as JSON. None of these is checked. Other keys (`sources`, `denylist`, `cross_check`) are kept only inside the stored manifest JSON.

An artifact map entry:

| Key | Meaning |
|---|---|
| `path` | The ref's path, as it appears in the events. |
| `sha256` | The ref's sha256 (of the original file, before cleaning). |
| `status` | `exported`, `missing`, `changed` or `not_text`. |
| `artifact` | `"artifacts/<sha256 of the cleaned copy>"` when `exported`, else `null`. |

## The checks

### (a) Manifest
- `manifest.json` exists, is UTF-8 and parses as a JSON object.
- The fields above are present and well-formed.

### (b) Events
- `events.jsonl` exists and is UTF-8. Lines are split on `\n` only, and one final newline is allowed.
- Every line is non-empty, parses as JSON and validates against the schema of its own `schema_version`. A line with no `schema_version`, or one not in the version table, is an error that names it.
- Every valid event's `task_id` equals the manifest's.
- Every valid event's `schema_version` equals the manifest's. A bundle is exported under one schema version, so an event of another version, even a known one that passes its own schema, is an error that names both versions. (No earlier rule covered this; it was added with schema 0.2.) It is not checked when the manifest's own `schema_version` is missing or unknown, which is already an error.
- `event_id`s are unique within the bundle.
- A hop (the `hop` value, `null` included) has at most one `brief`, one `hop_run`, one `hop_steps` (from schema 0.2) and one `hop_result`. A second valid event of one of these types for the same hop is an error that names both lines, such as `events.jsonl line 4: hop_run of hop 1 repeats line 3`. This holds in every schema version, and a `reconstructed` event is no exception. The producer's exporter requires exactly one `brief` per hop, and its `hop_close.py` writes one of each of the other three and replaces them when rerun. No other event type is limited this way.
- The line count equals `event_count`, and the per-type counts equal `events_by_type`.

### (c) Completeness
- Every `exported` entry names `artifacts/<sha256>`. The file exists, its sha256 equals its name, and it decodes as UTF-8 (the store keeps the text).
- An entry with status `missing`, `changed` or `not_text` must have `artifact: null`. It is **recorded**, not an error: it is printed as `recorded:` and stored in `refs.status`.
- An unknown status, a malformed entry, or the same (path, sha256) listed twice is an error.
- Every `*_ref` object in an event's `data`, at any depth, must appear in the map as (path, sha256). A `null` ref is skipped. A ref is a key ending in `_ref` whose value is an object with exactly `path` and `sha256`. Nested objects and lists are searched, so a ref inside a nested object is checked like a top-level one; its `field` (in the output and in `refs.field`) is the path of keys leading to it, such as `outer.items[2].inner_ref`. A top-level ref keeps its plain name, such as `brief_ref`.
- The refs today: schema 0.1, 0.2 and 0.3 have the same six, all at the top of `data`: `brief_ref` and `output_ref` (brief), `deliverable_ref` and `self_critique_ref` (hop_result), `before_ref` and `after_ref` (correction). None of them has a nested `*_ref`.
- Not refs: from schema 0.2 the `added` and `changed` entries of a step's `changes` (in `hop_steps` and `orchestrator_run`) also hold `path` and `sha256`, but they record a file's state after a step, are not exported, and are not under a `*_ref` key. They are not checked against the map. From schema 0.3 the `instruction` of a `correction` holds a `path` and a `heading`. It is not a ref either: the schema checks the form of both, but the file and the heading are not looked up.
- A file in `artifacts/` that no map entry names is a **warning**.

### (d) Ordering

These checks use file order and count only events that passed the schema.

- `task_opened` is the first event. A `task_opened` elsewhere is a late event: a **warning**. A bundle with no `task_opened` is an **error**.
- Per hop (the `hop` value, `null` included), the first `brief` comes before every `hop_run`, `hop_steps` (from schema 0.2) and `hop_result` of that hop. One that comes before the brief is also reported as a late event: a **warning**. A `hop_run`, `hop_steps` or `hop_result` whose hop has no `brief` is an **error**.
- `orchestrator_run` (from schema 0.2) is task-level: its `hop` is always `null`. Like a gate, it is ordered only by the two task-wide rules: after `task_opened` and before `archived`. It is not tied to any hop or brief.
- `archived`, if present, is the last event. Any event after it makes this an **error**.
- Nothing else is ordered. `outcome` need not be last; a `correction` may follow it. Hops may interleave, and gates and orchestrator runs may come anywhere between `task_opened` and `archived`. Within a hop, `hop_run`, `hop_steps` and `hop_result` are not ordered against each other.

Where the rules added with schema 0.2 come from (0.3 changes none of them):
- From the schema: `hop_steps` must have an integer `hop` and `orchestrator_run` a `null` one, so the first is a per-hop event and the second a task-level one. The schema states no order between events.
- From the first 0.2 bundle: each hop's one `hop_steps` follows that hop's brief, so it gets the same brief-first rule as `hop_run`. The `orchestrator_run` events sit between hops and inside them, for example between a hop's brief and its `hop_run`, so no order is set for them beyond the task-wide rules.
- Not made a rule: in that bundle `hop_steps` follows its `hop_run` directly and carries the same `ts`. The exporter sorts by `ts`, so the order of the two depends on how it breaks the tie, and one bundle does not settle it.

Late events are warnings because the bundle still holds everything; only its order is off. There is one warning per late event, and the report lists the same ones (`late_events` in `src/bundle.py` finds them for both).

An ordering error becomes a **warning** when it involves an event with `fidelity: reconstructed`. The events involved are: the hop event that has no brief; the archived event and every event after it. Every ordering warning that involves a reconstructed event ends with "(involves a reconstructed event)"; for a late event, the events involved are the misplaced `task_opened` and the first event, or the hop event and that hop's first brief.

Why reconstructed events are treated leniently: the exporter sorts by `ts`, and a reconstructed `hop_run` carries the time it was rebuilt, so it can sit after later hops' events.
