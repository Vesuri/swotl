"""A cache of the footprint proof's handler runs (build/irq-cache), keyed on all they read.

A handler run (irq.Handler.run) is a pure function of:
- the code that runs: the irq module as loaded (canonical or lineage_b), the modules
  it calls into (sem, ir, decode, image, port, cfg for the units' methods, this
  module), the Python version, and the port's sources and image model (port.files);
- the annotations it reads: those the irq module reads when it is imported (the
  `image.rows("...")` calls at module level and in the module's functions they call;
  a module-level call with any other argument disables the cache), every table an
  `image.rows` call reads during the run (recording, stored with the entry), and the
  root image file (image.overlays). A table read only outside the run (the proof's
  checks of compute rows, the main analysis) is no part of the key;
- the program it is given, through View: only the attributes the irq module's
  CACHE_VIEW names (VIEW by default; a read of any other fails, so a change in what
  the proof reads cannot go unkeyed), digested whole by value (`canon`: every field
  of every unit, instruction and module, recursively);
- its arguments: the handler entry and the irq module's values from lower (`extra`).

A hit is a stored entry whose key, recomputed over the tables that entry's run read,
equals the stored one: a run now would read the same tables with the same contents
from the same code and program, so it would read nothing else and give the same
footprint (the analyses do not depend on the hash seed or on what ran before them).
An entry that differs or fails to load is a miss; a run that raises stores nothing;
a load is a fresh copy (unpickled), so a consumer's change to it reaches no later
load. X86TR_IRQ_CACHE=0 disables the cache.
"""
from __future__ import annotations

import ast
import contextlib
import hashlib
import os
import pickle
import sys
from pathlib import Path

from . import image, port

VIEW = ("units", "succ", "hle", "dispatch", "indirect")
KEEP = 4                 # entries kept per handler (the newest)


def enabled() -> bool:
    return os.environ.get("X86TR_IRQ_CACHE", "1") != "0"


def directory() -> Path:
    return image.REPO / "build/irq-cache"


class View:
    """The program as a handler run sees it: `fields` (VIEW by default) and node_insn,
    nothing else."""

    def __init__(self, prog, fields=VIEW):
        object.__setattr__(self, "_fields", tuple(fields))
        for name in self._fields:
            if hasattr(prog, name):
                object.__setattr__(self, name, getattr(prog, name))

    def node_insn(self, n):
        return self.units[n[0]].insns.get(n[1])

    def __getattr__(self, name):
        raise AttributeError(f"irqcache.View: the proof reads prog.{name}, which the cache "
                             f"key does not cover (add it to irqcache.VIEW)")


def canon(x, out: list, seen: set) -> None:
    """A canonical encoding of a value: type-tagged, dicts and sets in sorted order,
    objects by their fields; anything without a stable encoding raises TypeError."""
    if x is None or isinstance(x, (bool, int, float, str, bytes)):
        out.append(f"{type(x).__name__}:{x!r}")
        return
    if isinstance(x, (bytearray, memoryview)):
        out.append(f"bytes:{bytes(x)!r}")
        return
    if isinstance(x, (tuple, list)):
        out.append(f"{type(x).__name__}[{len(x)}")
        for v in x:
            canon(v, out, seen)
        out.append("]")
        return
    if isinstance(x, (set, frozenset)):
        out.append(f"set[{len(x)}")
        out.extend(sorted(encode(v, seen) for v in x))
        out.append("]")
        return
    if isinstance(x, dict):
        out.append(f"dict[{len(x)}")
        out.extend(sorted(encode(k, seen) + "=" + encode(v, seen) for k, v in x.items()))
        out.append("]")
        return
    if id(x) in seen:
        raise TypeError(f"irqcache: a cycle through {type(x).__name__}")
    fields = getattr(x, "__dict__", None)
    slots = [s for c in type(x).__mro__ for s in getattr(c, "__slots__", ())]
    if fields is None and not slots or callable(x) and not hasattr(x, "__dataclass_fields__"):
        raise TypeError(f"irqcache: no stable encoding for {type(x).__name__}")
    seen.add(id(x))
    out.append(f"{type(x).__module__}.{type(x).__qualname__}{{")
    data = dict(fields or {})
    data.update({s: getattr(x, s) for s in slots if hasattr(x, s)})
    for k in sorted(data):
        out.append(k)
        canon(data[k], out, seen)
    out.append("}")
    seen.discard(id(x))


def encode(x, seen: set) -> str:
    out: list = []
    canon(x, out, seen)
    return "\x1f".join(out)


