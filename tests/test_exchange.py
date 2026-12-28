"""The exchange command: which deliveries count, refusals, writing the file, exit codes."""
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

import cli
import exchange
import results
import store
from bundle import check_bundle
from conftest import REPO, Exchange, load_manifest, save_manifest, sha256, write_bundle
from event_builders import ev, hop, number, opened, sound


def tree(folder):
    return {str(p.relative_to(folder)): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in [folder, *folder.rglob("*")]}


def same_apart_from_made_at(a, b):
    return {**a, "made_at": None} == {**b, "made_at": None}


def test_highest_as_a_number(ex):
    for n in (1, 2, 9, 10):
        ex.deliver("t", n, sound("t"), {"exported_at": f"2026-12-{n:02d}T00:00:00Z"})
    assert ex.run() == 0
    [entry] = ex.read()["coverage"]
    assert entry["delivery"] == 10
    assert entry["manifest_sha256"] == sha256((ex.traces / "t/10/manifest.json").read_bytes())


def skipped_names(out):
    return {line.split(": skipped")[0] for line in out.splitlines() if ": skipped" in line}


def test_names_that_are_not_deliveries(ex, capsys):
    source = ex.deliver("t", 1, sound("t"))
    odd = ["02", "0", "-3", "1.5", "2-old", "latest", "²", "٣"]
    for name in [*odd, ".3", ".tmp-4"]:
        shutil.copytree(source, ex.traces / "t" / name)
    (ex.traces / "t" / "7").write_text("x")
    assert ex.run() == 0
    out = capsys.readouterr().out
    assert ex.coverage()["t"]["delivery"] == 1
    assert skipped_names(out) == {f"t/{name}" for name in [*odd, "7"]}
    assert ".3" not in out and ".tmp-4" not in out


def test_no_delivery_and_stray_entries(ex, capsys):
    ex.deliver("good", 1, sound("good"))
    (ex.traces / "empty").mkdir()
    ex.deliver("halfway", ".tmp-1", sound("halfway"))
    ex.deliver(".staging", 1, sound("staged"))
    (ex.traces / "note.txt").write_text("x")
    assert ex.run() == 0
    out = capsys.readouterr().out
    assert list(ex.coverage()) == ["good"] and list(ex.tasks()) == ["good"]
    assert {"empty", "halfway"} <= skipped_names(out)
    assert ".staging" not in out


def test_highest_without_manifest(ex):
    ex.deliver("t", 1, sound("t"))
    (ex.traces / "t/2").mkdir()
    assert ex.run() == 1
    entry = ex.coverage()["t"]
    assert (entry["delivery"], entry["status"], entry["manifest_sha256"]) == (2, "refused", None)
    assert "manifest.json" in entry["reason"]
    assert ex.read()["tasks"] == []


def test_whole_replacement(ex):
    ex.deliver("a", 1, sound("a"))
    ex.deliver("b", 1, sound("b"))
    assert not ex.results.exists()
    for expected in (["a", "b"], ["b"]):
        assert ex.run() == 0
        assert list(ex.coverage()) == expected and list(ex.tasks()) == expected
        assert os.listdir(ex.results) == ["eval_results.json"]
        text = ex.file.read_bytes().decode("utf-8")
        assert text.endswith("}\n") and not text.endswith("\n\n")
        shutil.rmtree(ex.traces / "a", ignore_errors=True)


@pytest.mark.parametrize("where", ["replace", "write"])
def test_failed_write(ex, monkeypatch, where):
    ex.deliver("a", 1, sound("a"))
    assert ex.run() == 0
    before = ex.file.read_bytes()
    if where == "replace":
        def broken(*_args, **_kwargs):
            raise OSError("synthetic")
        monkeypatch.setattr(exchange.os, "replace", broken)
    else:
        original = Path.write_bytes

        def half(self, data):
            if self.parent.name == "results":
                original(self, data[:10])
                raise OSError("synthetic")
            return original(self, data)
        monkeypatch.setattr(Path, "write_bytes", half)
    assert ex.run() != 0
    assert ex.file.read_bytes() == before
    assert os.listdir(ex.results) == ["eval_results.json"]


def test_temporary_file(ex, monkeypatch):
    ex.deliver("a", 1, sound("a"))
    seen, real = [], os.replace

    def recorder(source, target):
        seen.append((Path(source), Path(target)))
        real(source, target)
    monkeypatch.setattr(exchange.os, "replace", recorder)
    assert ex.run() == 0
    [(source, target)] = seen
    assert source.parent == target.parent == ex.results
    assert source.name.startswith(".") and target.name == "eval_results.json"


def broken_line(events):
    lines = [json.dumps(e) for e in events]
    lines[1] = "{broken"
    return lines


