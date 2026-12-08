"""Proved module images (the port's image model, port.MODEL) and annotations."""

from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

from . import port

REPO = port.REPO
M = port.MODEL

ANNOTATIONS = REPO / "annotations"
SCOPE = M.SCOPE            # generated as 68020 code
X86_SCOPE = M.X86_SCOPE    # decoded and lifted (gate 3)


def load(ref: Path = M.REF) -> dict[str, M.Module]:
    return M.load_modules(ref)


def rows(name: str) -> list[dict]:
    """An annotation table's rows, as the port's annotation_rows hook gives them. A
    missing file is an empty table unless the port's options require it
    (port.required_annotations; the formats: the translator's ANNOTATIONS.md)."""
    f = ANNOTATIONS / name
    if not f.exists():
        if name in port.required_annotations():
            raise port.PortError(f"{f}: a required annotation file is missing")
        return []
    with f.open() as fh:
        reader = csv.DictReader(fh)
        got = [Row(f, reader.fieldnames or (), r) for r in reader]
    return port.hook("annotation_rows")(name, got)


class ColumnError(KeyError):
    """An annotation row read by a column its file lacks."""

    def __str__(self):
        return self.args[0]


class Row(dict):
    """An annotation row: a missing column is a ColumnError naming the file, the
    column and the columns it has (ANNOTATIONS.md gives each file's)."""

    def __init__(self, file, columns, data):
        super().__init__(data)
        self.file, self.columns = file, tuple(columns)

    def __missing__(self, key):
        raise ColumnError(f"{self.file}: no column {key!r} (its columns: {', '.join(self.columns)})")


# The overlay scheme (port.OPTIONS["overlays"]): with "stubs" the model's stub manager
# (overlays, STUBS, root_code_segs, ROOT_CODE_END); with "none" no overlay, no stub
# range, the root's code segments from the model's root_code_segs if it has one, else
# the MZ entry's CS, and the root code's end from its code ranges.
STUBBED = port.OPTIONS["overlays"] == "stubs"


def overlays() -> list:
    return M.overlays() if STUBBED else []


def stubs() -> tuple[int, int]:
    """The root offsets of the stub cells (empty without stubs)."""
    return M.STUBS if STUBBED else (0, 0)


def code_ranges(ovls: list) -> list:
    return M.code_ranges(ovls=ovls) if STUBBED else M.code_ranges()


def root_code_segs() -> list[int]:
    if STUBBED or hasattr(M, "root_code_segs"):
        return M.root_code_segs(M.image_file())
    return [M.mz(M.REF / M.ROOT)[2][0]]


def root_code_end(ranges: list) -> int:
    if STUBBED:
        return M.ROOT_CODE_END
    return max(r.hi for r in ranges if r.module == M.ROOT)


def smc_regions() -> dict[str, list[tuple[int, int]]]:
    out: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for r in rows("self-modifying.csv"):
        span = (int(r["first"], 16), int(r["last"], 16))
        if span not in out[r["module"]]:
            out[r["module"]].append(span)
    return out


def smc_forms() -> dict[tuple[str, int, int], list[str]]:
    """Cell forms (hex, `ww` = word read at run time) per self-modified region."""
    out: dict[tuple[str, int, int], list[str]] = defaultdict(list)
    for r in rows("self-modifying.csv"):
        if r["kind"] == "form":
            out[(r["module"], int(r["first"], 16), int(r["last"], 16))].append(r["form"])
    return out


def form_len(form: str) -> int:
    """Bytes of a form: hex with `ww` an operand word and `bb` an operand byte, or
    `@OFFSET+LEN`, LEN bytes of the image at OFFSET (a code template in the original)."""
    if form.startswith("@"):
        return int(form.split("+")[1], 16)
    return len(form.replace("ww", "0000").replace("bb", "00")) // 2


def form_bytes(form: str, data: bytes) -> bytes:
    """A form's bytes, operands as zeros (form_len)."""
    if form.startswith("@"):
        off, n = (int(x, 16) for x in form[1:].split("+"))
        return bytes(data[off:off + n])
    return bytes.fromhex(form.replace("ww", "0000").replace("bb", "00"))


def form_operands(form: str) -> list[tuple[int, int]]:
    """(position, bytes) of each run-time operand of a form (`ww` 2, `bb` 1)."""
    out, pos = [], 0
    for k in range(0, 0 if form.startswith("@") else len(form), 2):
        tok = form[k:k + 2]
        n = {"ww": 2, "bb": 1}.get(tok)
        if n:
            out.append((pos, n))
        pos += n or 1
    return out


def guard_forms() -> dict[tuple[str, int, int], list[str]]:
    """Self-modified regions whose longest form fills them: the image holds one of
    the forms, decoded as code behind an entry guard (emit.py `guard_text`). None
    under the smc_form_switch variant: every form region is entered as a whole."""
    if port.variant("smc_form_switch"):
        return {}
    return {k: v for k, v in smc_forms().items() if max(map(form_len, v)) == k[2] - k[1] + 1}


def walk_forms() -> dict[tuple[str, int, int], list[str]]:
    """The other form regions: a cell walk (smc.py), never decoded from the image."""
    g = guard_forms()
    return {k: v for k, v in smc_forms().items() if k not in g}


def walk_regions() -> dict[str, list[tuple[int, int]]]:
    out: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for mod, lo, hi in walk_forms():
        out[mod].append((lo, hi))
    return out


def runtime_bytes(traces: list[Path], scope: list[str] | None = None) -> dict[str, bytes]:
    """Module images as found in the first snapshot holding each self-modified region."""
    scope = SCOPE if scope is None else scope
    out = {}
    mods = load()
    for name, spans in smc_regions().items():
        if name not in scope:       # its regions wait until the module is in scope
            continue
        for t in traces:
            for snap in sorted(t.glob("snap-*")):
                res = M.residency(snap / "residency.csv")
                img = bytearray(mods[name].data)
                ram = (snap / "ram.bin").read_bytes()
                covered = set()
                for lo, hi, mod, off in res:
                    if mod == name:
                        n = min(hi - lo, len(img) - off)
                        img[off:off + n] = ram[lo:lo + n]
                        covered.update(range(off, off + n))
                if all(a in covered for lo, hi in spans for a in (lo, hi)):
                    out[name] = bytes(img)
                    break
            if name in out:
                break
    return out
