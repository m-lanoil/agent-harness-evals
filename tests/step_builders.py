"""Synthetic steps, step lists and tasks, all derived from the committed 0.2 fixture."""
import copy
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "contracts/fixtures/v0.2/valid/one_of_each_event.jsonl"
EVENTS = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]
BY_NAME = {event["event"]: event for event in EVENTS}

PRE = "mcp__docs_fetcher__"
F, S = PRE + "fetch_url", PRE + "get_fetch_stats"
LOG, STD = "logs/KB_STALENESS_LOG.md", "workers/WORKER_STANDARDS.md"
P1, P2, P3 = (f"https://example.org/docs/p{n}" for n in (1, 2, 3))
NO_CHANGES = {"added": [], "changed": [], "deleted": [], "generated": [], "uncredited": []}


def step(tool, target=None, result="succeeded", known=True, sidechain=False, n=None):
    made = copy.deepcopy(BY_NAME["hop_steps"]["data"]["steps"][0])
    shell = tool == "Bash"
    made.update(tool=tool, target=target, result=result, fully_known=known, sidechain=sidechain,
                unknown_reasons=[] if known else ["no_record"], reads_recorded=not shell,
                changes=copy.deepcopy(NO_CHANGES) if shell and known else None, n=n)
    if sidechain:
        made["reply"] = None
    return made


def fetch(target=P1, **options):
    return step(F, target, **options)


def read(target, **options):
    return step("Read", target, **options)


def bash(**options):
    return step("Bash", **options)


def stats(**options):
    return step(S, **options)


def step_list(steps, unseen=False):
    steps = copy.deepcopy(steps)
    for position, one in enumerate(steps, start=1):
        one["n"] = one["n"] or position
        one["tool_use_id"] = f"toolu_{one['n']}"
    partly = sum(1 for one in steps if not one["fully_known"])
    reasons = (["missing_transcript"] if unseen else []) + (["step_not_fully_known"] if partly else [])
    data = copy.deepcopy(BY_NAME["hop_steps"]["data"])
    data.update(steps=steps, step_count=len(steps), not_fully_known_count=partly,
                incomplete_reasons=reasons, complete=not reasons)
    if unseen:
        data["missing_session_ids"] = list(data["session_ids"])
    return data


def recorded(result="pass", rule="source registration", reason="Synthetic reason.", steps=()):
    return {"rule": rule, "result": result, "reason": reason, "steps": list(steps), "items": []}


def task(task_id, hops):
    """The events of one 0.2 task. hops: [{"worker", "steps", "budget", "checks", "unseen"}]."""
    made = [copy.deepcopy(BY_NAME["task_opened"])]
    for number, hop in enumerate(hops, start=1):
        brief, run, listed, result = (copy.deepcopy(BY_NAME[name]) for name in
                                      ("brief", "hop_run", "hop_steps", "hop_result"))
        brief["data"].update(worker=hop.get("worker", "developer"), fetch_budget=hop.get("budget", 5))
        listed["data"] = step_list(hop["steps"], hop.get("unseen", False))
        result["data"]["checks"] = hop.get("checks", [recorded()])
        for event in (brief, run, listed, result):
            event["hop"] = number
            made.append(event)
    made.append(copy.deepcopy(BY_NAME["archived"]))
    for number, event in enumerate(made, start=1):
        event["task_id"], event["event_id"] = task_id, f"{task_id}-{number}"
    return made
