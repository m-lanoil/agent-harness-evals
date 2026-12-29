"""Whether one hop followed five harness rules, decided from its recorded steps.

The definitions are in docs/QUERYING.md. A result is "pass", "miss", "unknown" or
"not_applicable". Unknown means the trace cannot settle the answer; it is never a miss.
Refused steps did not run and are ignored. Subagent steps count with the hop's own.
A rule the harness has dropped is not applicable to a hop briefed since then.
"""
from datetime import datetime

RULES = (
    ("staleness_log", "Staleness log consulted"),
    ("fetch_checkpoint", "Fetch checkpoint"),
    ("fetch_budget", "Fetch budget"),
    ("source_registration", "Source registration"),
    ("standards_read", "Standards read"),
)
# When the harness dropped a rule. Hops briefed earlier are still checked against it.
DROPPED = {
    "staleness_log": "2026-12-29T20:20:18Z",
    "fetch_checkpoint": "2026-12-29T20:29:57Z",
}
PASS = "pass"
MISS = "miss"
UNKNOWN = "unknown"
NOT_APPLICABLE = "not_applicable"
RESULTS = (PASS, MISS, UNKNOWN, NOT_APPLICABLE)

STALENESS_LOG = "KB_STALENESS_LOG.md"
STANDARDS = "WORKER_STANDARDS.md"
# The repo folder that holds each file; a search over it may read the file.
FOLDERS = {STALENESS_LOG: "logs", STANDARDS: "workers"}
REPO_ROOT = "."
CRAWL_TOOL = "mcp__docs_fetcher__crawl_docs"
FETCH_TOOLS = (
    "mcp__docs_fetcher__fetch_url",
    "mcp__docs_fetcher__fetch_docs",
    "mcp__docs_fetcher__search_docs",
    CRAWL_TOOL,
    "WebFetch",
)
STATS_TOOL = "mcp__docs_fetcher__get_fetch_stats"
SEARCH_TOOL = "Grep"
READ_TOOLS = ("Read", SEARCH_TOOL)
CHECKPOINT_EVERY = 3
RECORDED_RULE = "source registration"
RECORDED_RESULTS = {"pass": PASS, "fail": MISS, "unknown": UNKNOWN, "not_applicable": NOT_APPLICABLE}
# The one incomplete reason that leaves every step in the list; any other may hide steps.
PARTLY_KNOWN = "step_not_fully_known"
REDACTED = "<redacted-"


def outcome(result, reason, steps=()):
    return {"result": result, "reason": reason, "steps": [step["n"] for step in steps]}


def names(step, file_name):
    """Whether the last path segment of the step's target is file_name."""
    return step["target"] is not None and step["target"].split("/")[-1] == file_name


def searches_folder_of(step, file_name):
    """Whether the step searched the repo root or the folder that holds file_name."""
    if step["tool"] != SEARCH_TOOL or step["result"] not in ("succeeded", "unknown"):
        return False
    if step["target"] is None:
        return True
    return step["target"].rstrip("/").removeprefix("./") in (REPO_ROOT, FOLDERS[file_name])


def may_have_read(steps, file_name):
    """The steps that could have read file_name without the trace showing it."""
    return [step for step in steps
            if not step["reads_recorded"] or (step["result"] == "unknown" and names(step, file_name))
            or searches_folder_of(step, file_name)]


def by_subagents(fetches):
    """A note for a reason: how many of the fetch calls subagents made, "" if none."""
    count = sum(1 for step in fetches if step["sidechain"])
    return f" ({count} of the {len(fetches)} fetch calls by subagents)" if count else ""


def check_staleness_log(ran, fetches, unseen):
    if unseen:
        return outcome(UNKNOWN, "Steps may be missing from the list.")
    first = fetches[0]
    before = [step for step in ran if step["n"] < first["n"]]
    note = by_subagents(fetches)
    readers = [step for step in before if step["result"] == "succeeded" and names(step, STALENESS_LOG)]
    if readers:
        return outcome(PASS, f"{STALENESS_LOG} was consulted before the first fetch call, "
                             f"step {first['n']}{note}.", readers)
    possible = may_have_read(before, STALENESS_LOG)
    if possible:
        return outcome(UNKNOWN, f"No step is seen to consult {STALENESS_LOG} before the first fetch call, "
                                f"step {first['n']}, but {len(possible)} earlier step(s) could have "
                                f"read it{note}.", possible)
    return outcome(MISS, f"No step consulted {STALENESS_LOG} before the first fetch call, "
                         f"step {first['n']}{note}.", [first])


def check_fetch_checkpoint(ran, fetches, unseen):
    if unseen:
        return outcome(UNKNOWN, "Steps may be missing from the list.")
    calls = [step for step in ran if step["tool"] in FETCH_TOOLS or step["tool"] == STATS_TOOL]
    partly = [step for step in calls if not step["fully_known"]]
    if partly:
        return outcome(UNKNOWN, f"{len(partly)} fetch or get_fetch_stats step(s) are not fully known.", partly)
    stretches = [[]]
    for step in calls:
        if step["tool"] == STATS_TOOL:
            stretches.append([])
        else:
            stretches[-1].append(step)
    longest = max(len(stretch) for stretch in stretches)
    note = by_subagents(fetches)
    text = (f"The longest run of fetch calls without get_fetch_stats is {longest}; "
            f"the rule allows {CHECKPOINT_EVERY}{note}.")
    too_long = [step for stretch in stretches if len(stretch) > CHECKPOINT_EVERY for step in stretch]
    if too_long:
        return outcome(MISS, text, too_long)
    return outcome(PASS, text, calls)


