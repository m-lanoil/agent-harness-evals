"""All database access. Switching to another engine changes only this module.

The tables are described in docs/STORE_SCHEMA.md. The store is derived data: it can be
deleted and rebuilt from the bundles at any time.
"""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB = Path("data") / "harness_evals.sqlite"
STORE_FORMAT = "1"

TABLES = {
    "meta": """
        CREATE TABLE meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )""",
    "bundles": """
        CREATE TABLE bundles (
            task_id TEXT PRIMARY KEY,
            bundle_format INTEGER,
            schema_version TEXT NOT NULL,
            topic TEXT,
            exported_at TEXT,
            harness_commit TEXT,
            harness_dirty INTEGER,
            event_count INTEGER NOT NULL,
            events_by_type TEXT NOT NULL,
            manifest TEXT NOT NULL,
            manifest_sha256 TEXT NOT NULL,
            bundle_dir TEXT NOT NULL,
            ingested_at TEXT NOT NULL
        )""",
    "events": """
        CREATE TABLE events (
            event_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            line INTEGER NOT NULL,
            schema_version TEXT NOT NULL,
            event TEXT NOT NULL,
            hop INTEGER,
            ts TEXT NOT NULL,
            harness_commit TEXT NOT NULL,
            harness_dirty INTEGER NOT NULL,
            mode TEXT NOT NULL,
            source TEXT NOT NULL,
            fidelity TEXT NOT NULL,
            data TEXT NOT NULL
        )""",
    "artifacts": """
        CREATE TABLE artifacts (
            sha256 TEXT PRIMARY KEY,
            text TEXT NOT NULL,
            size_bytes INTEGER NOT NULL
        )""",
    "refs": """
        CREATE TABLE refs (
            event_id TEXT NOT NULL,
            field TEXT NOT NULL,
            path TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            status TEXT NOT NULL,
            artifact_sha256 TEXT,
            PRIMARY KEY (event_id, field)
        )""",
    "hop_workers": """
        CREATE TABLE hop_workers (
            brief_event_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            hop INTEGER,
            worker TEXT NOT NULL
        )""",
}

EXAMPLE_QUERIES = {
    "events_of_hop": (
        "SELECT line, event_id, event, fidelity, ts FROM events "
        "WHERE task_id = ? AND hop = ? ORDER BY line"
    ),
    "gates_of_task": (
        "SELECT line, event_id, hop, ts, data FROM events "
        "WHERE task_id = ? AND event = 'gate' ORDER BY line"
    ),
    "orchestrator_runs_of_task": (
        "SELECT line, event_id, ts, "
        "json_extract(data, '$.cost_usd') AS cost_usd, "
        "json_extract(data, '$.step_list.step_count') AS step_count, "
        "json_type(data, '$.step_list.complete') AS complete "
        "FROM events WHERE task_id = ? AND event = 'orchestrator_run' ORDER BY line"
    ),
    "subagent_turns_of_task": (
        "SELECT line, event_id, event, hop, "
        "json_extract(data, '$.subagent_turns') AS subagent_turns "
        "FROM events WHERE task_id = ? AND event IN ('hop_run', 'orchestrator_run') ORDER BY line"
    ),
    "step_lists_of_task": (
        "SELECT line, event_id, event, hop, "
        "json_type(step_list, '$.complete') AS complete, "
        "json_extract(step_list, '$.incomplete_reasons') AS incomplete_reasons, "
        "json_extract(step_list, '$.step_count') AS step_count, "
        "json_extract(step_list, '$.not_fully_known_count') AS not_fully_known_count "
        "FROM (SELECT line, event_id, event, hop, "
        "CASE event WHEN 'hop_steps' THEN data ELSE json_extract(data, '$.step_list') END AS step_list "
        "FROM events WHERE task_id = ? AND event IN ('hop_steps', 'orchestrator_run')) ORDER BY line"
    ),
    "unknown_reasons_of_task": (
        "SELECT e.line, e.event_id, e.event, e.hop, r.value AS reason, count(DISTINCT s.key) AS steps "
        "FROM events e, "
        "json_each(e.data, CASE e.event WHEN 'hop_steps' THEN '$.steps' ELSE '$.step_list.steps' END) AS s, "
        "json_each(s.value, '$.unknown_reasons') AS r "
        "WHERE e.task_id = ? AND e.event IN ('hop_steps', 'orchestrator_run') "
        "GROUP BY e.event_id, r.value ORDER BY e.line, r.value"
    ),
}

