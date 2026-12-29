# The exchange folder

The agent harness and harness-evals exchange files through one plain folder on the same machine, outside both repos and not in git. The harness delivers trace bundles, and harness-evals writes eval results back.

```
<exchange>/
├── traces/
│   └── <task_id>/
│       ├── 1/                  a trace bundle: manifest.json, events.jsonl, artifacts/
│       └── 2/                  a corrected one
└── results/
    └── eval_results.json       the results of every task
```

Each side is told where the folder is by a setting. In harness-evals that is `--dir`, or else the environment variable `HARNESS_EXCHANGE_DIR`. The path is never written into code or docs.

## Who writes where

- The harness writes only under `traces/`.
- harness-evals writes only under `results/`. It never creates, changes or removes anything under `traces/`.

## Deliveries

**Making one.** Write the whole bundle to a folder with a hidden name (one that starts with `.`) inside `traces/<task_id>/`. Then rename that folder to the task's next number. This way nobody reads a half-written bundle.

**What counts.** A delivery is a folder directly under `traces/<task_id>/` whose name is a whole number from 1, in plain digits with no leading zero.
- `<task_id>` must be the `task_id` in the bundle's manifest.
- Numbers are compared as numbers, so 10 is above 9. Gaps are fine.
- Hidden names are skipped silently, in `traces/` and in a task's folder. Any other name that is not a delivery is skipped and printed.
- A task folder with no delivery is printed and is not in the results.
- A task folder that cannot be read, such as one without permission, is printed too and is not in the results, because its delivery number is unknown. The other tasks go on, and the command exits with 1.

**The highest number counts.** Older deliveries stay as history and are not read. A delivery never changes once it has its number; a corrected bundle is a new number.

**A refused delivery.** The highest delivery is refused if it fails the bundle checks (`docs/BUNDLE_CHECKS.md`), if its manifest names another task, if a cost or context percentage in it is NaN or Infinity, which JSON does not allow, if a step list in it cannot be copied (below), or if it repeats an `event_id` of another task with different content. A numbered folder without a manifest is refused too. The task is then listed as refused, with the reason, and gets no figures. **An older delivery is never used in its place.**

A step list cannot be copied in two cases. The trace contract allows both, so only `exchange` refuses them:
- A reason in `incomplete_reasons` or `unknown_reasons` is not a short code, which is one or more of `a-z`, `0-9` and `_`, and nothing else. This keeps typed text out of the results. The refusal names the line, the field and the event, not the reason.
- `not_fully_known_count` is not the number of steps with `fully_known` false.

## Results

`results/eval_results.json` holds the results of all tasks and is replaced as a whole each time, so results of old and new rule checks never mix. It is written under a hidden temporary name in `results/` and then renamed. Ignore hidden files there.

`coverage` lists every task that has a delivery: the delivery used, the sha256 of its `manifest.json`, and whether it was evaluated or refused. `tasks` holds only the evaluated ones.

The results are facts. They hold no thresholds and no advice: the harness decides what they mean. They also leave out the free text typed into the trace, such as gate notes, what was wrong, the `cause` of a correction or the text fields of an `outcome`. The harness has that text and can join it by `task_id` and `event_id`. There are two exceptions. The `path` and `heading` of a correction's `instruction` are references to a rule file, and the harness matches corrections on them. The reason codes in a `step_list` are short codes that the harness's scripts write, not typed text.

### How to read them

- **Null is unknown, never zero.**
- **A total** is `{"value", "known", "null", "event_ids"}`. `value` adds the known values and is null when none is known. `known` and `null` count the events with and without a value, and `event_ids` lists all of them. 0 known and 0 null means that no event carries the figure, as with the orchestrator cost of a schema 0.1 task. Values are not rounded.
- **Fix counts** depend on the trace schema version. `claims_fixed` is schema 0.1; the other three are from 0.2. Never add them together or convert one into another.
- **`corrections`** has one entry per correction, in the order of the bundle: `event_id`, `time`, `instruction`, `instruction_fault` and `context_verdict`. The last three are as recorded in the trace; `contracts/trace.v0.3.schema.json` defines their values. Corrections are not matched, counted or ranked here.
- **A null in a correction** has a meaning per field. For a trace of schema 0.1 or 0.2 all three are null, because those versions do not record them; the task's `schema_version` tells. From 0.3, a null `instruction_fault` means not known, and a null `context_verdict` means not assessed. `instruction` is null when `instruction_fault` is null or `none`; `none` means that someone looked and no instruction was behind the fault.
- **The time of a correction** is when it was recorded, not when the fault was made.
- **Times** are UTC with six decimals, such as `2026-01-02T03:04:05.000000Z`. In this one form, text order is time order, so hops can be sorted across tasks. Leave out hops whose `time` is null.
- **The time and commit of a hop** are those of its `brief`: when the worker was sent out, and the harness commit whose rules were then in force. If `harness_dirty` is true, there were uncommitted changes, and the commit alone does not name those rules.
- **The time of an orchestrator session** is when it ended.
- **`date`** is the date written in the task's last `outcome`, not taken from a UTC time, which can fall on the next day.
- **A rule's `result`** is `pass`, `miss`, `unknown` or `not_applicable`. Unknown means that the trace cannot settle it, and is never a miss. The definitions are in `docs/QUERYING.md`. `steps` are step numbers in the hop's `hop_steps` event.
- **`rules` is null** for a hop without a brief or without a number, which is not checked.
- **`subagent_turns`** of a hop is that of its `hop_run`, and of an orchestrator session that of its `orchestrator_run`. Null means not known, or a hop without a `hop_run`. 0 is a recorded count.
- **`step_list`** says how much of a hop's `hop_steps`, or of the step list of an orchestrator session, is not fully known. It is null if there is no list, as for every trace of schema 0.1. `complete`, `incomplete_reasons`, `step_count` and `not_fully_known_count` are as recorded.
- **An incomplete list can have a `not_fully_known_count` of 0.** Steps may be missing from the list, for example because a transcript is missing, and missing steps are not counted. Read `complete` as well as the counts.
- **`unknown_reasons`** gives, for each reason code, the number of steps that carry it, and is empty exactly when `not_fully_known_count` is 0. One step can carry several reasons, so the numbers can add up to more than `not_fully_known_count`. The codes are not a fixed list.
- **`harness_evals_commit`** says which version of the checks made the file, with the same caution about `harness_evals_dirty`.

## The two formats

Each has its own version, and the main copy of both is in harness-evals. The harness keeps a copy.

| Format | Written by | Version field | Schema |
|---|---|---|---|
| Trace contract | the harness | `schema_version`, 0.1, 0.2 or 0.3 | `contracts/trace.v0.1.schema.json`, `contracts/trace.v0.2.schema.json`, `contracts/trace.v0.3.schema.json` |
| Results | harness-evals | `results_version`, 0.1 | `contracts/results.v0.1.schema.json` |

**Results 0.1 is a draft.** It may change without a new version until the harness first reads it. After that, a change needs a new version.
