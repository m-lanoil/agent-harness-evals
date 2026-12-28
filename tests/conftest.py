"""Synthetic bundles for the tests, built from the pinned valid fixture.

No text from a real bundle is used: events come from the one_of_each_event.jsonl in
contracts/fixtures/valid/ (schema 0.1), contracts/fixtures/v0.2/valid/ (schema 0.2) or
contracts/fixtures/v0.3/valid/ (schema 0.3), and artifact texts are generated here.
"""
import hashlib
import json
from pathlib import Path

import pytest

import cli

REPO = Path(__file__).resolve().parent.parent
FIXTURES = REPO / "contracts" / "fixtures"
TASK_ID = "example-task"
VALID_DIRS = {"0.1": FIXTURES / "valid", "0.2": FIXTURES / "v0.2" / "valid",
              "0.3": FIXTURES / "v0.3" / "valid"}


def fixture_events(version="0.1"):
    """Fresh copies of the events of one_of_each_event.jsonl of a schema version, in file order.

    0.1 (9 events): task_opened, brief, hop_run, hop_result, gate, correction, rule_change,
    outcome, archived.
    0.2 and 0.3 (11 events): task_opened, brief, hop_run, hop_steps, hop_result, orchestrator_run,
    gate, correction, rule_change, outcome, archived."""
    text = (VALID_DIRS[version] / "one_of_each_event.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.split("\n") if line.strip()]


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def write_bundle(folder, events, statuses=None, manifest_changes=None, lines=None):
    """Write a bundle the way the exporter lays it out and return its folder.

    statuses: {(path, sha256): status} for refs that are not exported.
    manifest_changes: manifest keys to set after the manifest is computed.
    lines: raw events.jsonl lines to write instead of the events (the manifest still
    describes events)."""
    statuses = statuses or {}
    folder.mkdir(parents=True)
    (folder / "artifacts").mkdir()
    artifacts, seen = [], set()
    for event in events:
        for field, value in sorted(event["data"].items()):
            if not field.endswith("_ref") or not isinstance(value, dict):
                continue
            key = (value["path"], value["sha256"])
            if key in seen:
                continue
            seen.add(key)
            status = statuses.get(key, "exported")
            entry = {"path": key[0], "sha256": key[1], "status": status, "artifact": None}
            if status == "exported":
                data = f"Synthetic artifact for {key[0]} at {key[1][:8]}.\n".encode("utf-8")
                name = sha256(data)
                (folder / "artifacts" / name).write_bytes(data)
                entry["artifact"] = f"artifacts/{name}"
            artifacts.append(entry)
    by_type = {}
    for event in events:
        by_type[event["event"]] = by_type.get(event["event"], 0) + 1
    manifest = {
        "bundle_format": 1,
        "schema_version": "0.1",
        "task_id": events[0]["task_id"] if events else TASK_ID,
        "topic": "example-topic",
        "exported_at": "2026-12-01T12:00:00Z",
        "harness_commit": "0123456789abcdef0123456789abcdef01234567",
        "harness_dirty": False,
        "sources": {"trace_live": len(events), "trace_rebuilt": None},
        "event_count": len(events),
        "events_by_type": dict(sorted(by_type.items())),
        "artifacts": artifacts,
        "denylist": {"used": False, "entries": 0},
        "cross_check": {"ran": False, "sessions": [], "open_flags": [], "dismissed_flags": [],
                        "unmatched_dismissals": 0},
    }
    manifest.update(manifest_changes or {})
    save_manifest(folder, manifest)
    if lines is None:
        lines = [json.dumps(event) for event in events]
    (folder / "events.jsonl").write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return folder


def load_manifest(folder):
    return json.loads((folder / "manifest.json").read_text(encoding="utf-8"))


def save_manifest(folder, manifest):
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def retask(events, task_id):
    """The events moved to another task, with new event_ids."""
    moved = json.loads(json.dumps(events))
    for number, event in enumerate(moved, start=1):
        event["task_id"] = task_id
        event["event_id"] = f"{task_id}-{number}"
    return moved


@pytest.fixture
def events():
    return fixture_events()


@pytest.fixture
def events_v0_2():
    return fixture_events("0.2")


@pytest.fixture
def bundles_dir(tmp_path):
    folder = tmp_path / "bundles"
    folder.mkdir()
    return folder


@pytest.fixture
def edit_manifest():
    """edit_manifest(folder, change) loads the manifest, calls change(manifest), saves it."""
    def edit(folder, change):
        manifest = load_manifest(folder)
        change(manifest)
        save_manifest(folder, manifest)
    return edit


@pytest.fixture
def moved_to_task():
    """moved_to_task(events, task_id): see retask."""
    return retask


@pytest.fixture
def make_bundle(bundles_dir):
    """make_bundle(events=None, name=None, parent=None, **write_bundle options) -> bundle folder.
    The folder is parent/name: parent defaults to bundles_dir, name to the task_id."""
    def make(events=None, name=None, parent=None, **options):
        events = fixture_events() if events is None else events
        name = name or (events[0]["task_id"] if events else TASK_ID)
        return write_bundle((parent or bundles_dir) / name, events, **options)
    return make


def bundle_maker(make_bundle, version):
    """make_bundle for a schema version: events default to its fixture, and the manifest's
    schema_version is that version unless manifest_changes sets it."""
    def make(events=None, name=None, parent=None, manifest_changes=None, **options):
        events = fixture_events(version) if events is None else events
        changes = {"schema_version": version, **(manifest_changes or {})}
        return make_bundle(events, name, parent, manifest_changes=changes, **options)
    return make


@pytest.fixture
def make_bundle_v0_2(make_bundle):
    return bundle_maker(make_bundle, "0.2")


@pytest.fixture
def make_bundle_v0_3(make_bundle):
    return bundle_maker(make_bundle, "0.3")


class Exchange:
    """A temporary exchange folder, with a store file beside it."""

    def __init__(self, root):
        self.root = root / "exchange"
        self.traces = self.root / "traces"
        self.traces.mkdir(parents=True)
        self.results = self.root / "results"
        self.file = self.results / "eval_results.json"
        self.db = root / "store" / "s.sqlite"

    def deliver(self, task_id, number, events, manifest=None, **options):
        changes = {"schema_version": events[0]["schema_version"], **(manifest or {})}
        return write_bundle(self.traces / task_id / str(number), events,
                            manifest_changes=changes, **options)

    def run(self):
        return cli.main(["exchange", "--dir", str(self.root), "--db", str(self.db)])

    def read(self):
        return json.loads(self.file.read_text(encoding="utf-8"))

    def tasks(self):
        return {task["task_id"]: task for task in self.read()["tasks"]}

    def coverage(self):
        return {entry["task_id"]: entry for entry in self.read()["coverage"]}


@pytest.fixture
def ex(tmp_path, monkeypatch):
    """An empty Exchange, with HARNESS_EXCHANGE_DIR not set."""
    monkeypatch.delenv("HARNESS_EXCHANGE_DIR", raising=False)
    return Exchange(tmp_path)
