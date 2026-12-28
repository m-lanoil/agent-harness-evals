# harness-evals

Reads the trace export bundles of the agent harness, checks them, and loads them into an SQLite store for harness evals.

- `contracts/`: the main copy of the trace contract (since 2026-12-12), schema v0.1 (`trace.v0.1.schema.json`, fixtures in `contracts/fixtures/valid/` and `contracts/fixtures/invalid/`) and v0.2 (`trace.v0.2.schema.json`, fixtures in `contracts/fixtures/v0.2/valid/` and `contracts/fixtures/v0.2/invalid/`). A new version is made here first, as a new schema file plus one entry in `src/versions.py`, and then copied into the producer repo's pinned `contracts/`.
- `src/`: the code, as plain modules (no package). `bundle.py` holds the checks, `store.py` all database access, `rule_checks.py` the harness rules checked per hop, `report.py` the eval report, `cli.py` the commands.
- `docs/BUNDLE_CHECKS.md`: what `validate` checks and which manifest fields it relies on.
- `docs/STORE_SCHEMA.md`: the store's tables and example queries.
- `docs/QUERYING.md`: how a script or a Claude session queries the store, with the SQL behind every report figure.
- `pipeline/`: a five-phase workflow (research, planning, coding, validation, publicizing) for new features; start at `pipeline/PIPELINE.md`. `scripts/check_pipeline_run.py` checks a run directory against it.

## Commands

From the repo root:

```
uv sync
uv run python src/cli.py validate <bundle>...
uv run python src/cli.py ingest <bundle>... [--db data/harness_evals.sqlite]
uv run python src/cli.py rebuild <bundles_dir> [--db data/harness_evals.sqlite]
uv run python src/cli.py report [--db data/harness_evals.sqlite] [--task <task_id>] [--out <file>]
uv run python -m pytest
```

Exit codes: 0 clean or warnings only, 1 check failures, 2 bad invocation (for `report`, also a missing store or an unknown task).

`report` writes Markdown totals per task and per worker: cost, tokens, turns, tool and MCP calls, duration, peak context, gates by decision, corrections and outcomes. It also lists each task's late events, and shows whether each hop followed five harness rules, per hop, per rule and per worker. A missed rule does not by itself mean the worker was wrong. Each figure is printed next to the `event_id`s it came from. It goes to stdout, or to `--out`.

Tests against real bundles run only when `HARNESS_EVALS_BUNDLES_DIR` names the directory holding them:

```
HARNESS_EVALS_BUNDLES_DIR=<export dir> uv run python -m pytest tests/test_real_bundles.py
```
