"""IRQ0 handler footprint proof (the second lineage, port.VARIANTS "lineage_b"): gen
time, generated code unchanged.

Handler: from the guest handler of IVT 08h (annotations/entries.csv, "INT 08h
handler") over its CFG with callees inlined (a context is the call stack), an
abstract interpretation of the lifted IR (translator/sem.py). Values: constants,
unsigned ranges, the interrupted registers (whole or halves), entry SP plus a
displacement, segment classes, words loaded through a displacement (typed by it).
States per context and instruction are partitioned by the index and segment
registers (SIGNATURES), joined within a partition and widened after WIDEN changes.
Segment classes: the link paragraphs relocated constants name (four hex digits in
the root's link space, `A` and four in the driver's, at DRVSEG), `G` (the driver's
DS: the word GAME_DS_SLOT its install stores), `S` (song data: segments of
the song pointers SEGMENT_WORDS and SEGMENT_LOADS name, huge pointers with their 1000h
carries), `BDA` (the BIOS tick the BIOS chain runs, rt_bios_int08), `IVT` (the vector
table, paragraph 0: the segment 0 constants IVT_SEGMENTS name: a device's vector
install and restore), `K` (the interrupted stack), `NULL`
(a null far pointer's segment, never dereferenced).
Calls the handler reaches through a pointer follow their traced targets
(annotations/irq-hooks.csv), or the one target a CONST_TABLES word gives (the driver
image's, a known index; I3 fails any write into those tables), and proved switch tables
all entries; a call on a deferred path stops (annotations/irq-stops.csv). A register
half keeps a known low byte under an unknown high byte (`q`). Unsigned and equality branches
after cmp r16,imm narrow the register on each edge. Indexed offsets are ranges; loads of annotations/irq-bounds.csv variables
take its bounds, as does a load at one known address of a variable it bounds (an
indexed table word), and accesses of a class with an extent row (`*`) are clamped to it
(I3's monitor checks every handler access against the footprint and every read of a
bounded variable against its bound). Ranges add and subtract modulo 2^w. A call site
already on the call stack (a re-entry: the song interpreter through a queued seek) is
followed SELF_DEPTH levels; deeper is an exit row (I3: same instructions and classes,
the stack depth checked).
Proved, else Violation: no interrupted register, flag or stack word is read but
to save it (a push or its copy), no unwritten word of the handler's stack area and no
stack address is stored outside it, every exit (IRET, or the chain to the BIOS
handler with the frame in place) has every register, SP and the frame as on entry,
no DF read, every port in PORTS, no software interrupt or indirect
transfer but the BIOS chain. A possible divide fault is listed (runtime row).

Main code: a forward analysis over emit.Program's graph from the MZ entry with the
DOS state; the IRQ0 handler entry is not main code. States are kept per context
(function entry, entry DS, entry SS): a call enters its targets' contexts, a return
site joins the caller's stack and BP with the callee context's state at its returns
(DS and the rest), so a function entered with several DS values is classified once
per value. State: segment registers, the general registers as constants (byte
halves too), the stack since the function entry (push/pop, `mov bp,sp`/`mov sp,bp`,
SP adjustments), IF and the STI shadow, and code-segment words stored on the path
(`mov cs:[x],ds` ... `mov ds,cs:[x]`; killed by stores that may overlap them, an
indexed writer by its self-modifying.csv region, else all). Unresolved transfers
reach their traced targets (indirect.csv); an untraced call keeps DS (MS C; I3's
monitor checks); INT 21h AH=4Ch ends a path. annotations/irq-ds.csv declares
entries that return the caller's DS where the analysis cannot see it. Constant-
address word stores give memory slots (resolved by iteration; G is the slot
GAME_DS_SLOT and must resolve). Each access of a reached instruction is masked (IF = 0
or STI shadow in every context: no delivery before it), disjoint (known address
outside the footprint), sync (may meet it: a read of a handler-written byte, a
write of a handler-accessed byte, a handler port; an indexed access whose
displacement lies in a footprint interval of its segment) or monitored (segment or
offset unknown, or not reached; host runs check them, I3; annotations/irq-sync.csv
declares the ones they found meeting it: sync for the declared span); the worst
context counts. Song segments (S) are only located at run time (I3). A sync access to a
handler-written byte must lower to one 68k instruction that touches memory (or a
load and a CAS store that retries on change), no
compute row may contain a sync access, and every main write of a bounded G
variable must keep its irq-bounds.csv bound, else Violation.
Output build/gen/irq-footprint.csv: kind (mem, port, if, hook, runtime, exit, extent,
stack, sync, shadow: a main instruction every state of which is in an STI's shadow),
class, first, last, access, where.
"""

from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace

from . import image, irqcache, jobs, port
from .decode import Far, Imm, Mem, Reg
from .ir import FLAG_KINDS, T, mask
from .lower import CC_READS, DRVSEG, LOADSEG
from .sem import lift

M = image.M
DRIVER = port.get("DRIVER")          # the translated loaded driver, relocated at DRVSEG (or None)
# Ports a handler may touch (irq-ports.csv: port -> name), and the ones whose writes
# reach a device model (`device`, rt_out8)
PORTS = {int(r["port"], 16): r["name"] for r in image.rows("irq-ports.csv")}
DEVICE_PORTS = tuple(int(r["port"], 16) for r in image.rows("irq-ports.csv") if r["device"])
BIOS_TICK = ("BDA", 0x6C, 0x70)      # rt_bios_int08: tick dword, midnight byte (0040:006C)
BIOS_ENTRY = port.get("BIOS_ENTRY")  # indirect.csv target of the chain
# The port's tables (port.irq_facts): GAME_DS_SLOT (module, paragraph, displacement) of
# the word that holds the driver's DS (class G); SEGMENT_WORDS (class, displacement) ->
# the class of the segment the word holds; CLASS_ALIAS class -> class; SEGMENT_LOADS
# (module, offset) -> the class of the segment word an indexed load reads; IVT_SEGMENTS
# the (module, offset) of each `mov es,ax` with AX = 0 that addresses the vector table;
# DEAD_READS (module, offset) -> the value of a read whose value reaches no use;
# CONST_TABLES (class, first, last) -> reason, words the driver image initialises and no
# code writes; CONST_BASE class -> its offset in the driver image.
_F = port.need("irq_facts")()
GAME_DS_SLOT = _F["GAME_DS_SLOT"]
SEGMENT_WORDS = _F["SEGMENT_WORDS"]
GAME_DS_PARA = _F["GAME_DS_PARA"]
CLASS_ALIAS = _F["CLASS_ALIAS"]
SEGMENT_LOADS = _F["SEGMENT_LOADS"]
IVT_SEGMENTS = _F["IVT_SEGMENTS"]
DEAD_READS = _F["DEAD_READS"]
CONST_TABLES = _F["CONST_TABLES"]
CONST_BASE = _F["CONST_BASE"]
SIGNATURES = 64                      # signatures per context and instruction before joining
WIDEN = 6                            # joins that change a joined state before widening
# A segment plus a carry keeps its class (port.VARIANTS "irq_huge_pointers")
HUGE = port.variant("irq_huge_pointers")
# A known low byte under an unknown high byte stays a half (`q`; port.VARIANTS
# "irq_known_low_byte"), else the word is a range
HALVES = port.variant("irq_known_low_byte")
SELF_DEPTH = 1                       # levels of one call site the proof follows (re-entry: an exit row)
REGS = ("ax", "bx", "cx", "dx", "si", "di", "bp", "sp", "cs", "ds", "es", "ss", "flagsx")
HALF = {"al": ("ax", 0), "ah": ("ax", 1), "bl": ("bx", 0), "bh": ("bx", 1),
        "cl": ("cx", 0), "ch": ("cx", 1), "dl": ("dx", 0), "dh": ("dx", 1)}
FLAGS = ("CF", "PF", "AF", "ZF", "SF", "TF", "IF", "DF", "OF")
X = ("x",)
NULL = "NULL"     # segment 0 of a null far pointer joined with a segment: never dereferenced
TAINT = ("e", "h", "p", "x")


class Violation(Exception):
    pass


def hooks() -> dict[tuple[str, int], list[tuple[str, int]]]:
    """irq-hooks.csv: indirect calls the handler reaches -> the targets the generated
    call dispatches to (indirect.csv's switch and traced targets, as emit.py reads
    them); it stops on any other (emit.py), so the proof follows exactly these."""
    def targets(r):
        return list(dict.fromkeys((t.split("+")[0], int(t.split("+")[1], 16))
                                  for col in ("switch_targets", "traced_targets")
                                  for t in r[col].split() if t != "(isr)"))
    listed = {(r["module"], int(r["offset"], 16)): targets(r) for r in image.rows("indirect.csv")}
    out = {}
    for r in image.rows("irq-hooks.csv"):
        n = (r["module"], int(r["offset"], 16))
        if not listed.get(n):
            raise Violation(f"irq-hooks.csv: {site(n)} has no targets in indirect.csv")
        out[n] = listed[n]
    return out


def stops() -> set[tuple[str, int]]:
    """irq-stops.csv: calls the handler may reach whose path is deferred; the generated
    call stops (emit.py) and the proof ends the path there."""
    return {(r["module"], int(r["offset"], 16)) for r in image.rows("irq-stops.csv")}


def bounds() -> dict[tuple[str, int, int], tuple[int, int]]:
    """(class, variable, width) -> (lo, hi): a load through the variable's displacement."""
    return {(r["class"], int(r["variable"], 16), int(r["width"])): (int(r["lo"], 16), int(r["hi"], 16))
            for r in image.rows("irq-bounds.csv") if r["variable"] != "*"}


def extents() -> dict[str, tuple[int, int]]:
    """class -> (lo, hi): the offsets every handler access of the class lies in (variable
    `*`); a wider access range is clamped and listed (extent rows; I3 checks)."""
    return {r["class"]: (int(r["lo"], 16), int(r["hi"], 16))
            for r in image.rows("irq-bounds.csv") if r["variable"] == "*"}


def declared_sync() -> dict[tuple[str, int], list[tuple[str, int, int, str]]]:
    """(module, offset) -> [(class, first, last, access)]: monitored accesses that the
    host runs found meeting the footprint (irq-sync.csv, I3); sync for that span."""
    out = defaultdict(list)
    for r in image.rows("irq-sync.csv"):
        out[(r["module"], int(r["offset"], 16))].append(
            (r["class"], int(r["first"], 16), int(r["last"], 16), r["access"]))
    return dict(out)


def base(mod: str) -> int:
    """The run-time segment a module's link paragraphs add (emit.loadseg)."""
    return DRVSEG if mod == DRIVER else LOADSEG


def para_name(mod: str, para: int) -> str:
    """A link paragraph's class: four hex digits in the root's link space, `A`
    and four in the driver's (lin_class adds base())."""
    return f"{'A' if mod == DRIVER else ''}{para:04X}"

