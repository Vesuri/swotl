"""A cache of the footprint proof's handler runs (build/irq-cache), keyed on all they read.

A handler run (irq.Handler.run) is a pure function of:
- the code that runs: the irq module as loaded (canonical or lineage_b), the modules
  it calls into (sem, ir, decode, image, port, cfg for the units' methods, this
  module), the Python version, and the port's sources and image model (port.files);
- the annotations: every file the irq module names in an `image.rows("...")` call
  (a call with any other argument disables the cache: it could read an unnamed file),
  and the root image file (image.overlays);
- the program it is given, through View: only the attributes in VIEW (a read of any
  other fails, so a change in what the proof reads cannot go unkeyed), digested whole
  by value (`canon`: every field of every unit, instruction and module, recursively);
- its arguments: the handler entry and the irq module's values from lower (`extra`).

A hit is the stored footprint of the same key: the run it replaces would read the
same inputs, so it would give the same footprint (the analyses do not depend on the
hash seed or on what ran before them). An entry whose stored key differs, or that
fails to load, is a miss. X86TR_IRQ_CACHE=0 disables the cache.
"""
from __future__ import annotations

import hashlib
import os
import pickle
import re
import sys
from pathlib import Path

from . import image, port

VIEW = ("units", "succ", "hle", "dispatch", "indirect")
KEEP = 4                 # entries kept per handler (the newest)
ROWS = re.compile(r"\bimage\.rows\(")
NAMED = re.compile(r"\bimage\.rows\(\"([^\"]+)\"\)")


def enabled() -> bool:
    return os.environ.get("X86TR_IRQ_CACHE", "1") != "0"


def directory() -> Path:
    return image.REPO / "build/irq-cache"


class View:
    """The program as a handler run sees it: VIEW and node_insn, nothing else."""

    def __init__(self, prog):
        for name in VIEW:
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
    for name in VIEW:
        h.update(f"\x1e{name}\x1e".encode())
        if hasattr(view, "__dict__") and name in view.__dict__:
            h.update(encode(view.__dict__[name], set()).encode())
    return h.hexdigest()


def code_digest(irq_module) -> str | None:
    """The code and annotation part of the key, or None when the irq module reads an
    annotation it does not name."""
    from . import cfg, decode, ir, sem
    text = Path(irq_module.__file__).read_text()
    names = NAMED.findall(text)
    if len(ROWS.findall(text)) != len(names):
        return None
    h = hashlib.sha256(f"python {sys.version}\0".encode())
    for mod in (irq_module, sem, ir, decode, image, port, cfg, sys.modules[__name__]):
        f = Path(mod.__file__)
        h.update(f"{mod.__name__}\0".encode() + f.read_bytes() + b"\0")
    for f in port.files():
        h.update(f"{f.name}\0".encode() + f.read_bytes() + b"\0")
    for name in sorted(set(names)):
        f = image.ANNOTATIONS / name
        h.update(f"{name}\0".encode() + (f.read_bytes() if f.exists() else b"(absent)") + b"\0")
    root = image.M.image_file()     # the root's load image, or its file
    if not isinstance(root, (bytes, bytearray)):
        root = Path(root).read_bytes() if Path(root).exists() else b"(absent)"
    h.update(b"root\0" + bytes(root))
    return h.hexdigest()


def key(code: str, program: str, entry, extra) -> str:
    h = hashlib.sha256(f"{code}\0{program}\0".encode())
    h.update(encode((entry, extra), set()).encode())
    return h.hexdigest()


def _name(entry) -> str:
    return f"{entry[0]}+{entry[1]:05X}" if isinstance(entry, tuple) else str(entry)


def load(entry, k: str):
    """The stored footprint data of key k, or None (a miss)."""
    f = directory() / f"{_name(entry)}.{k}.pickle"
    try:
        stored, data = pickle.loads(f.read_bytes())
    except Exception:
        return None
    return data if stored == k else None


def store(entry, k: str, data) -> None:
    d = directory()
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{_name(entry)}.{k}.pickle"
    tmp = f.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_bytes(pickle.dumps((k, data)))
    tmp.replace(f)
    old = sorted(d.glob(f"{_name(entry)}.*.pickle"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in old[KEEP:]:        # the cache's own outputs, newest kept
        p.unlink(missing_ok=True)