def program_digest(view: View) -> str:
    h = hashlib.sha256()
    for name in view.__dict__["_fields"]:
        h.update(f"\x1e{name}\x1e".encode())
        if hasattr(view, "__dict__") and name in view.__dict__:
            h.update(encode(view.__dict__[name], set()).encode())
    return h.hexdigest()


def import_tables(text: str) -> list[str] | None:
    """The tables a module reads when it is imported: its module-level `image.rows`
    calls and those of the module's functions a module-level statement names
    (transitively); None when one of those calls names no literal table."""
    tree = ast.parse(text)
    defs = {d.name: d for d in tree.body if isinstance(d, (ast.FunctionDef, ast.ClassDef))}
    todo = [d for d in tree.body if not isinstance(d, (ast.FunctionDef, ast.ClassDef))]
    for d in defs.values():     # decorators and defaults run at import too
        todo += getattr(d, "decorator_list", []) + getattr(d, "bases", [])
        if isinstance(d, ast.FunctionDef):
            todo += d.args.defaults + [x for x in d.args.kw_defaults if x is not None]
    names, seen = [], set()
    while todo:
        node = todo.pop()
        for x in ast.walk(node):
            if isinstance(x, ast.Name) and x.id in defs and x.id not in seen:
                seen.add(x.id)
                todo.append(defs[x.id])
            if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and x.func.attr == "rows" \
                    and isinstance(x.func.value, ast.Name) and x.func.value.id == "image":
                if not (x.args and isinstance(x.args[0], ast.Constant) and isinstance(x.args[0].value, str)):
                    return None
                names.append(x.args[0].value)
    return sorted(set(names))


def code_digest(irq_module) -> str | None:
    """The code part of the key with the tables the irq module reads on import, or None
    when one of those is not named."""
    from . import cfg, decode, ir, sem
    names = import_tables(Path(irq_module.__file__).read_text())
    if names is None:
        return None
    h = hashlib.sha256(f"python {sys.version}\0".encode())
    for mod in (irq_module, sem, ir, decode, image, port, cfg, sys.modules[__name__]):
        f = Path(mod.__file__)
        h.update(f"{mod.__name__}\0".encode() + f.read_bytes() + b"\0")
    for f in port.files():
        h.update(f"{f.name}\0".encode() + f.read_bytes() + b"\0")
    h.update(tables_digest(names).encode())
    root = image.M.image_file()     # the root's load image, or its file
    if not isinstance(root, (bytes, bytearray)):
        root = Path(root).read_bytes() if Path(root).exists() else b"(absent)"
    h.update(b"root\0" + bytes(root))
    return h.hexdigest()


def tables_digest(names) -> str:
    h = hashlib.sha256()
    for name in sorted(set(names)):
        f = image.ANNOTATIONS / name
        h.update(f"{name}\0".encode() + (f.read_bytes() if f.exists() else b"(absent)") + b"\0")
    return h.hexdigest()


@contextlib.contextmanager
def recording():
    """The tables `image.rows` reads meanwhile (a list, filled as they are read)."""
    read: list[str] = []
    rows = image.rows

    def logged(name, *a, **k):
        read.append(name)
        return rows(name, *a, **k)

    image.rows = logged
    try:
        yield read
    finally:
        image.rows = rows


def run(job, *args):
    """job(*args) as plain data, with the sorted tables it read: what a worker returns."""
    with recording() as read:
        data = job(*args)
    return data, sorted(set(read))


def key(code: str, program: str, entry, extra, reads=()) -> str:
    h = hashlib.sha256(f"{code}\0{program}\0{tables_digest(reads)}\0".encode())
    h.update(encode((entry, extra, tuple(sorted(set(reads)))), set()).encode())
    return h.hexdigest()


def _name(entry) -> str:
    return f"{entry[0]}+{entry[1]:05X}" if isinstance(entry, tuple) else str(entry)


def load(entry, code: str, program: str, extra):
    """The stored footprint data of a hit, or None (a miss): each stored entry's key
    recomputed over the tables its run read."""
    for f in sorted(directory().glob(f"{_name(entry)}.*.pickle"),
                    key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            stored, reads, data = pickle.loads(f.read_bytes())
        except Exception:
            continue
        if stored == key(code, program, entry, extra, reads):
            return data
    return None


def store(entry, code: str, program: str, extra, reads, data) -> None:
    k = key(code, program, entry, extra, reads)
    d = directory()
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{_name(entry)}.{k}.pickle"
    tmp = f.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_bytes(pickle.dumps((k, sorted(set(reads)), data)))
    tmp.replace(f)
    old = sorted(d.glob(f"{_name(entry)}.*.pickle"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in old[KEEP:]:        # the cache's own outputs, newest kept
        p.unlink(missing_ok=True)
