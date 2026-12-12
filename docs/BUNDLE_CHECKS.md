# Bundle checks

`python -m harness_lab validate <bundle>...` checks export bundles and writes nothing. `ingest` and `rebuild` run the same checks first and refuse a bundle with errors. The code is `src/harness_lab/bundle.py`.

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
| 1 | At least one check failed (or, for `ingest`/`rebuild`, a bundle was refused). |
| 2 | Bad invocation: unknown command, missing argument, a bundle path that is not a directory, a `--db` file that is not a harness-lab store, or a `rebuild` directory with no bundle. |

## Output

One line per finding, prefixed with the bundle's folder name:

```
<bundle>: error: <text>
<bundle>: warning: <text>
<bundle>: recorded: <field> of event_id <id> is <status> (<path>)
<bundle>: <n> error(s), <n> warning(s), <n> recorded ref(s)
```

Schema failures name the line, the field path and the failed keyword, never the value.

## Manifest fields relied on

The manifest has no schema. Its layout is defined by the producer's exporter (`scripts/export_trace.py`, bundle format 1). These are the only fields the checks rely on. Each must be present with the type shown, or validation fails:

| Field | Type | Used for |
|---|---|---|
| `schema_version` | string with an entry in the version table (`src/harness_lab/versions.py`) | An unknown version is an error that names it. |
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
- `event_id`s are unique within the bundle.
- The line count equals `event_count`, and the per-type counts equal `events_by_type`.

### (c) Completeness
- Every `exported` entry names `artifacts/<sha256>`. The file exists, its sha256 equals its name, and it decodes as UTF-8 (the store keeps the text).
- An entry with status `missing`, `changed` or `not_text` must have `artifact: null`. It is **recorded**, not an error: it is printed as `recorded:` and stored in `refs.status`.
- An unknown status, a malformed entry, or the same (path, sha256) listed twice is an error.
- Every `*_ref` object in an event's `data` (a `null` ref is skipped) must appear in the map as (path, sha256).
- A file in `artifacts/` that no map entry names is a **warning**.

### (d) Ordering

These checks use file order and count only events that passed the schema.

- `task_opened` is the first event. Every `task_opened` elsewhere is a problem, and so is a bundle with no `task_opened`.
- Per hop (the `hop` value, `null` included), the first `brief` comes before every `hop_run` and `hop_result` of that hop. A `hop_run` or `hop_result` whose hop has no `brief` is a problem.
- `archived`, if present, is the last event.
- Nothing else is ordered. `outcome` need not be last; a `correction` may follow it. Hops may interleave, and gates may come anywhere.

An ordering problem that involves an event with `fidelity: reconstructed` is a **warning**. Otherwise it is an **error**. The events involved are: the misplaced event and the first event (task_opened); the hop event and that hop's first brief; the archived event and every event after it.

Why this is lenient: the exporter sorts by `ts`, and a reconstructed `hop_run` carries the time it was rebuilt, so it can sit after later hops' events.