def test_exit_codes(ex, capsys):
    ex.deliver("a", 1, sound("a"))
    ex.deliver("b", 1, sound("b"))
    assert ex.run() == 0
    out = capsys.readouterr().out
    assert "eval_results.json" in out and "2 task(s) evaluated" in out and "0 refused" in out
    assert "a/1" in out and "b/1" in out
    bad = sound("b")
    ex.deliver("b", 2, bad, lines=broken_line(bad))
    assert ex.run() == 1
    out = capsys.readouterr().out
    assert "1 task(s) evaluated" in out and "1 refused" in out and "b/2" in out
    shutil.rmtree(ex.traces / "a")
    assert ex.run() == 1
    data = ex.read()
    assert data["tasks"] == [] and [c["status"] for c in data["coverage"]] == ["refused"]


def test_late_event_warning_only(ex, capsys):
    events = [opened(), *hop(1)]
    events[1], events[2] = events[2], events[1]
    ex.deliver("late", 1, number("late", events))
    assert ex.run() == 0
    assert "late/1: warning" in capsys.readouterr().out
    assert list(ex.tasks()) == ["late"]


BAD = ["no_setting", "missing_dir", "no_traces", "empty_traces", "text_db", "db_results", "db_traces", "db_dots"]


@pytest.mark.parametrize("case", BAD)
def test_bad_invocations(ex, tmp_path, capsys, monkeypatch, case):
    ex.deliver("a", 1, sound("a"))
    assert ex.run() == 0
    text = tmp_path / "notes.txt"
    text.write_text("not a store")
    folder, db = str(ex.root), str(ex.db)
    if case == "missing_dir":
        folder = str(tmp_path / "nowhere")
    elif case in ("no_traces", "empty_traces"):
        folder = str(tmp_path / case)
        Path(folder, *(["traces"] if case == "empty_traces" else [])).mkdir(parents=True)
    elif case == "text_db":
        db = str(text)
    elif case == "db_results":
        db = str(ex.results / "s.sqlite")
    elif case == "db_traces":
        db = str(ex.traces / "s.sqlite")
    elif case == "db_dots":
        (tmp_path / "work").mkdir()
        monkeypatch.chdir(tmp_path / "work")
        db = "../work/../exchange/s.sqlite"
    capsys.readouterr()
    before = tree(tmp_path)
    args = ["exchange", "--db", db] + ([] if case == "no_setting" else ["--dir", folder])
    assert cli.main(args) == 2
    assert capsys.readouterr().err.strip()
    assert tree(tmp_path) == before


def test_path_setting(ex, tmp_path, monkeypatch):
    (tmp_path / "y").mkdir()
    y = Exchange(tmp_path / "y")
    ex.deliver("x", 1, sound("x"))
    y.deliver("y", 1, sound("y"))
    monkeypatch.setenv("HARNESS_EXCHANGE_DIR", str(ex.root))
    assert cli.main(["exchange", "--dir", str(y.root), "--db", str(ex.db)]) == 0
    assert y.file.exists() and not ex.results.exists()
    assert cli.main(["exchange", "--db", str(ex.db)]) == 0
    assert list(ex.tasks()) == ["x"]
    monkeypatch.setenv("HARNESS_EXCHANGE_DIR", "")
    assert cli.main(["exchange", "--db", str(ex.db)]) == 2


def test_no_fallback(ex):
    old = number("a", [opened(), *hop(1)])
    for event in old:
        event["event_id"] = "old-" + event["event_id"]
    ex.deliver("a", 1, old)
    new = sound("a")
    folder = ex.deliver("a", 2, new, lines=broken_line(new))
    ex.deliver("b", 1, sound("b"))
    assert ex.run() == 1
    entry = ex.coverage()["a"]
    assert (entry["delivery"], entry["status"]) == (2, "refused") and entry["reason"]
    assert entry["manifest_sha256"] == sha256((folder / "manifest.json").read_bytes())
    assert list(ex.tasks()) == ["b"]
    assert "old-" not in ex.file.read_text()
    with store.Store(ex.db) as db:
        assert db.query("SELECT DISTINCT task_id FROM events") == [{"task_id": "b"}]


