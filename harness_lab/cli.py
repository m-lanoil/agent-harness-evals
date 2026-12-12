"""Command line: validate, ingest and rebuild.

  python -m harness_lab validate <bundle>...
  python -m harness_lab ingest <bundle>... [--db <file>]
  python -m harness_lab rebuild <bundles_dir> [--db <file>]

Exit codes: 0 clean or warnings only; 1 a check failed or a bundle was refused;
2 bad invocation (including a --db file that is not a harness-lab store).
"""
import argparse
import sys
from pathlib import Path

from harness_lab import bundle, store


def build_parser():
    parser = argparse.ArgumentParser(
        prog="harness_lab",
        description="Check trace export bundles and load them into the harness-lab store.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    validate = commands.add_parser("validate", help="check bundles; write nothing")
    validate.add_argument("bundles", nargs="+", metavar="bundle", help="a bundle directory")
    validate.set_defaults(func=run_validate)

    ingest = commands.add_parser("ingest", help="check bundles, then add the clean ones to the store")
    ingest.add_argument("bundles", nargs="+", metavar="bundle", help="a bundle directory")
    ingest.add_argument("--db", default=str(store.DEFAULT_DB), help="store file; default %(default)s")
    ingest.set_defaults(func=run_ingest)

    rebuild = commands.add_parser("rebuild", help="delete the store and ingest every bundle in a directory")
    rebuild.add_argument("bundles_dir", help="the directory holding one folder per bundle")
    rebuild.add_argument("--db", default=str(store.DEFAULT_DB), help="store file; default %(default)s")
    rebuild.set_defaults(func=run_rebuild)
    return parser


def fail(text):
    print(f"harness_lab: error: {text}", file=sys.stderr)
    return 2


def print_check(check):
    name = check.path.name
    for problem in check.problems:
        print(f"{name}: {problem}")
    for ref in check.recorded:
        print(f"{name}: recorded: {ref.field} of event_id {ref.event_id} is {ref.status} ({ref.path})")
    print(f"{name}: {len(check.errors)} error(s), {len(check.warnings)} warning(s), "
          f"{len(check.recorded)} recorded ref(s)")


def check_all(paths):
    """A BundleCheck per path. Raise NotABundle before checking anything if one is not a directory."""
    for path in paths:
        if not Path(path).is_dir():
            raise bundle.NotABundle(f"{path} is not a directory")
    return [bundle.check_bundle(path) for path in paths]


def ingest_checked(db, checks):
    """Ingest each check that has no errors; 1 if any bundle was refused, else 0."""
    refused = False
    for check in checks:
        print_check(check)
        name = check.path.name
        if check.errors:
            print(f"{name}: refused: the bundle has errors")
            refused = True
            continue
        try:
            added = db.ingest(check)
        except store.StoreConflict as exc:
            print(f"{name}: refused: {exc}")
            refused = True
            continue
        if any(added.values()):
            print(f"{name}: ingested task {check.task_id}: {added['events']} event(s), "
                  f"{added['artifacts']} artifact(s), {added['refs']} ref(s) added")
        else:
            print(f"{name}: task {check.task_id} is already in the store; nothing changed")
    return 1 if refused else 0


def run_validate(args):
    try:
        checks = check_all(args.bundles)
    except bundle.NotABundle as exc:
        return fail(exc)
    for check in checks:
        print_check(check)
    return 1 if any(check.errors for check in checks) else 0


def run_ingest(args):
    try:
        checks = check_all(args.bundles)
    except bundle.NotABundle as exc:
        return fail(exc)
    try:
        db = store.Store(args.db)
    except store.StoreError as exc:
        return fail(exc)
    with db:
        return ingest_checked(db, checks)


def find_bundles(folder):
    """(bundle directories to ingest, [(directory, why skipped)]), sorted by name.

    A bundle is a subdirectory holding manifest.json. Hidden directories are ignored. A
    directory whose name is not its manifest's task_id (for example a copy the exporter
    moved aside as <task_id>.replaced-<time>) is skipped."""
    found, skipped = [], []
    for path in sorted(Path(folder).iterdir()):
        if not path.is_dir() or path.name.startswith(".") or not (path / bundle.MANIFEST).is_file():
            continue
        task_id = bundle.manifest_task_id(path)
        if task_id is not None and task_id != path.name:
            skipped.append((path, f"its manifest's task_id is {task_id}"))
            continue
        found.append(path)
    return found, skipped


def run_rebuild(args):
    folder = Path(args.bundles_dir)
    if not folder.is_dir():
        return fail(f"{folder} is not a directory")
    found, skipped = find_bundles(folder)
    for path, reason in skipped:
        print(f"{path.name}: skipped: {reason}")
    if not found:
        return fail(f"no bundle (a folder holding {bundle.MANIFEST}) in {folder}; the store was not touched")
    checks = [bundle.check_bundle(path) for path in found]
    try:
        store.delete_store(args.db)
    except store.StoreError as exc:
        return fail(exc)
    with store.Store(args.db) as db:
        return ingest_checked(db, checks)


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)