# -- abstract values -----------------------------------------------------------
def rng(v, w):
    """(lo, hi) of a handler-defined value, else None."""
    k = v[0]
    if k == "c":
        return v[1] & mask(w), v[1] & mask(w)
    if k == "r":
        return (v[1], v[2]) if v[2] <= mask(w) else (0, mask(w))
    if k in ("l", "s"):
        return 0, mask(w)
    if k == "q":
        a, b = rng(v[1], 8), rng(v[2], 8)
        return (a[0] | b[0] << 8, a[1] | b[1] << 8) if w == 16 else a
    return None


def mk(lo, hi, w):
    if lo < 0 or hi > mask(w):
        return ("r", 0, mask(w))
    return ("c", lo) if lo == hi else ("r", lo, hi)


def wrap(lo, hi, w):
    """mk of lo..hi modulo 2^w: an interval wholly below 0 or above the mask is the
    same interval shifted by the modulus (cmp byte [v],2 of a 0..1 variable: 254..255,
    ZF clear); one that straddles either end is every value."""
    m = mask(w) + 1
    if hi < 0 or lo >= m:
        k = lo // m
        lo, hi = lo - k * m, hi - k * m
    return mk(lo, hi, w)


def split(v, k):
    t = v[0]
    if t == "c":
        return ("c", v[1] >> 8 * k & 0xFF)
    if t == "r":
        return mk(v[1] >> 8 * k if k else v[1], v[2] >> 8 * k if k else v[2], 8) if k or v[2] < 256 \
            else ("r", 0, 0xFF)
    if t == "e":
        return ("h", v[1], k)
    if t in ("p", "q"):
        return v[1 + k]
    if t in ("l", "s"):
        return ("r", 0, 0xFF)
    return X


def combine(lo, hi):
    if lo[0] == "c" and hi[0] == "c":
        return ("c", lo[1] | hi[1] << 8)
    if lo[0] == "h" and hi[0] == "h" and lo[1] == hi[1] and (lo[2], hi[2]) == (0, 1):
        return ("e", lo[1])
    if lo[0] in TAINT or hi[0] in TAINT:
        return ("p", lo, hi)
    if lo[0] == "c" and hi[0] != "c" and HALVES:
        return ("q", lo, hi)    # a known low byte the range would lose (mov al,[bp+7]; cbw in
                                # a register that held a segment); a known high byte stays a range
    a, b = rng(lo, 8), rng(hi, 8)
    return mk(a[0] | b[0] << 8, a[1] | b[1] << 8, 16)


def join8(a, b):
    if a == b:
        return a
    if a[0] in TAINT or b[0] in TAINT:
        return X
    x, y = rng(a, 8), rng(b, 8)
    return mk(min(x[0], y[0]), max(x[1], y[1]), 8)


def join(a, b):
    if a == b:
        return a
    if a[0] == "s" and b[0] == "s":
        return ("s", a[1] | b[1])
    if {a[0], b[0]} == {"s", "c"} and (a if a[0] == "c" else b)[1] == 0:
        return ("s", (a if a[0] == "s" else b)[1] | {NULL})    # a null far pointer's segment
    if a[0] == "F" or b[0] == "F":
        return X        # two different saved FLAGS: a POPF of the join fails
    if a[0] in ("e", "p", "q") or b[0] in ("e", "p", "q"):
        return combine(join8(split(a, 0), split(b, 0)), join8(split(a, 1), split(b, 1)))
    if a[0] in TAINT or b[0] in TAINT or a[0] in ("sp", "s") or b[0] in ("sp", "s"):
        return X
    x, y = rng(a, 16), rng(b, 16)
    return mk(min(x[0], y[0]), max(x[1], y[1]), 16)


def widen(v):
    return ("r", 0, 0xFFFF) if v[0] in ("r", "q") else v


@dataclass
class Footprint:
    mem: dict = field(default_factory=lambda: defaultdict(set))   # (cls, lo, hi, 'r'|'w') -> sites
    ports: dict = field(default_factory=lambda: defaultdict(set))
    ifs: dict = field(default_factory=lambda: defaultdict(set))   # value -> sites
    hooks: dict = field(default_factory=lambda: defaultdict(set))
    exits: dict = field(default_factory=lambda: defaultdict(set))
    runtime: dict = field(default_factory=lambda: defaultdict(set))
    clamped: dict = field(default_factory=lambda: defaultdict(set))   # class -> sites (extents)
    huge: dict = field(default_factory=lambda: defaultdict(set))      # class -> segment arithmetic sites
    depth: int = 0
    nodes: set = field(default_factory=set)
    errors: list = field(default_factory=list)

def site(n) -> str:
    return f"{n[0]}+{n[1]:05X}"


# -- handler interpretation ----------------------------------------------------
class _Path:
    """One state while interpreting an instruction's ops."""

    def __init__(self, regs, flags, slots):
        self.regs, self.flags, self.slots = dict(regs), dict(flags), dict(slots)
        self.t = {}

    def freeze(self):
        return (tuple(self.regs[r] for r in REGS), tuple(self.flags.get(f) for f in FLAGS),
                tuple(sorted(self.slots.items())))


def thaw(st):
    regs, flags, slots = st
    return _Path(dict(zip(REGS, regs)), {f: v for f, v in zip(FLAGS, flags) if v is not None},
                 dict(slots))


def join_states(a, b):
    regs = a[0] if a[0] == b[0] else tuple(join(x, y) for x, y in zip(a[0], b[0]))
    flags = tuple(None if x is None or y is None else x if x == y
                  else X if x[0] in TAINT or y[0] in TAINT else ("r", 0, 1)
                  for x, y in zip(a[1], b[1]))
    if a[2] == b[2] and not any(w == 8 for _, (w, _v) in a[2]):
        return regs, flags, tuple(sorted(a[2]))     # equal word slots: no split, each its own join
    sa, sb = dict(a[2]), dict(b[2])
    # a word slot one side wrote a byte of: both sides as bytes. Each pass splits the
    # words of p (as they were when it began, in order) that meet a byte of q; only p
    # changes in it, so q's bytes are fixed for the pass. No byte on either side: none.
    split_any = False
    if any(w == 8 for w, _ in sa.values()) or any(w == 8 for w, _ in sb.values()):
        for _ in range(2):
            for p, q in ((sa, sb), (sb, sa)):
                qb = {k for k, (w, _) in q.items() if w == 8}
                if not qb:
                    continue
                for d, v in [(d, v) for d, (w, v) in p.items()
                             if w == 16 and (d in qb or d + 1 in qb)]:
                    p[d], p[d + 1] = (8, split(v, 0)), (8, split(v, 1))
                    split_any = True
    if not split_any:
        # the same slots on both sides (offsets and widths): pairwise, in offset order
        xs, ys = sorted(sa.items()), sorted(sb.items())
        if len(xs) == len(ys) and all(x[0] == y[0] and x[1][0] == y[1][0] for x, y in zip(xs, ys)):
            return regs, flags, tuple([x if x == y else (x[0], (x[1][0], (join if x[1][0] == 16 else join8)(
                x[1][1], y[1][1]))) for x, y in zip(xs, ys)])
    slots = []
    for d, (w, v) in sorted(sa.items()):
        o = sb.get(d)
        if o is not None and o[0] == w:     # join and join8 of equal values: the value
            slots.append((d, (w, v if v == o[1] else (join if w == 16 else join8)(v, o[1]))))
    return regs, flags, tuple(slots)


SIG = tuple(REGS.index(r) for r in ("cx", "bx", "si", "di", "sp", "ds", "es"))


def signature(s):
    """States join only with states of equal loop registers (constants) and segments."""
    return tuple(s[0][k] if s[0][k][0] in ("c", "s", "sp") else s[0][k][0] for k in SIG)


def widen_state(old, new):
    """Widen the values that grew."""
    slots = dict(old[2])
    return (tuple(v if v == o else widen(v) for o, v in zip(old[0], new[0])), new[1],
            tuple((d, (w, v if slots.get(d) == (w, v) else widen(v))) for d, (w, v) in new[2]))


