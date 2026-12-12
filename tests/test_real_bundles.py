"""Checks against real export bundles. Skipped unless HARNESS_LAB_BUNDLES_DIR names the
directory that holds one folder per bundle (the exporter's export/ directory)."""
import os

import pytest

from harness_lab import cli, store
from harness_lab.bundle import check_bundle

BUNDLES_ENV = "HARNESS_LAB_BUNDLES_DIR"
BUNDLES_DIR = os.environ.get(BUNDLES_ENV)

pytestmark = pytest.mark.skipif(
    not BUNDLES_DIR, reason=f"set {BUNDLES_ENV} to the directory holding the export bundles"
)

KNOWN = {}  # expected totals of local bundles


def bundle_dirs():
    found, _ = cli.find_bundles(BUNDLES_DIR)
    return found


def test_every_bundle_validates_without_errors():
    folders = bundle_dirs()
    assert folders
    for folder in folders:
        check = check_bundle(folder)
        assert [str(p) for p in check.errors] == [], folder.name


def test_known_bundles_have_the_expected_counts():
    for folder in bundle_dirs():
        if folder.name in KNOWN:
            check = check_bundle(folder)
            assert len(check.events) == KNOWN[folder.name]["events"], folder.name
            assert len(check.texts) == KNOWN[folder.name]["artifacts"], folder.name


def test_rebuild_loads_every_event_and_is_repeatable(tmp_path):
    db = tmp_path / "store.sqlite"
    assert cli.main(["rebuild", BUNDLES_DIR, "--db", str(db)]) == 0
    with store.Store(db) as opened:
        first = opened.counts()
        stored = opened.query("SELECT task_id, event_count FROM bundles ORDER BY task_id")
        per_task = opened.query("SELECT task_id, COUNT(*) AS n FROM events GROUP BY task_id ORDER BY task_id")
    assert [(row["task_id"], row["event_count"]) for row in stored] == [
        (row["task_id"], row["n"]) for row in per_task]
    assert cli.main(["rebuild", BUNDLES_DIR, "--db", str(db)]) == 0
    with store.Store(db) as opened:
        assert opened.counts() == first