REPORT_QUERIES = {
    "tasks": (
        "SELECT task_id, topic, exported_at, event_count FROM bundles "
        "WHERE ? IS NULL OR task_id = ? ORDER BY task_id"
    ),
    "events": (
        "SELECT task_id, line, event_id, event, hop, fidelity, data FROM events "
        "WHERE event IN ('hop_run', 'gate', 'correction', 'outcome') "
        "AND (? IS NULL OR task_id = ?) ORDER BY task_id, line"
    ),
    "workers": (
        "SELECT task_id, hop, worker FROM hop_workers "
        "WHERE hop IS NOT NULL AND (? IS NULL OR task_id = ?) ORDER BY task_id, hop, worker"
    ),
    "hop_events": (
        "SELECT task_id, line, event_id, schema_version, ts, event, hop, data FROM events "
        "WHERE event IN ('brief', 'hop_steps', 'hop_result') "
        "AND (? IS NULL OR task_id = ?) ORDER BY task_id, line"
    ),
    "order": (
        "SELECT task_id, line, event_id, event, hop, fidelity FROM events "
        "WHERE ? IS NULL OR task_id = ? ORDER BY task_id, line"
    ),
}

# The rows the eval results are computed from (src/results.py), for every task in the store.
RESULTS_QUERIES = {
    "bundles": "SELECT task_id, schema_version FROM bundles ORDER BY task_id",
    "events": (
        "SELECT task_id, line, event_id, event, hop, ts, harness_commit, harness_dirty, "
        "schema_version, data FROM events "
        "WHERE event IN ('brief', 'hop_run', 'hop_steps', 'hop_result', 'orchestrator_run', "
        "'gate', 'correction', 'outcome') ORDER BY task_id, line"
    ),
}

