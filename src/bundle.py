"""Read one export bundle and check it.

A bundle is a directory holding manifest.json, events.jsonl and artifacts/. The checks,
and the manifest fields they rely on, are described in docs/BUNDLE_CHECKS.md.
"""
import hashlib
import json
from pathlib import Path

from versions import UnknownSchemaVersion, validator_for

MANIFEST = "manifest.json"
EVENTS = "events.jsonl"
ARTIFACTS = "artifacts"
EXPORTED = "exported"
RECORDED_STATUSES = ("missing", "changed", "not_text")
# Per hop, these come after that hop's first brief. orchestrator_run (hop always null) is
# task-level and, like gate, is ordered only by task_opened first and archived last.
HOP_ORDERED = ("hop_run", "hop_steps", "hop_result")
# A hop has at most one of each of these, whatever its fidelity.
ONCE_PER_HOP = ("brief", "hop_run", "hop_steps", "hop_result")
REF_SUFFIX = "_ref"
REF_KEYS = {"path", "sha256"}
RECONSTRUCTED = "reconstructed"
HEX = "0123456789abcdef"


class NotABundle(ValueError):
    """The path given is not a directory."""


class Problem:
    """One finding: level is "error" or "warning"."""

    def __init__(self, level, text):
        self.level = level
        self.text = text

    def __str__(self):
        return f"{self.level}: {self.text}"


class Ref:
    """One *_ref of one event, with the status and artifact the manifest maps it to."""

    def __init__(self, event_id, field, path, sha256, status, artifact):
        self.event_id = event_id
        self.field = field
        self.path = path
        self.sha256 = sha256
        self.status = status
        self.artifact = artifact


class BundleCheck:
    """The result of checking one bundle, and what was read from it."""

    def __init__(self, path):
        self.path = Path(path)
        self.problems = []
        self.manifest = None
        self.manifest_sha256 = None
        self.events = []
        self.texts = {}
        self.refs = []

    def error(self, text):
        self.problems.append(Problem("error", text))

    def warning(self, text):
        self.problems.append(Problem("warning", text))

    @property
    def errors(self):
        return [p for p in self.problems if p.level == "error"]

    @property
    def warnings(self):
        return [p for p in self.problems if p.level == "warning"]

    @property
    def recorded(self):
        """The refs whose manifest status is missing, changed or not_text."""
        return [r for r in self.refs if r.status in RECORDED_STATUSES]

    @property
    def task_id(self):
        value = self.manifest.get("task_id") if self.manifest is not None else None
        return value if isinstance(value, str) else None


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def is_sha256(value):
    return isinstance(value, str) and len(value) == 64 and all(c in HEX for c in value)


def is_count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def artifact_name(value):
    """The sha256 in "artifacts/<sha256>", else None."""
    if not isinstance(value, str):
        return None
    parts = value.split("/")
    if len(parts) == 2 and parts[0] == ARTIFACTS and is_sha256(parts[1]):
        return parts[1]
    return None


def is_ref(value):
    """Whether value has the shape of a ref object: exactly path and sha256."""
    return isinstance(value, dict) and set(value) == REF_KEYS


def find_refs(value, prefix=""):
    """[(field, ref)] for every non-null *_ref in value, at any depth, in sorted key order.

    field is the key itself at the top level ("brief_ref"), and below it the path of keys
    and list positions that leads to it ("outer.items[2].inner_ref"). A *_ref key whose
    value is null, or is not shaped like a ref, is not a ref; its value is searched further."""
    found = []
    if isinstance(value, dict):
        for key, item in sorted(value.items()):
            field = f"{prefix}.{key}" if prefix else key
            if key.endswith(REF_SUFFIX) and is_ref(item):
                found.append((field, item))
            else:
                found.extend(find_refs(item, field))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(find_refs(item, f"{prefix}[{index}]"))
    return found


