"""Synthetic events for the exchange tests, all derived from the committed fixtures."""
import copy

from conftest import fixture_events

BASE = {v: {e["event"]: e for e in fixture_events(v)} for v in ("0.1", "0.2", "0.3")}


def ev(name, version="0.2", hop="same", head=None, **data):
    made = copy.deepcopy(BASE[version][name])
    if hop != "same":
        made["hop"] = hop
    made.update(head or {})
    unknown = set(data) - set(made["data"])
    assert not unknown, unknown
    made["data"].update(data)
    return made


def number(task_id, events):
    for n, event in enumerate(events, start=1):
        event["task_id"], event["event_id"] = task_id, f"{task_id}-{n}"
    return events


def opened(version="0.2"):
    return ev("task_opened", version)


def hop(n, version="0.2", worker="developer", cost=0.75):
    names = ["hop_result"] if version == "0.1" else ["hop_steps", "hop_result"]
    return [ev("brief", version, hop=n, worker=worker), ev("hop_run", version, hop=n, cost_usd=cost),
            *[ev(name, version, hop=n) for name in names]]


def sound(task_id, version="0.2"):
    return number(task_id, fixture_events(version))


def of(events, name):
    return [e["event_id"] for e in events if e["event"] == name]
