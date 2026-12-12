"""The store, ingest and rebuild, on synthetic bundles."""
import json
from pathlib import Path

from harness_lab import cli, store

CLEAN_COUNTS = {"meta": 1, "bundles": 1, "events": 9, "artifacts": 3, "refs": 5, "hop_workers": 1}


def ingest(db, *folders):
    return cli.main(["ingest", *[str(folder) for folder in folders], "--db", str(db)])


def rebuild(db, folder):
    return cli.main(["rebuild", str(folder), "--db", str(db)])


def counts(db):
    with store.Store(db) as opened:
        return opened.counts()


def snapshot(db):
    with store.Store(db) as opened:
        return {name: opened.query(f"SELECT * FROM {name} ORDER BY 1") for name in store.TABLES}


def test_default_store_file():
    assert store.DEFAULT_DB == Path("data") / "harness_lab.sqlite"


def test_ingest_fills_every_table(make_bundle, tmp_path):
    db = tmp_path / "data" / "store.sqlite"
    assert ingest(db, make_bundle()) == 0
    assert counts(db) == CLEAN_COUNTS


def test_ingested_rows(make_bundle, tmp_path):
    db = tmp_path / "store.sqlite"
    ingest(db, make_bundle())
    with store.Store(db) as opened:
        bundle = opened.query("SELECT * FROM bundles")[0]
        assert bundle["task_id"] == "example-task"
        assert bundle["schema_version"] == "0.1"
        assert bundle["event_count"] == 9
        assert bundle["harness_dirty"] == 0
        assert bundle["bundle_dir"] == "example-task"
        assert json.loads(bundle["events_by_type"])["gate"] == 1

        event = opened.query("SELECT * FROM events WHERE event = 'hop_run'")[0]
        assert event["line"] == 3
        assert event["hop"] == 1
        assert event["fidelity"] == "recorded"
        assert json.loads(event["data"])["turns"] == 13

        ref = opened.query("SELECT * FROM refs WHERE field = 'brief_ref'")[0]
        assert ref["path"] == "output/example/brief.md"
        assert ref["status"] == "exported"
        text = opened.query("SELECT text FROM artifacts WHERE sha256 = ?", (ref["artifact_sha256"],))
        assert text[0]["text"].startswith("Synthetic artifact for output/example/brief.md")


def test_ingesting_the_same_bundle_again_changes_nothing(make_bundle, tmp_path, capsys):
    db = tmp_path / "store.sqlite"
    folder = make_bundle()
    ingest(db, folder)
    before = snapshot(db)
    capsys.readouterr()
    assert ingest(db, folder) == 0
    assert "task example-task is already in the store; nothing changed" in capsys.readouterr().out
    assert snapshot(db) == before


def test_same_event_id_with_different_content_names_the_id(make_bundle, moved_to_task, events, tmp_path, capsys):
    db = tmp_path / "store.sqlite"
    ingest(db, make_bundle(events))
    before = snapshot(db)
    other = moved_to_task(events, "other-task")
    for moved, original in zip(other, events):
        moved["event_id"] = original["event_id"]
    capsys.readouterr()
    assert ingest(db, make_bundle(other)) == 1
    assert ("refused: event_id 00000000-0000-5000-8000-000000000001 is already in the store "
            "with different content") in capsys.readouterr().out
    assert snapshot(db) == before


def test_same_task_from_a_different_manifest_is_refused(make_bundle, edit_manifest, tmp_path, capsys):
    db = tmp_path / "store.sqlite"
    folder = make_bundle()
    ingest(db, folder)
    edit_manifest(folder, lambda manifest: manifest.update(exported_at="2026-12-02T00:00:00Z"))
    capsys.readouterr()
    assert ingest(db, folder) == 1
    assert "task example-task is already in the store from a different manifest.json" in capsys.readouterr().out


def test_bundle_with_errors_is_refused(make_bundle, tmp_path, capsys):
    db = tmp_path / "store.sqlite"
    folder = make_bundle(manifest_changes={"event_count": 99})
    assert ingest(db, folder) == 1
    assert "example-task: refused: the bundle has errors" in capsys.readouterr().out
    assert counts(db)["events"] == 0


def test_one_refused_bundle_does_not_stop_the_others(make_bundle, moved_to_task, events, tmp_path):
    db = tmp_path / "store.sqlite"
    bad = make_bundle(events, manifest_changes={"event_count": 99})
    good = make_bundle(moved_to_task(events, "other-task"))
    assert ingest(db, bad, good) == 1
    assert counts(db)["bundles"] == 1


