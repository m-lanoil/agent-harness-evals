# agent-harness-evals

Evals for an AI agent harness, computed from traces of real work.

[claude-agents-harness](https://github.com/m-lanoil/claude-agents-harness) is a Claude Code harness in which an orchestrator routes tasks to specialised worker agents. Each finished task can be exported as a trace bundle: what was asked, what each worker did step by step, what it cost, what the owner approved, and what had to be corrected. This repo checks those bundles, loads them into SQLite and reports what they show. The aim is to change the harness based on evidence.

```mermaid
flowchart LR
    H[Agent harness] -->|exports| B[Trace bundle]
    B --> V[validate: contract and bundle checks]
    V --> S[(SQLite store)]
    S --> R[Eval report]
    R -->|which rule or worker to look at| H
    S --> J[Results file, JSON]
    J -->|read by scripts| H
```

The results fill the harness's track record. At each task start the harness also reads them to name rules and instructions that need a review; a person decides on every change.

## What the report answers

- **Cost and effort**, per task and per worker: cost, tokens, turns, tool and MCP calls, duration, peak context.
- **Human involvement**: approvals, revisions and rejections, corrections, and outcomes.
- **Rule-following**: whether each hop (one worker run within a task) followed five harness rules, such as staying within its fetch budget. Two of the five were dropped by the harness on 2026-12-29 and are checked only for earlier hops. These are scripted checks; no model does the grading.

Three choices keep the figures honest:

- **Unknown is not zero, and not a miss.** Totals say how many values they cover. A rule that the trace cannot settle is reported as unknown.
- **Every figure can be traced.** It is printed next to the `event_id`s it came from.
- **A miss does not by itself blame the worker.** The rule may be the thing to change, and the report says so.

## Limits

- The traces come from one person's use of one harness, so the results say nothing general about models or agents.
- A trace shows only what was recorded. It does not hold what a shell command read, or a fault that nobody caught.
- Real bundles are private and no sample bundle is included. The tests build synthetic ones.

## Commands

Needs [uv](https://docs.astral.sh/uv/). From the repo root:

```
uv sync
uv run python -m pytest
uv run python src/cli.py validate <bundle>...
uv run python src/cli.py ingest <bundle>... [--db data/harness_evals.sqlite]
uv run python src/cli.py rebuild <bundles_dir> [--db data/harness_evals.sqlite]
uv run python src/cli.py report [--db data/harness_evals.sqlite] [--task <task_id>] [--out <file>]
uv run python src/cli.py exchange [--dir <exchange>] [--db data/harness_evals.sqlite]
```

Exit codes: 0 clean or warnings only, 1 check failures, 2 bad invocation (for `report`, also a missing store or an unknown task; for `exchange`, also no exchange folder or no delivery in it).

`report` writes Markdown to stdout, or to `--out`.

`exchange` works on a folder shared with the harness, given by `--dir` or by the environment variable `HARNESS_EXCHANGE_DIR`. It checks the newest delivery of every task under `traces/`, replaces the store with those bundles as `rebuild` does, and writes the figures and rule results to `results/eval_results.json`. That file also holds what the report leaves out: the orchestrator sessions, the subagent turns, and how much of each step list is not fully known. A refused task is listed there with the reason, and the exit code is then 1. `contracts/EXCHANGE.md` has the rules of the folder.

Tests against real bundles run only when `HARNESS_EVALS_BUNDLES_DIR` names the directory holding them. Those that compare totals also need `data/known_totals.json`, which is local:

```
HARNESS_EVALS_BUNDLES_DIR=<export dir> uv run python -m pytest tests/test_real_bundles.py
```

## Repo map

- `contracts/`: the trace contract as JSON Schema, versions 0.1, 0.2 and 0.3, with valid and invalid fixtures. `results.v0.1.schema.json` is the format of the results file, with its fixtures in `fixtures/results/`, and `EXCHANGE.md` the rules of the exchange folder. This is the main copy; the harness pins a copy of each version.
- `src/`: plain modules, no package. `bundle.py` holds the checks, `store.py` all database access, `rule_checks.py` the harness rules checked per hop, `report.py` the eval report, `results.py` the figures of the results file, `exchange.py` the exchange folder, `versions.py` the schema versions, `cli.py` the commands.
- `docs/BUNDLE_CHECKS.md`: what `validate` checks and which manifest fields it relies on.
- `docs/STORE_SCHEMA.md`: the store's tables and example queries.
- `docs/QUERYING.md`: how to query the store, the SQL behind the report's figures, and the rule definitions.
- `pipeline/`: the five-phase workflow (research, planning, coding, validation, publicizing) used to build features here; start at `pipeline/PIPELINE.md`. `scripts/check_pipeline_run.py` checks a run against it.

## Credits

The five-phase pipeline was contributed to the harness by Bao Nguyen ([@BaoTNguyen](https://github.com/BaoTNguyen)).

## Licence

MIT, see [LICENSE](LICENSE).

## Author

Built by Magnus Lanoil · [Personal Website](https://m-lanoil.github.io/)
