"""The shared exchange folder: finding trace deliveries, and writing the results file.

The rules both sides follow are in contracts/EXCHANGE.md. Nothing here writes outside
the results folder.
"""
import json
import os
import re
import uuid
from pathlib import Path
from typing import NamedTuple

TRACES = "traces"
RESULTS = "results"
RESULTS_FILE = "eval_results.json"
DELIVERY_NAME = re.compile(r"[1-9][0-9]*")
UNREADABLE = "the task folder cannot be read"


class Delivery(NamedTuple):
    """The highest delivery of one task."""
    task_id: str
    number: int
    path: Path

    @property
    def name(self):
        return f"{self.task_id}/{self.number}"


def visible_entries(folder):
    """What folder holds, sorted by name, without hidden names."""
    return sorted((path for path in folder.iterdir() if not path.name.startswith(".")),
                  key=lambda path: path.name)


def task_entries(task_dir):
    """What a task folder holds. Raise OSError if it cannot be listed or its entries not reached."""
    # Without search permission the names can be listed, but every entry looks like no folder.
    if not os.access(task_dir, os.R_OK | os.X_OK):
        raise PermissionError(f"no permission to read {task_dir}")
    return visible_entries(task_dir)


def find_deliveries(traces_dir):
    """(the highest Delivery of each task, [(path, why skipped)]), both sorted by task_id.

    A delivery counts whether or not it is a sound bundle: a broken highest one must be
    refused, not replaced by an older one. A task folder that cannot be read is skipped with
    the reason UNREADABLE."""
    found, skipped = [], []
    for task_dir in visible_entries(Path(traces_dir)):
        if not task_dir.is_dir():
            skipped.append((task_dir, "not a task folder"))
            continue
        try:
            entries = task_entries(task_dir)
        except OSError:
            skipped.append((task_dir, UNREADABLE))
            continue
        numbers = []
        for path in entries:
            if path.is_dir() and DELIVERY_NAME.fullmatch(path.name):
                numbers.append(int(path.name))
            else:
                skipped.append((path, "not a delivery (a folder named 1, 2, 3 and so on)"))
        if numbers:
            highest = max(numbers)
            found.append(Delivery(task_dir.name, highest, task_dir / str(highest)))
        else:
            skipped.append((task_dir, "it holds no delivery"))
    return found, skipped


def write_results(exchange_dir, data):
    """Replace the results file as a whole and return its path.

    The text goes to a hidden temporary file first, which is then renamed, so a reader never
    sees half a file. If anything fails, the earlier file stays and the temporary one is removed."""
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    folder = Path(exchange_dir) / RESULTS
    folder.mkdir(exist_ok=True)
    target = folder / RESULTS_FILE
    temporary = folder / f".{RESULTS_FILE}.{uuid.uuid4().hex}.tmp"
    try:
        temporary.write_bytes(text.encode("utf-8"))
        os.replace(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return target
