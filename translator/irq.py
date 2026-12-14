"""IRQ handler footprint proof (the asynchronous interrupt option): gen time, generated
code unchanged. The host runs' interrupt monitor ("the monitor") checks at run time
what the proof leaves to it.

Handlers: every one the game installs (HANDLERS, annotations/irq-handlers.csv), each an
abstract interpretation of the lifted IR (translator/sem.py) over its CFG; one footprint for the set (merge). Values: constants,
unsigned and signed ranges, byte pairs (`b`: a known byte under another), the
interrupted registers (whole or halves), entry SP plus a displacement, segment
classes, words loaded through a displacement (typed by it). Contexts: a call enters
its target with the input as markers; CTX_LIMIT exact inputs per function, then one
joined context per DS classes and constant argument words; a function calling itself
nests SELF_DEPTH deep, deeper is recursion (an error). States per context and
instruction are partitioned by SP, BP and DS (and the counter of a leaf loop counted
below UNROLL, which runs unrolled), joined within a partition, widened at loop heads
to the compare constants nearby (thresholds) after WIDEN changes. Branches narrow
both compared operands (registers, stack slots, memory facts, the slot a register
was just loaded from; constants or bounded values), and JZ/JNZ/JS/JNS after
DEC/INC/ADD/SUB/AND/OR/XOR/NEG of a register its new value against 0. REP MOVS/STOS is one access over
the bytes any count in CX moves. Segment classes: a load-relative link paragraph
(four hex digits; the drivers' at emit.DRIVER_SEG), `abs:XXXX` an absolute paragraph
(the BIOS tick the BIOS chain runs, rt_bios_int08; segment 0, the EMS resolver's
null result, is left out: a runtime row, the monitor fails any handler access there), a
runtime class `[C:a-b]` (segments the words at C:a..b hold: the EMS frame segment,
buffers; the monitor places them at run time), `K` (the interrupted stack). Loads inside an
annotations/irq-bounds.csv variable or byte table take its bound; a handler store
outside it is an error, one that may break it a runtime row (the monitor checks every bound
at handler entry and return); accesses of a class with an extent row (`*`) are
clamped to it. INT 67h AH=44h/47h/48h is the runtime's EMS service (runtime rows).
Proved, else Violation: no interrupted register, flag or stack word is read but
to save it (a push or its copy), every exit (IRET, or the chain to the BIOS
handler with the frame in place) has every register, SP and the frame as on entry,
no DF read, every port in PORTS, no other software interrupt, no recursion, no
indirect transfer but traced far calls, the BIOS chain, and the near indirect calls
annotations/irq-hooks.csv lists: those follow their indirect.csv traced targets, each
continuing after its return (a routine that never returns gives none), and the
generated call stops on any other target (emit.py). A possible divide fault is listed
(runtime row).

Main code: a forward analysis over emit.Program's graph from the MZ entry with the
DOS state; the handler entries are not main code. States are kept per context
(function entry, entry DS, entry SS): a call enters its targets' contexts, a return
site joins the caller's stack and BP with the callee context's state at its returns
(DS and the rest), so a function entered with several DS values is classified once
per value. State: segment registers, the general registers as constants (byte
halves too), the stack since the function entry (push/pop, `mov bp,sp`/`mov sp,bp`,
SP adjustments), IF and the STI shadow, and code-segment words stored on the path
(`mov cs:[x],ds` ... `mov ds,cs:[x]`; killed by stores that may overlap them, an
indexed writer by its self-modifying.csv region, else all). Unresolved transfers
reach their traced targets (indirect.csv); an untraced call keeps DS (Borland C; the
monitor checks); INT 21h AH=4Ch ends a path. annotations/irq-ds.csv declares
entries that return the caller's DS where the analysis cannot see it. Constant-
address word stores give memory slots (resolved by iteration). Each access of a reached instruction is masked (IF = 0
or STI shadow in every context: no delivery before it), disjoint (known address
outside the footprint), sync (may meet it: a read of a handler-written byte, a
write of a handler-accessed byte, a handler port; an indexed access whose
displacement lies in a footprint interval of its segment) or monitored (segment or
offset unknown, or not reached; host runs check them; annotations/irq-sync.csv
declares the ones they found meeting it: sync for the declared span); the worst
context counts. Runtime classes are only located at run time. A sync access to a
handler-written byte must lower to one 68k instruction that touches memory, or to
straight-line code the emitter runs under rt_irq_hold (Proof.held, irq-hold.csv), and
no compute row may contain a sync access, else Violation; main writes of bounded
variables are checked by the monitor whenever a handler reads them.
Output build/gen/irq-footprint.csv: kind (mem, port, if, hook, runtime, exit, extent,
stack, save, dead, stale, entry, sync), class, first, last, access, where. An `entry` row is
an irq-entry-bounds.csv bound: register, lo, hi, step (in the access column) and the site.

Also: the runtime's port answers (PORT_IN, irq-ports.csv), listed vectors through
segment 0 (IVT, irq-ivt.csv), flags of interrupted state an error only where read, a computed paragraph in a
segment register an error only where used, constant-address stores that set memory
facts, and private stacks (STACKS, irq-stacks.csv) with the interrupted SS:SP saved in module memory
(SAVE; `save` rows, whose bytes host lockstep does not compare), and stores of interrupted
state that annotations/irq-dead-stores.csv lists, each into its span, which only its listed
readers read (`dead` rows: lockstep masks the span; a host monitor fails a listed read of
bytes a listed store wrote last).
"""

from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import image, irqcache, jobs, port

V = port.variant
from .decode import Far, Imm, Mem, Reg
from .ir import FLAG_KINDS, T, mask
from .lower import CC_READS, LOADSEG
from .sem import lift

M = image.M
# The port's interrupt facts (annotations): the ports the handlers may touch
# (irq-ports.csv: port -> name), the ones whose writes reach a device model
# (`device`, rt_out8), and what the runtime's device model answers to an IN
# (`in`); the interrupt vector table entries a handler may access through segment 0
# (irq-ivt.csv: (first, last) -> reason); the private stacks a handler switches to
# (`mov ss,<class>` then `mov sp,imm`; irq-stacks.csv: class -> (lowest byte, top)).
# Offsets on a private stack are ('sp', PRIV + offset); its bytes are handler-written memory.
PORTS = {int(r["port"], 16): r["name"] for r in image.rows("irq-ports.csv")}
OPL_PORTS = tuple(int(r["port"], 16) for r in image.rows("irq-ports.csv") if r["device"])
PORT_IN = {int(r["port"], 16): int(r["in"], 16) for r in image.rows("irq-ports.csv") if r["in"]}
IVT = {(int(r["first"], 16), int(r["last"], 16)): r["reason"] for r in image.rows("irq-ivt.csv")}
STACKS = {r["class"]: (int(r["first"], 16), int(r["top"], 16)) for r in image.rows("irq-stacks.csv")}
PRIV = -0x100000
# A constant-address store of the interrupted SS or SP to a module class is a save,
# kept (as a slot SAVE - k) across calls; a load of it gives the value back, a store
# that may meet it kills it, and any other handler write of its bytes is an error
SAVE = -(1 << 40)
_SAVES: dict = {}


# Drivers' call gates (irq-gates.csv): entered with a function number in AX, a gate
# looks the number up in the driver's function table and jumps there (a far jump by
# push/push/retf at the jump row). The proof takes AX at the entry (kept in GATE_SLOT)
# and jumps to that function in each listed driver's table (the model's driver_table;
# no store in a driver may address its table)
GATES = {(r["module"], int(r["offset"], 16)): (r["jump_module"], int(r["jump_offset"], 16))
         for r in image.rows("irq-gates.csv")}
GATE_DRIVERS = tuple(dict.fromkeys(m for r in image.rows("irq-gates.csv") for m in r["drivers"].split()))
GATE_SLOT = SAVE - (1 << 20)
if GATES and not port.OPTIONS["drivers"]:
    raise port.PortError("irq-gates.csv: call gates into drivers under the drivers=False option")
if GATES and not hasattr(M, "driver_table"):
    raise port.PortError("irq-gates.csv: call gates need the model's driver_table")


def gate_targets(prog, fn: int) -> list[tuple[str, int]]:
    return [(m, off) for m in GATE_DRIVERS if m in prog.units
            for f, off in M.driver_table(prog.units[m].module.data) if f == fn]


# A far pointer advance (a huge-pointer idiom, found by pattern): `mov R,DS|ES`,
# the paragraph shifted into CX:R, offset and a 32-bit count added, shifted back and
# loaded by `mov DS|ES,R`: the new segment is the old one's classes a forward paragraph
# step (any; the monitor checks every access)
IDIOM_SLOT = SAVE - (1 << 21)


def advance_idioms(prog) -> dict:
    """end node (`mov DS|ES,R`) -> start node (`mov R,DS|ES`), straight-line code."""
    out = {}
    for mod, u in prog.units.items():
        offs = sorted(u.insns)
        for k, off in enumerate(offs):
            i = u.insns[off]
            if i.op != "mov" or not (isinstance(i.operands[0], Reg) and i.operands[0].name in ("ds", "es")
                                     and isinstance(i.operands[1], Reg)):
                continue
            r = i.operands[1].name
            prev = [u.insns[o] for o in offs[max(0, k - 8):k]]
            if sum(1 for j in prev if j.op == "rcr" and j.operands[0] == Reg(r)) != 4:
                continue
            for b in range(k - 1, max(-1, k - 45), -1):
                j = u.insns[offs[b]]
                if j.op in ("jmp", "jcc", "call", "callf", "jmpf", "ret", "retf", "iret", "int", "loop",
                            "jcxz"):
                    break
                if j.op == "mov" and j.operands[0] == Reg(r) and isinstance(j.operands[1], Reg) and \
                        j.operands[1].name in ("ds", "es"):
                    out[(mod, off)] = (mod, offs[b])
                    break
    return out


def save_key(cls: str, a: int, w: int) -> int:
    if (cls, a, w) not in _SAVES:
        _SAVES[(cls, a, w)] = SAVE - len(_SAVES)
    return _SAVES[(cls, a, w)]


def private(d) -> bool:
    return PRIV <= d < PRIV + 0x10000


def stack_seg(seg) -> bool:
    """SS as the interrupted stack's or a listed private stack's class."""
    return seg == ("e", "ss") or (seg[0] == "s" and len(seg[1]) == 1 and next(iter(seg[1])) in STACKS)
NULL_CLASS = "abs:0000"   # the EMS resolver's failure result 0000:0000
BIOS_TICK = ("abs:0040", 0x6C, 0x70)  # rt_bios_int08: tick dword, midnight byte (0040:006C)
# The BIOS INT 08h chain (an indirect.csv target, port.BIOS_ENTRY) and the keyboard hook's
# chain (rt_bios_int15, port.BIOS_INT15); None: the port's handlers chain to neither
BIOS_ENTRY = ("-", port.get("BIOS_ENTRY")) if port.get("BIOS_ENTRY") is not None else None
BIOS_INT15 = ("-", port.get("BIOS_INT15")) if port.get("BIOS_INT15") is not None else None
# The hardware interrupt handlers the game installs -> vector, and the entries.csv
# "interrupt handler" rows no hardware interrupt enters (irq-handlers.csv, kind
# `hardware` or `not-hardware`)
HANDLERS = {(r["module"], int(r["offset"], 16)): int(r["vector"], 16)
            for r in image.rows("irq-handlers.csv") if r["kind"] == "hardware"}
NOT_HARDWARE = {(r["module"], int(r["offset"], 16)): r["reason"]
                for r in image.rows("irq-handlers.csv") if r["kind"] == "not-hardware"}
# Entry state of a handler beyond its vector's (an INT 15h keyboard intercept: 4Fh in AH,
# the scan code in AL, CF set): {handler: ({register: class}, {flag: class})} (port.IRQ_ENTRY)
ENTRY: dict = dict(port.get("IRQ_ENTRY"))
EMS_HANDLER = {0x44: "map a page", 0x47: "save the page map", 0x48: "restore the page map"}
# INT 16h in a handler (the keyboard hook drains the BIOS buffer): rt_int16
KEY_HANDLER = {0x00: "read a key", 0x01: "check for a key"}
SIGNATURES = 64                      # signatures per context and instruction before joining
INDEX_ENDS = {0xFF, 0x1FF, 0x3FF, 0xFFF}    # widening's upper steps below 7FFFh: a byte, a
                                            # byte index scaled to words or dwords, 4K
WIDEN = 6                            # joins that change a loop head's state before widening (4x elsewhere)
STATES = 400_000                     # handler states (context, instruction, signature) at most
WINDOW = 0x40                        # caller stack bytes above a callee's return address it sees
TH_SPAN = 0x200                      # bytes around a loop head whose compare constants bound widening
SELF_DEPTH = 3                       # nested contexts of a function calling itself
CTX_LIMIT = V("irq_ctx_limit")       # exact input contexts per function before one joined one
REGS = ("ax", "bx", "cx", "dx", "si", "di", "bp", "sp", "cs", "ds", "es", "ss", "flagsx")
HALF = {"al": ("ax", 0), "ah": ("ax", 1), "bl": ("bx", 0), "bh": ("bx", 1),
        "cl": ("cx", 0), "ch": ("cx", 1), "dl": ("dx", 0), "dh": ("dx", 1)}
FLAGS = ("CF", "PF", "AF", "ZF", "SF", "TF", "IF", "DF", "OF")
X = ("x",)
TAINT = ("e", "h", "p", "x")


class Violation(Exception):
    pass


def bounds(gaps: dict | None = None) -> dict[tuple[str, int, int], tuple[int, int, int]]:
    """(class, first, width) -> (lo, hi, last): every element at first..last (a
    variable, or `first-last` a table of bytes or of words, `last` its last byte)
    holds lo..hi (with an `except` sentinel next to it, the interval holding both:
    FFh or 0..8 is -1..8; with one apart from it, their hull, and `gaps` gets
    (class, first, width) -> (sentinel, lo, hi) for the not-equal edge's narrowing);
    a load that lies inside takes the bound (in a word table, one starting at an
    element: the monitor checks the alignment)."""
    out = {}
    for r in image.rows("irq-bounds.csv"):
        if r["variable"] == "*" or r["width"] in ("*", "far"):
            continue
        first, _, last = r["variable"].partition("-")
        w = int(r["width"])
        if last and (w not in (8, 16) or w == 16 and (int(last, 16) - int(first, 16)) % 2 != 1):
            raise Violation(f"irq-bounds.csv: table {r['class']}:{r['variable']} of {w}-bit elements")
        lo, hi = int(r["lo"], 16), int(r["hi"], 16)
        if (r.get("except") or "").strip():     # a sentinel, else lo..hi: as one interval
            x = int(r["except"], 16)
            if not (lo <= hi <= mask(w)) or x > mask(w) or lo <= x <= hi:
                raise Violation(f"irq-bounds.csv: {r['class']}:{r['variable']} except {r['except']}: "
                                f"not a {w}-bit value outside {r['lo']}..{r['hi']}")
            if x == hi + 1:
                hi = x
            elif x == mask(w) and lo == 0:
                lo = -1     # FFh (FFFFh) or 0..hi: the signed interval -1..hi
            else:           # apart: the hull, narrowed on a compare's not-equal edge
                if gaps is not None:
                    gaps[(r["class"], int(first, 16), w)] = (x, lo, hi)
                lo, hi = min(lo, x), max(hi, x)
        out[(r["class"], int(first, 16), w)] = (lo, hi, int(last or first, 16))
    return out


def gap_of(gaps, rows, cls, a, b, w):
    """The apart sentinel (sentinel, lo, hi) of the irq-bounds.csv row a w-bit load
    of cls bytes a..b takes its bound from, else None."""
    for key, got in gaps.items():
        if bound_of({key: rows[key]}, cls, a, b, w) is not None:
            return got
    return None


def bound_of(rows, cls, a, b, w):
    """The irq-bounds.csv bound (lo, hi) of a w-bit load of cls bytes a..b, else None."""
    for (bc, first, bw), (lo, hi, last) in rows.items():
        if bc != cls or bw != w:
            continue
        if w == 16 and last > first:    # a word table: a load starting at an element
            if first <= a and b <= last and (a - first) % 2 == 0:
                return lo, hi
        elif first <= a and b <= last + w // 8 - 1 and (w == 8 or a == first):
            return lo, hi
    return None


def segs() -> list[tuple[str, int, int, str]]:
    """annotations/irq-segs.csv: (class, first, last, segment class): the words at
    class:first..last a handler loads as segments hold that class (host runs check
    them whenever a handler reads them, as bounds of its paragraph)."""
    return [(r["class"], int(r["first"], 16), int(r["last"], 16), r["segment"])
            for r in image.rows("irq-segs.csv")]


def seg_rows(rows, cls, a, b):
    """The segment classes irq-segs.csv rows give a word load of cls bytes a..b:
    the classes of the contiguous rows covering it, but `none` (a word no handler
    access goes through); None: not covered."""
    got, at = set(), a
    for c, f, last, sc in sorted(rows):
        if c == cls and f <= at <= last:
            if sc != "none":
                got.add(sc)
            at = last + 1
            if at > b:
                return got or None
    return None


