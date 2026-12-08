"""Parallel parts of generation within $AMIGA_JOBS, at low priority.

`jobs()` is the job budget: $AMIGA_JOBS, else half the logical CPUs (share/env.sh's
rule), at least 1. `run(local, tasks)` runs each task (a picklable module-level
function and its picklable arguments) in a worker process while the calling process
runs `local()`, and returns local's result and the tasks' results in task order: a
merge in that order is deterministic whatever finishes first. With a budget of 1, or
one task and nothing local to overlap, everything runs here, in order.

Workers are new interpreters (`python -m translator.jobs`), never forked (no inherited
locks, threads or framework state), and the caller's main module is not re-run in
them: each imports the translator afresh from the caller's import path, unpickles its
task from stdin and pickles the result to stdout. A task rebuilds what it needs from
the project's inputs and returns plain data. Each worker lowers its priority to at
least nice 10 (AGENTS.md: other projects share the machine). The results of a task
are the same as in the calling process: the translator's analyses do not depend on
the hash seed or on what else ran before them in the process.
"""
from __future__ import annotations

import dataclasses
import os
import pickle
import subprocess
import sys
import threading
import traceback
from collections import defaultdict

NICE = 10


def jobs() -> int:
    try:
        n = int(os.environ.get("AMIGA_JOBS", ""))
    except ValueError:
        n = (os.cpu_count() or 2) // 2
    return max(1, n)


def _nice() -> None:
    try:
        now = os.nice(0)
        if now < NICE:
            os.nice(NICE - now)
    except OSError:
        pass


def run(local, tasks: list[tuple]) -> tuple:
    """(local(), [f(*args) for f, *args in tasks]), the tasks in worker processes."""
    budget = jobs()
    if budget <= 1 or not tasks or (len(tasks) == 1 and local is None):
        return (local() if local else None), [f(*args) for f, *args in tasks]
    width = max(1, min(len(tasks), budget - (1 if local else 0)))
    pending = list(enumerate(tasks))
    running: list = []
    results: list = [None] * len(tasks)
    mine = None

    def start():
        while pending and len(running) < width:
            k, task = pending.pop(0)
            proc = subprocess.Popen([sys.executable, "-m", __name__], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, env=_env())
            # the task goes in a thread: a large argument must not block on a full pipe
            data = pickle.dumps(sys.path) + pickle.dumps(task)
            feed = threading.Thread(target=_feed, args=(proc, data))
            feed.start()
            running.append((k, proc, feed))

    def finish(k, proc, feed):
        out = proc.stdout.read()
        proc.wait()
        feed.join()
        if proc.returncode:
            raise RuntimeError(f"{__name__}: worker for {tasks[k][0].__qualname__} failed (rc {proc.returncode})")
        ok, value = pickle.loads(out)
        if not ok:
            raise RuntimeError(f"{__name__}: worker for {tasks[k][0].__qualname__} failed:\n{value}")
        results[k] = value

    try:
        start()
        if local:
            mine = local()
        while running:
            finish(*running.pop(0))
            start()
    finally:
        for _, proc, _ in running:      # an error here: no worker outlives the run
            proc.kill()
            proc.wait()
    return mine, results


def _feed(proc, data: bytes) -> None:
    try:
        proc.stdin.write(data)
        proc.stdin.close()
    except BrokenPipeError:
        pass


def _env() -> dict:
    """The worker's environment: this one, with this process's import path (the
    translator package as the caller found it)."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
    return env


def _worker() -> int:
    """A worker (python -m translator.jobs): the caller's pickled sys.path, then
    (f, *args), on stdin (the path set before the task's modules load); its pickled
    (ok, result or traceback) on stdout."""
    _nice()
    sys.path[:] = pickle.load(sys.stdin.buffer)
    f, *args = pickle.load(sys.stdin.buffer)
    out = sys.stdout.buffer
    sys.stdout = sys.stderr     # the task's prints stay off the result pipe
    try:
        value = (True, f(*args))
    except Exception:
        value = (False, traceback.format_exc())
    out.write(pickle.dumps(value))
    out.flush()
    return 0


def plain(dc) -> dict:
    """A dataclass's fields as picklable data (defaultdicts as dicts, order kept)."""
    return {f.name: dict(v) if isinstance(v, defaultdict) else v
            for f in dataclasses.fields(dc) for v in (getattr(dc, f.name),)}


def restore(cls, data: dict):
    """The dataclass plain() gave, its defaultdicts rebuilt with their factories."""
    out = cls()
    for name, v in data.items():
        have = getattr(out, name)
        if isinstance(have, defaultdict):
            have.update(v)
        else:
            setattr(out, name, v)
    return out


if __name__ == "__main__":
    sys.exit(_worker())