def test_ingest_into_a_file_that_is_not_a_store_exits_2(make_bundle, tmp_path):
    db = tmp_path / "notes.txt"
    db.write_text("not a store\n", encoding="utf-8")
    assert ingest(db, make_bundle()) == 2
    assert db.read_text(encoding="utf-8") == "not a store\n"


def test_ingest_of_a_missing_bundle_exits_2_and_creates_no_store(tmp_path):
    db = tmp_path / "store.sqlite"
    assert ingest(db, tmp_path / "no-such-bundle") == 2
    assert not db.exists()


def test_rebuild_replaces_the_store_with_the_bundles(make_bundle, moved_to_task, events, bundles_dir,
                                                     tmp_path, capsys):
    db = tmp_path / "store.sqlite"
    stale = tmp_path / "elsewhere"
    stale.mkdir()
    ingest(db, make_bundle(moved_to_task(events, "old-task"), parent=stale))

    make_bundle(events)
    make_bundle(moved_to_task(events, "other-task"))
    make_bundle(events, name="example-task.replaced-20261201T120000Z")
    capsys.readouterr()

    assert rebuild(db, bundles_dir) == 0
    assert "example-task.replaced-20261201T120000Z: skipped: its manifest's task_id is example-task" in (
        capsys.readouterr().out)
    with store.Store(db) as opened:
        tasks = [row["task_id"] for row in opened.query("SELECT task_id FROM bundles ORDER BY task_id")]
        assert tasks == ["example-task", "other-task"]
        assert opened.counts()["events"] == 18


def test_rebuild_twice_gives_the_same_rows(make_bundle, bundles_dir, tmp_path):
    db = tmp_path / "store.sqlite"
    make_bundle()
    assert rebuild(db, bundles_dir) == 0
    first = snapshot(db)
    assert rebuild(db, bundles_dir) == 0
    second = snapshot(db)
    for rows in (first, second):
        for row in rows["bundles"]:
            row.pop("ingested_at")
    assert first == second


def test_rebuild_keeps_going_past_a_bad_bundle(make_bundle, moved_to_task, events, bundles_dir, tmp_path):
    db = tmp_path / "store.sqlite"
    make_bundle(events, manifest_changes={"event_count": 99})
    make_bundle(moved_to_task(events, "other-task"))
    assert rebuild(db, bundles_dir) == 1
    assert counts(db)["bundles"] == 1


def test_rebuild_refuses_to_delete_a_file_that_is_not_a_store(make_bundle, bundles_dir, tmp_path):
    db = tmp_path / "notes.txt"
    db.write_text("keep me\n", encoding="utf-8")
    make_bundle()
    assert rebuild(db, bundles_dir) == 2
    assert db.read_text(encoding="utf-8") == "keep me\n"


def test_rebuild_with_no_bundle_leaves_the_store_alone(make_bundle, tmp_path):
    db = tmp_path / "store.sqlite"
    ingest(db, make_bundle())
    empty = tmp_path / "empty"
    empty.mkdir()
    assert rebuild(db, empty) == 2
    assert counts(db) == CLEAN_COUNTS


def test_rebuild_of_a_missing_directory_exits_2(tmp_path):
    assert rebuild(tmp_path / "store.sqlite", tmp_path / "nowhere") == 2


def test_example_queries(make_bundle, tmp_path):
    db = tmp_path / "store.sqlite"
    ingest(db, make_bundle())
    with store.Store(db) as opened:
        hop_1 = opened.query(store.EXAMPLE_QUERIES["events_of_hop"], ("example-task", 1))
        assert [row["event"] for row in hop_1] == [
            "brief", "hop_run", "hop_result", "gate", "correction", "rule_change"]
        gates = opened.query(store.EXAMPLE_QUERIES["gates_of_task"], ("example-task",))
        assert [json.loads(row["data"])["decision"] for row in gates] == ["approved"]


def test_worker_of_a_hop_run_is_one_join(make_bundle, tmp_path):
    db = tmp_path / "store.sqlite"
    ingest(db, make_bundle())
    with store.Store(db) as opened:
        rows = opened.query(
            "SELECT e.event_id, w.worker FROM events e "
            "JOIN hop_workers w ON w.task_id = e.task_id AND w.hop = e.hop "
            "WHERE e.event = 'hop_run'"
        )
    assert rows == [{"event_id": "00000000-0000-5000-8000-000000000003", "worker": "developer"}]
