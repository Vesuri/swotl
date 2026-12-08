"""`python3 -m translator.gen --fresh`: whether build/gen is generated from the current inputs.

Shared by both lineages' gen.py, each passing its own inputs_digest."""

from __future__ import annotations

from pathlib import Path
from typing import Callable


def stale(out: Path, inputs_digest: Callable[[str], str]) -> list[str]:
    """The generated modules (G1 files with a `; module` header) whose `; inputs` line is
    not inputs_digest of their module now, and a note for a directory with none."""
    found, bad = 0, []
    for f in sorted(out.glob("*.s")):
        head = f.read_text(errors="replace").split("\n", 4)[:4]
        if len(head) < 3 or not head[1].startswith("; module ") or not head[2].startswith("; inputs "):
            continue
        found += 1
        module = head[1].split(maxsplit=2)[2]
        if head[2].split()[2] != inputs_digest(module):
            bad.append(f"{f.name}: generated from other inputs than the current ones")
    return bad if found else [f"{out}: no generated modules"]


def main(out: Path, inputs_digest: Callable[[str], str]) -> int:
    bad = stale(out, inputs_digest)
    for msg in bad:
        print(msg)
    if not bad:
        print(f"{out}: generated from the current inputs")
    return 1 if bad else 0