def dead_stores() -> dict[tuple[str, int], tuple[tuple[str, int, int], frozenset]]:
    """annotations/irq-dead-stores.csv: (module, offset) -> ((class, first, last),
    readers): a handler store of interrupted state to a span no reader takes while it
    holds that value (dead on every route, but timing-dependent). The proof accepts it
    when every store there stays in the span, and fails any read of the span by a
    site not in `readers` (handler or main code); `dead` footprint rows name the span
    (lockstep masks it) and the stores and readers (a host monitor fails a listed
    read whose bytes a listed store wrote last)."""
    out = {}
    for r in image.rows("irq-dead-stores.csv"):
        readers = set()
        for t in r["readers"].replace("/", " ").split():
            mod, _, off = t.partition("+")
            if not mod or not re.fullmatch(r"(0x)?[0-9A-Fa-f]+", off):
                raise Violation(f"irq-dead-stores.csv: reader {t!r} is no MODULE+OFFSET")
            readers.add(site((mod, int(off, 16))))
        out[(r["module"], int(r["offset"], 16))] = (
            (r["class"], int(r["first"], 16), int(r["last"], 16)), frozenset(readers))
    return out


def load_bounds() -> dict[tuple[str, int], tuple[int, int]]:
    """annotations/irq-load-bounds.csv: (module, offset) -> (lo, hi): the value the
    handler instruction at that site loads from memory (a word or a byte by its operand
    size) lies in lo..hi (measured; a runtime row: the monitor checks every execution)."""
    out = {}
    for r in image.rows("irq-load-bounds.csv"):
        lo, hi = int(r["lo"], 16), int(r["hi"], 16)
        if not 0 <= lo <= hi <= 0xFFFF:
            raise Violation(f"irq-load-bounds.csv: {r['module']}+{r['offset']}: bound {r['lo']}..{r['hi']}")
        out[(r["module"], int(r["offset"], 16))] = (lo, hi)
    return out


ENTRY_REGS = ("ax", "bx", "cx", "dx", "si", "di", "bp")


def entry_bounds() -> dict[tuple[str, int], list[tuple[str, int, int, int]]]:
    """annotations/irq-entry-bounds.csv: (module, offset) -> [(register, lo, hi, step)]: at
    every handler execution of the instruction there, the register holds a value of
    lo..hi with (value - lo) % step == 0 (derived or measured; the footprint's `entry`
    row: the monitor checks every execution and stops on any other value)."""
    out = defaultdict(list)
    for r in image.rows("irq-entry-bounds.csv"):
        at = f"{r['module']}+{r['offset']}"
        reg = r["register"].strip().lower()
        if reg not in ENTRY_REGS:
            raise Violation(f"irq-entry-bounds.csv: {at}: register {r['register']!r} "
                            f"(one of {', '.join(ENTRY_REGS)})")
        lo, hi = int(r["lo"], 16), int(r["hi"], 16)
        step = int(r.get("step") or "1", 16)
        if not 0 <= lo <= hi <= 0xFFFF or step < 1 or (hi - lo) % step:
            raise Violation(f"irq-entry-bounds.csv: {at}: bound {r['lo']}..{r['hi']} step {r.get('step')} "
                            f"(lo <= hi <= FFFF, hi - lo a multiple of step)")
        key = (r["module"], int(r["offset"], 16))
        if any(b[0] == reg for b in out[key]):
            raise Violation(f"irq-entry-bounds.csv: {at}: two rows for {reg}")
        out[key].append((reg, lo, hi, step))
    return dict(out)


def stale() -> dict[tuple[str, int], tuple[int, int, int]]:
    """annotations/irq-stale.csv: (module, offset) -> (width, lo, hi): a read of a private stack
    word the handler's path may not have written (an earlier handler run's word: the
    private stacks are the handlers' own), bounded (host runs check the value read and
    that no main code writes a private stack)."""
    out = {}
    for r in image.rows("irq-stale.csv"):
        mod, _, off = r["site"].partition("+")
        out[(mod, int(off, 16))] = (int(r["width"]), int(r["lo"], 16), int(r["hi"], 16))
    return out


def tables() -> dict[str, list[tuple[int, int]]]:
    """Class -> [(first, last)]: tables (irq-bounds.csv width `*`, variable
    `first-last`) a handler access starting inside stays in (clamped; the monitor checks)."""
    out = defaultdict(list)
    for r in image.rows("irq-bounds.csv"):
        if r["width"] in ("*", "far"):
            first, _, last = r["variable"].partition("-")
            out[r["class"]].append((int(first, 16), int(last, 16)))
    return out


def far_tables() -> dict[str, list[tuple[int, int, int, int]]]:
    """Class -> [(first, last, lo, hi)]: tables of far pointers (irq-bounds.csv width
    `far`; clamped as tables) whose offset words hold lo..hi: a word load at an element's
    offset (its range starting at first + 4k) takes the bound (the monitor checks the offsets at each
    handler read, and each listed load's element phase)."""
    out = defaultdict(list)
    for r in image.rows("irq-bounds.csv"):
        if r["width"] == "far":
            first, _, last = r["variable"].partition("-")
            out[r["class"]].append((int(first, 16), int(last, 16), int(r["lo"], 16), int(r["hi"], 16)))
    return out


def extents() -> dict[str, tuple[int, int]]:
    """class -> (lo, hi): the offsets every handler access of the class lies in (variable
    `*`); a wider access range is clamped and listed (extent rows; the monitor checks)."""
    return {r["class"]: (int(r["lo"], 16), int(r["hi"], 16))
            for r in image.rows("irq-bounds.csv") if r["variable"] == "*"}


def stops() -> dict[tuple[str, int], str]:
    """irq-stops.csv: calls a handler may reach whose path is deferred (reason); the
    generated call stops (emit.py) and the proof ends the path there."""
    return {(r["module"], int(r["offset"], 16)): r["reason"] for r in image.rows("irq-stops.csv")}


def declared_sync() -> dict[tuple[str, int], list[tuple[str, int, int, str]]]:
    """(module, offset) -> [(class, first, last, access)]: monitored accesses that the
    host runs found meeting the footprint (irq-sync.csv); sync for that span."""
    out = defaultdict(list)
    for r in image.rows("irq-sync.csv"):
        out[(r["module"], int(r["offset"], 16))].append(
            (r["class"], int(r["first"], 16), int(r["last"], 16), r["access"]))
    return dict(out)


# Runtime classes: a segment register loaded from a handler-visible word of class
# C at offsets a..b (an indexed word: every offset its address may take) is the
# class "[C:a-b]": the paragraphs those words hold when the access runs. The
# monitor takes them at each handler entry and adds the words the handler stores
# there while it runs. An index range wider than RUNTIME_SPAN is an error (an
# unbounded index).
RUNTIME_SPAN = 0x400


def runtime_class(cls, a, b) -> str:
    return f"[{cls}:{a:04X}-{b:04X}]"


# Memory facts: a cmp/test of a non-stack memory operand keeps the value it read
# (narrowed by the branch after it) as a state slot keyed by the operand's form, so
# compiled code's reload of a tested field sees the bound. A store through the
# fact's own form sets it; it dies when a register of its address changes, at a
# non-stack store that may meet it (any but one through the same address registers
# to other bytes), at calls (a constant-address one enters the callee, and one the
# callee holds at its return is the caller's: irq_call_facts), and at INT 67h unless its
# segment is a module class. States apart by the constant values of the tested flag
# bytes they know (fact_paths, irq_fact_paths).
FACT = 1 << 32
_FACTS: dict = {}
FACT_REGS: dict = {}
FACT_FORM: dict = {}


def fact_key(m) -> int:
    form = (m.seg, m.base, m.index, m.disp, m.width)
    if form not in _FACTS:
        _FACTS[form] = FACT + len(_FACTS)
        FACT_REGS[_FACTS[form]] = {r for r in (m.seg, m.base, m.index) if r}
        FACT_FORM[_FACTS[form]] = form
    return _FACTS[form]


SWAP = {"e": "e", "ne": "ne", "b": "a", "a": "b", "be": "ae", "ae": "be",
        "l": "g", "g": "l", "le": "ge", "ge": "le"}


def bound(x, w, cc, y):
    """x bounded by `x cc y` (y a constant or a range): the new value, None (no
    bound), or False (infeasible)."""
    half = 1 << (w - 1)
    clo, chi = srng(y, w)
    if cc in ("l", "ge", "le", "g"):        # on the signed interval
        lo, hi = signed(*srng(x, w), w) or (-half, half - 1)
        got = signed(clo, chi, w)
        if got is None:
            return None
        clo, chi = got
    else:
        lo, hi = srng(x, w)
        if lo < 0 and cc in ("e", "ne"):
            clo, chi = signed(clo, chi, w) or (clo, chi)
        elif lo < 0:
            lo, hi = rng(x, w)
        if clo < 0 and lo >= 0:
            clo, chi = rng(y, w)
    if cc in ("b", "l"):
        hi = min(hi, chi - 1)
    elif cc in ("be", "le"):
        hi = min(hi, chi)
    elif cc in ("a", "g"):
        lo = max(lo, clo + 1)
    elif cc in ("ae", "ge"):
        lo = max(lo, clo)
    elif cc == "e":
        lo, hi = max(lo, clo), min(hi, chi)
    elif cc == "ne" and clo == chi:
        lo, hi = lo + (lo == clo), hi - (hi == clo)
    else:
        return None
    if lo > hi:
        return False
    return mk(lo, hi, w)


def self_depth(ctx) -> int:
    """How many nested self-call contexts ctx is in."""
    d = 0
    while isinstance(ctx[1], tuple) and ctx[1][0] == "self":
        d, ctx = d + 1, ctx[1][1]
    return d


def code_class(prog, n) -> str:
    """The class of a static code segment: its link paragraph (load-relative; a
    driver's at its emit.DRIVER_SEG)."""
    from .emit import DRIVER_SEG
    u = prog.units[n[0]]
    return f"{u.cs[n[1]] + DRIVER_SEG.get(n[0], 0):04X}"


def handler_entries() -> dict[tuple[str, int], int]:
    """HANDLERS, checked against entries.csv: every "interrupt handler" row is a
    hardware handler or in NOT_HARDWARE, and each of those is an entries.csv row (an overlay
    manager's trap may be found first as a far pointer in the manager's data)."""
    entries = {(r["module"], int(r["offset"], 16)): r["reason"] for r in image.rows("entries.csv")}
    rows = {n for n, why in entries.items() if why == "interrupt handler"}
    known = set(HANDLERS) | set(NOT_HARDWARE)
    if not rows <= known or not known <= set(entries):
        raise Violation(f"entries.csv interrupt handlers {sorted(rows)} are not HANDLERS and NOT_HARDWARE")
    return dict(HANDLERS)


def traced_far(prog, n) -> list:
    """The traced targets of an indirect far transfer (indirect.csv), an interrupt
    handler the trace entered through it ("(isr)", a call of the previous handler)
    included; the BIOS tick as BIOS_ENTRY."""
    out = []
    for r in image.rows("indirect.csv"):
        if (r["module"], int(r["offset"], 16)) == n:
            for t in r["traced_targets"].split():
                if t != "(isr)":
                    mod, off = t.split("+")
                    out.append((mod, int(off, 16)))
    return list(dict.fromkeys(out))


def hooks() -> dict[tuple[str, int], list[tuple[str, int]]]:
    """irq-hooks.csv: indirect calls the handler reaches -> the targets the generated
    call dispatches to (indirect.csv's switch and traced targets, as emit.py reads
    them); it stops on any other (emit.py), so the proof follows exactly these."""
    def targets(r):
        # emit.py's parse: "(isr)" marks the target before it as an interrupt handler
        # the trace entered there, not a target of the site
        ts = [t for col in ("switch_targets", "traced_targets") for t in r[col].split()]
        return list(dict.fromkeys((t.split("+")[0], int(t.split("+")[1], 16))
                                  for k, t in enumerate(ts)
                                  if t != "(isr)" and ts[k + 1:k + 2] != ["(isr)"]))
    listed = {(r["module"], int(r["offset"], 16)): targets(r) for r in image.rows("indirect.csv")}
    out = {}
    for r in image.rows("irq-hooks.csv"):
        n = (r["module"], int(r["offset"], 16))
        if not listed.get(n):
            raise Violation(f"irq-hooks.csv: {site(n)} has no targets in indirect.csv")
        out[n] = listed[n]
    return out


# -- abstract values -----------------------------------------------------------
def pointer_targets(mod, text) -> list:
    """The traced targets of every far transfer in mod through the same fixed
    pointer (indirect.csv's instruction text): what that variable held."""
    out = []
    for r in image.rows("indirect.csv"):
        if r["module"] == mod and r["instruction"] == text:
            for t in r["traced_targets"].split():
                if t != "(isr)":
                    m, off = t.split("+")
                    out.append((m, int(off, 16)))
    return list(dict.fromkeys(out))


def raw(v):
    """A value without its input marker: ('in', r, v) is v, the callee's input
    register r (Handler.call), kept through copies so a return can give the
    caller its own value back."""
    return v[2] if v[0] == "in" else v


def rng(v, w):
    """Unsigned (lo, hi) of a handler-defined value, else None."""
    v = raw(v)
    k = v[0]
    if k == "c":
        return v[1] & mask(w), v[1] & mask(w)
    if k == "r":
        return (v[1], v[2]) if 0 <= v[1] and v[2] <= mask(w) else (0, mask(w))
    if k in ("l", "s", "sd"):
        return 0, mask(w)
    if k == "b" and w == 16:
        lo, hi = rng(v[1], 8), rng(v[2], 8)
        return lo[0] | hi[0] << 8, lo[1] | hi[1] << 8
    if k == "b":
        return 0, mask(w)
    return None


def srng(v, w):
    """(lo, hi) as a signed interval when the value is one (a range ("r", lo, hi)
    with lo < 0: -1..N and the like, or a word's bytes apart with the high one signed:
    their hull), else as rng."""
    v = raw(v)
    if v[0] == "r" and v[1] < 0 and v[2] <= mask(w):
        return v[1], v[2]
    if v[0] == "b" and w == 16 and raw(v[2])[0] == "r" and raw(v[2])[1] < 0:
        a, h = rng(v[1], 8), raw(v[2])      # bytes apart, the high one signed (combine)
        return h[1] * 256 + a[0], h[2] * 256 + a[1]
    return rng(v, w)


def signed(lo, hi, w):
    """An unsigned or signed interval as a signed one, else None (it crosses 8000h)."""
    half = 1 << (w - 1)
    if lo < 0 or hi < half:
        return lo, hi
    if lo >= half:
        return lo - 2 * half, hi - 2 * half
    return None


def mk(lo, hi, w):
    """A range of w-bit values: unsigned, or signed (lo < 0) when it holds
    values on both sides of zero; else every value. Wrapped sums fold back."""
    full = 1 << w
    if lo >= full:
        lo, hi = lo - full, hi - full
    elif hi >= full > lo and lo - full >= -(full >> 1) and hi - full < full >> 1:
        lo, hi = lo - full, hi - full
    if lo < 0 and lo >= -(full >> 1) and hi < 0:
        lo, hi = lo + full, hi + full
    if lo < -(full >> 1) or hi > mask(w) or (lo < 0 and hi >= full >> 1):
        return ("r", 0, mask(w))
    return ("c", lo & mask(w)) if lo == hi else ("r", lo, hi)


def hull(x, y, w):
    """The smaller of the unsigned and the signed hull of two intervals."""
    u = (min(x[0], y[0]), max(x[1], y[1])) if x[0] >= 0 and y[0] >= 0 else None
    sx, sy = signed(*x, w), signed(*y, w)
    s_ = (min(sx[0], sy[0]), max(sx[1], sy[1])) if sx and sy else None
    if u is None and s_ is None:
        return ("r", 0, mask(w))
    if u is None or (s_ is not None and s_[1] - s_[0] < u[1] - u[0]):
        return mk(*s_, w)
    return mk(*u, w)


def split(v, k):
    v = raw(v)
    t = v[0]
    if t == "c":
        return ("c", v[1] >> 8 * k & 0xFF)
    if t == "r" and not k and v[1] >> 8 == v[2] >> 8:     # one high byte: the low bytes exact
        return mk(v[1] & 0xFF, v[2] & 0xFF, 8)
    if t == "r" and v[1] < 0:      # a signed word: its high byte signed (-1..0: 00h or FFh)
        return mk(v[1] >> 8, v[2] >> 8, 8) if k and V("irq_signed_bytes") else ("r", 0, 0xFF)
    if t == "r":
        return mk(v[1] >> 8 * k if k else v[1], v[2] >> 8 * k if k else v[2], 8) if k or v[2] < 256 \
            else ("r", 0, 0xFF)
    if t == "e":
        return ("h", v[1], k)
    if t in ("p", "b"):
        return v[1 + k]
    if t in ("l", "s", "sd"):
        return ("r", 0, 0xFF)
    return X


def combine(lo, hi):
    lo, hi = raw(lo), raw(hi)
    if lo[0] == "c" and hi[0] == "c":
        return ("c", lo[1] | hi[1] << 8)
    if lo[0] == "h" and hi[0] == "h" and lo[1] == hi[1] and (lo[2], hi[2]) == (0, 1):
        return ("e", lo[1])
    # nothing known of either byte: X, so that join absorbs X (a caller's word on one
    # path only joins to X, join_states; as a pair, the next caller's word made it a pair
    # again and every caller flipped a joined context's entry, changes that widen)
    if lo == X and hi == X:
        return X
    if lo[0] in TAINT or hi[0] in TAINT:
        return ("p", lo, hi)
    if hi[0] == "r" and hi[1] < 0 and V("irq_signed_bytes"):    # a signed high byte (split)
        a = rng(lo, 8)
        if a == (0, 0xFF) or hi[1] == hi[2]:    # the signed interval is exact
            return mk(hi[1] * 256 + a[0], hi[2] * 256 + a[1], 16)
        return ("b", mk(*a, 8), hi)     # else the bytes apart (srng: the signed hull)
    a, b = rng(lo, 8), rng(hi, 8)
    if b[0] != b[1] and a != (0, 0xFF):     # not one interval: the bytes apart
        return ("b", mk(*a, 8), mk(*b, 8))
    return mk(a[0] | b[0] << 8, a[1] | b[1] << 8, 16)


