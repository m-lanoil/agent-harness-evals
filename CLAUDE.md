# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# agent-harness-evals

Reads the trace export bundles of an agent harness, checks them against the trace contract, and loads them into an SQLite store for harness evals. See `README.md` for an overview and `pipeline/PIPELINE.md` for the feature pipeline.

## Commands

Use `uv` only. Do not use bare `pip` or create a venv by hand. Run commands from the repo root:

```
uv sync
uv run python src/cli.py validate <bundle>...
uv run python src/cli.py ingest <bundle>... [--db data/harness_evals.sqlite]
uv run python src/cli.py rebuild <bundles_dir> [--db data/harness_evals.sqlite]
uv run python src/cli.py report [--db ...] [--task <task_id>] [--out <file>]
uv run python src/cli.py exchange [--dir <exchange>] [--db data/harness_evals.sqlite]

uv run python -m pytest                                   # all tests
uv run python -m pytest tests/test_store.py               # one file
uv run python -m pytest tests/test_store.py::<test_name>  # one test
HARNESS_EVALS_BUNDLES_DIR=<export dir> uv run python -m pytest tests/test_real_bundles.py
```

Exit codes: 0 means clean or warnings only, 1 means a check failed or a bundle was refused, 2 means a bad invocation. Without `--dir`, `exchange` uses the environment variable `HARNESS_EXCHANGE_DIR`; there is no default. The tests against real bundles are skipped unless `HARNESS_EVALS_BUNDLES_DIR` is set; those that compare totals also need `data/known_totals.json` (local, gitignored).

## Architecture

- **Plain modules, no package.** `src/*.py` modules import each other by bare name (`import store`). Pytest puts `src/` on the path through `pyproject.toml` (`pythonpath = ["src"]`). Commands always go through `src/cli.py`.
- **The flow:** bundle directory (`manifest.json`, `events.jsonl`, `artifacts/` named by sha256) → `bundle.py` checks it → `store.py` inserts it → `report.py` queries it. `ingest` and `rebuild` run the same checks as `validate`, and they refuse a bundle that has errors. Late events (an event exported before the one it should follow) are warnings, not errors; `late_events` in `bundle.py` finds them for both `validate` and the report.
- **The exchange:** `exchange` is the whole round with the harness: `exchange.py` finds the highest numbered delivery of each task → `bundle.py` checks it → `store.py`, rebuilt → `results.py` computes the results and checks them against their schema → `exchange.py` writes `results/eval_results.json`. It writes nothing else in the exchange folder. A refused highest delivery is listed with its reason and never replaced by an older one. `results.py` is pure and takes the figures that the report also shows from the functions of `report.py`, so the two cannot disagree. The report does not show the orchestrator sessions, `subagent_turns` and `step_list` summaries that the results hold. `check_delivery` in `cli.py` refuses a delivery with values the results cannot copy (`not_finite` and `step_list_faults` in `results.py`); the other commands accept it. The rules both sides follow are in `contracts/EXCHANGE.md`.
- **`store.py` holds all database access.** Switching database engines should only change this file. The store is derived data: `data/` is gitignored and can always be rebuilt from bundles. Ingesting the same bundle again changes nothing. A bundle whose manifest differs from the one already stored raises `StoreConflict`; the fix is `rebuild`.
- **Schema versions.** `src/versions.py` maps each `schema_version` to its schema file in `contracts/`. This table is the only place that dispatches on the version. To add a version, add a schema file to `contracts/` and one entry in `SCHEMA_FILES`. Then copy the schema into the producer repo's pinned `contracts/`. This repo holds the main copy of the contract.
- **The results format** has its own version and its own table, `RESULTS_SCHEMA_FILES` in `src/versions.py`. To change it, change `results.py`, the schema `contracts/results.v0.1.schema.json`, its fixtures in `contracts/fixtures/results/v0.1/` and `contracts/EXCHANGE.md` together. Version 0.1 is frozen: the harness has read it since 2026-12-29, so a change needs a new version: a schema file, a table entry and `RESULTS_VERSION`. The harness takes its copy of the schema from here, as with the trace contract.
- **Version-specific fields are never merged.** Schema 0.1 has `claims_fixed`. From schema 0.2 there are `unsupported_claims_fixed`, `deliverable_faults_fixed` and `process_errors_fixed` instead; from 0.3 only corrections carry them, not outcomes. The store and the report keep, total and show each field separately, and never convert one into another. Schema 0.3 adds `instruction`, `instruction_fault` and `context_verdict` to a correction. The results give null for them on an older correction, and nothing is filled in afterwards. For all of these, code looks at which fields the event carries, not at its version.
- **Rule checks.** `src/rule_checks.py` decides from one hop's brief, step list and recorded checks whether it followed five harness rules. It is pure: `report.py` calls it when the report is made, and no result is stored. A result is pass, miss, unknown or not applicable. When the trace cannot settle a rule, the result is unknown, never a miss. The definitions are in `docs/QUERYING.md`; change them together with the code. `results.py` puts the same results in the results file.
- **Report conventions.** A null means unknown, not zero. Totals add only the known values and say how many values they cover. Each figure is printed next to the `event_id`s it came from.
- **Fixtures and tests.** v0.1 fixtures live in `contracts/fixtures/{valid,invalid}/`, v0.2 fixtures in `contracts/fixtures/v0.2/{valid,invalid}/` and v0.3 fixtures in `contracts/fixtures/v0.3/{valid,invalid}/`. The invalid v0.3 fixtures cover only the rules that are new or changed since 0.2. Results fixtures live in `contracts/fixtures/results/v0.1/{valid,invalid}/`, one JSON file each. Invalid fixtures are named after the rule they break. `tests/conftest.py` builds synthetic bundles from `one_of_each_event.jsonl` for each version. Never put text from real bundles into tests or fixtures.
- **Docs to keep in sync with code:** `docs/BUNDLE_CHECKS.md` (what `validate` checks), `docs/STORE_SCHEMA.md` (the tables) and `docs/QUERYING.md` (the SQL behind every report figure, and the rule check definitions).

## Conventions

`pipeline/TASTE.md` holds the user's standing preferences. Read it before making changes. The key points:
- Prefer stdlib and the dependencies already installed. Justify any new dependency.
- Use `lowercase_snake_case` names.
- Keep agent artifacts out of code and comments: no kb references, grounding notes or orchestration metadata.
- The repo may be shown publicly. Committed files must not contain personal paths, client details or names of private tooling.

## Before running a pipeline phase

Run each phase in its own fresh session. When the user wants to start or continue a run, check which phase is next with `python3 scripts/check_pipeline_run.py pipeline/runs/<task_slug>`, then give them the commands below with the slug filled in.

**Phase 3 (coding) needs a session started with this command:**

```
claude --disallowedTools "Read(pipeline/runs/**/holdback/**)"
```

Then, in that session:

```
Read pipeline/phases/03_coding.md and execute it. Run slug: <task_slug>.
```

If asked to run phase 3, first ask the user whether this session was started with that command. If it was not, or they are not sure, do not start coding: tell them to exit and start a new session with it. The flag cannot be added to a running session.

The flag blocks only the Read tool. During phase 3, do not open or search anything under `holdback/` with shell commands either.

Start every other phase with plain `claude`. Phase 4 must be able to read `holdback/`, and phase 5 needs the user's own `Human Verdict: APPROVED` in `validation_report.md`.