def test_reasons(ex):
    one = ex.deliver("one", 1, sound("one"), {"event_count": 99})
    three = ex.deliver("three", 1, sound("three"), {"event_count": 99})
    manifest = load_manifest(three)
    manifest["events_by_type"]["gate"] += 1
    manifest["events_by_type"]["brief"] += 1
    save_manifest(three, manifest)
    ex.deliver("folder", 1, sound("inside"))
    first, second = sound("p"), sound("q")
    second[0]["event_id"] = first[0]["event_id"]
    ex.deliver("p", 1, first)
    ex.deliver("q", 1, second)
    ex.deliver("ver", 1, sound("ver"), {"schema_version": "9.7"})
    [error] = check_bundle(one).errors
    many = check_bundle(three).errors
    assert len(many) == 3
    assert ex.run() == 1
    found = ex.coverage()
    for name in ("one", "three", "folder", "q", "ver"):
        assert found[name]["status"] == "refused"
        assert found[name]["reason"].strip() and "\n" not in found[name]["reason"]
    assert found["one"]["reason"] == error.text
    assert found["three"]["reason"].startswith(many[0].text) and "2 more" in found["three"]["reason"]
    assert "folder" in found and "inside" not in found and "inside" in found["folder"]["reason"]
    assert "folder" in found["folder"]["reason"]
    assert found["p"]["status"] == "evaluated"
    assert first[0]["event_id"] in found["q"]["reason"]
    assert "9.7" in found["ver"]["reason"]
    with store.Store(ex.db) as db:
        assert db.query("SELECT * FROM events WHERE task_id = 'q'") == []


def test_nothing_outside_results(ex):
    ex.deliver("a", 1, sound("a"))
    ex.deliver("a", "old", sound("a"))
    bad = sound("b")
    ex.deliver("b", 1, bad, lines=broken_line(bad))
    before = tree(ex.traces)
    assert ex.run() == 1
    assert tree(ex.traces) == before
    assert sorted(os.listdir(ex.root)) == ["results", "traces"]
    first = ex.read()
    paths = [ex.traces, *ex.traces.rglob("*")]
    try:
        for path in sorted(paths, reverse=True):
            path.chmod(0o555 if path.is_dir() else 0o444)
        assert ex.run() == 1
    finally:
        for path in sorted(paths):
            path.chmod(0o755 if path.is_dir() else 0o644)
    assert same_apart_from_made_at(first, ex.read())


def test_schema_break(ex, monkeypatch, capsys):
    ex.deliver("a", 1, sound("a"))
    assert ex.run() == 0
    before = ex.file.read_bytes()
    real = results.build

    def broken(*args):
        data = real(*args)
        del data["tasks"][0]["gates"]
        return data
    monkeypatch.setattr(results, "build", broken)
    capsys.readouterr()
    assert ex.run() == 1
    assert capsys.readouterr().err.strip()
    assert ex.file.read_bytes() == before
    assert os.listdir(ex.results) == ["eval_results.json"]


def head():
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=True).stdout.strip()


def test_header(ex, tmp_path, monkeypatch):
    ex.deliver("a", 1, sound("a"))
    monkeypatch.chdir(tmp_path)
    start = datetime.now(timezone.utc)
    assert ex.run() == 0
    end = datetime.now(timezone.utc)
    data = ex.read()
    assert data["results_version"] == "0.1"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z", data["made_at"])
    assert start <= datetime.fromisoformat(data["made_at"]) <= end
    assert data["harness_evals_commit"] == head()


@pytest.mark.parametrize("how", ["missing", "failing"])
def test_git_fails(ex, tmp_path, monkeypatch, how):
    ex.deliver("a", 1, sound("a"))
    tools = tmp_path / "tools"
    tools.mkdir()
    if how == "failing":
        (tools / "git").write_text("#!/bin/sh\nexit 128\n")
        (tools / "git").chmod(0o755)
    monkeypatch.setenv("PATH", str(tools))
    assert ex.run() == 0
    data = ex.read()
    assert data["harness_evals_commit"] is None and data["harness_evals_dirty"] is None


@pytest.mark.parametrize("status, dirty", [(" M file", True), ("", False)])
def test_dirty_flag_follows_git_status(ex, tmp_path, monkeypatch, status, dirty):
    ex.deliver("a", 1, sound("a"))
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "git").write_text(f'#!/bin/sh\nif [ "$1" = status ]; then printf "{status}"; else echo {"a" * 40}; fi\n')
    (tools / "git").chmod(0o755)
    monkeypatch.setenv("PATH", str(tools))
    assert ex.run() == 0
    assert ex.read()["harness_evals_dirty"] is dirty and ex.read()["harness_evals_commit"] == "a" * 40