def check_fetch_budget(fetch_budget, fetches, unseen):
    if fetch_budget is None:
        return outcome(UNKNOWN, "The brief records no fetch budget.")
    partly = [step for step in fetches if not step["fully_known"]]
    if partly:
        return outcome(UNKNOWN, f"{len(partly)} fetch step(s) are not fully known.", partly)
    succeeded = [step for step in fetches if step["result"] == "succeeded"]
    targets = [step["target"] for step in succeeded if step["target"] is not None]
    pages = set(targets)
    note = by_subagents(fetches)
    counted = f"{len(pages)} distinct page(s) known to be fetched against a budget of {fetch_budget}{note}"
    if len(pages) > fetch_budget:
        return outcome(MISS, f"{counted}.", succeeded)

    doubts, doubtful = [], []

    def doubt(text, steps):
        if steps:
            doubts.append(text)
            doubtful.extend(step for step in steps if step not in doubtful)

    if unseen:
        doubts.append("steps may be missing from the list")
    doubt("a crawl names only its start page", [s for s in succeeded if s["tool"] == CRAWL_TOOL])
    doubt("a successful fetch call names no page", [s for s in succeeded if s["target"] is None])
    doubt("calls that share a redacted target may be different pages",
          [s for s in succeeded if s["target"] is not None and REDACTED in s["target"]
           and targets.count(s["target"]) > 1])
    doubt("a fetch call with an unknown result may have added a page",
          [s for s in fetches if s["result"] == "unknown" and s["target"] not in pages])
    if doubts:
        return outcome(UNKNOWN, f"{counted}, but the number is not certain: {'; '.join(doubts)}.",
                       sorted(doubtful, key=lambda step: step["n"]))
    return outcome(PASS, f"{counted}.", succeeded)


def check_source_registration(recorded_checks):
    if recorded_checks is None:
        return outcome(UNKNOWN, "The hop has no hop_result event.")
    found = [check for check in recorded_checks if check["rule"] == RECORDED_RULE]
    if len(found) != 1:
        return outcome(UNKNOWN, f"hop_result records {len(found)} \"{RECORDED_RULE}\" checks, not one.")
    check = found[0]
    return {"result": RECORDED_RESULTS[check["result"]], "reason": check["reason"],
            "steps": list(check["steps"])}


def check_standards_read(ran, unseen):
    readers = [step for step in ran if step["tool"] in READ_TOOLS and step["result"] == "succeeded"
               and names(step, STANDARDS)]
    if readers:
        return outcome(PASS, f"{STANDARDS} was read.", readers)
    possible = may_have_read(ran, STANDARDS)
    if unseen:
        return outcome(UNKNOWN, f"No step is seen to read {STANDARDS}, but steps may be missing "
                                f"from the list.", possible)
    if possible:
        return outcome(UNKNOWN, f"No step is seen to read {STANDARDS}, but {len(possible)} step(s) "
                                f"could have read it.", possible)
    return outcome(MISS, f"No step read {STANDARDS}.")


def without_dropped(results, brief_time):
    """results, with each rule that was dropped by brief_time as not applicable."""
    briefed = datetime.fromisoformat(brief_time)
    return {key: outcome(NOT_APPLICABLE, f"The harness dropped this rule on {DROPPED[key][:10]}.")
            if key in DROPPED and briefed >= datetime.fromisoformat(DROPPED[key]) else result
            for key, result in results.items()}


def check_hop(fetch_budget, step_list, recorded_checks, brief_time):
    """The results of check_steps, except for the rules dropped by brief_time, the ts of the
    hop's brief."""
    return without_dropped(check_steps(fetch_budget, step_list, recorded_checks), brief_time)


def check_steps(fetch_budget, step_list, recorded_checks):
    """{rule key: {"result", "reason", "steps"}} for one hop, in the order of RULES.

    fetch_budget is the brief's, or None. step_list is the hop_steps data, or None if the hop
    has no such event. recorded_checks is the checks list of hop_result, or None. steps holds
    the n of the steps that decided the result."""
    if step_list is None:
        results = {key: outcome(UNKNOWN, "The hop has no hop_steps event.") for key, _ in RULES}
        results["source_registration"] = check_source_registration(recorded_checks)
        return results

    ran = sorted((step for step in step_list["steps"] if step["result"] != "refused"),
                 key=lambda step: step["n"])
    unseen = any(reason != PARTLY_KNOWN for reason in step_list["incomplete_reasons"])
    fetches = [step for step in ran if step["tool"] in FETCH_TOOLS]
    unsettled = [step for step in fetches if step["result"] == "unknown"]
    if any(step["result"] == "succeeded" for step in fetches):
        staleness_log = check_staleness_log(ran, fetches, unseen)
        fetch_checkpoint = check_fetch_checkpoint(ran, fetches, unseen)
        fetch_budget_result = check_fetch_budget(fetch_budget, fetches, unseen)
    else:
        if unsettled or unseen:
            why = "steps may be missing from the list" if unseen else "a fetch call has an unknown result"
            shared = outcome(UNKNOWN, f"No fetch call is known to have succeeded, but {why}"
                                      f"{by_subagents(fetches)}.", unsettled)
        else:
            shared = outcome(NOT_APPLICABLE, "The hop fetched no page.")
        staleness_log, fetch_checkpoint, fetch_budget_result = (
            {**shared, "steps": list(shared["steps"])} for _ in range(3))
    return {
        "staleness_log": staleness_log,
        "fetch_checkpoint": fetch_checkpoint,
        "fetch_budget": fetch_budget_result,
        "source_registration": check_source_registration(recorded_checks),
        "standards_read": check_standards_read(ran, unseen),
    }
