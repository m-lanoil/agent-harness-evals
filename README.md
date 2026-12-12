# harness-lab

Reads the trace export bundles of the agent harness, checks them, and loads them into an SQLite store for harness evals and, later, memory and context work.

- `contracts/`: a pinned, byte-identical copy of the trace contract (schema v0.1 and its fixtures). Do not edit it here; a new contract version arrives as a new schema file plus one entry in `harness_lab/versions.py`.
- `harness_lab/`: the package. `bundle.py` holds the checks, `store.py` all database access, `cli.py` the commands.
- `docs/BUNDLE_CHECKS.md`: what `validate` checks and which manifest fields it relies on.
- `docs/STORE_SCHEMA.md`: the store's tables and example queries.

## Commands

From the repo root:

```
uv sync
uv run python -m harness_lab validate <bundle>...
uv run python -m harness_lab ingest <bundle>... [--db data/harness_lab.sqlite]
uv run python -m harness_lab rebuild <bundles_dir> [--db data/harness_lab.sqlite]
uv run python -m pytest
```

Exit codes: 0 clean or warnings only, 1 check failures, 2 bad invocation.

Tests against real bundles run only when `HARNESS_LAB_BUNDLES_DIR` names the directory holding them:

```
HARNESS_LAB_BUNDLES_DIR=<export dir> uv run python -m pytest tests/test_real_bundles.py
```
