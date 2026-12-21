# harness-lab

See `README.md` for what this repo does and `pipeline/PIPELINE.md` for the feature pipeline.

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