def join8(a, b):
    a, b = raw(a), raw(b)
    if a == b:
        return a
    if a[0] in TAINT or b[0] in TAINT:
        return X
    return hull(srng(a, 8), srng(b, 8), 8)


def join_flag(x, y):
    """Flag values; None (the interrupted flag) absorbs."""
    return x if x == y else None if x is None or y is None else ("r", 0, 1)


def join(a, b):
    """Values on two paths: interrupted state on either stays X (reading it
    fails); handler values of different kinds join to the full range."""
    if a == b:
        return a
    if a[0] == "in" and b[0] == "in" and a[1] == b[1]:
        return ("in", a[1], join(a[2], b[2]))
    a, b = raw(a), raw(b)
    if a == b:
        return a
    if a[0] == "w" and b[0] == "w":     # FLAGS images (Handler.flags_value)
        return ("w", tuple(join_flag(x, y) for x, y in zip(a[1], b[1])), join(a[2], b[2]))
    if a[0] == "l" == b[0] and len(a) == len(b) == 5 and a[1] == b[1]:
        return ("l", a[1], None, min(a[3], b[3]), max(a[4], b[4]))   # a word of either
    # a loaded word with a segment or a constant (FFFFh: none): as its runtime class
    # (as a number any word either way)
    if a[0] == "l" and len(a) == 5 and b[0] in ("s", "sd", "c") and not a[1].startswith("["):
        a = ("s", frozenset({runtime_class(a[1], a[3], a[4])}))
    if b[0] == "l" and len(b) == 5 and a[0] in ("s", "sd", "c") and not b[1].startswith("["):
        b = ("s", frozenset({runtime_class(b[1], b[3], b[4])}))
    if a[0] in ("s", "sd") and b[0] == "c":    # a segment or a constant (FFFFh: none)
        a, b = b, a
    if a[0] == "c" and b[0] in ("s", "sd"):
        a = ("s", frozenset({abs_class(a[1])}))
    if a[0] in ("s", "sd") and b[0] in ("s", "sd"):
        return seg_join(a, b)
    if a[0] in ("e", "p", "b") or b[0] in ("e", "p", "b"):
        return combine(join8(split(a, 0), split(b, 0)), join8(split(a, 1), split(b, 1)))
    if a[0] in TAINT or b[0] in TAINT:
        return X
    x, y = srng(a, 16), srng(b, 16)
    if x is None or y is None or a[0] in ("sp", "s", "sd") or b[0] in ("sp", "s", "sd"):
        return ("r", 0, 0xFFFF)     # stack addresses, segments, markers: a handler word
    return hull(x, y, 16)


def abs_class(para) -> str:
    """The class of a constant paragraph."""
    return f"abs:{para & 0xFFFF:04X}"


def paras(v):
    """A segment value's paragraph displacement from its classes' bases."""
    return (v[2], v[3]) if v[0] == "sd" else (0, 0)


def seg_of(classes, lo, hi):
    """Segment classes displaced by lo..hi paragraphs ('sd'), or plain ('s')."""
    return ("s", classes) if (lo, hi) == (0, 0) else ("sd", classes, lo, hi)


def seg_key(v):
    """What a joined context keeps of a segment register: its classes."""
    v = raw(v)
    return v[1] if v[0] in ("s", "sd") else v[0]


def seg_join(a, b):
    (alo, ahi), (blo, bhi) = paras(a), paras(b)
    return seg_of(a[1] | b[1], min(alo, blo), max(ahi, bhi))


def widen(o, v, th=()):
    """v widened from o: a range bound that grew goes to the next threshold (th:
    the compare constants near a loop head), the next index size's end (INDEX_ENDS:
    FFh, 1FFh, 3FFh, FFFh), the end of the signed positive half, then the end; a lower bound that fell, to the next of the
    thresholds, 0, -1, -80h and -100h (a sign-extended byte; a word whose high byte is
    FFh: irq_signed_bytes), then -8000h. Bytes kept apart widen as their word interval
    (srng), as a range would: which of the two forms a join gives depends on the order
    the paths arrive in, and widening must not lose more for one of them."""
    if v[0] == "in":
        return ("in", v[1], widen(o[2] if o and o[0] == "in" else None, v[2], th))
    if v[0] == "sd":
        return ("sd", v[1], v[2], 0xFFFF)
    if v[0] == "b":     # bytes apart: widened as their word interval
        r = srng(v, 16)
        return widen(o, mk(*r, 16), th) if r is not None else ("r", 0, 0xFFFF)
    if v[0] != "r":
        return v
    old = srng(o, 16) if o is not None else None
    if old is None:
        return ("r", 0, 0xFFFF)
    if v[1] < 0:        # signed: the old interval as signed too
        old = signed(*old, 16)
        if old is None:
            return ("r", 0, 0xFFFF)
    low = {0, -1} | ({-0x80, -0x100} if V("irq_signed_bytes") else set())
    lo = old[0] if v[1] >= old[0] else \
        max((t for t in set(th) | low if t <= v[1]), default=-0x8000)
    hi = old[1] if v[2] <= old[1] else \
        min(t for t in set(th) | INDEX_ENDS | {0x7FFF, 0xFFFF} if t >= v[2])
    return mk(lo, hi, 16)


@dataclass
class Footprint:
    mem: dict = field(default_factory=lambda: defaultdict(set))   # (cls, lo, hi, 'r'|'w') -> sites
    ports: dict = field(default_factory=lambda: defaultdict(set))
    ifs: dict = field(default_factory=lambda: defaultdict(set))   # value -> sites
    hooks: dict = field(default_factory=lambda: defaultdict(set))
    exits: dict = field(default_factory=lambda: defaultdict(set))
    runtime: dict = field(default_factory=lambda: defaultdict(set))
    clamped: dict = field(default_factory=lambda: defaultdict(set))   # class -> sites (extents)
    pointers: dict = field(default_factory=lambda: defaultdict(set))  # (cls, var) -> far targets
    saves: dict = field(default_factory=lambda: defaultdict(set))     # (cls, lo, hi) -> save sites
    dead: dict = field(default_factory=lambda: defaultdict(set))      # (cls, lo, hi) -> dead stores
    kept: dict = field(default_factory=lambda: defaultdict(set))      # (cls, lo, hi) -> return sites
    stale: dict = field(default_factory=dict)                         # site -> (w, lo, hi)
    load_sites: set = field(default_factory=set)                      # irq-load-bounds.csv sites met
    body: set = field(default_factory=set)                            # handler-body instructions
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


def bytewise(sa, sb):
    """A word slot on one path where the other holds its bytes (byte locals
    across calls): split into its bytes, so the join keeps them."""
    ba = {d for d, (w, _) in sa.items() if w == 8}
    bb = {d for d, (w, _) in sb.items() if w == 8}
    if not ba and not bb:
        return sa, sb   # no byte slot on either path: nothing to split
    for d in sorted(set(sa) | set(sb)):
        for x, y, bx, by in ((sa, sb, ba, bb), (sb, sa, bb, ba)):
            if (d in by or d + 1 in by) and d in x and x[d][0] == 16:
                v = x.pop(d)[1]
                if caller_word(v):      # a caller's word: its bytes, each still the caller's
                    x[d], x[d + 1] = ((8, ("in", ("slot", v[1][1] + k), split(v[2], k))) for k in (0, 1))
                else:
                    x[d], x[d + 1] = (8, split(v, 0)), (8, split(v, 1))
                bx.update((d, d + 1))
    return sa, sb


def byte_of(v, k):
    """Byte k of a stack word, a caller's word's byte still its caller's."""
    if caller_word(v):
        return ("in", ("slot", v[1][1] + k), split(v[2], k))
    return split(v, k)


def caller_word(v):
    """An input marker of a caller's stack word (unchanged on this path)."""
    return v[0] == "in" and not isinstance(v[1], str)


def join_states(a, b):
    # join(x, x) is x: equal parts need no element joins
    regs = a[0] if a[0] == b[0] else tuple(join(x, y) for x, y in zip(a[0], b[0]))
    flags = a[1] if a[1] == b[1] else tuple(join_flag(x, y) for x, y in zip(a[1], b[1]))
    sa, sb = bytewise(dict(a[2]), dict(b[2]))
    out = []
    for d, (wa, va) in sorted(sa.items()):
        o = sb.get(d)
        if o is not None and o[0] == wa:
            vb = o[1]
            out.append((d, (wa, va if va == vb else join(va, vb))))
    slots = tuple(out)
    # a caller's word unchanged on one path, absent on the other (callers of a
    # joined context differ): still the caller's on return, unreadable here
    one = [(d, sa.get(d) or sb[d]) for d in sorted(sa.keys() ^ sb.keys())]
    slots += tuple((d, (w, ("in", v[1], X))) for d, (w, v) in one if caller_word(v))
    slots = tuple(sorted(slots))
    return regs, flags, slots


SIG = tuple(REGS.index(r) for r in ("sp", "bp", "ds"))
UNROLL = 0x10                        # leaf loops counted to below this run unrolled
DEC_UNROLL = 0x40                    # a counter kept apart up to this constant


def signature(s):
    """States join only with states of equal stack addresses and segments (numbers
    join to ranges; Handler.narrow bounds them at the branches)."""
    regs = tuple(raw(s[0][k]) if raw(s[0][k])[0] in ("s", "sp") else
                 ("sd", raw(s[0][k])[1]) if raw(s[0][k])[0] == "sd" else raw(s[0][k])[0] for k in SIG)
    return regs


def fact_paths(s, tested):
    """The constant values of a state's facts at the constant-address bytes some
    instruction tests against a constant (`test`/`cmp byte [m],imm`): states that know
    different values of such a flag byte stay apart (a callee that sets a stop flag
    and returns another index than the rest: the caller's test of the flag then
    separates them), until SIGNATURES states join."""
    return tuple((k, v[1]) for k, (w, v) in s[2] if k in tested and v[0] == "c")


def widen_state(old, new, th=()):
    """Widen the values that grew."""
    slots = dict(old[2])

    def was(d, w):
        got = slots.get(d)
        return got[1] if got is not None and got[0] == w else None

    return (tuple(v if v == o else widen(o, v, th) for o, v in zip(old[0], new[0])), new[1],
            tuple((d, (w, v if slots.get(d) == (w, v) else widen(was(d, w), v, th)))
                  for d, (w, v) in new[2]))


