"""Command line: validate, ingest, rebuild, report and exchange.

  python src/cli.py validate <bundle>...
  python src/cli.py ingest <bundle>... [--db <file>]
  python src/cli.py rebuild <bundles_dir> [--db <file>]
  python src/cli.py report [--db <file>] [--task <task_id>] [--out <file>]
  python src/cli.py exchange [--dir <exchange>] [--db <file>]

Exit codes: 0 clean or warnings only; 1 a check failed, or a bundle was refused or could not be read;
2 bad invocation (including a --db file that is not a harness-evals store, no store file
for report, a task that is not in the store, or an exchange folder that is not set, does not
exist or holds no delivery).
"""
import argparse
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import bundle
import exchange
import report
import results
import store
from versions import UnknownSchemaVersion

REPO_ROOT = Path(__file__).resolve().parents[1]
EXCHANGE_VARIABLE = "HARNESS_EXCHANGE_DIR"


def build_parser():
    parser = argparse.ArgumentParser(
        prog="harness_evals",
        description="Check trace export bundles and load them into the harness-evals store.",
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

    report_cmd = commands.add_parser("report", help="write the eval report (Markdown) from the store")
    report_cmd.add_argument("--db", default=str(store.DEFAULT_DB), help="store file; default %(default)s")
    report_cmd.add_argument("--task", default=None, help="report only this task_id; default every task")
    report_cmd.add_argument("--out", default=None, help="write the report to this file; default stdout")
    report_cmd.set_defaults(func=run_report)

    exchange_cmd = commands.add_parser(
        "exchange", help="evaluate the newest delivery of every task and write the results back")
    exchange_cmd.add_argument("--dir", default=None,
                              help=f"the exchange folder; default ${EXCHANGE_VARIABLE}")
    exchange_cmd.add_argument("--db", default=str(store.DEFAULT_DB),
                              help="store file, replaced; default %(default)s")
    exchange_cmd.set_defaults(func=run_exchange)
    return parser


def fail(text):
    print(f"harness_evals: error: {text}", file=sys.stderr)
    return 2


def print_check(check, name):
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


def ingest_one(db, check, name):
    """Print a check under name and ingest it if it has no errors.

    Returns why the bundle was refused, or None if it was not."""
    print_check(check, name)
    if check.errors:
        print(f"{name}: refused: the bundle has errors")
        more = len(check.errors) - 1
        return check.errors[0].text + (f" (and {more} more error(s))" if more else "")
    try:
        added = db.ingest(check)
    except store.StoreConflict as exc:
        print(f"{name}: refused: {exc}")
        return str(exc)
    if any(added.values()):
        print(f"{name}: ingested task {check.task_id}: {added['events']} event(s), "
              f"{added['artifacts']} artifact(s), {added['refs']} ref(s) added")
    else:
        print(f"{name}: task {check.task_id} is already in the store; nothing changed")
    return None


def ingest_checked(db, checks):
    """Ingest each check that has no errors; 1 if any bundle was refused, else 0."""
    reasons = [ingest_one(db, check, check.path.name) for check in checks]
    return 1 if any(reason is not None for reason in reasons) else 0


def run_validate(args):
    try:
        checks = check_all(args.bundles)
    except bundle.NotABundle as exc:
        return fail(exc)
    for check in checks:
        print_check(check, check.path.name)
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


def run_report(args):
    db = Path(args.db)
    if not db.exists():
        return fail(f"no store at {db}; run ingest or rebuild first")
    try:
        text = report.report_text(db, args.task)
    except (store.StoreError, report.NoSuchTask) as exc:
        return fail(exc)
    if args.out is None:
        print(text, end="")
        return 0
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote the report to {out}")
    return 0


def lies_inside(path, folder):
    """Whether path is somewhere below folder. Compares the folders themselves, not their
    names, because one folder can have several spellings."""
    return any(parent.exists() and parent.samefile(folder) for parent in Path(path).resolve().parents)


def git_state():
    """(commit, whether there are uncommitted changes) of this repo; (None, None) if git fails."""
    def git(*arguments):
        return subprocess.run(["git", *arguments], cwd=REPO_ROOT, check=True,
                              capture_output=True, text=True).stdout.strip()
    try:
        return git("rev-parse", "HEAD"), bool(git("status", "--porcelain"))
    except (OSError, subprocess.CalledProcessError):
        return None, None


def check_delivery(delivery):
    """The BundleCheck of a delivery. One that cannot be read, or that holds a number or a step
    list the results file cannot, gets an error, so that it does not stop the other tasks."""
    try:
        check = bundle.check_bundle(delivery.path)
    except OSError as exc:
        check = bundle.BundleCheck(delivery.path)
        check.error(f"the bundle cannot be read: {exc.strerror}")
        return check
    for line, name, field in results.not_finite(check.events):
        check.error(f"{bundle.EVENTS} line {line}: {field} of {name} is not a finite number")
    for line, name, field, fault in results.step_list_faults(check.events):
        check.error(f"{bundle.EVENTS} line {line}: {field} of {name} {fault}")
    return check


def ingest_delivery(db, delivery, check):
    """Ingest a delivery; returns why it was refused, or None if it was not."""
    if not check.errors and check.task_id != delivery.task_id:
        print_check(check, delivery.name)
        reason = f"its manifest's task_id is {check.task_id}, but its task folder is {delivery.task_id}"
        print(f"{delivery.name}: refused: {reason}")
        return reason
    return ingest_one(db, check, delivery.name)


def run_exchange(args):
    setting = os.environ.get(EXCHANGE_VARIABLE) if args.dir is None else args.dir
    if not setting:
        return fail(f"no exchange folder; give --dir or set {EXCHANGE_VARIABLE}")
    folder = Path(setting)
    traces = folder / exchange.TRACES
    if not traces.is_dir():
        return fail(f"{traces} is not a directory")
    if lies_inside(args.db, folder):
        return fail(f"the store {args.db} lies inside the exchange folder")
    deliveries, skipped = exchange.find_deliveries(traces)
    for path, reason in skipped:
        print(f"{path.relative_to(traces)}: skipped: {reason}")
    if not deliveries:
        return fail(f"no delivery in {traces}; the store and the results were not touched")

    checks = [check_delivery(delivery) for delivery in deliveries]
    try:
        store.delete_store(args.db)
    except store.StoreError as exc:
        return fail(exc)
    coverage = []
    with store.Store(args.db) as db:
        for delivery, check in zip(deliveries, checks):
            reason = ingest_delivery(db, delivery, check)
            coverage.append(results.coverage_entry(
                delivery.task_id, delivery.number, check.manifest_sha256, reason))
        inputs = db.results_inputs()

    made_at = results.utc_text(datetime.now(timezone.utc).isoformat())
    data = results.build(inputs, coverage, made_at, *git_state())
    try:
        results.check(data)
        written = exchange.write_results(folder, data)
    except (results.InvalidResults, UnknownSchemaVersion) as exc:
        print(f"harness_evals: error: the results break their schema and were not written: {exc}",
              file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"harness_evals: error: the results were not written: {exc}", file=sys.stderr)
        return 1
    refused = sum(1 for entry in coverage if entry["status"] == results.REFUSED)
    print(f"wrote the results to {written}: {len(coverage) - refused} task(s) evaluated, {refused} refused")
    unreadable = any(reason == exchange.UNREADABLE for _, reason in skipped)
    return 1 if refused or unreadable else 0


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