def test_store_after_a_run(ex, capsys):
    ex.deliver("a", 2, sound("a"))
    ex.deliver("b", 1, sound("b"))
    ex.deliver("bad", 1, sound("bad"), {"event_count": 99})
    ex.db.parent.mkdir()
    with store.Store(ex.db):
        pass
    other = write_bundle(ex.root.parent / "other", sound("other"), manifest_changes={"schema_version": "0.2"})
    assert cli.main(["ingest", str(other), "--db", str(ex.db)]) == 0
    assert ex.run() == 1
    first = ex.read()
    with store.Store(ex.db) as db:
        assert db.query("SELECT task_id, bundle_dir FROM bundles ORDER BY task_id") == [
            {"task_id": "a", "bundle_dir": "2"}, {"task_id": "b", "bundle_dir": "1"}]
        stored = {row["event_id"] for row in db.query("SELECT event_id FROM events")}
    named = set()

    def walk(value, key=None):
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, k) if k != "events" else named.update(i for i in v.values() if i)
        elif isinstance(value, list):
            for v in value:
                named.add(v) if key == "event_ids" else walk(v)
        elif key == "event_id":
            named.add(value)
    walk(first)
    assert named and named <= stored
    capsys.readouterr()
    assert cli.main(["report", "--db", str(ex.db)]) == 0
    assert re.findall(r"^## Task `(.*)`", capsys.readouterr().out, re.M) == ["a", "b"]
    assert ex.run() == 1
    assert {**first, "made_at": 0} == {**ex.read(), "made_at": 0}


BAD_NUMBERS = [float("nan"), float("inf"), float("-inf")]


def test_reason_names_both_ids(ex, capsys):
    ex.deliver("outer-name", 1, sound("inner-name"))
    ex.deliver("good", 1, sound("good"))
    assert ex.run() == 1
    reason = ex.coverage()["outer-name"]["reason"]
    assert "inner-name" in reason and "outer-name" in reason
    assert reason in capsys.readouterr().out
    assert list(ex.tasks()) == ["good"]


def with_number(task_id, version, name, field, value):
    events = [opened(version), *hop(1, version)]
    if name == "orchestrator_run":
        events.append(ev(name, version))
    next(e for e in events if e["event"] == name)["data"][field] = value
    return number(task_id, events)


@pytest.mark.parametrize("value", BAD_NUMBERS, ids=str)
@pytest.mark.parametrize("field", ["cost_usd", "peak_context_pct"])
@pytest.mark.parametrize("version, name", [("0.1", "hop_run"), ("0.2", "hop_run"), ("0.2", "orchestrator_run")])
def test_not_finite_is_refused_and_others_go_on(ex, version, name, field, value):
    ex.deliver("bad", 1, sound("bad", version))
    ex.deliver("bad", 2, with_number("bad", version, name, field, value))
    ex.deliver("good", 1, sound("good"))
    assert ex.run() == 1
    entry = ex.coverage()["bad"]
    assert (entry["delivery"], entry["status"]) == (2, "refused")
    assert entry["manifest_sha256"] and field in entry["reason"]
    assert list(ex.tasks()) == ["good"]
    with store.Store(ex.db) as db:
        assert db.query("SELECT DISTINCT task_id FROM events") == [{"task_id": "good"}]


def test_other_commands_accept_a_number_that_is_not_finite(ex, tmp_path):
    folder = write_bundle(tmp_path / "all" / "bad", with_number("bad", "0.2", "hop_run", "cost_usd", float("nan")),
                          manifest_changes={"schema_version": "0.2"})
    db = str(tmp_path / "other.sqlite")
    assert cli.main(["validate", str(folder)]) == 0
    assert cli.main(["ingest", str(folder), "--db", db]) == 0
    assert cli.main(["rebuild", str(folder.parent), "--db", db]) == 0
    assert cli.main(["report", "--db", db]) == 0


needs_permissions = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permissions")


@needs_permissions
@pytest.mark.parametrize("mode", [0o000, 0o444, 0o111])
def test_unreadable_task_folder(ex, capsys, mode):
    ex.deliver("locked", 1, sound("locked"))
    ex.deliver("good", 1, sound("good"))
    folder = ex.traces / "locked"
    folder.chmod(mode)
    try:
        assert ex.run() == 1
    finally:
        folder.chmod(0o755)
    assert "locked: skipped" in capsys.readouterr().out
    assert list(ex.tasks()) == ["good"] and list(ex.coverage()) == ["good"]


@needs_permissions
def test_only_an_unreadable_task_touches_nothing(ex):
    ex.deliver("a", 1, sound("a"))
    assert ex.run() == 0
    before = ex.file.read_bytes(), ex.db.read_bytes()
    (ex.traces / "a").chmod(0)
    try:
        assert ex.run() == 2
    finally:
        (ex.traces / "a").chmod(0o755)
    assert (ex.file.read_bytes(), ex.db.read_bytes()) == before


@needs_permissions
def test_unreadable_delivery_is_refused(ex):
    ex.deliver("locked", 1, sound("locked"))
    ex.deliver("good", 1, sound("good"))
    folder = ex.traces / "locked" / "1"
    folder.chmod(0)
    try:
        assert ex.run() == 1
    finally:
        folder.chmod(0o755)
    assert ex.coverage()["locked"]["status"] == "refused"
    assert list(ex.tasks()) == ["good"]