def event_problems(event):
    """Why one parsed events.jsonl line is not a valid event of its schema_version ([] if valid).

    Problems name the field path and the failed keyword, never the value."""
    if not isinstance(event, dict):
        return ["not a JSON object"]
    if "schema_version" not in event:
        return ["no schema_version"]
    try:
        validator = validator_for(event["schema_version"])
    except UnknownSchemaVersion as exc:
        return [str(exc)]
    problems = []
    for error in validator.iter_errors(event):
        where = "/".join(str(part) for part in error.absolute_path) or "(event)"
        problems.append(f"{where}: failed '{error.validator}'")
    return sorted(problems)


def manifest_task_id(bundle):
    """The task_id of a bundle's manifest, or None if it cannot be read."""
    try:
        manifest = json.loads((Path(bundle) / MANIFEST).read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    value = manifest.get("task_id") if isinstance(manifest, dict) else None
    return value if isinstance(value, str) else None


def check_bundle(path):
    """Check the bundle at path. Raise NotABundle if path is not a directory."""
    bundle = Path(path)
    if not bundle.is_dir():
        raise NotABundle(f"{path} is not a directory")
    check = BundleCheck(bundle)
    fields = read_manifest(check)
    lines = read_event_lines(check)
    if lines is not None:
        check_events(check, lines, fields)
    mapped = check_artifact_map(check, fields["artifacts"])
    check_refs(check, mapped)
    check_order(check)
    return check


# ---------------------------------------------------------------------------
# (a) manifest
# ---------------------------------------------------------------------------

def read_manifest(check):
    """The manifest fields the checks rely on; a field is None if it is missing or malformed."""
    fields = {"schema_version": None, "task_id": None, "event_count": None,
              "events_by_type": None, "artifacts": None}
    path = check.path / MANIFEST
    if not path.is_file():
        check.error(f"{MANIFEST} is missing")
        return fields
    data = path.read_bytes()
    try:
        manifest = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        check.error(f"{MANIFEST} is not UTF-8 JSON")
        return fields
    if not isinstance(manifest, dict):
        check.error(f"{MANIFEST} is not a JSON object")
        return fields
    check.manifest = manifest
    check.manifest_sha256 = sha256(data)

    if "schema_version" not in manifest:
        check.error(f"{MANIFEST} has no schema_version")
    else:
        try:
            validator_for(manifest["schema_version"])
            fields["schema_version"] = manifest["schema_version"]
        except UnknownSchemaVersion as exc:
            check.error(f"{MANIFEST}: {exc}")

    task_id = manifest.get("task_id")
    if isinstance(task_id, str) and task_id:
        fields["task_id"] = task_id
    else:
        check.error(f"{MANIFEST}: task_id is missing or not a non-empty string")

    if is_count(manifest.get("event_count")):
        fields["event_count"] = manifest["event_count"]
    else:
        check.error(f"{MANIFEST}: event_count is missing or not an integer >= 0")

    by_type = manifest.get("events_by_type")
    if isinstance(by_type, dict) and all(is_count(n) for n in by_type.values()):
        fields["events_by_type"] = by_type
    else:
        check.error(f"{MANIFEST}: events_by_type is missing or not an object of counts")

    if isinstance(manifest.get("artifacts"), list):
        fields["artifacts"] = manifest["artifacts"]
    else:
        check.error(f"{MANIFEST}: artifacts is missing or not a list")
    return fields


# ---------------------------------------------------------------------------
# (b) events
# ---------------------------------------------------------------------------

def read_event_lines(check):
    """[(line number, text)] of events.jsonl, or None if it cannot be read."""
    path = check.path / EVENTS
    if not path.is_file():
        check.error(f"{EVENTS} is missing")
        return None
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        check.error(f"{EVENTS} is not UTF-8")
        return None
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return list(enumerate(lines, start=1))


def check_events(check, lines, fields):
    """Parse and validate every line; check task_id, schema_version, unique event_ids, one
    event per hop of each ONCE_PER_HOP type, and the counts."""
    seen = {}
    seen_in_hop = {}
    counts = {}
    for number, text in lines:
        where = f"{EVENTS} line {number}"
        if not text.strip():
            check.error(f"{where} is empty")
            continue
        try:
            event = json.loads(text)
        except json.JSONDecodeError:
            check.error(f"{where} is not JSON")
            continue
        if isinstance(event, dict) and isinstance(event.get("event"), str):
            counts[event["event"]] = counts.get(event["event"], 0) + 1
        problems = event_problems(event)
        if problems:
            for problem in problems:
                check.error(f"{where}: {problem}")
            continue
        if fields["task_id"] is not None and event["task_id"] != fields["task_id"]:
            check.error(f"{where}: task_id {event['task_id']!r} is not the manifest's {fields['task_id']!r}")
        version = fields["schema_version"]
        if version is not None and event["schema_version"] != version:
            check.error(f"{where}: schema_version {event['schema_version']!r} is not the manifest's {version!r}")
        event_id = event["event_id"]
        if event_id in seen:
            check.error(f"{where}: event_id {event_id} repeats line {seen[event_id]}")
            continue
        seen[event_id] = number
        name, hop = event["event"], event["hop"]
        if name in ONCE_PER_HOP:
            first = seen_in_hop.setdefault((name, hop), number)
            if first != number:
                shown = "null" if hop is None else hop
                check.error(f"{where}: {name} of hop {shown} repeats line {first}")
        check.events.append((number, event))

    expected = fields["event_count"]
    if expected is not None and len(lines) != expected:
        check.error(f"{EVENTS} has {len(lines)} line(s); the manifest's event_count is {expected}")
    by_type = fields["events_by_type"]
    if by_type is not None:
        for name in sorted(set(counts) | set(by_type)):
            found, listed = counts.get(name, 0), by_type.get(name, 0)
            if found != listed:
                check.error(f"{EVENTS} has {found} {name} event(s); events_by_type says {listed}")


# ---------------------------------------------------------------------------
# (c) completeness
# ---------------------------------------------------------------------------

def check_artifact_map(check, entries):
    """{(path, sha256): (status, artifact sha256 or None)} of the manifest's artifact map.

    Every exported artifact must exist, be UTF-8 and hash to its name. Returns None if the
    manifest has no usable artifact list."""
    if entries is None:
        return None
    mapped = {}
    listed = set()
    for index, entry in enumerate(entries):
        where = f"{MANIFEST} artifacts[{index}]"
        if not isinstance(entry, dict):
            check.error(f"{where} is not an object")
            continue
        path, ref_sha, status = entry.get("path"), entry.get("sha256"), entry.get("status")
        if not isinstance(path, str) or not is_sha256(ref_sha):
            check.error(f"{where}: path or sha256 is missing or malformed")
            continue
        key = (path, ref_sha)
        if key in mapped:
            check.error(f"{where}: {path} with sha256 {ref_sha} is listed twice")
            continue
        if status in RECORDED_STATUSES:
            if entry.get("artifact") is not None:
                check.error(f"{where}: status {status} but an artifact is named")
            mapped[key] = (status, None)
            continue
        if status != EXPORTED:
            check.error(f"{where}: unknown status {status!r}")
            continue
        name = artifact_name(entry.get("artifact"))
        if name is None:
            check.error(f"{where}: status {EXPORTED} needs artifact \"{ARTIFACTS}/<sha256>\"")
            continue
        mapped[key] = (status, name)
        if name in listed:
            continue
        listed.add(name)
        file = check.path / ARTIFACTS / name
        if not file.is_file():
            check.error(f"{where}: {ARTIFACTS}/{name} does not exist")
            continue
        data = file.read_bytes()
        if sha256(data) != name:
            check.error(f"{ARTIFACTS}/{name}: its sha256 does not equal its name")
            continue
        try:
            check.texts[name] = data.decode("utf-8")
        except UnicodeDecodeError:
            check.error(f"{ARTIFACTS}/{name} is not UTF-8 text")

    folder = check.path / ARTIFACTS
    if folder.is_dir():
        for file in sorted(folder.iterdir()):
            if file.name not in listed:
                check.warning(f"{ARTIFACTS}/{file.name} is not in the manifest's artifact map")
    return mapped


def check_refs(check, mapped):
    """Every non-null *_ref of every valid event, at any depth of its data, must be in the
    artifact map."""
    if mapped is None:
        return
    for number, event in check.events:
        for field, value in find_refs(event["data"]):
            key = (value["path"], value["sha256"])
            if key not in mapped:
                check.error(f"{EVENTS} line {number}: {field} {value['path']} "
                            f"(sha256 {value['sha256']}) is not in the manifest's artifact map")
                continue
            status, name = mapped[key]
            check.refs.append(Ref(event["event_id"], field, key[0], key[1], status, name))


# ---------------------------------------------------------------------------
# (d) ordering
# ---------------------------------------------------------------------------

def order_text(text, involved):
    """text, with a note when one of the events involved is reconstructed."""
    if any(event["fidelity"] == RECONSTRUCTED for event in involved):
        return f"{text} (involves a reconstructed event)"
    return text


def report_order(check, text, involved):
    """An ordering problem that is a warning if it involves a reconstructed event, else an error."""
    if any(event["fidelity"] == RECONSTRUCTED for event in involved):
        check.warning(order_text(text, involved))
    else:
        check.error(text)


def first_briefs(rows):
    """{hop: (line, brief event)} of the first brief of each hop."""
    found = {}
    for number, event in rows:
        if event["event"] == "brief" and event["hop"] not in found:
            found[event["hop"]] = (number, event)
    return found


def late_events(rows):
    """[(line, text)] for every task_opened that is not the first event, then every
    HOP_ORDERED event that comes before its hop's first brief.

    rows is [(line, event)] in file order; an event needs only event, hop and fidelity."""
    if not rows:
        return []
    first_number, first = rows[0]
    found = []
    for number, event in rows:
        if event["event"] == "task_opened" and number != first_number:
            found.append((number, order_text(
                f"ordering: line {number} task_opened is not the first event "
                f"(line {first_number} is {first['event']})", [event, first])))
    briefs = first_briefs(rows)
    for number, event in rows:
        if event["event"] not in HOP_ORDERED or event["hop"] not in briefs:
            continue
        brief_number, brief = briefs[event["hop"]]
        if brief_number > number:
            found.append((number, order_text(
                f"ordering: line {number} {event['event']} of hop {event['hop']} comes before "
                f"that hop's brief (line {brief_number})", [event, brief])))
    return found


def check_order(check):
    """task_opened first; per hop, the first brief before that hop's hop_run, hop_steps and
    hop_result; archived, if present, last. File order; only events that passed the schema
    count. A late event is a warning; a missing task_opened or brief, or an archived that is
    not last, is an error."""
    events = check.events
    if not events:
        return
    if not any(event["event"] == "task_opened" for _, event in events):
        check.error("ordering: there is no task_opened event")
    for _, text in late_events(events):
        check.warning(text)

    briefs = first_briefs(events)
    for number, event in events:
        if event["event"] in HOP_ORDERED and event["hop"] not in briefs:
            report_order(check, f"ordering: line {number} {event['event']} of hop {event['hop']} "
                                f"has no brief", [event])

    for index, (number, event) in enumerate(events):
        if event["event"] == "archived" and index < len(events) - 1:
            after = [later for _, later in events[index + 1:]]
            report_order(check, f"ordering: line {number} archived is not the last event "
                                f"({len(after)} event(s) follow, the first at line {events[index + 1][0]})",
                         [event, *after])