# The report's figures recomputed in SQL, for docs/QUERYING.md. The task_* queries take one
# parameter, a task_id; the worker_* queries cover every task. The report itself does its
# arithmetic in src/report.py; tests/test_report.py checks that these agree with it.
# task_steps and task_recorded_checks give the input of the rule checks, not their results:
# those are computed in src/rule_checks.py.
# Schema 0.1 claims_fixed and the three counts that replace it from schema 0.2 are separate
# columns: no query adds one kind to the other. A *_events column counts the events that
# carry the field at all (json_type is NULL only when the field is absent).
# The last four columns of task_corrections are from schema 0.3. They are NULL both for an
# older correction and for a recorded null; schema_version tells the two apart.
FIGURE_QUERIES = {
    "task_hop_runs": """
SELECT e.hop, w.worker, e.fidelity, e.event_id,
       json_extract(e.data, '$.cost_usd') AS cost_usd,
       json_extract(e.data, '$.turns') AS turns,
       json_extract(e.data, '$.tool_calls') AS tool_calls,
       json_extract(e.data, '$.mcp_calls') AS mcp_calls,
       json_extract(e.data, '$.duration_s') AS duration_s,
       json_extract(e.data, '$.peak_context_pct') AS peak_context_pct
FROM events e
LEFT JOIN hop_workers w ON w.task_id = e.task_id AND w.hop = e.hop
WHERE e.task_id = ? AND e.event = 'hop_run'
ORDER BY e.hop, e.line""",
    "task_hop_run_totals": """
SELECT count(*) AS hop_runs,
       sum(json_extract(data, '$.cost_usd')) AS cost_usd,
       count(json_extract(data, '$.cost_usd')) AS cost_usd_known,
       sum(json_extract(data, '$.turns')) AS turns,
       count(json_extract(data, '$.turns')) AS turns_known,
       sum(json_extract(data, '$.tool_calls')) AS tool_calls,
       count(json_extract(data, '$.tool_calls')) AS tool_calls_known,
       sum(json_extract(data, '$.mcp_calls')) AS mcp_calls,
       count(json_extract(data, '$.mcp_calls')) AS mcp_calls_known,
       sum(json_extract(data, '$.duration_s')) AS duration_s,
       count(json_extract(data, '$.duration_s')) AS duration_s_known,
       max(json_extract(data, '$.peak_context_pct')) AS peak_context_pct,
       count(json_extract(data, '$.peak_context_pct')) AS peak_context_pct_known,
       group_concat(event_id, ', ') AS event_ids
FROM events
WHERE task_id = ? AND event = 'hop_run'""",
    "task_tokens_by_model": """
SELECT m.key AS model,
       count(*) AS hop_runs,
       sum(json_extract(m.value, '$.input')) AS input,
       count(json_extract(m.value, '$.input')) AS input_known,
       sum(json_extract(m.value, '$.output')) AS output,
       count(json_extract(m.value, '$.output')) AS output_known,
       sum(json_extract(m.value, '$.cache_read')) AS cache_read,
       count(json_extract(m.value, '$.cache_read')) AS cache_read_known,
       sum(json_extract(m.value, '$.cache_creation')) AS cache_creation,
       count(json_extract(m.value, '$.cache_creation')) AS cache_creation_known,
       group_concat(e.event_id, ', ') AS event_ids
FROM events e, json_each(e.data, '$.tokens') AS m
WHERE e.task_id = ? AND e.event = 'hop_run' AND json_type(e.data, '$.tokens') = 'object'
GROUP BY m.key
ORDER BY m.key""",
    "task_tokens_unknown": """
SELECT event_id
FROM events
WHERE task_id = ? AND event = 'hop_run' AND json_type(data, '$.tokens') = 'null'
ORDER BY line""",
    "task_gates_by_decision": """
SELECT json_extract(data, '$.decision') AS decision,
       count(*) AS gates,
       count(hop) AS at_a_hop,
       group_concat(event_id, ', ') AS event_ids
FROM events
WHERE task_id = ? AND event = 'gate'
GROUP BY json_extract(data, '$.decision')
ORDER BY json_extract(data, '$.decision')""",
    "task_correction_totals": """
SELECT count(*) AS corrections,
       count(json_type(data, '$.claims_fixed')) AS claims_fixed_events,
       sum(json_extract(data, '$.claims_fixed')) AS claims_fixed,
       count(json_extract(data, '$.claims_fixed')) AS claims_fixed_known,
       count(json_type(data, '$.unsupported_claims_fixed')) AS unsupported_claims_fixed_events,
       sum(json_extract(data, '$.unsupported_claims_fixed')) AS unsupported_claims_fixed,
       count(json_extract(data, '$.unsupported_claims_fixed')) AS unsupported_claims_fixed_known,
       count(json_type(data, '$.deliverable_faults_fixed')) AS deliverable_faults_fixed_events,
       sum(json_extract(data, '$.deliverable_faults_fixed')) AS deliverable_faults_fixed,
       count(json_extract(data, '$.deliverable_faults_fixed')) AS deliverable_faults_fixed_known,
       count(json_type(data, '$.process_errors_fixed')) AS process_errors_fixed_events,
       sum(json_extract(data, '$.process_errors_fixed')) AS process_errors_fixed,
       count(json_extract(data, '$.process_errors_fixed')) AS process_errors_fixed_known,
       group_concat(event_id, ', ') AS event_ids
FROM events
WHERE task_id = ? AND event = 'correction'""",
    "task_corrections": """
SELECT event_id, schema_version, hop, ts,
       json_extract(data, '$.instruction.path') AS path,
       json_extract(data, '$.instruction.heading') AS heading,
       json_extract(data, '$.instruction_fault') AS instruction_fault,
       json_extract(data, '$.context_verdict') AS context_verdict
FROM events
WHERE task_id = ? AND event = 'correction'
ORDER BY line""",
    "task_outcomes": """
SELECT event_id, schema_version,
       json_extract(data, '$.date') AS date,
       json_extract(data, '$.claims_fixed') AS claims_fixed,
       json_extract(data, '$.unsupported_claims_fixed') AS unsupported_claims_fixed,
       json_extract(data, '$.deliverable_faults_fixed') AS deliverable_faults_fixed,
       json_extract(data, '$.process_errors_fixed') AS process_errors_fixed
FROM events
WHERE task_id = ? AND event = 'outcome'
ORDER BY line""",
    "worker_hop_runs": """
SELECT w.worker,
       count(*) AS hop_runs,
       sum(json_extract(e.data, '$.cost_usd')) AS cost_usd,
       count(json_extract(e.data, '$.cost_usd')) AS cost_usd_known,
       sum(json_extract(e.data, '$.turns')) AS turns,
       count(json_extract(e.data, '$.turns')) AS turns_known,
       sum(json_extract(e.data, '$.tool_calls')) AS tool_calls,
       count(json_extract(e.data, '$.tool_calls')) AS tool_calls_known,
       sum(json_extract(e.data, '$.mcp_calls')) AS mcp_calls,
       count(json_extract(e.data, '$.mcp_calls')) AS mcp_calls_known,
       sum(json_extract(e.data, '$.duration_s')) AS duration_s,
       count(json_extract(e.data, '$.duration_s')) AS duration_s_known,
       max(json_extract(e.data, '$.peak_context_pct')) AS peak_context_pct,
       count(json_extract(e.data, '$.peak_context_pct')) AS peak_context_pct_known,
       group_concat(e.event_id, ', ') AS event_ids
FROM events e
JOIN hop_workers w ON w.task_id = e.task_id AND w.hop = e.hop
WHERE e.event = 'hop_run'
GROUP BY w.worker
ORDER BY w.worker""",
    "worker_gates": """
SELECT w.worker,
       json_extract(e.data, '$.decision') AS decision,
       count(*) AS gates,
       group_concat(e.event_id, ', ') AS event_ids
FROM events e
JOIN hop_workers w ON w.task_id = e.task_id AND w.hop = e.hop
WHERE e.event = 'gate'
GROUP BY w.worker, json_extract(e.data, '$.decision')
ORDER BY w.worker, json_extract(e.data, '$.decision')""",
    "task_steps": """
SELECT e.hop, e.event_id,
       json_extract(s.value, '$.n') AS n,
       json_extract(s.value, '$.tool') AS tool,
       json_extract(s.value, '$.target') AS target,
       json_extract(s.value, '$.result') AS result,
       json_extract(s.value, '$.sidechain') AS sidechain,
       json_extract(s.value, '$.fully_known') AS fully_known,
       json_extract(s.value, '$.reads_recorded') AS reads_recorded
FROM events e, json_each(e.data, '$.steps') AS s
WHERE e.task_id = ? AND e.event = 'hop_steps'
ORDER BY e.hop, n""",
    "task_recorded_checks": """
SELECT e.hop, e.event_id,
       json_extract(c.value, '$.rule') AS rule,
       json_extract(c.value, '$.result') AS result,
       json_extract(c.value, '$.reason') AS reason
FROM events e, json_each(e.data, '$.checks') AS c
WHERE e.task_id = ? AND e.event = 'hop_result'
ORDER BY e.hop, e.line, c.key""",
}