class Handler:
    def __init__(self, prog, entry):
        self.prog = prog
        self.entry = entry
        self.code_cls = code_class(prog, entry)
        self.gaps = {}      # irq-bounds.csv rows whose sentinel lies apart from lo..hi
        self.bounds = bounds(self.gaps)
        self.extents = extents()
        self.tables = tables()
        self.far_rows = far_tables()
        self.seg_half, self.load_half = set(), 0
        self.idioms = advance_idioms(prog)
        self.idiom_starts = set(self.idioms.values())
        self.segs = segs()
        self.stale = stale()
        self.load_bounds = load_bounds()
        self.load_bound = None
        self.entry_bounds = entry_bounds()
        self.fp = Footprint()
        self.stops = stops()
        self.hooks = hooks()
        self.dead = dead_stores()
        self.far = {}
        self._th = {}

    def err(self, n, msg):
        self.fp.errors.append(f"{site(n)}: {msg}")

    def cs_value(self, n):
        return ("s", frozenset({code_class(self.prog, n)}))

    def para_class(self, n, para):
        mod = self.prog.units[n[0]].module
        if mod.link_lo <= para * 16 < mod.link_hi:
            return ("s", frozenset({f"{para:04X}"}))
        self.err(n, f"relocated segment {para:04X} outside {n[0]}")
        return X

    # -- contexts: one per function entry and input state -------------------------
    # A call enters its target with SP and the stack slots rebased to the callee's
    # entry (0: the return address, as RET markers) and only the WINDOW bytes above
    # it visible; calls with equal inputs share the callee's analysis. A return
    # rebases the callee's exit state into each caller that entered with it.
    def run(self) -> Footprint:
        regs = {r: ("e", r) for r in REGS}
        regs["cs"] = ("s", frozenset({self.code_cls}))
        regs["sp"] = ("sp", 0)
        flags = {"IF": ("c", 0), "TF": ("c", 0)}   # the others: the interrupted ones (absent)
        if self.entry in ENTRY:                     # what the code delivering it sets
            regs.update(ENTRY[self.entry][0])
            flags.update(ENTRY[self.entry][1])
        slots = {0: (16, ("e", "ip")), 2: (16, ("e", "cs")), 4: (16, ("e", "fl"))}
        start = _Path(regs, flags, slots).freeze()
        root = (self.entry, "root")
        self.states: dict = {}
        self.changes: Counter = Counter()
        self.done: dict = defaultdict(set)
        self.work, self.queued = [], set()
        # conts, exits and grown in insertion order (dicts as sets): the order returns are
        # joined in must not depend on string hashing (PYTHONHASHSEED), or the result would
        self.conts: dict = defaultdict(dict)    # ctx -> {(caller ctx, return node, d, caller state)}
        self.exits: dict = defaultdict(dict)    # ctx -> {exit state (callee-relative)}
        self.edges: dict = defaultdict(set)     # ctx -> {(callee ctx, d)}
        self.local: Counter = Counter()         # ctx -> bytes below its entry it writes
        self.writes: dict = defaultdict(set)    # ctx -> stack bytes at or above its entry it may write
        self.grown: dict = {}                   # contexts whose writes grew: their returns re-run
        self.count = 0
        self.inputs: Counter = Counter()        # function entry -> exact input contexts
        self.joined_consts: Counter = Counter()  # function entry -> joined contexts split by constants
        self.add(root, self.entry, start)
        while self.work:
            key = self.work.pop()
            self.queued.discard(key)
            ctx, n = key
            for st in [s for s in self.states[key].values() if s not in self.done[key]]:
                self.done[key].add(st)
                self.ctx = ctx
                for nctx, nn, ns in self.step(ctx, n, st):
                    self.add(nctx, nn, ns)
            while self.grown:
                g = next(iter(self.grown))
                del self.grown[g]
                for c in list(self.conts[g]):
                    for r in list(self.exits[g]):
                        self.add(*self.back(c, r, g))
        self.fp.depth = self.depth(root, set())
        return self.fp

    def add(self, ctx, n, ns):
        k2 = (ctx, n)
        have = self.states.setdefault(k2, {})
        sig = signature(ns)
        if V("irq_fact_paths"):     # known flag bytes keep paths apart (fact_paths)
            sig += fact_paths(ns, self.tested_flags())
        for k in self.unrolled(n):      # a counted leaf loop: one state per count
            v = raw(ns[0][k])
            lim = self._unroll_lim.get((n[0], n[1], k), DEC_UNROLL)
            sig += (v if v[0] == "c" and (v[1] & 0xFFFF) <= lim else None,)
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
                return
            self.changes[(k2, sig)] += 1
            head = n in self.heads()
            if self.changes[(k2, sig)] > (WIDEN if head else 4 * WIDEN):
                new = widen_state(old, new, self.thresholds(n) if head else ())
            ns = new
        else:
            self.count += 1
            if self.count > STATES:
                hot = Counter(k[1] for k in self.states).most_common(5)
                raise Violation(f"{site(self.entry)}: more than {STATES} handler states "
                                f"(most contexts: {[(site(x), c) for x, c in hot]})")
        have[sig] = ns
        if k2 not in self.queued:
            self.queued.add(k2)
            self.work.append(k2)

    def tested_flags(self):
        """The fact keys of the constant-address bytes an instruction of the program
        tests against a constant (fact_paths)."""
        if not hasattr(self, "_tested"):
            self._tested = set()
            for u in self.prog.units.values():
                for i in u.insns.values():
                    if i.op in ("test", "cmp") and len(i.operands) == 2:
                        a, b = i.operands
                        if isinstance(a, Mem) and a.width == 8 and not (a.base or a.index) \
                                and isinstance(b, Imm):
                            self._tested.add(fact_key(a))
        return self._tested

    def unrolled(self, n):
        """The counter registers of the leaf loops n lies in: a backward jcc right
        after `cmp R,imm` (imm below UNROLL) with no call, interrupt or indirect jump
        between its target and it. States there are kept apart per constant
        counter (the loop runs unrolled, so an index moving with the counter stays
        exact); a counter that is no constant joins as before. Also `dec R; jne` loops
        (a device poll counting down, up to DEC_UNROLL), and with irq_dec_calls DX as R
        and direct near and far calls in the body, then up to UNROLL counts (an outer
        loop over a voice's operators whose index moves with the counter: joined, the
        index grows without bound)."""
        if not hasattr(self, "_unroll"):
            self._unroll = defaultdict(tuple)
            self._unroll_lim = {}       # (unit, offset, counter) -> constants kept apart
            for m, ss in self.prog.succ.items():
                i = self.prog.node_insn(m)
                if i.op not in ("jcc", "loop"):
                    continue
                for h in ss:
                    if not (isinstance(h, tuple) and h[0] == m[0] and h[1] <= m[1]):
                        continue
                    u = self.prog.units[m[0]]
                    body = [o for o in u.insns if h[1] <= o <= m[1]]
                    j = self.prog.node_insn(self._prev[m]) if self.preds_ok(m) else None
                    # Also `dec R; jne` (a device poll counting down), kept
                    # apart while the counter is a constant up to DEC_UNROLL (add)
                    calls = V("irq_dec_calls")
                    dec = j is not None and j.op == "dec" and i.op == "jcc" and i.cc == "ne" and \
                        isinstance(j.operands[0], Reg) and \
                        j.operands[0].name in ("si", "di", "cx", "bx") + (("dx",) if calls else ())
                    # and LOOP (CX)
                    if i.op == "loop":
                        k = REGS.index("cx")
                    elif not dec and (j is None or j.op != "cmp" or not isinstance(j.operands[0], Reg) or
                                    j.operands[0].name not in ("si", "di", "cx", "bx") or
                                    not isinstance(j.operands[1], Imm) or
                                    not 0 < j.operands[1].value & 0xFFFF <= UNROLL):
                        continue
                    else:
                        k = REGS.index(j.operands[0].name)
                    # A counted `cmp R,imm` loop may call direct near functions
                    # (a register-file write loop through a near routine)
                    # A `dec R; jne` loop may call direct near and far functions too
                    # (an outer loop over a voice's two operators, each written through
                    # a far port routine), kept apart only up to UNROLL counts then
                    near_ok = i.op != "loop" and (calls or not dec)
                    direct = [o for o in body if u.insns[o].op in ("call", "callf")]
                    if any(u.insns[o].op in ("int", "jmpf") or
                           u.insns[o].op == "callf" and not (dec and calls) or
                           u.insns[o].op in ("call", "callf") and (not near_ok or
                                                                  isinstance(u.insns[o].operands[0], (Mem, Reg))) or
                           u.insns[o].op == "jmp" and isinstance(u.insns[o].operands[0], (Mem, Reg))
                           for o in body):
                        continue
                    lim = UNROLL if dec and direct else DEC_UNROLL
                    for o in body:
                        if k not in self._unroll[(m[0], o)]:
                            self._unroll[(m[0], o)] += (k,)
                        self._unroll_lim[(m[0], o, k)] = min(self._unroll_lim.get((m[0], o, k), lim), lim)
        return self._unroll.get(n, ())

    def heads(self):
        """Loop heads (backward jump targets): widened first, so a branch in the body
        bounds the body before the body widens."""
        if not hasattr(self, "_heads"):
            self._heads = {t for m, ss in self.prog.succ.items() for t in ss
                           if isinstance(t, tuple) and t[0] == m[0] and t[1] <= m[1]}
        return self._heads

    def thresholds(self, n):
        """Widening thresholds at loop head n: the constants (and one less) its
        neighbourhood's compares test, the bounds of the irq-bounds.csv variables they
        test, and 7FFFh, ascending."""
        if n not in self._th:
            u = self.prog.units[n[0]]
            out = set()
            for off in range(max(0, n[1] - TH_SPAN), n[1] + TH_SPAN):
                i = u.insns.get(off)
                if i is None or i.op != "cmp":
                    continue
                b = i.operands[1]
                if isinstance(b, Imm):
                    c = b.value & mask(b.width)
                    out |= {c, c - 1} - {-1}
                elif isinstance(b, Mem) and not (b.base or b.index):
                    for (cls, var, w), (lo, hi, last) in self.bounds.items():   # a bounded variable
                        if var <= b.disp <= last and w == b.width:
                            out |= {lo, hi, hi - 1} - {-1}
            self._th[n] = sorted(out | {0x7FFF})
        return self._th[n]

    def depth(self, ctx, path) -> int:
        if ctx in path:
            self.err(ctx[0], "recursion")
            return 0
        d = self.local[ctx]
        for callee, at in self.edges[ctx]:
            got = self.depth(callee, path | {ctx})
            if private(at):     # a call on a private stack (STACKS)
                (lo, _), = STACKS.values()
                if at - PRIV - got < lo:
                    self.err(ctx[0], f"private stack below {lo:04X}h ({at - PRIV - got:#x})")
                continue
            d = max(d, -at + got)
        return d

    @staticmethod
    def rebase(v, d):
        return ("sp", v[1] - d) if v[0] == "sp" else v

    def call(self, ctx, n, q, target, fall, far):
        """Enter target from q (the return address pushed): its context's input.
        Registers but SP and CS enter as input markers (raw); a function with
        CTX_LIMIT exact inputs takes the next ones in one joined context per
        DS classes and constant argument words (a command dispatcher: a join across
        commands reaches one command's table with another command's index). A
        function calling itself enters a nested context per calling site and context,
        SELF_DEPTH deep (a command that resets the following channels by calling
        itself); deeper is a cycle (recursion, an error)."""
        sp = q.regs["sp"]
        if sp[0] != "sp":
            self.err(n, f"call with SP {sp}")
            return []
        d = sp[1]
        regs = {r: ("in", r, self.rebase(raw(v), d)) for r, v in q.regs.items()}
        regs["sp"] = ("sp", 0)
        regs["cs"] = self.cs_value(target)
        slots = {k - d: (w, self.rebase(raw(v), d)) for k, (w, v) in q.slots.items()
                 if 0 <= k - d < WINDOW}
        self.preds_ok(n)
        before = self._prev.get(n)
        j = self.prog.node_insn(before) if before else None
        borland = not far and j is not None and j.op == "push" and j.operands[0] == Reg("cs") \
            and slots.get(2) == (16, self.cs_value(n))      # push cs; call near
        slots = {k: (w, ("in", ("slot", k), v)) for k, (w, v) in slots.items()}
        if V("irq_call_facts"):
            # A constant-address fact (a number or a segment) enters the callee: its
            # DS is the caller's, and the callee's own stores and register writes kill
            # it as anywhere (a reload of a word the caller just stored keeps its bound)
            # (a fact through a base or index register too: the callee's registers
            # are the caller's at entry, and a write of one kills it)
            for k, (w, v) in q.slots.items():
                if k >= FACT and raw(v)[0] in ("c", "r", "b", "s", "sd"):
                    slots[k] = (w, raw(v))
        slots[0] = (16, ("ret", "ip"))
        if far or borland:
            slots[2] = (16, ("ret", "cs"))
        entry = _Path(regs, q.flags, slots).freeze()
        callee = (target, entry)
        if ctx[0] == target and self_depth(ctx) < SELF_DEPTH:
            callee = (target, ("self", ctx, n))    # a call of itself: nested, per context and site
        elif callee not in self.conts and self.inputs[target] >= CTX_LIMIT:
            consts = tuple((k, raw(v[1])) for k, v in sorted(slots.items())
                           if k >= (4 if far or borland else 2) and raw(v[1])[0] == "c")
            key = ("joined", seg_key(regs["ds"]))
            if consts and V("irq_joined_consts") and (target, key + (consts,)) not in self.conts:
                # The constant arguments split a joined context only CTX_LIMIT times
                # per function (a caller may pass many: unbounded contexts otherwise)
                if self.joined_consts[target] >= CTX_LIMIT:
                    consts = ()
                else:
                    self.joined_consts[target] += 1
            callee = (target, key + ((consts,) if consts else ()))
        elif callee not in self.conts:
            self.inputs[target] += 1
        cont = (ctx, fall, d, q.freeze())
        self.edges[ctx].add((callee, d))
        out = [(callee, target, entry)]
        if cont not in self.conts[callee]:
            self.conts[callee][cont] = None
            out += [self.back(cont, r, callee) for r in self.exits[callee]]
        return out

    def wrote(self, ctx, offsets):
        """Stack bytes a context writes; those at or above its entry are its caller's."""
        new = {k for k in offsets if k >= 0} - self.writes[ctx]
        if new and ctx[1] != "root":
            self.writes[ctx] |= new
            self.grown[ctx] = None

    def back(self, cont, r, callee):
        """The caller's state after a return with callee exit state r: input
        markers give the caller's own values back; a window word the callee
        never writes is the caller's."""
        cctx, fall, d, cst = cont
        c = thaw(cst)
        e = thaw(r)
        self.wrote(cctx, {k + d for k in self.writes[callee]})

        def up(v):
            if v[0] == "in" and isinstance(v[1], str):
                return c.regs[v[1]]
            if v[0] == "in":
                got = c.slots.get(d + v[1][1])
                return got[1] if got is not None else X
            return ("sp", v[1] + d) if v[0] == "sp" else v

        regs = {k: up(v) for k, v in e.regs.items()}
        slots = {k: s for k, s in c.slots.items() if d + WINDOW <= k < FACT or k <= SAVE}
        if V("irq_call_facts"):
            # The callee's constant-address facts at its return hold (its stores and
            # register writes killed the others): the caller's now, over the caller's own
            for k, (w, v) in e.slots.items():
                if k >= FACT and raw(v)[0] in ("c", "r", "b", "s", "sd"):
                    slots[k] = (w, raw(v))
        if cctx[1] == "root" and V("irq_kept_facts") and not V("irq_call_facts"):
            # A constant-address fact in a module class outlives a call from the handler
            # body; Proof checks that only handler-body instructions write its bytes.
            # (With irq_call_facts the callee's return state is the caller's: a fact it
            # does not return, it killed.)
            for k, s in c.slots.items():
                if FACT <= k:
                    seg_r, base, index, disp, w = FACT_FORM[k]
                    sv = raw(c.regs[seg_r])
                    if not (base or index) and sv[0] == "s" and len(sv[1]) == 1 and \
                            re.fullmatch(r"[0-9A-F]{4}", next(iter(sv[1]))):
                        slots[k] = s
                        self.fp.kept[(next(iter(sv[1])), disp, disp + w // 8 - 1)].add(site(fall))
        top = e.regs["sp"][1]
        written = self.writes[callee]
        kept = {v[1][1] + b for k, (w, v) in e.slots.items() if caller_word(v) for b in range(w // 8)}
        for k, (w, v) in e.slots.items():
            if 0 <= k < WINDOW and k >= top:
                if caller_word(v):
                    # unchanged: this caller's own slot, or a word this caller never had
                    # (another caller's): still absent. A slot the callee never
                    # writes comes back whole below; one it may write, whole while each
                    # of its bytes is unchanged here, else this byte (bytewise splits)
                    at = d + v[1][1]
                    gk = next((g for g in (at, at - 1) if g in c.slots and g <= at < g + c.slots[g][0] // 8), None)
                    if gk is None:
                        continue
                    got = c.slots[gk]
                    if not any(b in written for b in range(gk - d, gk - d + got[0] // 8)):
                        continue
                    if all(gk - d + b in kept for b in range(got[0] // 8)):
                        slots[gk] = got
                    elif w == 8:
                        slots[at] = (8, byte_of(got[1], at - gk))
                    continue
                slots[k + d] = (w, up(v))
        for k, s in c.slots.items():
            if d + top <= k < d + WINDOW and k not in slots and \
                    not any(b in written for b in range(k - d, k - d + s[0] // 8)):
                slots[k] = s
        p = _Path(regs, e.flags, slots)
        return (cctx, fall, p.freeze())

    def returned(self, ctx, n, p, words):
        """A RET, RETF or IRET in a called context: the markers checked, SP past
        them (words: the return address and flags words popped, the RET imm)."""
        if ctx[1] == "root":
            self.err(n, "return with an empty call stack")
            return []
        exit_ = p.freeze()
        if exit_ not in self.exits[ctx]:
            self.exits[ctx][exit_] = None
            return [self.back(c, exit_, ctx) for c in self.conts[ctx]]
        return []

    # one instruction from one state: [(ctx, node, state)]
    def step(self, ctx, n, st):
        prog = self.prog
        mod, off = n
        u = prog.units[mod]
        i = u.insns.get(off)
        if i is None:
            self.err(n, "flow outside decoded code")
            return []
        if any(o.code <= off < o.code + o.size for o in self.overlays(mod)):
            self.err(n, "overlay code (dynamic CS) in the handler")
            return []
        self.fp.nodes.add(n)
        if ctx[1] == "root":
            self.fp.body.add(n)
        if n in prog.hle:
            self.fp.hooks[prog.hle[n][1]].add(site(n))
        fall = (mod, off + i.size)
        p = thaw(st)
        p.regs["cs"] = self.cs_value(n)
        for reg, lo, hi, step_ in self.entry_bounds.get(n, ()):
            if not self.entry_bound(n, p, reg, lo, hi, step_):
                return []
        self.disp = self.table_disp = None
        if n in GATES:      # the call gate's function number
            p.slots[GATE_SLOT] = (16, raw(p.regs["ax"]))
        if n in self.idiom_starts:      # a pointer advance's segment
            p.slots[IDIOM_SLOT] = (16, raw(p.regs[i.operands[1].name]))
        if i.op == "pushf":
            return self.pushf(ctx, n, p, fall)
        if i.op == "popf":
            return self.popf(ctx, n, p, fall)
        if i.op == "iret":
            return self.iret(ctx, n, p)
        if i.op in ("jmpf", "callf") and isinstance(i.operands[0], Mem):
            return self.indirect_far(ctx, n, i, p, fall)
        out = []
        for q, ex in self.ops(n, i, p, u):
            kind = ex[0]
            if i.op == "jcc" and kind in ("fall", "jump") and not self.narrow(n, i, q, kind == "jump"):
                continue    # the compared value cannot take this edge
            if kind == "fall":
                out.append((ctx, fall, q.freeze()))
            elif kind == "jump":
                t = ex[1]
                if isinstance(t, int):
                    ip = t
                elif t[0] == "c":
                    ip = t[1]
                else:
                    self.err(n, "indirect jump")
                    continue
                out.append((ctx, (mod, u.off_of(u.cs[off], ip)), q.freeze()))
            elif kind in ("call", "callf"):
                if n in self.stops:
                    self.fp.exits["stop (irq-stops.csv)"].add(site(n))
                    continue
                if kind == "call":
                    t = ex[1]
                    if n in self.hooks:
                        targets = self.hooks[n]     # irq-hooks.csv: other targets stop
                        ip = t if isinstance(t, int) else t[1] if isinstance(t, tuple) and t[0] == "c" else None
                        if ip is not None:          # a known target
                            one = (mod, u.off_of(u.cs[off], ip))
                            if one not in targets:
                                self.err(n, f"calls {site(one)}, not a target indirect.csv lists")
                                continue
                            targets = [one]
                        for tt in targets:
                            out += self.call(ctx, n, q, tt, fall, False)
                        continue
                    if not isinstance(t, int):
                        self.err(n, "indirect call")
                        continue
                    target = (mod, u.off_of(u.cs[off], t))
                elif off in u.far_targets:
                    target = u.far_targets[off]
                else:
                    self.err(n, "far call outside the scope")
                    continue
                out += self.call(ctx, n, q, target, fall, kind == "callf")
            elif kind == "jumpf" and off in u.far_targets:
                out.append((ctx, u.far_targets[off], q.freeze()))
            elif kind == "int" and ex[1] == 0x67:
                out += self.ems(ctx, n, q, fall)
            elif kind == "int" and ex[1] == 0x16:
                out += self.keys(ctx, n, q, fall)
            elif kind == "fault":
                self.fp.runtime[f"fault {ex[1]:02X}h (divide error: guest INT 00h at interrupt level)"].add(site(n))
            elif kind == "retf" and n in GATES.values():
                fn = raw(q.slots.pop(GATE_SLOT, (16, X))[1])
                if fn[0] != "c" or not gate_targets(self.prog, fn[1]):
                    self.err(n, f"call gate jump for function {fn} (no driver function)")
                    continue
                for t in gate_targets(self.prog, fn[1]):
                    self.fp.runtime[f"call gate function {fn[1]:02X}h"].add(f"{site(n)}>{site(t)}")
                    out.append((ctx, t, q.freeze()))
            elif kind in ("ret", "retf"):
                want = [("ret", "ip")] + ([("ret", "cs")] if kind == "retf" else [])
                if list(ex[1:][::-1]) != want:
                    self.err(n, f"{kind} to {ex[1:]}, not the caller's return address")
                    continue
                out += self.returned(ctx, n, q, 0)
            else:
                self.err(n, f"{kind} in the handler")
        return out

    def ems(self, ctx, n, q, fall):
        """INT 67h in the handler: the runtime's EMS service (rt_int67) for the
        functions EMS_HANDLER; AH comes back as the status, the other registers and
        the flags as they were; memory facts but those in a module class die (it
        maps frame pages)."""
        if not port.OPTIONS["ems"]:
            self.err(n, "INT 67h in the handler without the EMS option")
            return []
        ah = raw(split(q.regs["ax"], 1))
        if ah[0] != "c" or ah[1] not in EMS_HANDLER:
            self.err(n, f"INT 67h AH={ah} in the handler (allowed: {sorted(EMS_HANDLER)})")
            return []
        self.fp.runtime[f"rt_int67 AH={ah[1]:02X}h ({EMS_HANDLER[ah[1]]})"].add(site(n))
        q.regs["ax"] = combine(split(q.regs["ax"], 0), ("r", 0, 0xFF))
        for k in [k for k in q.slots if k >= FACT]:
            seg = raw(q.regs[FACT_FORM[k][0]])
            if seg[0] == "s" and all(re.fullmatch(r"[0-9A-F]{4}", c) for c in seg[1]):
                continue    # a module class: never in the page frame
            del q.slots[k]
        return [(ctx, fall, q.freeze())]

    def keys(self, ctx, n, q, fall):
        """INT 16h in the handler: the runtime's BIOS keyboard service (rt_int16) for
        the functions KEY_HANDLER on the BIOS buffer (0040:001A-003D). AH=00h returns
        the key in AX; AH=01h AX and ZF, and IF set (DOSBox-X CALLBACK_SIF: the
        runtime delivers no interrupt while a handler runs)."""
        ah = raw(split(q.regs["ax"], 1))
        if ah[0] != "c" or ah[1] not in KEY_HANDLER:
            self.err(n, f"INT 16h AH={ah} in the handler (allowed: {sorted(KEY_HANDLER)})")
            return []
        self.fp.runtime[f"rt_int16 AH={ah[1]:02X}h ({KEY_HANDLER[ah[1]]})"].add(site(n))
        for kind in "rw":
            self.fp.mem[("abs:0040", 0x1A, 0x3D, kind)].add(f"rt_int16 AH={ah[1]:02X}h")
        q.regs["ax"] = ("r", 0, 0xFFFF)
        if ah[1] == 0x01:
            q.flags["ZF"] = ("r", 0, 1)
            q.flags["IF"] = ("c", 1)
            self.fp.ifs[1].add(f"{site(n)} (rt_int16 AH=01h)")
        return [(ctx, fall, q.freeze())]

    # -- branch narrowing ---------------------------------------------------------
    NEG = {"e": "ne", "ne": "e", "b": "ae", "ae": "b", "be": "a", "a": "be",
           "l": "ge", "ge": "l", "le": "g", "g": "le", "s": "ns", "ns": "s"}

    def preds_ok(self, n):
        """n is entered only by falling through from the instruction before it."""
        if not hasattr(self, "_jumped"):
            self._jumped = set()
            for m, ss in self.prog.succ.items():
                f = (m[0], m[1] + self.prog.node_insn(m).size)
                self._jumped |= {t for t in ss if isinstance(t, tuple) and t != f}
            self._jumped |= set(self.prog.dispatch)
            self._prev = {}
            for mod, u in self.prog.units.items():
                for off, i in u.insns.items():
                    self._prev[(mod, off + i.size)] = (mod, off)
        return n not in self._jumped and n in self._prev

    def location(self, q, o):
        """A register or a stack slot (ss:[bp+d], BP a stack address) the state holds."""
        if isinstance(o, Reg) and (o.name in GPR or o.name in HALF):
            return ("reg", o.name)
        if isinstance(o, Mem) and o.seg == "ss" and o.base == "bp" and not o.index \
                and raw(q.regs["bp"])[0] == "sp" and o.width in (8, 16):
            return ("slot", raw(q.regs["bp"])[1] + o.disp - (0x10000 if o.disp >= 0x8000 else 0), o.width)
        if isinstance(o, Mem) and o.seg != "ss" and o.width in (8, 16) and fact_key(o) in q.slots:
            return ("slot", fact_key(o), o.width)
        return None

    def loc_get(self, q, loc):
        if loc[0] == "reg":
            return raw(self.get(q, loc[1])), 8 if loc[1] in HALF else 16
        got = q.slots.get(loc[1])
        return (None if got is None or got[0] != loc[2] else raw(got[1])), loc[2]

    def loc_put(self, n, q, loc, v):
        if loc[0] == "reg":
            old = q.regs[HALF[loc[1]][0] if loc[1] in HALF else loc[1]]
            if loc[1] not in HALF and old[0] == "in":
                v = ("in", old[1], v)       # still the input register, now bounded
            self.put(n, q, loc[1], v)
        else:
            old = q.slots.get(loc[1])
            if old is not None and old[1][0] == "in":
                v = ("in", old[1][1], v)    # still the caller's word, now bounded
            q.slots[loc[1]] = (loc[2], v)

    def entry_bound(self, n, p, reg, lo, hi, step_) -> bool:
        """irq-entry-bounds.csv: the register takes lo..hi here (the monitor stops on any
        other value); False: no value of it lies in the bound, so this path ends at the
        monitor's stop (a runtime row names the site)."""
        name = f"{reg.upper()} {lo:04X}..{hi:04X} step {step_:X}"
        v = raw(p.regs[reg])
        r = rng(v, 16) if v[0] not in TAINT else None
        if r is not None and v[0] in ("c", "r", "b"):
            a, b = max(lo, r[0]), min(hi, r[1])
            if a <= b and step_ > 1:    # the bound's values only: the first and last on its step
                a += -(a - lo) % step_
                b -= (b - lo) % step_
            if a > b:
                self.fp.runtime[f"entry bound {name} cuts a path the proof reached "
                                f"(irq-entry-bounds.csv; I3 stops there)"].add(site(n))
                return False
            if (a, b) != r:
                p.regs[reg] = mk(a, b, 16)
            return True
        p.regs[reg] = mk(lo, hi, 16)     # unknown or interrupted state: the bound
        return True

    def narrow(self, n, i, q, taken) -> bool:
        """After `cmp A,B` / `test R,R` / `or R,R` right before this jcc: bound A (a
        register, stack slot or memory fact) by B (a constant or a bounded value) on
        this edge; False: infeasible."""
        if not self.preds_ok(n):
            return True
        j = self.prog.node_insn(self._prev[n])
        cc = i.cc if taken else self.NEG.get(i.cc)
        if cc is None:
            return True
        if j.op in ("test", "or", "and") and j.operands[0] == j.operands[1] and \
                cc in ("e", "ne", "l", "ge", "le", "g", "s", "ns"):
            a, b = j.operands[0], Imm(0, j.operands[0].width)    # the value against 0
            cc = {"s": "l", "ns": "ge"}.get(cc, cc)
        elif j.op in ("dec", "inc", "add", "sub", "and", "or", "xor", "neg") and \
                isinstance(j.operands[0], Reg) and cc in ("e", "ne", "s", "ns"):
            # ZF and SF of a register's new value: the value against 0 (`dec bx; js`
            # leaves a loop with BX >= 0 on its fall-through)
            a, b = j.operands[0], Imm(0, j.operands[0].width)
            cc = {"s": "l", "ns": "ge"}.get(cc, cc)
        elif j.op == "cmp":
            a, b = j.operands
        else:
            return True
        la = self.location(q, a)
        x, w = self.loc_get(q, la) if la else (None, a.width if hasattr(a, "width") else 16)
        whole = None
        if V("irq_narrow") and la and la[0] == "reg" and la[1] in HALF and HALF[la[1]][1] == 0 and \
                isinstance(b, Imm) and cc == "ne":
            # The low byte against a constant bounds the word too: values at the
            # word range's ends whose low byte is that constant leave it (a lookup
            # returning 0..BFh or FFFFh, then `cmp bl,0FFh; jne`)
            reg = HALF[la[1]][0]
            wv = raw(q.regs[reg])
            if wv[0] == "r":
                lo, hi = wv[1], wv[2]
                if lo > hi:
                    lo -= 0x10000
                c = b.value & 0xFF
                lo2, hi2 = lo, hi
                while lo2 <= hi2 and lo2 & 0xFF == c:
                    lo2 += 1
                while lo2 <= hi2 and hi2 & 0xFF == c:
                    hi2 -= 1
                if lo2 > hi2:
                    return False
                if (lo2, hi2) != (lo, hi):
                    whole = (reg, mk(lo2, hi2, 16))
        if whole is not None:
            ok = self.narrow_value(n, q, la, x, w, cc, b, a)
            self.loc_put(n, q, ("reg", whole[0]), whole[1])
            return ok
        return self.narrow_value(n, q, la, x, w, cc, b, a)

    def narrow_value(self, n, q, la, x, w, cc, b, a=None):
        if x is not None and x[0] in ("s", "sd") and isinstance(b, Imm) and cc in ("e", "ne"):
            const = abs_class(b.value)      # a segment against a constant: its abs class
            if cc == "e":
                if const not in x[1]:
                    return False
                self.loc_put(n, q, la, ("c", b.value & 0xFFFF))
                return True
            rest = x[1] - {const}
            if not rest:
                return False
            self.loc_put(n, q, la, (x[0], rest) + x[2:])
            return True
        if isinstance(b, Imm):
            lb, y = None, ("c", b.value & mask(w))
        else:
            lb = self.location(q, b)
            y = self.loc_get(q, lb)[0] if lb else self.bounded_operand(q, b)
        num = ("c", "r")
        if V("irq_narrow") and x is not None and x[0] == "l" and y is not None and y[0] in num and \
                not str(x[1]).startswith("["):
            x = ("r", 0, mask(w))   # a word loaded from a fixed class, as a number
        if x is None or y is None or x[0] not in num or y[0] not in num:
            return True
        got = bound(x, w, cc, y)
        if got is False:
            return False
        gap = None
        if cc == "ne" and y[0] == "c" and self.gaps:
            # a sentinel apart from lo..hi (irq-bounds.csv `except`): its not-equal
            # edge holds lo..hi, in the register the variable was just loaded into
            # and in the variable
            src = self.loaded_from(self._prev[n], q, a) if la[0] == "reg" and a is not None else None
            gap = self.mem_gap(q, src) if src is not None else None
            if gap is None and isinstance(a, Mem):
                gap = self.operand_gap(q, a)
            if gap is not None and gap[0] == y[1] & mask(w):
                got = got if got is not None else x
                r = rng(got, w)
                if r is None or max(r[0], gap[1]) > min(r[1], gap[2]):
                    return False
                got = mk(max(r[0], gap[1]), min(r[1], gap[2]), w)
            else:
                gap = None
        if got is not None:
            self.loc_put(n, q, la, got)
            src = self.loaded_from(self._prev[n], q, a) if la[0] == "reg" and a is not None else None
            if src is not None and src[1] >= FACT:
                # memory: only a bounded variable's bytes (irq-bounds.csv: an `except`
                # sentinel's not-equal edge); a fact per compare elsewhere grows loop
                # states, which then widen sooner
                mb = self.mem_bound(q, src)
                src = src if mb is not None else None
            if src is not None and gap is not None:
                got2 = got
            elif src is not None:   # the slot the register was just loaded from, too
                got2 = bound(self.loc_get(q, src)[0] or (mb if src[1] >= FACT else None) or x,
                             w, cc, y)
                if got2 is False:
                    return False
                if got2 is not None:
                    self.loc_put(n, q, src, got2)
        if lb is not None:                  # B too, by the reversed condition
            got = bound(y, w, SWAP[cc], x)
            if got is False:
                return False
            if got is not None:
                self.loc_put(n, q, lb, got)
        return True

    def bounded_operand(self, q, o):
        """A constant-address memory operand's irq-bounds.csv bound, else None."""
        if not (isinstance(o, Mem) and o.seg != "ss" and not o.base and not o.index):
            return None
        seg = raw(q.regs[o.seg])
        if seg[0] != "s" or len(seg[1]) != 1:
            return None
        got = bound_of(self.bounds, next(iter(seg[1])), o.disp, o.disp + o.width // 8 - 1, o.width)
        return mk(*got, o.width) if got else None

    def operand_gap(self, q, o):
        """A constant-address memory operand's apart sentinel (self.gaps) as
        (sentinel, lo, hi), else None."""
        if not (isinstance(o, Mem) and o.seg != "ss" and not o.base and not o.index):
            return None
        seg = raw(q.regs[o.seg])
        if seg[0] != "s" or len(seg[1]) != 1:
            return None
        return gap_of(self.gaps, self.bounds, next(iter(seg[1])), o.disp, o.disp + o.width // 8 - 1, o.width)

    def mem_gap(self, q, loc):
        """The apart sentinel (sentinel, lo, hi) every byte the memory fact location
        loc may name shares (as mem_bound), else None."""
        if loc[0] != "slot" or loc[1] < FACT:
            return None
        sr, base, index, disp, w = FACT_FORM[loc[1]]
        seg = raw(q.regs[sr])
        if seg[0] != "s" or len(seg[1]) != 1:
            return None
        lo = hi = disp
        for r in (base, index):
            if r:
                got = srng(q.regs[r], 16)
                if got is None:
                    return None
                lo, hi = lo + got[0], hi + got[1]
        if lo < 0 or hi > 0xFFFF or hi - lo >= 0x100:
            return None
        cls = next(iter(seg[1]))
        out = None
        for a in range(lo, hi + 1):
            got = gap_of(self.gaps, self.bounds, cls, a, a + w // 8 - 1, w)
            if got is None and w == 16 and any(
                    gc == cls and gw == 16 and self.bounds[(gc, gf, gw)][2] > gf and
                    gf <= a <= self.bounds[(gc, gf, gw)][2] for gc, gf, gw in self.gaps):
                continue    # between a word table's elements: no load (I3 checks the alignment)
            if got is None or out is not None and got != out:
                return None
            out = got
        return out

    def mem_bound(self, q, loc):
        """The irq-bounds.csv bound of the memory fact location loc's bytes (its
        segment one class, its address registers bounded), else None."""
        if loc[0] != "slot" or loc[1] < FACT:
            return None
        sr, base, index, disp, w = FACT_FORM[loc[1]]
        seg = raw(q.regs[sr])
        if seg[0] != "s" or len(seg[1]) != 1:
            return None
        lo = hi = disp
        for r in (base, index):
            if r:
                got = srng(q.regs[r], 16)
                if got is None:
                    return None
                lo, hi = lo + got[0], hi + got[1]
        if lo < 0 or hi > 0xFFFF or hi - lo >= 0x100:
            return None
        cls = next(iter(seg[1]))
        out = None
        for a in range(lo, hi + 1):     # every address the registers allow
            got = bound_of(self.bounds, cls, a, a + w // 8 - 1, w)
            if got is None:
                return None
            out = mk(*got, w) if out is None else join(out, mk(*got, w))
        return out

    def loaded_from(self, at, q, a):
        """The location register a was loaded from by the instruction before node
        `at`, if that is how `at` is entered: a stack slot (`mov a,[bp+d]`) or the
        memory fact of the bytes it loaded (`mov al,[bx+d]`; on this edge they hold
        the register's value)."""
        if not self.preds_ok(at):
            return None
        i = self.prog.node_insn(self._prev[at])
        if i.op != "mov" or i.operands[0] != a:
            return None
        o = i.operands[1]
        loc = self.location(q, o)
        if loc is not None and loc[0] == "slot" and loc[1] < FACT and loc[2] == a.width:
            return loc
        if isinstance(o, Mem) and o.seg != "ss" and o.width == a.width and o.width in (8, 16) \
                and isinstance(a, Reg):
            # A memory byte or word: its fact, unless the load wrote an address
            # register (`mov bl,[bx+d]`: the fact's BX is another)
            full = HALF[a.name][0] if a.name in HALF else a.name
            if full not in {r for r in (o.seg, o.base, o.index) if r}:
                return ("slot", fact_key(o), o.width)
        return None

    def overlays(self, mod):
        if mod != M.ROOT:
            return []
        if not hasattr(self, "_ovls"):
            self._ovls = image.overlays()
        return self._ovls

    def transparent(self, n, p, sp):
        for r in REGS:
            want = ("sp", sp) if r == "sp" else ("s", frozenset({self.code_cls})) if r == "cs" \
                else ("e", r)
            if r == "cs":
                continue    # IRET and the chain take CS from the frame
            if r in ENTRY.get(self.entry, ({},))[0]:
                continue    # an argument the delivering code set (and restores after)
            if p.regs[r] != want:
                self.err(n, f"{r} is {p.regs[r]} at the exit, not as interrupted")

    # -- the FLAGS image: PUSHF, POPF, IRET ---------------------------------------
    def flags_value(self, n, p):
        """The FLAGS register as a stack word: ('w', per-flag values; None: the
        interrupted flag), flagsx as interrupted unless the handler wrote it."""
        if any(v is not None and v[0] in TAINT for v in p.flags.values()):
            self.err(n, "pushes flags computed from interrupted state")
        return ("w", tuple(p.flags.get(f) for f in FLAGS), p.regs["flagsx"])

    def set_flags(self, n, p, word):
        if word is None or word[0] != "w":
            self.err(n, f"pops FLAGS from {word}, not a FLAGS image the handler pushed")
            return False
        p.flags = {f: v for f, v in zip(FLAGS, word[1]) if v is not None}
        p.regs["flagsx"] = word[2]
        return True

    def pop_word(self, n, p, k=0):
        sp = p.regs["sp"]
        if sp[0] != "sp":
            self.err(n, f"pops through SP {sp}")
            return None
        got = p.slots.get(sp[1] + 2 * k)
        if got is None or got[0] != 16:
            self.err(n, f"reads the stack at SP{sp[1] + 2 * k:+d} (interrupted or unwritten)")
            return None
        return raw(got[1])

    def pushf(self, ctx, n, p, fall):
        sp = p.regs["sp"]
        if sp[0] != "sp":
            self.err(n, f"pushes through SP {sp}")
            return []
        p.regs["sp"] = ("sp", sp[1] - 2)
        self.access(n, p, p.regs["ss"], p.regs["sp"], 16, "w", self.flags_value(n, p))
        return [(ctx, fall, p.freeze())]

    def popf(self, ctx, n, p, fall):
        word = self.pop_word(n, p)
        if word is None or not self.set_flags(n, p, word):
            return []
        p.regs["sp"] = ("sp", p.regs["sp"][1] + 2)
        return [(ctx, fall, p.freeze())]

    def iret(self, ctx, n, p):
        """IRET: out of the handler with the interrupt frame (the root context), or
        back from a handler called as `pushf; callf` (the frame that call pushed)."""
        if ctx[1] == "root":
            for d, name in ((0, "ip"), (2, "cs"), (4, "fl")):
                sp = p.regs["sp"]
                if sp[0] != "sp" or p.slots.get(sp[1] + d) != (16, ("e", name)):
                    self.err(n, f"IRET pops {p.slots.get(sp[1] + d) if sp[0] == 'sp' else sp}, not the frame's {name}")
                    return []
            p.regs["sp"] = ("sp", p.regs["sp"][1] + 6)
            self.transparent(n, p, 6)
            self.fp.exits["iret"].add(site(n))
            return []
        ip, cs, word = (self.pop_word(n, p, k) for k in range(3))
        if (ip, cs) != (("ret", "ip"), ("ret", "cs")):
            self.err(n, f"IRET to {cs}:{ip}, not the caller's return address")
            return []
        if not self.set_flags(n, p, word):
            return []
        p.regs["sp"] = ("sp", p.regs["sp"][1] + 6)
        return self.returned(ctx, n, p, 0)

    # -- far transfers through memory --------------------------------------------
    def indirect_far(self, ctx, n, i, p, fall):
        """`jmpf`/`callf` through a pointer: its traced targets (indirect.csv); the
        BIOS tick (F000:FEA5) runs rt_bios_int08, which IRETs on this stack."""
        m = i.operands[0]
        u = self.prog.units[n[0]]
        out = []
        for q, ex in self.ops(n, i, p, u):     # reads the pointer, pushes CS:IP for callf
            if ex[0] not in ("jumpf", "callf"):
                self.err(n, f"{ex[0]} at a far transfer")
                continue
            targets = traced_far(self.prog, n)
            ds = raw(p.regs["ds"])
            if not targets and m.base is None and m.index is None and m.seg == "ds" \
                    and ds[0] == "s" and len(ds[1]) == 1:
                # an untraced site through a fixed pointer: the targets traced through
                # that pointer elsewhere; the monitor checks it at handler entry
                text = next(r["instruction"] for r in image.rows("indirect.csv")
                            if (r["module"], int(r["offset"], 16)) == n)
                targets = pointer_targets(n[0], text)
                self.fp.pointers[(next(iter(ds[1])), m.disp)].update(targets)
            if not targets:
                self.err(n, f"far {i.op} through {m} with no traced target (DS {ds})")
                continue
            for t in targets:
                r = _Path(q.regs, q.flags, q.slots)
                if t == BIOS_ENTRY:
                    if i.op == "callf":
                        # `pushf; callf` (a timer client chaining the saved
                        # INT 08h): rt_bios_int08 IRETs to the return address
                        out += self.bios_tick_call(ctx, n, r, fall)
                        continue
                    out += self.bios_tick(ctx, n, r)
                elif t == BIOS_INT15:
                    if i.op == "callf":
                        self.err(n, "far call of the BIOS INT 15h")
                        continue
                    out += self.bios_int15(ctx, n, r)
                elif t[0] in self.prog.units and t[1] in self.prog.units[t[0]].insns:
                    out += self.call(ctx, n, r, t, fall, True) if i.op == "callf" else [(ctx, t, r.freeze())]
                else:
                    self.err(n, f"far {i.op} target {t} outside the program")
        return out

    def bios_tick(self, ctx, n, p):
        cls, lo, hi = BIOS_TICK
        self.fp.mem[(cls, lo, hi, "r")].add("rt_bios_int08")
        self.fp.mem[(cls, lo, hi, "w")].add("rt_bios_int08")
        self.fp.runtime["rt_bios_int08 (BIOS tick, IRET)"].add(site(n))
        if ctx[1] == "root":
            self.fp.exits["BIOS chain"].add(site(n))
        return self.iret(ctx, n, p)

    def bios_tick_call(self, ctx, n, p, fall):
        """The BIOS tick entered by `pushf; callf`: its IRET pops the return
        address and the pushed FLAGS image, back at fall."""
        cls, lo, hi = BIOS_TICK
        self.fp.mem[(cls, lo, hi, "r")].add("rt_bios_int08")
        self.fp.mem[(cls, lo, hi, "w")].add("rt_bios_int08")
        self.fp.runtime["rt_bios_int08 (BIOS tick, IRET)"].add(site(n))
        word = self.pop_word(n, p, 2)
        if word is None or not self.set_flags(n, p, word):
            return []
        p.regs["sp"] = ("sp", p.regs["sp"][1] + 6)
        return [(ctx, fall, p.freeze())]

    def bios_int15(self, ctx, n, p):
        """The chain to the BIOS INT 15h (rt_bios_int15): AH=4Fh, the keyboard
        intercept, sets CF in the frame's flags (DOSBox-X CALLBACK_SCF), then IRET."""
        ah = raw(split(p.regs["ax"], 1))
        if ah != ("c", 0x4F):
            self.err(n, f"BIOS INT 15h AH={ah} at interrupt level (allowed: 4Fh)")
            return []
        self.fp.runtime["rt_bios_int15 AH=4Fh (keyboard intercept, IRET)"].add(site(n))
        if ctx[1] == "root":
            self.fp.exits["BIOS chain"].add(site(n))
        return self.iret(ctx, n, p)

    # -- memory --------------------------------------------------------------
    def access(self, n, p, seg, off, w, kind, val=None):
        size = w // 8
        seg, off = raw(seg), raw(off)
        if stack_seg(seg) and off[0] == "sp" and private(off[1]) != (seg != ("e", "ss")) and \
                self.ctx[1] == "root":
            self.err(n, f"stack access through SS {seg} at {off} (a private stack half switched)")
            return X
        if stack_seg(seg) and (seg == ("e", "ss") or off[0] == "sp"):
            if off[0] != "sp":
                self.err(n, f"stack access at {off}")
                return X
            d = off[1]
            if private(d):
                (lo, _), = STACKS.values()
                if d - PRIV < lo:
                    self.err(n, f"private stack below {lo:04X}h")
            if kind == "w":
                if not private(d):
                    self.local[self.ctx] = max(self.local[self.ctx], -d)
                self.wrote(self.ctx, range(d, d + size))
                for k in (d - 1, d, d + 1):     # a word slot a byte write meets: two bytes
                    got = p.slots.get(k)
                    if got and got[0] == 16 and w == 8 and k <= d <= k + 1:
                        p.slots[k], p.slots[k + 1] = (8, split(got[1], 0)), (8, split(got[1], 1))
                for k in range(d - 1, d + size):
                    if k in p.slots and k != d and k + p.slots[k][0] // 8 > d:
                        del p.slots[k]
                for k in list(p.slots):
                    if d < k < d + size:
                        del p.slots[k]
                p.slots[d] = (w, val)
                return None
            return self.stack_read(n, p, d, w)
        if seg[0] not in ("s", "sd"):
            self.err(n, f"segment {seg}")
            return X
        val = None if val is None else raw(val)
        key = fact_key(self.mem_op) if self.mem_op is not None and self.mem_op.width == w else None
        if kind == "w":
            st = self.mem_op
            for k in [k for k in p.slots if k >= FACT]:
                f = FACT_FORM[k]
                if k == key and val is not None and val[0] not in TAINT:
                    p.slots[k] = (w, val)   # a store through the fact's own form: its value
                    continue
                if st is not None and (st.seg, st.base, st.index) == f[:3] and \
                        (st.disp + st.width // 8 <= f[3] or f[3] + f[4] // 8 <= st.disp):
                    continue    # the same address registers, other bytes: no alias
                if V("irq_kept_facts") and self.apart(p, f, seg, off, size):
                    continue
                del p.slots[k]
            if V("irq_kept_facts") and key is not None and key not in p.slots and val is not None and \
                    raw(val)[0] not in TAINT + ("sp",) and st is not None and not (st.base or st.index):
                p.slots[key] = (w, raw(val))    # a constant-address store sets its fact
        r = srng(off, 16)
        if r is None:
            self.err(n, f"offset {off} from interrupted state")
            return X
        lo, hi = r[0], r[1] + size - 1
        plo, phi = paras(seg)
        if lo < 0:      # a signed interval: the top of the segment and its bottom
            pieces = ((lo + 0x10000, 0xFFFF), (0, hi)) if hi >= 0 else ((lo + 0x10000, hi + 0x10000),)
        else:
            pieces = ((lo, min(hi, 0xFFFF)), (0, hi - 0x10000)) if hi > 0xFFFF else ((lo, hi),)
        pieces = tuple((16 * plo + a, 16 * phi + b) for a, b in pieces)    # from the class base
        out = None
        for cls in sorted(seg[1]):
            if cls == NULL_CLASS and all(any(a <= x <= y <= b for (a, b) in IVT) for x, y in pieces):
                pass    # a listed vector (IVT): in the footprint as abs:0000
            elif cls == NULL_CLASS:   # a failed pointer's segment 0: not in the footprint
                if kind == "w":
                    self.err(n, "stores through segment 0 (a null far pointer)")
                else:
                    self.fp.runtime["read through segment 0, a null far pointer (I3 fails it)"].add(site(n))
                continue
            cpieces = pieces
            for t0, t1 in self.tables.get(cls, ()):
                if self.table_disp is not None and t0 <= self.table_disp <= t1 and \
                        not all(t0 <= a and b <= t1 for a, b in pieces):
                    # an indexed access whose displacement lies in a listed table
                    # (irq-bounds.csv width `*`) stays in it: a scan the proof cannot bound;
                    # the monitor checks every access
                    cpieces = ((t0, t1),)
                    self.fp.runtime[f"table {cls}:{t0:04X}-{t1:04X} (accesses clamped; I3 checks)"].add(site(n))
                    break
            for a, b in cpieces:
                if cls in self.extents and not (self.extents[cls][0] <= a and b <= self.extents[cls][1]):
                    self.fp.clamped[cls].add(site(n))
                    a, b = max(a, self.extents[cls][0]), min(b, self.extents[cls][1])
                if b >= a:
                    self.fp.mem[(cls, a, b, kind)].add(site(n))
            var = self.disp if self.disp is not None else lo
            a, b = min(x for x, _ in cpieces), max(y for _, y in cpieces)
            if cls in STACKS and not (b < STACKS[cls][0] or STACKS[cls][1] <= a):
                self.err(n, f"accesses private stack bytes {cls}:{a:04X}..{b:04X} as memory")
            saved = [k for (c_, sa, sw), k in _SAVES.items()
                     if c_ == cls and sa <= b and a <= sa + sw // 8 - 1]
            if kind == "r" and len(seg[1]) == 1 and a == b - size + 1 and \
                    save_key(cls, a, w) in p.slots:
                return p.slots[save_key(cls, a, w)][1]
            if kind == "w":
                for k in saved:
                    p.slots.pop(k, None)
                if val is not None and val[0] in TAINT + ("sp",) and len(seg[1]) == 1 and \
                        re.fullmatch(r"[0-9A-F]{4}", cls) and a == lo and b == hi and \
                        (val == ("e", "ss") or (val[0] == "sp" and not private(val[1]))):
                    p.slots[save_key(cls, a, w)] = (w, val)
                    self.fp.saves[(cls, a, a + size - 1)].add(site(n))
                    continue
                dead, dead_value = self.dead.get(n), False
                if dead is not None:    # irq-dead-stores.csv: every store there stays in its span
                    (dc, d0, d1), _ = dead
                    if cls != dc or len(seg[1]) != 1 or not all(d0 <= x and y <= d1 for x, y in cpieces):
                        self.err(n, f"stores to {cls}:{a:04X}..{b:04X}, outside its irq-dead-stores.csv "
                                    f"span {dc}:{d0:04X}..{d1:04X}")
                    elif val is not None and val[0] in TAINT:
                        self.fp.dead[(dc, d0, d1)].add(site(n))
                        dead_value = True   # no bound holds it (the monitor checks the span's
                                            # bounds at the listed reads instead)
                elif val is not None and val[0] in TAINT + ("sp",):
                    self.err(n, f"stores {val} (interrupted state) to {cls}")
                for (bc, bv, bw), (blo, bhi, last) in () if dead_value else self.bounds.items():
                    if bc == cls and bv <= b and a <= last + bw // 8 - 1:
                        exact_ = bound_of({(bc, bv, bw): (blo, bhi, last)}, cls, a, b, w) is not None
                        got = rng(val, bw) if val is not None and exact_ else None
                        if got is not None and blo < 0:     # a signed bound (an except row)
                            got = signed(*srng(val, bw), bw)
                        if got is not None and blo <= got[0] and got[1] <= bhi:
                            continue
                        if got is not None and (got[1] < blo or bhi < got[0]):
                            self.err(n, f"stores {val} into bounded {cls}:{bv:04X} ({blo:#x}..{bhi:#x})")
                        else:   # may meet it: the monitor checks the variable after the store
                            self.fp.runtime[f"bounded {cls}:{bv:04X} store (I3 checks)"].add(site(n))
                continue
            got = ("l", cls, var, a, b) if w == 16 else ("l", cls, var)
            got_b = bound_of(self.bounds, cls, a, b, w)
            if got_b is not None:
                got = mk(*got_b, w)
                if w == 16 and a < b - 1:   # inside a word table, aligned as assumed
                    self.fp.runtime[f"word table {cls} load at an element (I3 checks the alignment)"].add(site(n))
            for t0, t1, flo, fhi in self.far_rows.get(cls, ()):
                at = lo if self.table_disp is None else self.table_disp + self.load_half
                if w == 16 and t0 <= a and b <= t1 and (at - t0) % 4 == 0:
                    got = mk(flo, fhi, w)    # a far pointer's offset (irq-bounds width `far`)
                    self.fp.runtime[f"far table {cls}:{t0:04X}-{t1:04X} offset load (I3 checks)"].add(site(n))
            out = got if out is None else join(out, got)
        if key is not None and kind == "r":
            if key in p.slots and p.slots[key][0] == w:
                return p.slots[key][1]
            if self.cur_op in ("cmp", "test"):
                p.slots[key] = (w, out)
        if out is None and kind == "r":
            return X    # a read only through segment 0 (noted above): no value the proof can use
        return out

    @staticmethod
    def apart(p, f, seg, off, size):
        """A store that cannot meet a constant-address fact in a module class:
        through other module classes, or its own class at other bytes (a store
        wrapping past FFFFh meets the bottom too)."""
        mod = re.compile(r"[0-9A-F]{4}")
        sv = raw(p.regs[f[0]])
        if f[1] or f[2] or sv[0] != "s" or len(sv[1]) != 1 or seg[0] != "s" or \
                not all(mod.fullmatch(c) for c in seg[1] | sv[1]):
            return False
        (c,) = sv[1]
        if c not in seg[1]:
            return True
        r = srng(off, 16)
        return seg[1] == {c} and r is not None and 0 <= r[0] and r[1] + size - 1 <= 0xFFFF and \
            (r[1] + size - 1 < f[3] or f[3] + f[4] // 8 - 1 < r[0])

    def stack_read(self, n, p, d, w):
        """A stack word or byte: as written, a byte of a word, or a word of two bytes."""
        got = p.slots.get(d)
        if got is not None and got[0] == w:
            return got[1]
        if w == 8:
            for k, half in ((d, 0), (d - 1, 1)):
                got = p.slots.get(k)
                if got is not None and got[0] == 16:
                    return split(got[1], half)
        elif w == 16:
            lo, hi = p.slots.get(d), p.slots.get(d + 1)
            if lo is not None and hi is not None and lo[0] == hi[0] == 8:
                return combine(lo[1], hi[1])
        ss = raw(p.regs["ss"])
        got = self.stale.get(n)
        if got is not None and got[0] == w and stack_seg(ss) and ss != ("e", "ss"):
            self.fp.stale[site(n)] = got     # an earlier run's word (irq-stale.csv; the monitor checks)
            return mk(got[1], got[2], w)
        self.err(n, f"reads the stack at SP{d:+d} (interrupted or unwritten)")
        return X

    def seg_value(self, n, v):
        """A value written to a segment register."""
        v = raw(v)
        if v[0] in ("s", "sd", "e"):
            return v
        if v[0] == "c":
            return ("s", frozenset({abs_class(v[1])}))
        if v[0] == "l" and len(v) == 5:
            cls, a, b = v[1], v[3], v[4]
            got = seg_rows(self.segs, cls, a, b)
            if got is not None:
                return ("s", frozenset(got))      # irq-segs.csv
            if cls.startswith("[["):
                self.err(n, f"segment register from a word of runtime class {cls}")
                return X
            # One level of nesting (a data pointer inside a state block): the monitor resolves the inner class first
            if b - a > RUNTIME_SPAN:
                self.err(n, f"segment register from {cls}:{a:04X}..{b:04X} (index unbounded)")
                return X
            return ("s", frozenset({runtime_class(cls, a, b)}))
        if v[0] == "r":
            return v    # a computed paragraph (buffer arithmetic): access() fails a use
        self.err(n, f"segment register from {v}")
        return X

    # -- IR ------------------------------------------------------------------
    def rep_string(self, n, i, p):
        """REP MOVS / REP STOS as one access per operand over the bytes any count
        in CX's range moves (the lifted loop would run once per element), SI/DI
        advanced by it and CX 0; None: not one of these."""
        if i.rep and i.op in ("scas", "cmps"):
            return self.rep_compare(n, i, p)
        if i.rep != "rep" or i.op not in ("movs", "stos"):
            return None
        step = i.width // 8
        cx, df = rng(p.regs["cx"], 16), raw(p.flags.get("DF", X))
        if cx is None or df[0] != "c":
            self.err(n, f"rep {i.op} with CX {p.regs['cx']}, DF {df}")
            return []
        self.mem_op, self.disp, self.cur_op = None, None, i.op

        def span(r):
            got = srng(p.regs[r], 16)
            if got is None or got[0] < 0:
                self.err(n, f"rep {i.op} with {r.upper()} {p.regs[r]}")
                return None
            lo, hi = got
            lo, hi = (lo, hi + step * (cx[1] - 1)) if not df[1] else (lo - step * (cx[1] - 1), hi)
            return ("r", lo, hi) if 0 <= lo and hi + step - 1 <= 0xFFFF else ("r", 0, 0xFFFF - step + 1)

        def advance(r):
            lo, hi = srng(p.regs[r], 16)
            d = (step * cx[0], step * cx[1]) if not df[1] else (-step * cx[1], -step * cx[0])
            p.regs[r] = mk(lo + d[0], hi + d[1], 16)

        val = ("r", 0, mask(i.width))
        if cx[1] > 0:
            if i.op == "movs":
                src = span("si")
                if src is None:
                    return []
                val = self.access(n, p, p.regs[i.seg or "ds"], src, i.width, "r")
            else:
                val = raw(p.regs["ax"]) if i.width == 16 else split(p.regs["ax"], 0)
            dst = span("di")
            if dst is None:
                return []
            self.access(n, p, p.regs["es"], dst, i.width, "w", val)
            if i.op == "movs":
                advance("si")
            advance("di")
        p.regs["cx"] = ("c", 0)
        return [(p, ("fall",))]

    def rep_compare(self, n, i, p):
        """REPE/REPNE SCAS and CMPS as one read per operand over
        the elements any count in CX's range compares; the count run is 1..CX (0
        with CX 0), SI/DI advanced by it, CX what is left, the compare's flags
        unknown (as they were where CX may be 0)."""
        step = i.width // 8
        cx, df = rng(p.regs["cx"], 16), raw(p.flags.get("DF", X))
        if cx is None or df[0] != "c" or df[1]:
            self.err(n, f"{i.rep} {i.op} with CX {p.regs['cx']}, DF {df}")
            return []
        self.mem_op, self.disp, self.cur_op = None, None, i.op
        runs = (min(1, cx[0]), cx[1])

        def span(r):
            got = srng(p.regs[r], 16)
            if got is None or got[0] < 0:
                self.err(n, f"{i.rep} {i.op} with {r.upper()} {p.regs[r]}")
                return None
            lo, hi = got[0], got[1] + step * (cx[1] - 1)
            return ("r", lo, hi) if hi + step - 1 <= 0xFFFF else ("r", 0, 0xFFFF - step + 1)

        if cx[1] > 0:
            regs = ("si", "di") if i.op == "cmps" else ("di",)
            for r in regs:
                sp = span(r)
                if sp is None:
                    return []
                seg = p.regs[i.seg or "ds"] if r == "si" else p.regs["es"]
                self.access(n, p, seg, sp, i.width, "r")
            if i.op == "scas":
                v = raw(p.regs["ax"]) if i.width == 16 else split(p.regs["ax"], 0)
                if raw(v)[0] in TAINT:
                    self.err(n, f"{i.op} compares interrupted {v}")
            for r in regs:
                lo, hi = srng(p.regs[r], 16)
                p.regs[r] = mk(lo + step * runs[0], hi + step * runs[1], 16)
        p.regs["cx"] = mk(max(0, cx[0] - runs[1]), cx[1] - runs[0], 16)
        unknown = ("r", 0, 1)
        for f in ("CF", "PF", "AF", "ZF", "SF", "OF"):
            old = p.flags.get(f)
            p.flags[f] = unknown if cx[0] > 0 else X if old is None else join(old, unknown)
        return [(p, ("fall",))]

    def ops(self, n, i, p, u):
        """Interpret the lifted ops of i on path p: [(path, exit)]."""
        self.seg_half, self.load_half, self.load_bound = set(), 0, None
        done = self.rep_string(n, i, p)
        if done is not None:
            return done
        ops = lift(i)
        labels = {o.args[0]: k for k, o in enumerate(ops) if o.op == "label"}
        # the second word an LES/LDS loads (the segment half: far_tables)
        loads = [o for o in ops if o.op == "load"]
        self.seg_half = {loads[1].args[1]} if i.op in ("les", "lds") and len(loads) == 2 else set()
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
        self.same = i.op in ("or", "and") and isinstance(i.operands[0], Reg) and \
            i.operands[0] == i.operands[1]      # or/and r, r: r itself
        mems = [o for o in i.operands if isinstance(o, Mem)]
        self.disp = mems[0].disp if len(mems) == 1 and i.op not in ("les", "lds") else None
        self.table_disp = mems[0].disp if len(mems) == 1 and (mems[0].base or mems[0].index) else None
        self.mem_op = mems[0] if len(mems) == 1 and i.op not in ("les", "lds") and \
            mems[0].seg != "ss" else None
        self.load_bound = self.load_bounds.get(n)
        if self.load_bound is not None:     # irq-load-bounds.csv: one memory operand's load
            if len(mems) != 1 or len(loads) != 1 or i.op in ("les", "lds", "pop"):
                self.err(n, "irq-load-bounds.csv: no handler load of one memory operand")
                self.load_bound = None
            else:
                self.fp.load_sites.add(site(n))
        self.cur_op = i.op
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
                    c = raw(self.val(q, a[0], 1))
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
        elif r in ("ds", "es", "ss") and v[0] == "in" and v[1] == r:
            # the callee's input restored (pop ds): the caller's own on return
            inner = v[2]
            q.regs[r] = v if inner[0] in TAINT + ("e",) else ("in", r, self.seg_value(n, inner))
        elif r in ("ds", "es") and n in self.idioms:
            was = raw(q.slots.pop(IDIOM_SLOT, (16, X))[1])
            if was[0] not in ("s", "sd"):
                self.err(n, f"pointer advance from segment {was}")
                q.regs[r] = X
            else:
                q.regs[r] = seg_of(was[1], paras(was)[0], 0xFFFF)
                self.fp.runtime["pointer advance (a forward paragraph step; I3 checks)"].add(site(n))
        elif r in ("ds", "es", "ss"):
            q.regs[r] = self.seg_value(n, v)
        elif r == "sp" and raw(v)[0] == "c" and stack_seg(raw(q.regs["ss"])) and \
                raw(q.regs["ss"]) != ("e", "ss"):
            cls = next(iter(raw(q.regs["ss"])[1]))
            lo, top = STACKS[cls]
            if not lo < raw(v)[1] <= top:
                self.err(n, f"SP {raw(v)[1]:#x} outside the private stack {cls}:{lo:04X}..{top - 1:04X}")
            q.regs[r] = ("sp", PRIV + raw(v)[1])    # the switch to a private stack
            self.fp.mem[(cls, lo, top - 1, "w")].add(site(n))
            self.fp.mem[(cls, lo, top - 1, "r")].add(site(n))
        else:
            q.regs[r] = v
        full = HALF[r][0] if r in HALF else r
        for k in [k for k in q.slots if k >= FACT and full in FACT_REGS[k]]:
            del q.slots[k]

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
            if v[0] in TAINT:
                self.err(n, f"reads {a[0]} computed from interrupted state")
            return v
        if op == "load":
            self.load_half = 2 if a[1] in self.seg_half else 0
            got = self.access(n, q, self.val(q, a[0], 16), self.val(q, a[1], 16), w, "r")
            if self.load_bound is not None:     # irq-load-bounds.csv: the measured values
                lo, hi = self.load_bound
                if hi > mask(w):
                    self.err(n, f"irq-load-bounds.csv: bound {lo:#x}..{hi:#x} of a {w}-bit load")
                    return got
                self.fp.runtime[f"load bound {lo:04X}..{hi:04X} (irq-load-bounds.csv; "
                                f"I3 checks every execution)"].add(site(n))
                return mk(lo, hi, w)
            return got
        if op == "in":
            port = raw(self.val(q, a[0], 16))
            self.port(n, port, "r")
            if port[0] == "c" and port[1] in PORT_IN and w == 8:
                return ("c", PORT_IN[port[1]])
            return ("r", 0, mask(w))
        if op == "cond":
            return self.cond(n, q, a[0])
        vals = [self.val(q, x, w if op not in ("zext", "sext", "trunc", "shl", "shr", "sar", "rol",
                                                 "ror", "eq", "ne", "ltu", "lts", "select")
                         else (x.w if isinstance(x, T) else w)) for x in a]
        vals = [raw(v) for v in vals]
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
            if op == "trunc" and w == 8 and src[0] == "b":
                return src[1]           # the low byte as it is
        if op in ("or", "xor") and len(vals) == 2 and vals[1] == ("c", 0) and vals[0][0] in TAINT:
            return vals[0]      # or/xor r,0 (the POPF idiom's `or bh,0`) leaves r as it is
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
        v0 = raw(vals[0])
        if op in ("add", "sub") and w == 16 and v0[0] == "l" and len(v0) == 5 and \
                not v0[1].startswith("[") and v0[4] - v0[3] <= RUNTIME_SPAN and raw(vals[1])[0] in ("c", "r"):
            # a loaded word stepped by paragraphs (a segment walk): as its runtime class;
            # as a number it stays any word
            vals = [("s", frozenset({runtime_class(v0[1], v0[3], v0[4])})), vals[1]]
        if op in ("add", "sub") and w == 16 and raw(vals[0])[0] in ("s", "sd") and \
                raw(vals[1])[0] in ("c", "r"):
            vals = [raw(v) for v in vals]
            (plo, phi), (c, d) = paras(vals[0]), rng(vals[1], 16)
            lo, hi = (plo + c, phi + d) if op == "add" else (plo - d, phi - c)
            hi = min(hi, 0xFFFF)    # a megabyte above the base covers every paragraph
            if lo >= 0:
                return seg_of(vals[0][1], lo, hi)     # a paragraph step from the class base
            return ("r", 0, 0xFFFF)     # below the base (cmp against a constant): a number
        for v in vals:
            if rng(v, 16) is None:
                self.err(n, f"{op} reads {v}")
                return X
        if op in ("or", "and") and self.same:
            return vals[0]      # or/and r, r leaves r as it is (a signed -1..N too)
        return arith(op, w, vals, [x.w if isinstance(x, T) else w for x in a])

    def cond(self, n, q, cc):
        need = CC_READS[cc]
        f = {}
        for name in need:
            v = q.flags.get(name)
            if v is None:
                self.err(n, f"reads {name} before the handler sets it")
                return X
            if v[0] in TAINT:
                self.err(n, f"reads {name} computed from interrupted state")
                return X
            f[name] = v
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
        v = raw(v)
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
            v = raw(self.val(q, a[1], 1))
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
            self.fp.runtime["rt_out8" if raw(port)[0] == "c" and raw(port)[1] in OPL_PORTS
                            else "rt_out8 (PIC: no effect)"].add(site(n))
            v = raw(self.val(q, a[1], 8))
            if v[0] in TAINT:
                self.err(n, f"writes interrupted {v} to a port")
            return None
        if op == "flags":
            self.flags(n, q, a)
            return None
        if op == "bcd":
            self.err(n, "BCD in the handler")
            return None
        return (op,) + tuple(raw(self.val(q, x, 16)) if isinstance(x, T) else x for x in a)

    def flags(self, n, q, a):
        kind, w = a[0], a[1]
        vals = [raw(self.val(q, x, w if not isinstance(x, T) else x.w)) for x in a[2:]]
        if self.zero:
            vals = [("c", 0)] * 3
        elif any(v[0] in TAINT for v in vals):
            # Flags of interrupted state are an error where they are read (flag, cond,
            # FLAGS images); the POPF idiom's `or bh,0` before IRET computes dead ones
            for f in set(FLAG_KINDS[kind][0]) | set(FLAG_KINDS[kind][1]):
                q.flags[f] = X
            return
        elif any(v[0] == "sp" for v in vals):     # e.g. sub sp,n: flags of the interrupted SP
            for f in set(FLAG_KINDS[kind][0]) | set(FLAG_KINDS[kind][1]):
                q.flags.pop(f, None)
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
    ss = [srng(v, ww) for v, ww in zip(vals, widths)]   # signed where a value is
    (a, b), rest = rs[0], rs[1:]
    (sa, sb), srest = ss[0], ss[1:]
    if op in ("zext",):
        return mk(a, b, w)
    if op == "sext":
        got = signed(sa, sb, widths[0])
        return mk(*got, w) if got else ("r", 0, m)
    if op == "trunc":
        if sa < 0 and sb < 1 << (w - 1):
            return mk(sa, sb, w)
        return mk(a, b, w) if b <= m else ("r", 0, m)
    if op == "add":
        c, d = srest[0]
        return mk(sa + c, sb + d, w)
    if op == "sub":
        c, d = srest[0]
        return mk(sa - d, sb - c, w)
    if op == "shl" and rest[0][0] == rest[0][1]:
        return mk(sa << rest[0][0], sb << rest[0][0], w)
    if op == "shr" and rest[0][0] == rest[0][1]:
        return mk(a >> rest[0][0], b >> rest[0][0], w)
    if op in ("srem", "urem") and rest[0][0] == rest[0][1] and rest[0][0]:
        k = abs(sgn(rest[0][0], widths[1])) if op == "srem" else rest[0][0]
        return mk(-(k - 1) if op == "srem" else 0, k - 1, w)    # |rem| < |divisor|
    if op == "and":
        return mk(0, min(b, rest[0][1]), w)
    if op in ("or", "xor"):
        hi = max(b, rest[0][1])
        # An OR is at least either operand (`or cx,si` with SI 0)
        return mk(max(a, rest[0][0]) if op == "or" else 0, (1 << hi.bit_length()) - 1, w)
    if op == "mul":
        c, d = srest[0]
        ps = (sa * c, sa * d, sb * c, sb * d)
        return mk(min(ps), max(ps), w)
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
IF_CHANGES = {"cli", "sti", "popf", "iret", "int", "into", "call", "callf", "jmpf", "retf", "ret", "hlt"}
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

    def __init__(self, prog, handlers):
        self.prog = prog
        self.handlers = set(handlers)
        self.fixups = {n: set(u.module.fixups) for n, u in prog.units.items()}
        self.slots: dict[int, int | None] = {}
        self.stores: dict[int, int | None] = {}
        self.state: dict = {}
        self.rets_to = defaultdict(set)
        for r, sites in prog.ret_of.items():
            for s in sites:
                self.rets_to[s].add(r)
        self.rows = sorted(e for e in prog.dispatch if e in prog.succ and e not in self.handlers)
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
        off = u.off_of(u.cs[n[1]], m.disp)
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

    def mem_lin(self, st: MState, m: Mem):
        seg = st.segs[SEGS.index(m.seg)] if m.seg in SEGS else None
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
                return LOADSEG + self.prog.units[n[0]].cs[n[1]]
            return None
        if isinstance(o, Imm):
            v = o.value
            if o.width == 16 and n[1] + i.size - 2 in self.fixups[n[0]]:
                v = (v + LOADSEG) & 0xFFFF
            return v
        if isinstance(o, Mem):
            if o.seg == "cs" and not (o.base or o.index) and o.width == 16:
                saved = dict(st.cs_mem)
                if self.cs_key(n, o) in saved:
                    return saved[self.cs_key(n, o)]
            lin = self.mem_lin(st, o)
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
            lin = self.mem_lin(st, dst)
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
            lin = self.mem_lin(st, ops[1])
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
            if op in ("movs", "cmps", "stos", "lods", "scas", "outs"):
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
        push = (LOADSEG + self.prog.units[n[0]].cs[n[1]], None) if i.op == "callf" else (None,)
        return MState(new.regs, new.segs, 0, (new.tail + push)[-STACK_CAP:], new.iflag, False,
                      new.cs_mem)

    def ret_words(self, rets) -> int | None:
        def imm(i):     # RET imm; a jump-return (jump-returns.csv) pops no more
            return i.operands[0].value // 2 if i.op in ("ret", "retf") and i.operands else 0

        words = {imm(self.prog.node_insn(r)) for r in rets}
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
                found = [x for x in sw + tr if x in self.prog.succ and x not in self.handlers]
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
                if t is None:   # never traced: MS C keeps DS (the monitor checks the accesses)
                    if site in prog.succ:
                        out.append(((ctx, site), self.after(st, None, words, st.segs[1])))
                    continue
                if t in self.handlers:
                    continue
                c = (t, entry.segs[1], entry.segs[2])
                out.append(((c, t), entry))
                self.callers[c].add((ctx, n))
                r = self.rets.get(c)
                if r is not None and site in prog.succ:
                    ds = st.segs[1] if t in self.declared else r.segs[1]
                    out.append(((ctx, site), self.after(st, r, words, ds)))
            return out
        if prog.is_ret(n):
            r = mjoin(self.rets.get(ctx), st)
            if r != self.rets.get(ctx):
                self.rets[ctx] = r
                out += [((cc, c), None) for cc, c in self.callers[ctx]]
            return out
        for t in self.targets(n):
            if t is not None and t not in self.handlers:
                out.append(((ctx, t), new))
        return out


# -- classification --------------------------------------------------------------
MEMLINE = re.compile(r"\((?:[^()]*,)?a[0-3](?:[,)])")
FLOWLINE = re.compile(r"^\S+:|^\s*(?:b[a-z]{2}|bra|bsr|jmp|jsr|db[a-z]{1,2}|rt[sde]|trap\w*|ifd|endif)\b")
STACKLINE = re.compile(r"\((?:[^()]*,)?a2(?:[,)])")    # the guest stack (SS base)


def hold_span(lines: list[str]) -> int | None:
    """Lines of a sync access's lowering the emitter brackets with rt_irq_hold:
    all of them when straight-line with more than one memory line; with control
    flow, the straight-line prefix to its last memory line when it holds more
    than one and every memory line after it touches only the guest stack (a far
    call's pointer loads, then its return frame); else None (atomic as it is, or
    not holdable)."""
    mem = [k for k, x in enumerate(lines) if MEMLINE.search(x) and not x.strip().startswith("lea")]
    flow = [k for k, x in enumerate(lines) if FLOWLINE.search(x)]
    if len(mem) <= 1:
        return None
    if not flow:
        return len(lines)
    head = [k for k in mem if k < flow[0]]
    if len(head) > 1 and all(STACKLINE.search(lines[k]) and not MEMLINE.search(
            STACKLINE.sub("", lines[k])) for k in mem if k > head[-1]):
        return head[-1] + 1
    return None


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


def merge(fps) -> Footprint:
    """One footprint for the handler set (the monitor checks every handler against it)."""
    out = Footprint()
    for fp in fps:
        for name in ("mem", "ports", "ifs", "hooks", "exits", "runtime", "clamped", "pointers", "saves", "dead", "kept"):
            for k, v in getattr(fp, name).items():
                getattr(out, name)[k] |= v
        out.stale.update(fp.stale)
        out.load_sites |= fp.load_sites
        out.depth = max(out.depth, fp.depth)
        out.nodes |= fp.nodes
        out.body |= fp.body
        out.errors += fp.errors
    return out


def proof_program():
    """The program gen proves (emit.Program of cfg.build(), no sync points), built once
    per process: what a worker rebuilds for its handlers."""
    global _PROGRAM
    if _PROGRAM is None:
        from . import cfg, emit
        _PROGRAM = emit.Program(cfg.build(), sync={})
    return _PROGRAM


_PROGRAM = None
def cache_extra() -> tuple:
    """The values the proof takes from other modules than irqcache.code_digest covers:
    lower's, and emit.DRIVER_SEG (modules.csv's driver segments, which name a driver's
    classes: seg_name)."""
    from .emit import DRIVER_SEG
    return (CC_READS, LOADSEG, tuple(sorted(DRIVER_SEG.items())))


def _handler_job(entry):
    """A handler's footprint as plain data (jobs.run), with the tables the run read
    (irqcache.run): through irqcache.View, the program's parts the cache key covers."""
    view = irqcache.View(proof_program())      # built outside the recording: the key's
    return irqcache.run(lambda: jobs.plain(Handler(view, entry).run()))   # program part


def footprints(prog, entries, gen):
    """{entry: footprint} of the handlers, and the main analysis (run here meanwhile).
    `gen`: prog is proof_program()'s program, so a handler may run in a worker that
    rebuilds it (jobs.run, within $AMIGA_JOBS), or come from the cache (irqcache) when
    nothing it reads changed; the footprints come back in entry order either way."""
    def main():
        return Main(prog, set(entries)).run()

    if not gen:
        fps = {e: Handler(irqcache.View(prog), e).run() for e in entries}
        return fps, main(), ""
    global _PROGRAM
    _PROGRAM = prog
    got = {}
    code = irqcache.code_digest(sys.modules[__name__]) if irqcache.enabled() else None
    if code is not None:
        digest = irqcache.program_digest(irqcache.View(prog))
        extra = cache_extra()
        for e in entries:
            got[e] = irqcache.load(e, code, digest, extra)
    todo = [e for e in entries if got.get(e) is None]
    m, results = jobs.run(main, [(_handler_job, e) for e in todo])
    for e, (data, reads) in zip(todo, results):
        got[e] = data
        if code is not None:
            irqcache.store(e, code, digest, extra, reads, data)
    note = (f"irq cache: {len(entries) - len(todo)} of {len(entries)} handler runs reused"
            if code is not None else "irq cache: off")
    return {e: jobs.restore(Footprint, got[e]) for e in entries}, m, note


class Proof:
    """`gen`: prog is proof_program()'s program (footprints)."""

    def __init__(self, prog, compute_rows=None, gen=False):
        self.prog = prog
        self.entries = handler_entries()
        self.handlers = [Handler(irqcache.View(prog), e) for e in sorted(self.entries)]
        self.handler = self.handlers[0]
        self.fps, self.main, self.cache_note = footprints(prog, [h.entry for h in self.handlers], gen)
        self.fp = merge(self.fps.values())
        self.compute_rows = prog.compute_rows if compute_rows is None else compute_rows
        self.errors = list(self.fp.errors)
        for (cls, lo, hi), sites in self.fp.saves.items():   # a save's bytes have no other writer
            for (c, a, b, k), by in self.fp.mem.items():
                if c == cls and k == "w" and a <= hi and lo <= b and by - sites:
                    self.errors.append(f"{cls}:{lo:04X}..{hi:04X} holds a save ({' '.join(sorted(sites))}) "
                                       f"and {' '.join(sorted(by - sites))} write it too")
        self.dead = {}      # irq-dead-stores.csv: span -> (stores, readers)
        for n, (span, readers) in sorted(dead_stores().items()):
            stores, rd = self.dead.setdefault(span, (set(), set()))
            stores.add(site(n))
            rd |= readers
            if site(n) not in self.fp.dead.get(span, ()):
                self.errors.append(f"irq-dead-stores.csv: {site(n)} stores no interrupted state "
                                   f"to {span[0]}:{span[1]:04X}..{span[2]:04X}")
        for (cls, lo, hi) in self.dead:     # its bounds: read-time checks (the dead rule)
            for (bc, bv, bw), (blo, bhi, last) in bounds().items():
                end = last if bw == 16 and last > bv else last + bw // 8 - 1
                if bc != cls or end < lo or hi < bv:
                    continue
                if not (lo <= bv and end <= hi):
                    self.errors.append(f"irq-bounds.csv: {bc}:{bv:04X} meets the dead-store span "
                                       f"{cls}:{lo:04X}..{hi:04X} (irq-dead-stores.csv) without lying in it")
                else:
                    self.fp.runtime[f"bounded {bc}:{bv:04X} in the dead-store span {cls}:{lo:04X}..{hi:04X} "
                                    f"(I3 checks it at the listed reads)"].update(self.dead[(cls, lo, hi)][1])
        self.dead_read = defaultdict(set)   # span -> the sites seen reading it
        for (cls, lo, hi), (stores, readers) in self.dead.items():
            for (c, a, b, k), by in self.fp.mem.items():
                if c == cls and k == "r" and a <= hi and lo <= b:
                    self.dead_read[(cls, lo, hi)] |= by
                    if by - readers:
                        self.errors.append(f"{' '.join(sorted(by - readers))}: reads {cls}:{a:04X}..{b:04X}, "
                                           f"the dead-store span {cls}:{lo:04X}..{hi:04X} "
                                           f"(irq-dead-stores.csv), not a listed reader")
        for n in sorted(entry_bounds()):    # every listed site: a handler instruction start
            if n not in self.fp.nodes:
                u = self.prog.units.get(n[0])
                what = "no decoded instruction start" if u is None or n[1] not in u.insns \
                    else "no instruction a handler runs"
                self.errors.append(f"irq-entry-bounds.csv: {site(n)} is {what}")
        for n in sorted(load_bounds()):     # every listed site: a handler load
            if site(n) not in self.fp.load_sites:
                self.errors.append(f"irq-load-bounds.csv: {site(n)} is no handler load")
        body = {site(n) for n in self.fp.body}
        for (cls, lo, hi), sites in self.fp.kept.items():    # facts kept across calls (irq_kept_facts)
            for (c, a, b, k), by in self.fp.mem.items():
                if c == cls and k == "w" and a <= hi and lo <= b and by - body:
                    self.errors.append(f"{cls}:{lo:04X}..{hi:04X}: a fact kept across the calls "
                                       f"returning at {' '.join(sorted(sites))}, written by called "
                                       f"code {' '.join(sorted(by - body))}")
        self.classify()

    def lin_class(self):
        """Footprint class -> runtime paragraph (None: located at run time)."""
        out = {"BDA": 0x40}
        for (cls, *_rest) in self.fp.mem:
            if re.fullmatch(r"[0-9A-F]{4}", cls):
                out[cls] = int(cls, 16) + LOADSEG
            elif cls.startswith("abs:"):
                out[cls] = int(cls[4:], 16)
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
        declared = declared_sync()
        prog = self.prog
        for mod, u in prog.units.items():
            for off, i in u.insns.items():
                n = (mod, off)
                states = self.main.states(n)
                if n in self.fp.nodes and not states and n not in declared:
                    continue    # handler code the main analysis does not reach (a
                                # declared row there is the code's main-level use)
                acc = accesses(i)
                port = i.op in ("in", "out", "outs")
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
        self.check_dead()
        self.check_atomic()
        self.check_rows()
        self.check_bounds()

    def check_dead(self):
        """irq-dead-stores.csv spans in main code: a constant-address read meeting one is
        a listed reader, else an error (an indexed one's address is the monitor's to
        check, as for every indexed sync access: it fails any read of bytes a listed
        store wrote last); and every listed reader reads its span."""
        for n, cls, lo, hi, kind, _w in self.sync:
            for (dc, d0, d1), (stores, readers) in self.dead.items():
                if cls != dc or "r" not in kind or not (lo <= d1 and d0 <= hi):
                    continue
                if site(n) in readers:
                    self.dead_read[(dc, d0, d1)].add(site(n))
                elif not any(m.base or m.index for m, _k in accesses(self.prog.node_insn(n))):
                    self.errors.append(f"{site(n)}: reads {cls}:{lo:04X}..{hi:04X}, the dead-store "
                                       f"span {dc}:{d0:04X}..{d1:04X} (irq-dead-stores.csv), "
                                       f"not a listed reader")
        for span, (stores, readers) in sorted(self.dead.items()):
            for r in sorted(readers - self.dead_read[span]):
                self.errors.append(f"irq-dead-stores.csv: reader {r} does not read "
                                   f"{span[0]}:{span[1]:04X}..{span[2]:04X}")

    def meets(self, lo, hi, spans):
        return [s for s in spans if s[0] <= hi and lo <= s[1]]

    def classify_insn(self, n, i, st, acc):
        out = "disjoint"
        if i.op in ("in", "out", "outs"):
            p = Reg("dx") if i.op == "outs" else i.operands[1 if i.op == "in" else 0]
            port = p.value if isinstance(p, Imm) else st.regs[GPR.index("dx")] if p == Reg("dx") else None
            if not isinstance(port, int):
                out = "monitored"
            elif port in PORTS:
                self.sync.add((n, "port", port, port, "r" if i.op == "in" else "w", False))
                return "sync"
        for m, kind in acc:
            seg = st.segs[SEGS.index(m.seg)] if m.seg in SEGS else LOADSEG + self.prog.units[n[0]].cs[n[1]]
            if seg is None:
                out = "monitored"
                continue
            size = m.width // 8 if m.width != 32 else 4
            if m.base or m.index:
                # indexed: sync when its displacement lies in a footprint span; the
                # row covers the spans it may reach (the monitor checks the address)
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
        """A sync access to a handler-written byte lowers to one memory-touching 68k
        line, or to code whose memory lines but stack pushes the emitter brackets with
        rt_irq_hold (held, hold_span: the tick waits across them, as an x86
        instruction is never interrupted: LES of a far pointer, ADC to memory, a far
        call through memory); any other lowering fails."""
        from .lower import lower
        prog = self.prog
        self.held = set()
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
            if hold_span(lines) is not None:
                self.held.add(n)
            elif len(mem) != 1:
                self.errors.append(f"{site(n)}: {i} meets handler-written {cls}:{lo:04X}..{hi:04X} "
                                   f"in {len(mem)} 68k memory accesses ({'; '.join(m.strip() for m in mem)})")

    def check_bounds(self):
        """Main-code writes of a bounded G variable (irq-bounds.csv): an immediate within
        the bound, or the restore of a frame copy taken in the same module
        (mov r,[v]; mov [bp+d],r ... mov r,[bp+d]; mov [v],r). Other classes are
        private to the main code; the monitor checks every handler access."""
        from .lower import mem_dests
        g = self.paras.get("G")
        rows = {var: (w, lo, hi) for (cls, var, w), (lo, hi, _) in bounds().items() if cls == "G"}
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
        a row with exits: its proved body (the exit stretches stay generated)."""
        syncs = {n for n, *_ in self.sync}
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
            # hle.csv syncs: the sync accesses the owner admitted in this row
            admitted = getattr(self.prog, "compute_syncs", {}).get(row, set())
            for n in sorted(admitted - (nodes & syncs)):
                self.errors.append(f"compute row {site(row)} admits {site(n)}, no sync access in its body")
            for n in sorted((nodes & syncs) - admitted):
                self.errors.append(f"compute row {site(row)} contains sync access {site(n)}")
        # hle.csv computes: a callee computed in place holds no sync point at all
        callees = getattr(self.prog, "compute_callee_nodes", {})
        points = self.sync_points() if callees else {}
        for row, nodes in sorted(callees.items()):
            for n in sorted(nodes):
                if n in points:
                    self.errors.append(f"compute row {site(row)} computes callee code at "
                                       f"{site(n)}, a sync point ({points[n]})")

    def sync_points(self) -> dict:
        """Sync points, (module, offset) -> kind: where tests and the reference
        deliver posted interrupts, before the instruction. `access`: a sync access;
        `int`: a software interrupt (a service); `clear`: CLI, POPF or IRET (IF may
        go 1→0: a tick due before it is taken there, as without polling, not after the
        masked accesses that follow); `if`: the instruction after an IF 0→1, i.e.
        after POPF or after STI's shadow (a RET there: its return sites).
        Accesses and interrupts that only run with IF = 0 never deliver; reached
        or not, every other one counts (the monitor checks what the analysis missed)."""
        prog = self.prog
        out = {n: "access" for n, *_ in self.sync}

        def live(n):
            states = self.main.states(n)
            return not states or any(not (st.iflag == 0 or st.shadow) for st in states)

        def after(n):
            ss = [s for s in prog.succ.get(n, ()) if isinstance(s, tuple) and s in prog.succ]
            if prog.is_ret(n):
                ss += sorted(prog.ret_of.get(n, ()))
            return ss

        restores = {r: s for s, r in getattr(prog, "saves", {}).items()} \
            if port.variant("irq_if_kept_pairs") else {}
        for mod, u in prog.units.items():
            for off, i in u.insns.items():
                n = (mod, off)
                if (n in self.fp.nodes and not self.main.states(n)) or n not in prog.succ:
                    continue
                if i.op == "popf" and n in restores and self.if_kept(restores[n], n):
                    continue    # IF neither 1→0 nor 0→1: no sync point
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

    def if_kept(self, save, restore) -> bool:
        """irq_if_kept_pairs: a flags.csv pair whose POPF restores the IF it finds: on
        every path from its PUSHF to its POPF no instruction can change IF (no CLI, STI,
        POPF, IRET, interrupt, call or far transfer) and none leaves the pair."""
        prog = self.prog
        seen, stack = {save}, [save]
        while stack:
            n = stack.pop()
            if n == restore:
                continue
            i = prog.node_insn(n)
            if n != save and (i.op in IF_CHANGES or prog.is_ret(n)):
                return False
            for x in prog.succ.get(n, ()):
                if not isinstance(x, tuple) or x not in prog.succ:
                    return False
                if x not in seen:
                    seen.add(x)
                    stack.append(x)
        return restore in seen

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
        out.append(f"stack,K,-0x{fp.depth:x},-0x1,rw,{' '.join(site(e) for e in sorted(self.entries))}")
        for (cls, lo, hi), sites in sorted(fp.saves.items()):     # the interrupted SS or SP
            out.append(f"save,{cls},0x{lo:04x},0x{hi:04x},w,{' '.join(sorted(sites))}")
        for (cls, lo, hi), (stores, readers) in sorted(self.dead.items()):
            # irq-dead-stores.csv: interrupted state no reader takes (lockstep masks the
            # span; a host monitor fails a reader whose bytes a store wrote last)
            out.append(f"dead,{cls},0x{lo:04x},0x{hi:04x},w,{' '.join(sorted(stores))}")
            out.append(f"dead,{cls},0x{lo:04x},0x{hi:04x},r,{' '.join(sorted(readers))}")
        for n, rows in sorted(entry_bounds().items()):    # irq-entry-bounds.csv: I3's rules
            for reg, lo, hi, step_ in rows:
                out.append(f"entry,{reg},0x{lo:04x},0x{hi:04x},{step_:x},{site(n)}")
        for at, (w, lo, hi) in sorted(fp.stale.items()):     # stale private stack words
            out.append(f"stale,{w},0x{lo:04x},0x{hi:04x},r,{at}")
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
        for n, cls, lo, hi, kind, written in sorted(self.sync):
            out.append(f"sync,{cls},0x{lo:04x},0x{hi:04x},{kind},{site(n)}")
        return out

    def summary(self) -> str:
        c = self.counts
        return ("irq footprint: handler " + f"{len(self.fp.nodes)} instructions, stack {self.fp.depth} bytes; "
                + "main accesses " + ", ".join(f"{k} {v}" for k, v in sorted(c.items())))


def prove(prog, gen=False) -> Proof:
    """The proof of prog; `gen`: gen's program (Proof, footprints)."""
    p = Proof(prog, gen=gen)
    if p.cache_note:
        print(p.cache_note)
    p.raise_errors()
    return p