class Handler:
    def __init__(self, prog, entry=None):
        self.prog = prog
        self._preds = None
        rows = [r for r in image.rows("entries.csv") if r["reason"].startswith("INT 08h handler")
                and r["module"] in image.SCOPE]
        if entry is None:
            if len(rows) != 1:
                raise Violation("entries.csv: one INT 08h handler row expected")
            entry = (rows[0]["module"], int(rows[0]["offset"], 16))
        self.entry = entry
        self.mod = entry[0]
        u = prog.units[self.mod]
        self.code_para = u.cs[entry[1]]
        self.bounds = bounds()
        self.stops = stops()
        self.extents = extents()
        self.fp = Footprint()
        self.chains = {(r["module"], int(r["offset"], 16)) for r in image.rows("indirect.csv")
                       if f"-+0x{BIOS_ENTRY:x} (isr)" in r["traced_targets"]}
        self.hooks = hooks()

    def err(self, n, msg):
        self.fp.errors.append(f"{site(n)}: {msg}")

    def para_class(self, n, para):
        m = self.prog.units[n[0]].module
        lo, hi = getattr(m, "link_lo", 0), getattr(m, "link_hi", 0)
        if para == self.prog.units[n[0]].cs[n[1]] or para * 16 < len(m.data) \
                or lo <= para * 16 < hi:    # its load image (an overlay's: in its link space)
            return ("s", frozenset({para_name(n[0], para)}))
        self.err(n, f"relocated segment {para:04X} outside {n[0]}")
        return X

    def run(self) -> Footprint:
        regs = {r: ("e", r) for r in REGS}
        regs["cs"] = ("s", frozenset({para_name(self.mod, self.code_para)}))
        regs["sp"] = ("sp", 0)
        flags = {"IF": ("c", 0), "TF": ("c", 0)}
        slots = {0: (16, ("e", "ip")), 2: (16, ("e", "cs")), 4: (16, ("e", "fl"))}
        start = _Path(regs, flags, slots).freeze()
        key0 = ((), self.entry)
        states: dict = {key0: {signature(start): start}}
        changes: Counter = Counter()
        done: dict = defaultdict(set)
        work, queued = [key0], {key0}
        while work:
            key = work.pop()
            queued.discard(key)
            ctx, n = key
            for st in [s for s in states[key].values() if s not in done[key]]:
                done[key].add(st)
                for nctx, nn, ns in self.step(ctx, n, st):
                    k2 = (nctx, nn)
                    have = states.setdefault(k2, {})
                    sig = signature(ns)
                    if len(have) >= SIGNATURES and sig not in have:
                        sig = None      # too many: one joined state
                        if None not in have:
                            base = ns
                            for v in have.values():
                                base = join_states(base, v)
                            have.clear()
                            have[None] = base
                    old = have.get(sig)
                    if old is not None:
                        new = join_states(old, ns)
                        if new == old:
                            continue
                        changes[(k2, sig)] += 1
                        if changes[(k2, sig)] > WIDEN:
                            new = widen_state(old, new)
                        ns = new
                    have[sig] = ns
                    if k2 not in queued:
                        queued.add(k2)
                        work.append(k2)
        return self.fp

    # one instruction from one state: [(ctx, node, state)]
    def step(self, ctx, n, st):
        prog = self.prog
        mod, off = n
        u = prog.units[mod]
        i = u.insns.get(off)
        if i is None:
            self.err(n, "flow outside decoded code")
            return []
        self.fp.nodes.add(n)
        fall = (mod, off + i.size)
        p = thaw(st)
        if i.op == "iret":
            return self.iret(n, p)
        if i.op == "jmpf" and isinstance(i.operands[0], Mem):
            return self.chain(n, i, p)
        if i.op in ("pushf", "popf"):
            return self.flags_word(ctx, n, i, p, fall)
        out = self.step_ops(ctx, n, i, p, u, fall)
        return self.narrow(n, i, fall, out)

    def flags_word(self, ctx, n, i, p, fall):
        """PUSHF saves the handler's own flags (a FLAGS token: each flag's value and
        flagsx), POPF of that token restores them (a device driver's far entry); a POPF of any other word is a violation."""
        sp = p.regs["sp"]
        if sp[0] != "sp":
            self.err(n, f"{i.op} with SP {sp}")
            return []
        if i.op == "pushf":
            token = ("F", tuple(p.flags.get(f) for f in FLAGS), p.regs["flagsx"])
            self.access(n, p, p.regs["ss"], ("sp", sp[1] - 2), 16, "w", token)
            p.regs["sp"] = ("sp", sp[1] - 2)
            return [(ctx, fall, p.freeze())]
        v = self.access(n, p, p.regs["ss"], sp, 16, "r")
        if v[0] != "F":
            self.err(n, f"POPF of {v}, not a word PUSHF saved")
            return []
        p.flags = {f: x for f, x in zip(FLAGS, v[1]) if x is not None}
        p.regs["flagsx"] = v[2]
        iv = p.flags.get("IF")
        self.fp.ifs[iv[1] if iv and iv[0] == "c" else "?"].add(site(n))
        p.regs["sp"] = ("sp", sp[1] + 2)
        return [(ctx, fall, p.freeze())]

    # the only predecessor of each node (prog.succ), for branch narrowing
    def single_pred(self, n):
        if self._preds is None:
            preds = defaultdict(set)
            for a, ss in self.prog.succ.items():
                for b in ss:
                    if isinstance(b, tuple):
                        preds[b].add(a)
            self._preds = {b: next(iter(a)) for b, a in preds.items() if len(a) == 1}
        return self._preds.get(n)

    def narrow(self, n, i, fall, out):
        """An unsigned or equality jcc whose only predecessor is cmp r16,imm (its
        flags): the register's range on each edge (a bounded index: cmp bx,4; jae;
        ... [bx+d]; a request code: cmp di,0Fh; jne)."""
        if i.op != "jcc" or i.cc not in ("b", "ae", "a", "be", "e", "ne") or not out:
            return out
        prev = self.single_pred(n)
        c = self.prog.node_insn(prev) if prev and prev[0] == n[0] else None
        if c is None or c.op != "cmp" or prev[1] + c.size != n[1] \
                or not isinstance(c.operands[0], Reg) or c.operands[0].width != 16 \
                or c.operands[0].name not in REGS or not isinstance(c.operands[1], Imm):
            return out
        r, k = c.operands[0].name, c.operands[1].value & 0xFFFF
        full = (0, 0xFFFF)      # r != k: a range only where k is an end
        taken = {"b": (0, k - 1), "ae": (k, 0xFFFF), "a": (k + 1, 0xFFFF), "be": (0, k),
                 "e": (k, k), "ne": full}[i.cc]
        other = {"b": (k, 0xFFFF), "ae": (0, k - 1), "a": (0, k), "be": (k + 1, 0xFFFF),
                 "e": full, "ne": (k, k)}[i.cc]
        res = []
        for ctx, nn, st in out:
            lo, hi = other if nn == fall else taken
            q = thaw(st)
            v = q.regs[r]
            if v[0] in ("c", "r", "l"):
                x = rng(v, 16)
                if (lo, hi) == full and i.cc in ("e", "ne"):
                    if x[0] == x[1] == k:
                        continue        # r == k cannot take the != edge
                    if x[0] == k:
                        x = (k + 1, x[1])
                    elif x[1] == k:
                        x = (x[0], k - 1)
                lo, hi = max(lo, x[0]), min(hi, x[1])
                if lo > hi:
                    continue        # the edge cannot be taken with this value
                if v[0] != "l" or (lo, hi) != (0, 0xFFFF):
                    q.regs[r] = mk(lo, hi, 16)
                st = q.freeze()
            res.append((ctx, nn, st))
        return res

    def step_ops(self, ctx, n, i, p, u, fall):
        prog = self.prog
        mod, off = n
        out = []
        for q, ex in self.ops(n, i, p, u):
            kind = ex[0]
            if kind == "fall":
                out.append((ctx, fall, q.freeze()))
            elif kind == "jump":
                t = ex[1]
                if isinstance(t, int):
                    ip = t
                elif t[0] == "c":
                    ip = t[1]
                elif prog.indirect.get(n, ([], []))[0]:
                    # a proved switch table: every entry (the generated jump stops
                    # outside the table)
                    out.extend((ctx, tgt, q.freeze()) for tgt in prog.indirect[n][0])
                    continue
                else:
                    self.err(n, "indirect jump")
                    continue
                out.append((ctx, (mod, u.off_of(u.cs[off], ip, off)), q.freeze()))
            elif kind in ("call", "callf"):
                if n in self.stops:
                    self.fp.exits["stop (irq-stops.csv)"].add(site(n))
                    continue
                if n in self.hooks:
                    targets = self.hooks[n]    # irq-hooks.csv: other targets stop
                    t = ex[1] if kind == "call" else None
                    ip = t if isinstance(t, int) else t[1] if isinstance(t, tuple) and t[0] == "c" else None
                    if ip is not None:         # a known target (a CONST_TABLES word)
                        one = (mod, u.off_of(u.cs[off], ip, off))
                        if one not in targets:
                            self.err(n, f"calls {site(one)}, not a target indirect.csv lists")
                            continue
                        targets = [one]
                elif kind == "call":
                    t = ex[1]
                    if not isinstance(t, int):
                        self.err(n, "indirect call")
                        continue
                    targets = [(mod, u.off_of(u.cs[off], t, off))]
                elif off in u.far_targets:
                    targets = [u.far_targets[off]]
                else:
                    self.err(n, "far call outside the scope")
                    continue
                if ctx.count(fall) >= SELF_DEPTH:
                    # a song marker (7Dh/40h, +03560 -> +02BBA) releases the requests
                    # main code queued for it (G:0EE8, 64 entries), and a queued seek
                    # (+01B04) re-runs the interpreter (+02D74), whose markers may release
                    # more: the tick re-enters it as deep as the queue goes. The proof
                    # follows SELF_DEPTH levels; a deeper one runs the same instructions
                    # over the same classes, each access checked against the footprint by
                    # I3's monitor, below the proved stack depth, which it fails (K)
                    self.fp.exits[f"call nested beyond {SELF_DEPTH} levels (I3: stack depth)"].add(site(n))
                    continue
                for target in targets:
                    if kind == "callf":     # the callee's CS (its retf pops the pushed one)
                        q.regs["cs"] = ("s", frozenset({para_name(target[0], prog.units[target[0]].cs[target[1]])}))
                    out.append((ctx + (fall,), target, q.freeze()))
            elif kind == "jumpf" and off in u.far_targets:
                out.append((ctx, u.far_targets[off], q.freeze()))
            elif kind == "fault":
                self.fp.runtime[f"fault {ex[1]:02X}h (divide error: guest INT 00h at interrupt level)"].add(site(n))
            elif kind in ("ret", "retf"):
                if not ctx:
                    self.err(n, "return with an empty call stack")
                    continue
                want = ctx[-1]
                ip = ex[-1]
                if ip != ("c", prog.units[want[0]].ip_of(want[1])):
                    self.err(n, f"return to {ip}, not {site(want)}")
                    continue
                if kind == "retf":          # the caller's CS (a hook's callee had its own)
                    q.regs["cs"] = ("s", frozenset({para_name(want[0], prog.units[want[0]].cs[want[1]])}))
                out.append((ctx[:-1], want, q.freeze()))
            else:
                self.err(n, f"{kind} in the handler")
        return out

    def transparent(self, n, p, sp):
        for r in REGS:
            want = ("sp", sp) if r == "sp" else ("s", frozenset({para_name(self.mod, self.code_para)})) if r == "cs" \
                else ("e", r)
            if p.regs[r] != want:
                self.err(n, f"{r} is {p.regs[r]} at the exit, not as interrupted")

    def iret(self, n, p):
        for d, name in ((0, "ip"), (2, "cs"), (4, "fl")):
            sp = p.regs["sp"]
            if sp[0] != "sp" or p.slots.get(sp[1] + d) != (16, ("e", name)):
                self.err(n, f"IRET pops {p.slots.get(sp[1] + d) if sp[0] == 'sp' else sp}, not the frame's {name}")
                return []
        p.regs["sp"] = ("sp", p.regs["sp"][1] + 6)
        self.transparent(n, p, 6)
        self.fp.exits["iret"].add(site(n))
        return []

    def chain(self, n, i, p):
        m = i.operands[0]
        if n not in self.chains or (m.seg, m.base, m.index) != ("cs", None, None):
            self.err(n, "indirect far jump other than the BIOS chain")
            return []
        self.access(n, p, self.ptr_seg(n, p, "cs"), ("c", m.disp), 16, "r")
        self.access(n, p, self.ptr_seg(n, p, "cs"), ("c", m.disp + 2), 16, "r")
        self.transparent(n, p, 0)
        if p.slots.get(0) != (16, ("e", "ip")) or p.slots.get(4) != (16, ("e", "fl")):
            self.err(n, "BIOS chain without the interrupt frame")
        cls, lo, hi = BIOS_TICK
        self.fp.mem[(cls, lo, hi, "r")].add("rt_bios_int08")
        self.fp.mem[(cls, lo, hi, "w")].add("rt_bios_int08")
        self.fp.runtime["rt_bios_int08 (BIOS tick, IRET)"].add(site(n))
        self.fp.exits["BIOS chain"].add(site(n))
        return []

    def ptr_seg(self, n, p, r):
        return p.regs[r]

    # -- memory --------------------------------------------------------------
    def access(self, n, p, seg, off, w, kind, val=None):
        size = w // 8
        if seg == ("e", "ss"):
            if off[0] != "sp":
                self.err(n, f"stack access at {off}")
                return X
            d = off[1]
            if kind == "w":
                self.fp.depth = max(self.fp.depth, -d)
                # overlapped word slots keep the bytes this write does not cover
                for k in list(p.slots):
                    kw, kv = p.slots[k]
                    if k < d + size and d < k + kw // 8:
                        del p.slots[k]
                        if kw == 16:
                            for j in (0, 1):
                                if not d <= k + j < d + size:
                                    p.slots[k + j] = (8, split(kv, j))
                p.slots[d] = (w, val)
                return None
            if n in DEAD_READS:
                return DEAD_READS[n]    # whatever the slot holds (a stale frame word)
            got = p.slots.get(d)
            if got is not None and got[0] == w:
                return got[1]
            # a byte of a pushed word (the player's byte arguments), a word of two bytes
            if w == 8 and got is not None and got[0] == 16:
                return split(got[1], 0)
            below = p.slots.get(d - 1)
            if w == 8 and got is None and below is not None and below[0] == 16:
                return split(below[1], 1)
            above = p.slots.get(d + 1)
            if w == 16 and got is not None and got[0] == 8 and above is not None and above[0] == 8:
                return combine(got[1], above[1])
            if d < 0:
                # the handler's own area, unwritten on this path: what the interrupted
                # program left there (DOS) or the private stack (the port), so an
                # interrupted value; copying it is allowed, any use fails (TAINT)
                return X
            self.err(n, f"reads the stack at SP{d:+d} (interrupted or unwritten)")
            return X
        if seg[0] != "s":
            self.err(n, f"segment {seg}")
            return X
        if seg[1] - {NULL} != seg[1]:
            # the null pointer's paths test it first (or dx,ax; jz); a delivered
            # access through segment 0 is outside the footprint (I3's monitor)
            seg = ("s", seg[1] - {NULL})
            if not seg[1]:
                self.err(n, "access through a null segment")
                return X
        # the driver's DS by its relocated paragraph (+00BEF mov ax,04D0h) is G
        seg = ("s", frozenset(CLASS_ALIAS.get(c, c) for c in seg[1]))
        r = rng(off, 16)
        if r is None:
            self.err(n, f"offset {off} from interrupted state")
            return X
        lo, hi = r[0], r[1] + size - 1
        out = None
        for cls in sorted(seg[1]):
            for a, b in ((lo, min(hi, 0xFFFF)), (0, hi - 0x10000)) if hi > 0xFFFF else ((lo, hi),):
                if cls in self.extents and not (self.extents[cls][0] <= a and b <= self.extents[cls][1]):
                    self.fp.clamped[cls].add(site(n))
                    a, b = max(a, self.extents[cls][0]), min(b, self.extents[cls][1])
                if b >= a:
                    self.fp.mem[(cls, a, b, kind)].add(site(n))
            var = self.disp if self.disp is not None else lo
            if kind == "w":
                if val is not None and val[0] in TAINT + ("sp",):
                    self.err(n, f"stores {val} (interrupted state) to {cls}")
                held = SEGMENT_WORDS.get((CLASS_ALIAS.get(cls, cls), var))
                if held and (w != 16 or self.seg_value(n, val) != ("s", frozenset({held}))):
                    self.err(n, f"stores {val} into a segment word of class {held}")
                continue
            got = ("l", cls, var)
            const = self.const_word(cls, lo, hi, w)
            if const is not None:
                got = const
            elif (cls, var, w) in self.bounds:
                got = mk(*self.bounds[(cls, var, w)], w)
            elif lo + size - 1 == hi and (cls, lo, w) in self.bounds:
                got = mk(*self.bounds[(cls, lo, w)], w)     # a bounded word at one known address
            if n in SEGMENT_LOADS and w == 16:
                got = ("s", frozenset({SEGMENT_LOADS[n]}))
            out = got if out is None else join(out, got)
        return out

    def const_word(self, cls, lo, hi, w):
        """A load at one known offset of a CONST_TABLES word: the driver image's."""
        cls = CLASS_ALIAS.get(cls, cls)
        if lo + w // 8 - 1 != hi:
            return None
        for (c, first, last) in CONST_TABLES:
            if c == cls and first <= lo and hi <= last:
                data = self.prog.units[DRIVER].module.data
                at = CONST_BASE[c] + lo
                return ("c", int.from_bytes(data[at:at + w // 8], "little"))
        return None

    @staticmethod
    def seg_class(v):
        """The segment classes v holds (a segment, or a load of a segment word), else None."""
        if v[0] == "s":
            return v[1]
        if v[0] == "l" and (CLASS_ALIAS.get(v[1], v[1]), v[2]) in SEGMENT_WORDS:
            return frozenset({SEGMENT_WORDS[(CLASS_ALIAS.get(v[1], v[1]), v[2])]})
        return None

    def seg_value(self, n, v):
        """A value written to a segment register."""
        if v[0] in ("s", "e"):
            return v
        if self.seg_class(v) is not None:
            return ("s", self.seg_class(v))
        if v == ("c", 0) and n in IVT_SEGMENTS:
            return ("s", frozenset({"IVT"}))
        self.err(n, f"segment register from {v}")
        return X

    # -- IR ------------------------------------------------------------------
    def ops(self, n, i, p, u):
        """Interpret the lifted ops of i on path p: [(path, exit)]."""
        ops = lift(i)
        labels = {o.args[0]: k for k, o in enumerate(ops) if o.op == "label"}
        fix = {f - n[1] for f in u.module.fixups if n[1] <= f < n[1] + i.size}
        reloc = None
        if fix:
            if i.op == "mov" and isinstance(i.operands[0], Reg) and isinstance(i.operands[1], Imm) \
                    and fix == {i.size - 2}:
                reloc = self.para_class(n, i.operands[1].value)
            elif not (i.op in ("callf", "jmpf") and isinstance(i.operands[0], Far)):
                self.err(n, "relocated operand")
                return []
        self.zero = i.op in ("xor", "sub") and isinstance(i.operands[0], Reg) and \
            i.operands[0] == i.operands[1]
        if self.zero:
            reloc = "zero"
        mems = [o for o in i.operands if isinstance(o, Mem)]
        self.disp = mems[0].disp if len(mems) == 1 and i.op not in ("les", "lds") else None
        out, pending = [], [(0, p)]
        guard = 0
        while pending:
            k, q = pending.pop()
            while k < len(ops):
                guard += 1
                if guard > 10000:
                    self.err(n, "op budget")
                    return out
                o = ops[k]
                k += 1
                op, a = o.op, o.args
                if op == "label":
                    continue
                if op == "goto":
                    k = labels[a[0]]
                    continue
                if op == "br":
                    c = self.val(q, a[0], 1)
                    if c[0] == "c":
                        if c[1]:
                            k = labels[a[1]]
                        continue
                    if c[0] in TAINT:
                        self.err(n, "branch on interrupted state")
                    alt = _Path(q.regs, q.flags, q.slots)
                    alt.t = dict(q.t)
                    pending.append((labels[a[1]], alt))
                    continue
                if o.dst is not None:
                    q.t[o.dst.n] = self.value(n, q, o, reloc)
                    continue
                ex = self.effect(n, q, o, reloc)
                if ex is not None:
                    out.append((q, ex))
                    break
            else:
                out.append((q, ("fall",)))
        return out

    def val(self, q, a, w):
        if isinstance(a, T):
            return q.t[a.n]
        return ("c", a & mask(w))

    def get(self, q, r):
        if r in HALF:
            reg, k = HALF[r]
            return split(q.regs[reg], k)
        return q.regs[r]

    def put(self, n, q, r, v):
        if r in HALF:
            reg, k = HALF[r]
            v8 = split(v, 0) if v[0] not in ("h", "c", "r") else v
            if v[0] == "c":
                v8 = ("c", v[1] & 0xFF)
            parts = [split(q.regs[reg], 0), split(q.regs[reg], 1)]
            parts[k] = v8
            q.regs[reg] = combine(*parts)
        elif r in ("ds", "es") and v[0] in TAINT:
            # a restore (push es ... pop es) of what differs by path: allowed; an access
            # through it fails (access) and so does an exit with it (transparent)
            q.regs[r] = v
        elif r in ("ds", "es", "ss"):
            q.regs[r] = self.seg_value(n, v)
        else:
            q.regs[r] = v

    def value(self, n, q, o, reloc):
        op, a, w = o.op, o.args, o.dst.w
        if op == "const":
            return ("c", a[0] & mask(w))
        if op == "get":
            return self.get(q, a[0])
        if op == "flag":
            v = q.flags.get(a[0])
            if v is None:
                self.err(n, f"reads {a[0]} before the handler sets it")
                return X
            return v
        if op == "load":
            return self.access(n, q, self.val(q, a[0], 16), self.val(q, a[1], 16), w, "r")
        if op == "in":
            self.port(n, self.val(q, a[0], 16), "r")
            return ("r", 0, mask(w))
        if op == "cond":
            return self.cond(n, q, a[0])
        vals = [self.val(q, x, w if op not in ("zext", "sext", "trunc", "shl", "shr", "sar", "rol",
                                                 "ror", "eq", "ne", "ltu", "lts", "select")
                         else (x.w if isinstance(x, T) else w)) for x in a]
        if op == "select":
            c = vals[0]
            if c[0] == "c":
                return vals[1] if c[1] else vals[2]
            if c[0] in TAINT:
                self.err(n, "select on interrupted state")
            return join(vals[1], vals[2])
        if op in ("xor", "sub") and reloc == "zero":
            return ("c", 0)     # xor/sub r, r: the result does not depend on r
        if op in ("zext", "trunc"):
            src = vals[0]
            if src[0] in ("e", "h", "p"):
                if op == "zext" or src[0] == "h":
                    self.err(n, f"{op} of interrupted {src}")
                    return X
            if op == "trunc" and w == 8 and src[0] in ("e", "p"):
                self.err(n, f"truncates interrupted {src}")
                return X
        for v in vals:
            if v[0] in TAINT:
                if op in ("zext", "trunc", "sext") or v[0] != "sp":
                    self.err(n, f"{op} reads interrupted {v}")
                    return X
        if any(v[0] == "sp" for v in vals):
            if op in ("add", "sub") and len(vals) == 2 and vals[0][0] == "sp" and vals[1][0] == "c":
                d = vals[1][1] if op == "add" else -vals[1][1]
                d = (d + 0x8000) % 0x10000 - 0x8000
                return ("sp", vals[0][1] + d)
            self.err(n, f"{op} on SP")
            return X
        if op == "add" and w == 16 and len(vals) == 2 and HUGE:
            # huge pointers (MS C __huge): a segment, or a word loaded from memory,
            # plus a handler-defined carry (times 1000h) keeps its type: a segment of
            # its class, or the word (typed by SEGMENT_WORDS where a segment register
            # takes it); the object's extent is checked at run time (I3)
            typed = [v for v in vals if v[0] in ("s", "l")]
            other = [v for v in vals if v[0] in ("c", "r")]
            if len(typed) == 1 and len(other) == 1:
                v = typed[0]
                self.fp.huge[v[1] if v[0] == "l" else "/".join(sorted(v[1]))].add(site(n))
                return v
        return arith(op, w, vals, [x.w if isinstance(x, T) else w for x in a])

    def cond(self, n, q, cc):
        need = CC_READS[cc]
        f = {}
        for name in need:
            v = q.flags.get(name)
            if v is None:
                self.err(n, f"reads {name} before the handler sets it")
                return X
            f[name] = v
        if any(v[0] in TAINT for v in f.values()):
            self.err(n, f"{cc} reads flags of interrupted state")
            return X
        if any(v[0] != "c" for v in f.values()):
            return ("r", 0, 1)
        g = {k: v[1] for k, v in f.items()}
        r = {"o": lambda: g["OF"], "b": lambda: g["CF"], "e": lambda: g["ZF"],
             "be": lambda: g["CF"] | g["ZF"], "s": lambda: g["SF"], "p": lambda: g["PF"],
             "l": lambda: g["SF"] ^ g["OF"], "le": lambda: g["ZF"] | (g["SF"] ^ g["OF"])}
        base = cc[1:] if cc.startswith("n") and cc not in ("ne",) and cc[1:] in r else cc
        if cc == "ne":
            return ("c", 1 - g["ZF"])
        if cc in ("ae", "a", "ge", "g"):
            inv = {"ae": "b", "a": "be", "ge": "l", "g": "le"}[cc]
            return ("c", 1 - r[inv]())
        if cc in r:
            return ("c", r[cc]())
        return ("c", 1 - r[base]())

    def port(self, n, v, kind):
        if v[0] != "c" or v[1] not in PORTS:
            self.err(n, f"port {v} not in PORTS")
            return
        self.fp.ports[(v[1], kind)].add(site(n))

    def effect(self, n, q, o, reloc=None):
        op, a = o.op, o.args
        if op == "put":
            if reloc not in (None, "zero") and isinstance(a[1], int):
                self.put(n, q, a[0], reloc)
                return None
            self.put(n, q, a[0], self.val(q, a[1], 8 if a[0] in HALF else 16))
            return None
        if op == "setflag":
            v = self.val(q, a[1], 1)
            if v[0] in TAINT:
                self.err(n, f"sets {a[0]} from interrupted state")
                v = ("r", 0, 1)
            if a[0] == "IF":
                self.fp.ifs[v[1] if v[0] == "c" else "?"].add(site(n))
            q.flags[a[0]] = v
            return None
        if op == "store":
            w = a[3]
            self.access(n, q, self.val(q, a[0], 16), self.val(q, a[1], 16), w, "w",
                        self.val(q, a[2], w))
            return None
        if op == "out":
            port = self.val(q, a[0], 16)
            self.port(n, port, "w")
            self.fp.runtime["rt_out8" if port[0] == "c" and port[1] in DEVICE_PORTS
                            else "rt_out8 (PIC: no effect)"].add(site(n))
            v = self.val(q, a[1], 8)
            if v[0] in TAINT:
                self.err(n, f"writes interrupted {v} to a port")
            return None
        if op == "flags":
            self.flags(n, q, a)
            return None
        if op == "bcd":
            self.err(n, "BCD in the handler")
            return None
        return (op,) + tuple(self.val(q, x, 16) if isinstance(x, T) else x for x in a)

    def flags(self, n, q, a):
        kind, w = a[0], a[1]
        vals = [self.val(q, x, w if not isinstance(x, T) else x.w) for x in a[2:]]
        if self.zero:
            vals = [("c", 0)] * 3
        elif any(v[0] in TAINT + ("sp",) for v in vals):
            # flags of interrupted state or SP (add sp,imm after a call): interrupted
            # values themselves; reading one is the violation (cond, flag)
            d, undef = FLAG_KINDS[kind]
            for f in set(d) | set(undef):
                q.flags[f] = X
            return
        d, undef = FLAG_KINDS[kind]
        unknown = ("r", 0, 1)
        for f in set(d) | set(undef):
            q.flags[f] = unknown
        x, y, r = (rng(v, w) if v[0] not in TAINT + ("sp",) else None for v in vals[:3])
        if r is None:
            return
        top = 1 << (w - 1)
        if r[0] == r[1]:
            q.flags["ZF"] = ("c", int(r[0] == 0)) if "ZF" in d else q.flags["ZF"]
            if "SF" in d:
                q.flags["SF"] = ("c", int(bool(r[0] & top)))
        elif r[0] > 0 and "ZF" in d:
            q.flags["ZF"] = ("c", 0)
        if kind == "logic":
            q.flags["CF"] = q.flags["OF"] = ("c", 0)
        elif kind == "sub" and x is not None and y is not None:
            if x[1] < y[0]:
                q.flags["CF"] = ("c", 1)
            elif x[0] >= y[1]:
                q.flags["CF"] = ("c", 0)
            if x[0] == x[1] and y[0] == y[1]:
                a_, b_, r_ = x[0], y[0], (x[0] - y[0]) & mask(w)
                q.flags["OF"] = ("c", int(bool((a_ ^ b_) & (a_ ^ r_) & top)))
        elif kind == "add" and x is not None and y is not None:
            if x[1] + y[1] <= mask(w):
                q.flags["CF"] = ("c", 0)
            elif x[0] + y[0] > mask(w):
                q.flags["CF"] = ("c", 1)


def arith(op, w, vals, widths):
    """Constants exactly, ranges conservatively."""
    rs = [rng(v, ww) for v, ww in zip(vals, widths)]
    m = mask(w)
    if all(r[0] == r[1] for r in rs):
        xs = [r[0] for r in rs]
        try:
            return ("c", exact(op, w, xs, widths) & m)
        except KeyError:
            return ("r", 0, m)
    (a, b), rest = rs[0], rs[1:]
    if op in ("zext",):
        return mk(a, b, w)
    if op == "trunc":
        return mk(a, b, w) if b <= m else ("r", 0, m)
    if op == "add":
        c, d = rest[0]
        return wrap(a + c, b + d, w)
    if op == "sub":
        c, d = rest[0]
        return wrap(a - d, b - c, w)
    if op == "shl" and rest[0][0] == rest[0][1]:
        return mk(a << rest[0][0], b << rest[0][0], w)
    if op == "shr" and rest[0][0] == rest[0][1]:
        return mk(a >> rest[0][0], b >> rest[0][0], w)
    if op == "and":
        return mk(0, min(b, rest[0][1]), w)
    if op in ("or", "xor"):
        hi = max(b, rest[0][1])
        return mk(0, (1 << hi.bit_length()) - 1, w)
    if op == "mul":
        c, d = rest[0]
        return mk(a * c, b * d, w)
    if op in ("eq", "ne"):
        c, d = rest[0]
        if b < c or d < a:
            return ("c", int(op == "ne"))
        return ("r", 0, 1)
    if op == "ltu":
        c, d = rest[0]
        if b < c:
            return ("c", 1)
        if a >= d:
            return ("c", 0)
        return ("r", 0, 1)
    return ("r", 0, m)


def sgn(v, w):
    return v - (1 << w) if v >> (w - 1) & 1 else v


def exact(op, w, xs, widths):
    a = xs[0]
    b = xs[1] if len(xs) > 1 else 0
    if op == "add":
        return a + b
    if op == "sub":
        return a - b
    if op == "and":
        return a & b
    if op == "or":
        return a | b
    if op == "xor":
        return a ^ b
    if op == "not":
        return ~a
    if op == "neg":
        return -a
    if op == "mul":
        return a * b
    if op == "shl":
        return a << b if b < w else 0
    if op == "shr":
        return a >> b if b < w else 0
    if op == "sar":
        return sgn(a, widths[0]) >> min(b, w)
    if op == "zext":
        return a
    if op == "sext":
        return sgn(a, widths[0])
    if op == "trunc":
        return a
    if op == "eq":
        return int(a == b)
    if op == "ne":
        return int(a != b)
    if op == "ltu":
        return int(a < b)
    if op == "lts":
        return int(sgn(a, widths[0]) < sgn(b, widths[1]))
    if op in ("udiv", "urem") and b:
        return a // b if op == "udiv" else a % b
    raise KeyError(op)


# -- main code -----------------------------------------------------------------
GPR = ("ax", "bx", "cx", "dx", "si", "di", "bp")
SEGS = ("es", "ds", "ss")
STACK_CAP = 48
READS_DST = {"cmp", "test", "push", "call", "callf", "jmp", "jmpf"}
WRITES_AX = {"mul", "imul", "div", "idiv", "cbw", "lahf", "xlat", "in", "lods", "aaa", "aas",
             "daa", "das", "aam", "aad"}


@dataclass(frozen=True)
class MState:
    regs: tuple          # GPR values: int (16-bit) | ('m', depth) | ('b', lo, hi) | None
    segs: tuple          # es, ds, ss: runtime paragraph | None
    depth: int | None    # words pushed since the function entry
    tail: tuple          # known top of the stack (last = top)
    iflag: int | None
    shadow: bool
    cs_mem: tuple = ()   # ((module, first, last), value) of code-segment words stored on this path


def mjoin(a: MState | None, b: MState) -> MState:
    if a is None:
        return b
    if a == b:
        return a
    regs = tuple(x if x == y else None for x, y in zip(a.regs, b.regs))
    segs = tuple(x if x == y else None for x, y in zip(a.segs, b.segs))
    depth = a.depth if a.depth == b.depth else None
    n = min(len(a.tail), len(b.tail)) if depth is not None else 0
    tail = tuple(x if x == y else None for x, y in zip(a.tail[len(a.tail) - n:], b.tail[len(b.tail) - n:]))
    return MState(regs, segs, depth, tail, a.iflag if a.iflag == b.iflag else None,
                  a.shadow and b.shadow, tuple(x for x in a.cs_mem if x in b.cs_mem))


class Main:
    """Segment registers, IF and memory slots of main code (module docstring)."""

    def __init__(self, prog, handler_entry):
        self.prog = prog
        self.handler = handler_entry
        self.fixups = {n: set(u.module.fixups) for n, u in prog.units.items()}
        self.slots: dict[int, int | None] = {}
        self.stores: dict[int, int | None] = {}
        self.state: dict = {}
        self.rets_to = defaultdict(set)
        for r, sites in prog.ret_of.items():
            for s in sites:
                self.rets_to[s].add(r)
        self.rows = sorted(e for e in prog.dispatch if e in prog.succ and e != self.handler)
        self.smc = {}
        for r in image.rows("self-modifying.csv"):
            for w in r["writers"].replace("/", " ").split():
                self.smc[(r["module"], int(w[1:], 16))] = (r["module"], int(r["first"], 16),
                                                          int(r["last"], 16))

    # -- one instruction ---------------------------------------------------------
    def site_after(self, n):
        u = self.prog.units[n[0]]
        i = u.insns[n[1]]
        return (n[0], n[1] + i.size + (2 if n[1] in u.manager_calls else 0))

    @staticmethod
    def terminates(i, st: MState) -> bool:
        """INT 21h AH=4Ch (exit) does not return."""
        ax = st.regs[0]
        hi = ax >> 8 if isinstance(ax, int) else ax[2] if isinstance(ax, tuple) and ax[0] == "b" else None
        return i.op == "int" and i.operands[0].value == 0x21 and hi == 0x4C

    def cs_key(self, n, m: Mem):
        """A code-segment word: (module, first, last) module offsets; an indexed writer
        its self-modifying.csv region, else '*'."""
        u = self.prog.units[n[0]]
        if m.base or m.index:
            return self.smc.get(n, "*")
        off = u.off_of(u.cs[n[1]], m.disp, n[1])
        return (n[0], off, off + 1)

    def cs_write(self, n):
        """The code-segment word n writes through a CS override, else None."""
        i = self.prog.node_insn(n)
        dst = i.operands[0] if i.operands else None
        if isinstance(dst, Mem) and dst.seg == "cs" and i.op not in READS_DST:
            return self.cs_key(n, dst)
        return None

    @staticmethod
    def kill(cs_mem, keys):
        """cs_mem without the words keys overlap ('*': all)."""
        if "*" in keys:
            return ()
        return tuple(x for x in cs_mem if not any(
            m == x[0][0] and lo <= x[0][2] and x[0][1] <= hi for m, lo, hi in keys))

    def mem_lin(self, st: MState, m: Mem, n=None):
        seg = st.segs[SEGS.index(m.seg)] if m.seg in SEGS else \
            base(n[0]) + self.prog.units[n[0]].cs[n[1]] if m.seg == "cs" and n is not None else None
        if not isinstance(seg, int) or m.base or m.index:
            return None
        return seg * 16 + m.disp

    def value(self, n, i, st: MState, o):
        if isinstance(o, Reg):
            if o.name in GPR:
                v = st.regs[GPR.index(o.name)]
                return v if not isinstance(v, tuple) else None
            if o.name in SEGS:
                return st.segs[SEGS.index(o.name)]
            if o.name == "cs":
                return base(n[0]) + self.prog.units[n[0]].cs[n[1]]
            return None
        if isinstance(o, Imm):
            v = o.value
            if o.width == 16 and n[1] + i.size - 2 in self.fixups[n[0]]:
                v = (v + base(n[0])) & 0xFFFF
            return v
        if isinstance(o, Mem):
            if o.seg == "cs" and not (o.base or o.index) and o.width == 16:
                saved = dict(st.cs_mem)
                if self.cs_key(n, o) in saved:
                    return saved[self.cs_key(n, o)]
            lin = self.mem_lin(st, o, n)
            return self.slots.get(lin) if lin is not None and o.width == 16 else None
        return None

    def transfer(self, n, st: MState, record: bool = False) -> MState:
        """The state after n (calls and returns: before their transfer)."""
        u = self.prog.units[n[0]]
        i = u.insns[n[1]]
        op, ops = i.op, i.operands
        regs, segs = list(st.regs), list(st.segs)
        depth, tail = st.depth, list(st.tail)
        iflag, shadow = st.iflag, False
        cs_mem = st.cs_mem

        def setr(r, v):
            nonlocal depth, tail
            if r in GPR:
                regs[GPR.index(r)] = v
            elif r in SEGS:
                segs[SEGS.index(r)] = v
            elif r == "sp":
                depth, tail = None, []
            elif r in HALF:
                full, k = HALF[r]
                old = regs[GPR.index(full)]
                b = ([old & 0xFF, old >> 8] if isinstance(old, int) else
                     list(old[1:]) if isinstance(old, tuple) and old[0] == "b" else [None, None])
                b[k] = v if isinstance(v, int) else None
                regs[GPR.index(full)] = (b[0] | b[1] << 8 if None not in b else
                                         None if b == [None, None] else ("b", *b))

        def push(v):
            nonlocal depth
            tail.append(v)
            if len(tail) > STACK_CAP:
                del tail[0]
            depth = None if depth is None else depth + 1

        def pop():
            nonlocal depth
            depth = None if depth is None else depth - 1
            return tail.pop() if tail else None

        dst = ops[0] if ops else None
        key = self.cs_write(n)
        if key is not None:
            cs_mem = self.kill(cs_mem, {key})
            if op == "mov" and key != "*" and not (dst.base or dst.index) and dst.width == 16:
                v = self.value(n, i, st, ops[1])
                if v is not None:
                    cs_mem = tuple(sorted(cs_mem + ((key, v),)))
        if op == "mov" and isinstance(dst, Reg):
            src = ops[1]
            if dst.name == "sp" and src == Reg("bp") and isinstance(regs[6], tuple):
                d = regs[6][1]
                if depth is not None and d <= depth:
                    tail = tail[:max(len(tail) - (depth - d), 0)]
                    depth = d
                else:
                    depth, tail = None, []
            elif dst.name == "bp" and src == Reg("sp"):
                regs[6] = ("m", depth) if depth is not None else None
            elif isinstance(src, Reg) and src.name in GPR and dst.name in GPR:
                setr(dst.name, st.regs[GPR.index(src.name)])
            else:
                setr(dst.name, self.value(n, i, st, src))
        elif op == "mov" and isinstance(dst, Mem):
            lin = self.mem_lin(st, dst, n)
            if record and lin is not None and dst.width == 16:
                v = self.value(n, i, st, ops[1])
                v = v if isinstance(v, int) else None
                self.stores[lin] = v if self.stores.get(lin, v) == v else None
        elif op in ("xor", "sub") and isinstance(dst, Reg) and ops[1] == dst:
            setr(dst.name, 0)
        elif op == "push":
            push(self.value(n, i, st, dst) if dst != Reg("sp") else None)
        elif op == "pop":
            v = pop()
            if isinstance(dst, Reg):
                setr(dst.name, v)
        elif op == "pushf":
            push(None)
        elif op == "popf":
            pop()
            iflag = None
        elif op in ("les", "lds"):
            setr(dst.name, None)
            lin = self.mem_lin(st, ops[1], n)
            setr("es" if op == "les" else "ds", self.slots.get(lin + 2) if lin is not None else None)
        elif op == "xchg" and all(isinstance(o, Reg) and o.name in GPR for o in ops):
            a, b = (GPR.index(o.name) for o in ops)
            regs[a], regs[b] = st.regs[b], st.regs[a]
        elif op in ("add", "sub") and dst == Reg("sp") and isinstance(ops[1], Imm):
            v = sgn(ops[1].value & 0xFFFF, 16)
            words = v // 2 if op == "add" else -v // 2
            if v % 2 or abs(words) > 0x400:
                depth, tail = None, []
            elif words > 0:
                for _ in range(words):
                    pop()
            else:
                for _ in range(-words):
                    push(None)
        elif op == "cli":
            iflag = 0
        elif op == "sti":
            iflag, shadow = 1, True
        elif op == "int":
            for r in ("ax", "bx", "cx", "dx", "si", "di", "es"):
                setr(r, None)
        elif op in ("call", "callf", "ret", "retf", "iret", "jmp", "jmpf", "jcc", "jcxz", "cmp",
                    "test", "out", "nop", "clc", "stc", "cmc", "cld", "std", "hlt"):
            pass
        else:
            if op in WRITES_AX:
                setr("ax", None)
            if op in ("mul", "imul", "div", "idiv", "cwd") or op in ("mul", "imul") and i.width == 16:
                setr("dx", None)
            if op in ("movs", "cmps", "stos", "lods", "scas"):
                setr("si", None)
                setr("di", None)
                if i.rep:
                    setr("cx", None)
            if op in ("loop", "loope", "loopne"):
                setr("cx", None)
            if op == "lea" or op in ("in", "xlat", "lahf", "cbw", "cwd"):
                pass
            for o in (ops if op == "xchg" else ops[:1]):
                if isinstance(o, Reg):
                    setr(o.name, None)
        return MState(tuple(regs), tuple(segs), depth, tuple(tail), iflag, shadow, cs_mem)

    def call_entry(self, n, new: MState) -> MState:
        """The callee's entry state (return address pushed: depth 0 below it)."""
        i = self.prog.node_insn(n)
        push = (base(n[0]) + self.prog.units[n[0]].cs[n[1]], None) if i.op == "callf" else (None,)
        return MState(new.regs, new.segs, 0, (new.tail + push)[-STACK_CAP:], new.iflag, False,
                      new.cs_mem)

    def ret_words(self, rets) -> int | None:
        words = {(self.prog.node_insn(r).operands[0].value // 2 if self.prog.node_insn(r).operands else 0)
                 for r in rets}
        return words.pop() if len(words) == 1 else None

    def after(self, caller: MState, callee: MState | None, words: int | None, ds) -> MState:
        """State at a return site: the caller's stack, BP and SS, DS from the callees'
        summaries (ds_after), the callee's other registers."""
        depth, tail = caller.depth, list(caller.tail)
        if words is None:
            depth, tail = None, []
        for _ in range(words or 0):
            depth = None if depth is None else depth - 1
            if tail:
                tail.pop()
        if callee is None:
            regs = tuple(caller.regs[k] if g == "bp" else None for k, g in enumerate(GPR))
            segs = (None, ds, caller.segs[2])
            iflag = None
        else:
            regs = tuple(caller.regs[k] if g == "bp" else callee.regs[k] for k, g in enumerate(GPR))
            segs = (callee.segs[0], ds, caller.segs[2])
            iflag = callee.iflag
        return MState(regs, segs, depth, tuple(tail), iflag, False,
                      () if callee is None else callee.cs_mem)

    # -- whole program -------------------------------------------------------------
    def targets(self, n):
        """Successors; an unresolved transfer reaches its traced targets (indirect.csv;
        others are not reached: monitored), None for a self-modified walk."""
        out = []
        for t in self.prog.succ.get(n, []):
            if t == "unknown":
                sw, tr = self.prog.indirect.get(n, ([], []))
                found = [x for x in sw + tr if x in self.prog.succ and x != self.handler]
                out += found or [None]
            elif t == "smc":
                out.append(None)
            elif isinstance(t, tuple):
                out.append(t)
        return out

    def run(self):
        """States per context (function entry, entry DS, entry SS): a call enters its
        targets' contexts; a return site joins the caller's stack and BP with the
        callee context's state at its returns. Iterated until the memory slots (word
        stores of constant addresses) are stable."""
        prog = self.prog
        self.declared = {(r["module"], int(r["offset"], 16)) for r in image.rows("irq-ds.csv")}
        root = (M.ROOT, M.entry())
        psp = LOADSEG - 0x10
        start = MState((None,) * len(GPR), (psp, psp, None), 0, (), 1, False)
        for _ in range(8):
            before = dict(self.slots)
            self.state, self.stores = {}, {}
            self.rets, self.callers = {}, defaultdict(set)
            first = ((root, psp, None), root)
            self.state[first] = start
            work, queued = [first], {first}
            while work:
                key = work.pop()
                queued.discard(key)
                for k, s in self.step(key[0], key[1], self.state[key]):
                    new = mjoin(self.state.get(k), s) if s is not None else self.state[k]
                    if new != self.state.get(k) or s is None:
                        self.state[k] = new
                        if k not in queued:
                            queued.add(k)
                            work.append(k)
            self.slots = self.stores
            if self.slots == before:
                break
        else:
            raise Violation("main-code slots did not converge")
        called = {c[0] for c in self.rets} | {c[0] for c in self.callers}
        for d in self.declared - called:
            raise Violation(f"irq-ds.csv: {site(d)} is no called entry")
        self.at = defaultdict(list)
        for (ctx, n), st in self.state.items():
            self.at[n].append(st)
        return self

    def states(self, n) -> list:
        return self.at.get(n, [])

    def step(self, ctx, n, st: MState):
        """(key, state) successors; state None re-runs a key (a callee's returns grew)."""
        prog = self.prog
        i = prog.node_insn(n)
        new = self.transfer(n, st, record=True)
        out = []
        if self.terminates(i, st):
            return out
        if i.op in ("call", "callf"):
            entry = self.call_entry(n, new)
            site = self.site_after(n)
            words = self.ret_words(self.rets_to.get(site, ()))
            for t in self.targets(n):
                if t is None:   # never traced: MS C keeps DS (I3 checks the accesses)
                    if site in prog.succ:
                        out.append(((ctx, site), self.after(st, None, words, st.segs[1])))
                    continue
                if t == self.handler:
                    continue
                c = (t, entry.segs[1], entry.segs[2])
                out.append(((c, t), entry))
                self.callers[c].add((ctx, n))
                r = self.rets.get(c)
                if r is not None and site in prog.succ:
                    ds = st.segs[1] if t in self.declared else r.segs[1]
                    out.append(((ctx, site), self.after(st, r, words, ds)))
            return out
        if i.op in ("ret", "retf"):
            r = mjoin(self.rets.get(ctx), st)
            if r != self.rets.get(ctx):
                self.rets[ctx] = r
                out += [((cc, c), None) for cc, c in self.callers[ctx]]
            return out
        for t in self.targets(n):
            if t is not None and t != self.handler:
                out.append(((ctx, t), new))
        return out


# -- classification --------------------------------------------------------------
MEMLINE = re.compile(r"\((?:[^()]*,)?a[0-3](?:[,)])")


def accesses(i):
    """(memory operand or None for the stack/string side, 'r'|'w'|'rw') of i."""
    from .lower import mem_dests
    out = []
    dests = mem_dests(i)
    for o in i.operands:
        if isinstance(o, Mem) and i.op != "lea":
            if o in dests:
                kind = "w" if i.op in ("mov", "pop") else "rw"
            else:
                kind = "r"
            out.append((o, kind))
    return out


RANK = ("sync", "monitored", "disjoint")


def proof_program():
    """The program gen proves (emit.Program of cfg.build(), no sync points), built once
    per process: what the handler's worker rebuilds."""
    global _PROGRAM
    if _PROGRAM is None:
        from . import cfg, emit
        _PROGRAM = emit.Program(cfg.build(), sync={})
    return _PROGRAM


_PROGRAM = None
CACHE_EXTRA = (CC_READS, DRVSEG, LOADSEG)    # the values the proof takes from lower
# The program's parts a handler run reads (irqcache.View): not its HLE rows, whose
# hooks come after the run (with_hooks), so a compute row reuses the run.
CACHE_VIEW = tuple(v for v in irqcache.VIEW if v != "hle")


def with_hooks(fp: Footprint, hle: dict) -> Footprint:
    """The footprint with the HLE hooks (hle.csv rows, service by first instruction)
    at its nodes; `fp` is left as it was."""
    out = replace(fp, hooks=defaultdict(set, {k: set(v) for k, v in fp.hooks.items()}))
    for n in out.nodes:
        if n in hle:
            out.hooks[hle[n][1]].add(site(n))
    return out


def _handler_job():
    """The handler's footprint as plain data (jobs.run), with the tables the run read
    (irqcache.run): through irqcache.View, the program's parts the cache key covers."""
    view = irqcache.View(proof_program(), CACHE_VIEW)  # built outside the recording
    return irqcache.run(lambda: jobs.plain(Handler(view).run()))


def footprint(prog, handler, gen):
    """The handler's footprint and the main analysis (run here meanwhile). `gen`: prog
    is proof_program()'s program, so the handler may run in a worker that rebuilds it
    (jobs.run, within $AMIGA_JOBS), or come from the cache (irqcache) when nothing it
    reads changed."""
    def main():
        return Main(prog, handler.entry).run()

    if not gen:
        return with_hooks(handler.run(), prog.hle), main(), ""
    global _PROGRAM
    _PROGRAM = prog
    code = irqcache.code_digest(sys.modules[__name__]) if irqcache.enabled() else None
    data = None
    if code is not None:
        digest = irqcache.program_digest(irqcache.View(prog, CACHE_VIEW))
        data = irqcache.load(handler.entry, code, digest, CACHE_EXTRA)
    if data is None:
        m, ((data, reads),) = jobs.run(main, [(_handler_job,)])
        if code is not None:
            irqcache.store(handler.entry, code, digest, CACHE_EXTRA, reads, data)
        reused = 0
    else:
        m, reused = main(), 1
    note = f"irq cache: {reused} of 1 handler runs reused" if code is not None else "irq cache: off"
    return with_hooks(jobs.restore(Footprint, data), prog.hle), m, note


class Proof:
    """`gen`: prog is proof_program()'s program (footprint)."""

    def __init__(self, prog, compute_rows=None, gen=False):
        self.prog = prog
        self.handler = Handler(irqcache.View(prog, CACHE_VIEW))
        self.fp, self.main, self.cache_note = footprint(prog, self.handler, gen)
        self.compute_rows = prog.compute_rows if compute_rows is None else compute_rows
        self.errors = list(self.fp.errors)
        self.classify()

    def lin_class(self):
        """Footprint class -> runtime paragraph (None: located at run time)."""
        out = {"BDA": 0x40, "IVT": 0}
        for (cls, *_rest) in self.fp.mem:
            if re.fullmatch(r"A?[0-9A-F]{4}", cls):
                out[cls] = int(cls[-4:], 16) + (DRVSEG if cls[0] == "A" else LOADSEG)
        mod, para, disp = GAME_DS_SLOT
        slot = (base(mod) + para) * 16 + disp
        g = self.main.slots.get(slot)
        if g is None:
            self.errors.append(f"G: the word at {mod} {para:04X}:{disp:04X} has no single stored value")
        out["G"] = g
        return out

    def classify(self):
        paras = self.lin_class()
        self.paras = paras
        written, accessed = [], []
        for (cls, lo, hi, kind) in self.fp.mem:
            para = paras.get(cls)
            if para is None:
                continue
            span = (para * 16 + lo, para * 16 + hi, cls, lo)
            accessed.append(span)
            if kind == "w":
                written.append(span)
        self.written, self.accessed = written, accessed
        self.counts = Counter()
        self.sync = set()
        self.row_excluded = set()   # check_rows: sync accesses a row's excludes admit
        self.shadow = set()
        declared = declared_sync()
        prog = self.prog
        for mod, u in prog.units.items():
            for off, i in u.insns.items():
                n = (mod, off)
                states = self.main.states(n)
                if n in self.fp.nodes and not states:
                    continue
                acc = accesses(i)
                port = i.op in ("in", "out")
                if n in declared and (not states or not acc and not port):
                    # monitored (unreached, or a string instruction's implicit access):
                    # a declared row makes it sync for its span
                    for cls, lo, hi, kind in declared.pop(n):
                        para = paras.get(cls)
                        w_hit = para is not None and self.meets(para * 16 + lo, para * 16 + hi, written)
                        self.sync.add((n, cls, lo, hi, kind, bool(w_hit)))
                    self.counts["sync (declared, monitored)"] += 1
                    continue
                if not acc and not port:
                    continue
                if not states:
                    self.counts["monitored (not reached)"] += 1
                    continue
                live = [st for st in states if not (st.iflag == 0 or st.shadow)]
                if not live:
                    self.counts["masked (IF = 0)"] += 1
                    if all(st.shadow for st in states):
                        self.shadow.add(n)   # entered only from an STI: no delivery before it
                    continue
                found = {self.classify_insn(n, i, st, acc) for st in live}
                if n in declared:
                    if "monitored" not in found:
                        self.errors.append(f"irq-sync.csv: {site(n)} is no monitored access ({found})")
                    for cls, lo, hi, kind in declared.pop(n):
                        para = paras.get(cls)
                        w_hit = para is not None and self.meets(para * 16 + lo, para * 16 + hi, written)
                        self.sync.add((n, cls, lo, hi, kind, bool(w_hit)))
                    found = {"sync"}
                self.counts[min(found, key=RANK.index)] += 1
        for n in declared:
            self.errors.append(f"irq-sync.csv: {site(n)} is not reached")
        self.check_atomic()
        self.check_rows()
        self.check_bounds()

    def meets(self, lo, hi, spans):
        return [s for s in spans if s[0] <= hi and lo <= s[1]]

    def classify_insn(self, n, i, st, acc):
        out = "disjoint"
        if i.op in ("in", "out"):
            p = i.operands[1 if i.op == "in" else 0]
            port = p.value if isinstance(p, Imm) else st.regs[GPR.index("dx")] if p == Reg("dx") else None
            if not isinstance(port, int):
                out = "monitored"
            elif port in PORTS:
                self.sync.add((n, "port", port, port, "w" if i.op == "out" else "r", False))
                return "sync"
        for m, kind in acc:
            seg = st.segs[SEGS.index(m.seg)] if m.seg in SEGS else base(n[0]) + self.prog.units[n[0]].cs[n[1]]
            if seg is None:
                out = "monitored"
                continue
            size = m.width // 8 if m.width != 32 else 4
            if m.base or m.index:
                # indexed: sync when its displacement lies in a footprint span; the
                # row covers the spans it may reach (I3 checks the address)
                at = seg * 16 + m.disp
                hits = [s for s in self.accessed if s[0] <= at <= s[1]]
                if not hits:
                    out = "monitored" if out != "sync" else out
                    continue
                w_hit = [s for s in self.written if s[0] <= at <= s[1]]
                if ("r" in kind and w_hit) or "w" in kind:
                    for s in hits if "w" in kind else w_hit:
                        self.sync.add((n, s[2], s[3], s[3] + s[1] - s[0], kind, bool(w_hit)))
                    return "sync"
                continue
            lo, hi = seg * 16 + m.disp, seg * 16 + m.disp + size - 1
            w_hit = self.meets(lo, hi, self.written)
            a_hit = self.meets(lo, hi, self.accessed)
            if ("r" in kind and w_hit) or ("w" in kind and a_hit):
                cls = (w_hit or a_hit)[0]
                self.sync.add((n, cls[2], lo - (cls[0] - cls[3]), hi - (cls[0] - cls[3]), kind,
                                  bool(w_hit)))
                return "sync"
        return out

    def check_atomic(self):
        """A sync access to a handler-written byte lowers to one memory-touching 68k line."""
        from .lower import lower
        prog = self.prog
        for n, cls, lo, hi, kind, written in self.sync:
            if not written or cls == "port":
                continue
            i = prog.node_insn(n)
            try:
                lines = lower(i, prog.ctx(n[0], n[1], Counter())).out
            except Exception as e:  # noqa: BLE001 - reported, not hidden
                self.errors.append(f"{site(n)}: lowering for the atomicity check failed: {e}")
                continue
            mem = [x for x in lines if MEMLINE.search(x) and not x.strip().startswith("lea")]
            # a load whose store is a CAS that retries on change (lower.shift) commits once
            if [x.split()[0] for x in mem] == ["move.b", "cas.b"] and mem[0].strip() == \
                    "move.b (a0),d6" and mem[1].strip() == "cas.b d6,d7,(a0)":
                continue
            # adc/sbb on a constant address (lower.carry_in_place): one add/sub of the
            # EA on each side of the CF branch, exactly one of which runs
            ops = [x.split() for x in mem]
            if len(mem) == 2 and {o[0].split(".")[0] for o in ops} <= {"addq", "addi", "subq", "subi"} \
                    and len({o[0].split(".")[0][:3] for o in ops}) == 1 \
                    and len({o[1].split(",", 1)[1] for o in ops}) == 1 \
                    and any(x.strip().startswith("bra ") for x in lines[lines.index(mem[0]):lines.index(mem[1])]):
                continue
            if len(mem) != 1:
                self.errors.append(f"{site(n)}: {i} meets handler-written {cls}:{lo:04X}..{hi:04X} "
                                   f"in {len(mem)} 68k memory accesses ({'; '.join(m.strip() for m in mem)})")

    def check_bounds(self):
        """Main-code writes of a bounded G variable (irq-bounds.csv): an immediate within
        the bound, or the restore of a frame copy taken in the same module
        (mov r,[v]; mov [bp+d],r ... mov r,[bp+d]; mov [v],r). Other classes are
        driver-private; I3 monitors every handler access."""
        from .lower import mem_dests
        g = self.paras.get("G")
        rows = {var: (w, lo, hi) for (cls, var, w), (lo, hi) in bounds().items() if cls == "G"}
        if not rows or g is None:
            return
        prog = self.prog
        prev = {}
        for mod, u in prog.units.items():
            for off, i in u.insns.items():
                prev[(mod, off + i.size)] = (mod, off)

        def is_g(n, m):
            return m.seg in SEGS and any(st.segs[SEGS.index(m.seg)] == g for st in self.main.states(n))

        def plain(m, var):
            return isinstance(m, Mem) and not (m.base or m.index) and m.disp == var

        def frame(m):
            return isinstance(m, Mem) and m.seg == "ss" and m.base == "bp" and not m.index

        copies = set()
        for mod, u in prog.units.items():
            for off, i in u.insns.items():
                n = (mod, off)
                p = prev.get(n)
                if i.op == "mov" and frame(i.operands[0]) and isinstance(i.operands[1], Reg) and p:
                    j = prog.node_insn(p)
                    src = j.operands[1] if j.op == "mov" else None
                    if isinstance(src, Mem) and j.operands[0] == i.operands[1] and src.disp in rows \
                            and plain(src, src.disp) and is_g(p, src):
                        copies.add((mod, j.operands[1].disp, i.operands[0].disp, i.operands[1].name))
        for mod, u in prog.units.items():
            for off, i in u.insns.items():
                n = (mod, off)
                for m in mem_dests(i):
                    var = next((v for v in rows if isinstance(m, Mem) and not (m.base or m.index)
                                and v <= m.disp + m.width // 8 - 1 and m.disp <= v + rows[v][0] // 8 - 1), None)
                    if var is None or not is_g(n, m):
                        continue
                    w, lo, hi = rows[var]
                    src = i.operands[1] if len(i.operands) > 1 else None
                    ok = i.op == "mov" and m.disp == var and m.width == w
                    if ok and isinstance(src, Imm):
                        ok = lo <= src.value <= hi
                    elif ok and isinstance(src, Reg) and n in prev:
                        j = prog.node_insn(prev[n])
                        ok = (j.op == "mov" and j.operands[0] == src and frame(j.operands[1])
                              and (mod, var, j.operands[1].disp, src.name) in copies)
                    else:
                        ok = False
                    if not ok:
                        self.errors.append(f"{site(n)}: {i} writes G:{var:04X} outside its irq-bounds.csv "
                                           f"bound {lo:#x}..{hi:#x} (immediate or frame-copy restore)")

    def check_rows(self):
        """No compute row's range or proved body (callees included) holds a sync access;
        a row with exits: its proved body (the exit stretches stay generated). A row's
        `excludes` (annotations/hle.csv) names
        footprint classes the native's entry checks keep the row's sync accesses out of
        (a declined entry runs the generated code, its sync points kept): a sync access
        whose every span lies in them stays, as a native run never makes it. The row's
        other accesses are as any row's (monitored ones unchecked while it runs)."""
        excluded = {}
        for r in image.rows("hle.csv"):
            classes = set((r.get("excludes") or "").split())
            if classes:
                row = (r["module"], int(r["first"], 16))
                if row not in self.compute_rows:
                    self.errors.append(f"hle.csv: {site(row)} excludes without a compute row")
                excluded[row] = classes
        spans = defaultdict(set)
        for n, cls, *_ in self.sync:
            spans[n].add(cls)
        bodies = getattr(self.prog, "compute_bodies", {})
        for row in sorted(self.compute_rows):
            resume = self.prog.hle.get(row, ((None, None), None))[0]
            mod, first = row
            u = self.prog.units[mod]
            end = self.prog.compute_end.get(row)
            last = max(o for o in u.insns if o < resume[1]) if resume[1] else first
            hi = max(last, end or 0)
            nodes = {(mod, off) for off in u.insns if first <= off <= hi}
            if row in bodies and row in getattr(self.prog, "compute_exits", {}):
                # exits and re-entries: the stretches between them run generated
                nodes = set(bodies[row].body)
            elif row in bodies:
                nodes |= bodies[row].body
            classes = excluded.get(row, set())
            for n in sorted(nodes & set(spans)):
                if spans[n] <= classes and "port" not in spans[n]:
                    self.row_excluded.add(n)
                    continue
                self.errors.append(f"compute row {site(row)} contains sync access {site(n)}")

    def sync_points(self) -> dict:
        """I8 sync points, (module, offset) -> kind: where tests and the reference
        deliver posted interrupts, before the instruction. `access`: a sync access;
        `row-access`: one a compute row's excludes admit (check_rows);
        `int`: a software interrupt (a service); `clear`: CLI, POPF or IRET (IF may
        go 1→0: a tick due before it is taken there, as without polling, not after the
        masked accesses that follow); `if`: the instruction after an IF 0→1, i.e.
        after POPF or after STI's shadow (a RET there: its return sites).
        Accesses and interrupts that only run with IF = 0 never deliver; reached
        or not, every other one counts (I3 checks what the analysis missed)."""
        prog = self.prog
        # `row-access`: a sync access a compute row's excludes admit (check_rows);
        # compute.validate admits it and the Program drops it with the row's loop
        # heads (RC5: the row is atomic to the interrupt)
        out = {n: "row-access" if n in self.row_excluded else "access" for n, *_ in self.sync}

        def live(n):
            states = self.main.states(n)
            return not states or any(not (st.iflag == 0 or st.shadow) for st in states)

        def after(n):
            ss = [s for s in prog.succ.get(n, ()) if isinstance(s, tuple) and s in prog.succ]
            if prog.node_insn(n).op in ("ret", "retf"):
                ss += sorted(prog.ret_of.get(n, ()))
            return ss

        for mod, u in prog.units.items():
            for off, i in u.insns.items():
                n = (mod, off)
                if (n in self.fp.nodes and not self.main.states(n)) or n not in prog.succ:
                    continue
                if i.op == "int" and live(n):
                    out.setdefault(n, "int")
                if i.op in ("cli", "popf", "iret") and live(n):
                    out.setdefault(n, "clear")
                if i.op in ("sti", "popf"):
                    states = self.main.states(n)
                    if states and all(st.iflag == 1 for st in states):
                        continue
                    for m in after(n) if i.op == "popf" else [x for s in after(n) for x in after(s)]:
                        out[m] = "if"   # checked in every build: wins over the other kinds
        return out

    def raise_errors(self):
        if self.errors:
            raise Violation("IRQ0 footprint:\n" + "\n".join(sorted(set(self.errors))[:60]))

    def rows(self) -> list[str]:
        out = []
        fp = self.fp

        def merged(cls, kind):
            spans = sorted((lo, hi, sites) for (c, lo, hi, k), sites in fp.mem.items()
                           if c == cls and k == kind)
            acc = []
            for lo, hi, sites in spans:
                if acc and lo <= acc[-1][1] + 1:
                    acc[-1] = (acc[-1][0], max(acc[-1][1], hi), acc[-1][2] | sites)
                else:
                    acc.append((lo, hi, set(sites)))
            return acc

        for cls in sorted({c for c, *_ in fp.mem}):
            for kind in ("r", "w"):
                for lo, hi, sites in merged(cls, kind):
                    out.append(f"mem,{cls},0x{lo:04x},0x{hi:04x},{kind},{' '.join(sorted(sites))}")
        for (port, kind), sites in sorted(fp.ports.items()):
            out.append(f"port,{PORTS[port].split(' ')[0]},0x{port:03x},0x{port:03x},{kind},{' '.join(sorted(sites))}")
        out.append(f"stack,K,-0x{fp.depth:x},-0x1,rw,{site(self.handler.entry)}")
        for v, sites in sorted(fp.ifs.items(), key=str):
            out.append(f"if,,{v},{v},w,{' '.join(sorted(sites))}")
        for name, sites in sorted(fp.hooks.items()):
            out.append(f"hook,{name},,,,{' '.join(sorted(sites))}")
        for name, sites in sorted(fp.runtime.items()):
            out.append(f"runtime,{name},,,,{' '.join(sorted(sites))}")
        for name, sites in sorted(fp.exits.items()):
            out.append(f"exit,{name},,,,{' '.join(sorted(sites))}")
        for cls, sites in sorted(fp.clamped.items()):
            lo, hi = self.handler.extents[cls]
            out.append(f"extent,{cls},0x{lo:04x},0x{hi:04x},rw,{' '.join(sorted(sites))}")
        for cls, sites in sorted(fp.huge.items()):
            out.append(f"huge,{cls},,,,{' '.join(sorted(sites))}")
        for n, cls, lo, hi, kind, written in sorted(self.sync):
            out.append(f"sync,{cls},0x{lo:04x},0x{hi:04x},{kind},{site(n)}")
        for n in sorted(self.shadow):
            out.append(f"shadow,,,,,{site(n)}")
        return out

    def summary(self) -> str:
        c = self.counts
        return ("irq footprint: handler " + f"{len(self.fp.nodes)} instructions, stack {self.fp.depth} bytes; "
                + "main accesses " + ", ".join(f"{k} {v}" for k, v in sorted(c.items())))


def prove(prog, gen=False) -> Proof:
    """The proof of prog; `gen`: gen's program (Proof, footprint)."""
    p = Proof(prog, gen=gen)
    if p.cache_note:
        print(p.cache_note)
    p.raise_errors()
    return p