class StoreError(Exception):
    """The store cannot be used: the file is not a harness-evals store, or has another format."""


class StoreConflict(Exception):
    """A bundle disagrees with what the store already holds."""


def canonical(value):
    """value as JSON with sorted keys and no spaces, so equal values give equal text."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def scalar(value):
    """value as something SQLite stores natively; objects and lists become canonical JSON."""
    if isinstance(value, bool):
        return int(value)
    if value is None or isinstance(value, (str, int, float)):
        return value
    return canonical(value)


def utc_now_text():
    now = datetime.now(timezone.utc)
    return (f"{now.year:04d}-{now.month:02d}-{now.day:02d}"
            f"T{now.hour:02d}:{now.minute:02d}:{now.second:02d}Z")


def is_store(path):
    """Whether the existing file at path is a harness-evals store."""
    con = None
    try:
        con = sqlite3.connect(path, autocommit=False)
        if con.execute("SELECT name FROM sqlite_master WHERE name = 'meta'").fetchone() is None:
            return False
        return con.execute("SELECT value FROM meta WHERE key = 'store_format'").fetchone() is not None
    except sqlite3.Error:
        return False
    finally:
        if con is not None:
            con.close()


def delete_store(path):
    """Delete the store file at path; True if one was deleted.

    Raise StoreError, deleting nothing, if something at path is not a harness-evals store."""
    path = Path(path)
    if not path.exists():
        return False
    if not path.is_file() or not is_store(path):
        raise StoreError(f"{path} is not a harness-evals store; not deleted")
    path.unlink()
    return True


class Store:
    """An open store. Use as a context manager, or call close()."""

    def __init__(self, path=DEFAULT_DB):
        self.path = Path(path)
        if self.path.exists() and not (self.path.is_file() and is_store(self.path)):
            raise StoreError(f"{self.path} exists and is not a harness-evals store")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(self.path, autocommit=False)
        self._con.row_factory = sqlite3.Row
        try:
            self._prepare()
        except Exception:
            self._con.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def close(self):
        self._con.close()

    def _prepare(self):
        existing = {row["name"] for row in self._con.execute("SELECT name FROM sqlite_master")}
        for name, sql in TABLES.items():
            if name not in existing:
                self._con.execute(sql)
        row = self._con.execute("SELECT value FROM meta WHERE key = 'store_format'").fetchone()
        if row is None:
            self._con.execute("INSERT INTO meta (key, value) VALUES (?, ?)", ("store_format", STORE_FORMAT))
        elif row["value"] != STORE_FORMAT:
            raise StoreError(f"{self.path} has store format {row['value']}, this code uses "
                             f"{STORE_FORMAT}; run rebuild")
        self._con.commit()

    def _put(self, table, keys, row, conflict):
        """Insert row, or check that the row already stored under its keys is the same.

        Returns 1 if inserted, 0 if already present; raises StoreConflict if different."""
        columns = list(row)
        where = " AND ".join(f"{key} = ?" for key in keys)
        found = self._con.execute(
            f"SELECT {', '.join(columns)} FROM {table} WHERE {where}", [row[key] for key in keys]
        ).fetchone()
        values = tuple(row[column] for column in columns)
        if found is None:
            self._con.execute(
                f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                values,
            )
            return 1
        if tuple(found) != values:
            raise StoreConflict(conflict)
        return 0

    def ingest(self, check):
        """Add a bundle that passed its checks. Returns {"events", "artifacts", "refs"}: rows added.

        Ingesting the same bundle again adds and changes nothing. Raise StoreConflict, and
        roll back the whole bundle, if the task is stored from another manifest.json or an
        event_id is stored with different content."""
        task_id = check.task_id
        manifest = check.manifest
        added = {"events": 0, "artifacts": 0, "refs": 0}
        with self._con:
            stored = self._con.execute(
                "SELECT manifest_sha256 FROM bundles WHERE task_id = ?", (task_id,)
            ).fetchone()
            if stored is not None and stored["manifest_sha256"] != check.manifest_sha256:
                raise StoreConflict(f"task {task_id} is already in the store from a different "
                                    f"manifest.json; run rebuild to replace it")
            for number, event in check.events:
                added["events"] += self._put("events", ("event_id",), {
                    "event_id": event["event_id"],
                    "task_id": event["task_id"],
                    "line": number,
                    "schema_version": event["schema_version"],
                    "event": event["event"],
                    "hop": event["hop"],
                    "ts": event["ts"],
                    "harness_commit": event["harness_commit"],
                    "harness_dirty": int(event["harness_dirty"]),
                    "mode": event["mode"],
                    "source": event["source"],
                    "fidelity": event["fidelity"],
                    "data": canonical(event["data"]),
                }, f"event_id {event['event_id']} is already in the store with different content")
            for name, text in sorted(check.texts.items()):
                added["artifacts"] += self._put("artifacts", ("sha256",), {
                    "sha256": name,
                    "text": text,
                    "size_bytes": len(text.encode("utf-8")),
                }, f"artifact {name} is already in the store with different text")
            for ref in check.refs:
                added["refs"] += self._put("refs", ("event_id", "field"), {
                    "event_id": ref.event_id,
                    "field": ref.field,
                    "path": ref.path,
                    "sha256": ref.sha256,
                    "status": ref.status,
                    "artifact_sha256": ref.artifact,
                }, f"{ref.field} of event_id {ref.event_id} is already in the store with a different value")
            for _, event in check.events:
                if event["event"] == "brief":
                    self._put("hop_workers", ("brief_event_id",), {
                        "brief_event_id": event["event_id"],
                        "task_id": event["task_id"],
                        "hop": event["hop"],
                        "worker": event["data"]["worker"],
                    }, f"brief {event['event_id']} is already in the store with a different worker")
            if stored is None:
                self._con.execute(
                    "INSERT INTO bundles (task_id, bundle_format, schema_version, topic, exported_at, "
                    "harness_commit, harness_dirty, event_count, events_by_type, manifest, "
                    "manifest_sha256, bundle_dir, ingested_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        task_id,
                        scalar(manifest.get("bundle_format")),
                        manifest["schema_version"],
                        scalar(manifest.get("topic")),
                        scalar(manifest.get("exported_at")),
                        scalar(manifest.get("harness_commit")),
                        scalar(manifest.get("harness_dirty")),
                        manifest["event_count"],
                        canonical(manifest["events_by_type"]),
                        canonical(manifest),
                        check.manifest_sha256,
                        check.path.name,
                        utc_now_text(),
                    ),
                )
        return added

    def query(self, sql, parameters=()):
        """Rows of a read query as dicts."""
        return [dict(zip(row.keys(), row)) for row in self._con.execute(sql, parameters)]

    def report_inputs(self, task_id=None):
        """The rows the eval report is computed from, as {"tasks", "events", "workers",
        "hop_events", "order"}.

        Each is a list of dicts from REPORT_QUERIES, limited to task_id when it is given.
        The "data" of "events" and "hop_events" is parsed from JSON; "order" has none."""
        parameters = (task_id, task_id)
        events = self.query(REPORT_QUERIES["events"], parameters)
        hop_events = self.query(REPORT_QUERIES["hop_events"], parameters)
        for row in events + hop_events:
            row["data"] = json.loads(row["data"])
        return {
            "tasks": self.query(REPORT_QUERIES["tasks"], parameters),
            "events": events,
            "workers": self.query(REPORT_QUERIES["workers"], parameters),
            "hop_events": hop_events,
            "order": self.query(REPORT_QUERIES["order"], parameters),
        }

    def results_inputs(self):
        """The rows the eval results are computed from, as {"bundles", "events"}: lists of
        dicts from RESULTS_QUERIES. The "data" of "events" is parsed from JSON."""
        events = self.query(RESULTS_QUERIES["events"])
        for row in events:
            row["data"] = json.loads(row["data"])
        return {"bundles": self.query(RESULTS_QUERIES["bundles"]), "events": events}

    def counts(self):
        """{table: row count} for every table."""
        return {name: self._con.execute(f"SELECT COUNT(*) AS n FROM {name}").fetchone()["n"]
                for name in TABLES}
