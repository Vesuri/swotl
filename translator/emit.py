"""Program mode: global flag liveness, block leaders and the 68020 `.s` of every
module (Motorola syntax, vasm). Generated text is G1-guarded like the IR listing.

Stub-managed overlays (Borland VROOMM): module tags; the root and the drivers at a
static CS (the drivers' paragraphs, annotations/modules.csv); overlay
code at a dynamic CS read from its stub's word 10h; the stub cells (`CD 3F` / `EA off seg`)
lowered as two-form cells; far returns that do not come back re-dispatched; the
start-up self-modification as a form switch and a run-time operand. Self-modified
code: the regions the image holds one form of behind an entry guard (guard_text), a
generated routine as an exact cell walk (cells_text), run-time immediates and displacements
(rt_operands), and the two-form cells (a run that a cell sits inside ends in a branch).

Successors: fall-through, direct
near/far targets (cfg), statically resolved switch tables; a `ret`/`retf`
continues at the return sites of the calls whose targets reach it without
crossing a call (native rts; a mismatch stops; a call through the dispatcher
returns from any ret reached by a row it may dispatch to: one of its own CS
for a near call, a far row for a far one (rt_dispatch_far stops at a
row only indirect near jmp/call sites target), and on through the rows those
leave to; a ret no call target reaches falls back
to every return site), an
unresolved indirect transfer at some row of the runtime dispatch table (the
cfg seeds: MZ entry, PLINK thunks, runtime.csv, indirect.csv targets; any
other target stops), so each sees the live-in union of that set; a divide
error continues in the guest INT 00h handler; a flag-preserving cell walk passes its caller continuation's live flags
through (other self-modified flow sees every flag live); an annotated PUSHF/POPF save reads what is live after
its POPF. Leaders: seeds, call and far targets, transfer targets, return
sites, sync points and starts without a fall-through predecessor.
"""

from __future__ import annotations

import bisect
import csv
import dataclasses
import re
from collections import Counter
from pathlib import Path

from . import cfg, compute, image, port, region, sem, smc
from .decode import Far, Imm, Mem, Rel, RtImm, decode
from .flags import ALL, plan, transfer
from .lower import EMS_WRITE_BITS, GREG, LOADSEG, MIRROR, SEGBIT, Ctx, LowerError, hx

M = image.M
V = port.variant
# annotations/modules.csv: each module's label tag, and each loaded driver's run-time
# paragraph above the load segment (measured; a driver elsewhere matches no row and stops)
TAG = {r["module"]: r["tag"] for r in image.rows("modules.csv")}
DRIVER_SEG = {r["module"]: int(r["driver_seg"], 16) for r in image.rows("modules.csv") if r["driver_seg"]}
if DRIVER_SEG and not port.OPTIONS["drivers"]:
    raise port.PortError("modules.csv: driver segments under the drivers=False option")
RET, UNKNOWN, SMC = "ret", "unknown", "smc"
TERMINAL = {"jmp", "jmpf", "ret", "retf", "iret", "hlt"}
RUNTIME = ("rt_int", "rt_irq", "rt_fault", "rt_halt", "rt_trap", "rt_in8", "rt_in16", "rt_out8", "rt_out16",
           "rt_ret_mismatch", "rt_ret_far_mismatch", "rt_dispatch_near", "rt_dispatch_far", "rt_stop_unknown",
           "rt_vram_mark", "rt_vdrv_depth", "rt_vdrv_return", "rt_irq_pending")
# the EMS model's entries (lower.py putseg, ems_guard, ems_exit)
if port.OPTIONS["ems"] == "es-guard":
    RUNTIME += ("rt_ems_es", "rt_ems_seg", "rt_ems_restore", "rt_ems_ds", "rt_ems_ds_leave", "rt_irq_hold",
                "rt_ems_es_miss", "rt_ems_ds_miss", "rt_ems_cache_es", "rt_ems_cache_ds")
elif port.OPTIONS["ems"] == "loads" and port.variant("ems_write_bits"):
    RUNTIME += ("rt_ems_ds_r", "rt_ems_ds_w", "rt_ems_es_r", "rt_ems_es_w", "rt_ems_ss_r", "rt_ems_ss_w",
                "rt_irq_hold")
else:
    RUNTIME += ("rt_ems_seg", "rt_irq_hold")
# the VGA device lowering's (lower.py ega_*, vga_byte)
if port.variant("vga_xrefs"):
    RUNTIME += ("rt_ega_read8", "rt_ega_read16", "rt_ega_write8", "rt_ega_write16", "rt_ega_string",
                "rt_vga_plane1", "rt_vga_blocks", "rt_vga_dirty")
# G3 native replacements (annotations/hle.csv): runtime service rt_hle_<service>
# at a range's first instruction; NE skips the range to the instruction after
# `last`, EQ runs the guest code. `args`: up to two guest word registers, in
# d7 and d6 for the service.
HLE_SERVICES = tuple(sorted({"rt_hle_" + r["service"] for r in image.rows("hle.csv")}))
# Hardware-sprite pointer: DGROUP offsets of the guest's pointer state
# (annotations/pointer.csv) as the table pointer_guest, in this order (the
# runtime's POINTER_* indices).
POINTER_NAMES = ("x", "y", "width", "height", "hot_x", "hot_y", "image", "x_min", "x_end", "y_min",
                 "y_end", "buffer")


def pointer_guest() -> list[int]:
    rows = image.rows("pointer.csv")
    if not rows:
        return [0] * len(POINTER_NAMES)  # no pointer state annotated yet; never read
    if tuple(r["name"] for r in rows) != POINTER_NAMES:
        raise LowerError(f"pointer.csv: names must be {', '.join(POINTER_NAMES)} in order")
    return [int(r["offset"], 16) for r in rows]


# Modules whose stores to A000h mark display rows (port.VRAM_MODULES: a game's
# graphics drivers; none by default).
VRAM_MODULES: tuple[str, ...] = tuple(port.get("VRAM_MODULES"))
# The assembler symbol a sync build defines (port.SYNC_SYMBOL)
SYNC_SYMBOL = port.get("SYNC_SYMBOL")
# The EMS option: ES, DS and SS loads checked against the page frame (lower.putseg)
EMS = port.OPTIONS["ems"]
EMS_GUARD = EMS == "es-guard"


def retried(i) -> bool:
    """A divide error branches back to the instruction after rt_fault, from
    its out-of-line path (lower.exit_fault)."""
    return i.op in ("div", "idiv") or i.op == "aam" and i.operands[0].value == 0


def copy_exits(p, nodes: set) -> set:
    """Where a copy run falls out of its component into the exact code
    (run_text): another way into those instructions."""
    return {p.fall[n] for n in nodes if p.node_insn(n).op not in TERMINAL
            and p.fall.get(n) not in nodes | {None}}


def label(mod: str, off: int) -> str:
    return f"{TAG[mod]}_{off:05X}"


def smc_label(mod: str, off: int) -> str:
    return f"{TAG[mod]}_{off:05X}_smc"


def walk_label(mod: str, first: int) -> str:
    return f"{TAG[mod]}_{first:05X}_walk"


def smc_call_label(mod: str, off: int) -> str:
    """A direct near call's entry into a cell walk (Program.walk_calls)."""
    return f"{TAG[mod]}_{off:05X}_smcc"


# The one cell cache's entry points and data, exported to the runtime's natives.
WALK_ALIASES = (("smc_walk", ""), ("smc_walk_wb", "_wb"), ("smc_walk_plant", "_plant"),
                ("smc_walk_cov", "_cov"))


def stop_label(mod: str, off: int) -> str:
    return f"{TAG[mod]}_{off:05X}_stop"


SYNC = "build/gen/poll-points.csv"   # make gen: module, offset, kind (irq.Proof.sync_points)
HOLD = "build/gen/irq-hold.csv"      # make gen: module, offset (irq.Proof.check_atomic held)


def sync_points(path=None) -> dict[tuple[str, int], str]:
    with (Path(path) if path else image.REPO / SYNC).open() as f:
        return {(r["module"], int(r["offset"], 16)): r["kind"] for r in csv.DictReader(f)}


def held_points(path=None) -> set[tuple[str, int]]:
    with (Path(path) if path else image.REPO / HOLD).open() as f:
        return {(r["module"], int(r["offset"], 16)) for r in csv.DictReader(f)}


def poll(lab: str, always: bool = False) -> list[str]:
    """A safe point at a sync point (a block leader: live flags are in the state
    block, so the CCR is free): a posted interrupt branches to the poll's stub
    (poll_stub), the common case falls through. Only sync builds (SYNC_SYMBOL
    defined: host runs, replays, the bench) test, but at an IF 0→1 point (always):
    production takes ticks at the CIA interrupt."""
    test = ["\ttst.b G_IRQ(a6)", f"\tbne {lab}_irq"]
    return (test if always else [f"\tifd {SYNC_SYMBOL}", *test, "\tendif"]) + [f"{lab}_np:"]


def poll_stub(lab: str, ip: int, cs: str, always: bool = False, loop: bool = False,
              slot: str = "") -> list[str]:
    """Out of line, after an unconditional transfer: rt_irq takes a pending
    hardware interrupt with d6 = CS << 16 (| 1 at a loop head: the bench's spin
    rule counts those, the loop-head poll set), d7 = the poll point's IP, then back
    past the test (`{lab}_np`; tools fold it into `lab`): a return to the label
    would be another visit, and loop while the bench watch keeps G_IRQ set."""
    if slot:    # dynamic CS (a VROOMM overlay)
        load = ["\tmoveq #0,d6", f"\tmove.w {slot},d6", "\tswap d6"] + (["\tmove.w #1,d6"] if loop else [])
    else:
        load = [f"\tmove.l #({cs})<<16{'|1' if loop else ''},d6"]
    stub = [f"{lab}_irq:", f"\tmove.l #{hx(ip)},d7", *load, "\tjsr rt_irq", f"\tbra {lab}_np"]
    return stub if always else [f"\tifd {SYNC_SYMBOL}", *stub, "\tendif"]


# A return check's mismatch branch (lower.return_check) targets a module-local
# trampoline, so vasm can encode it as bne.s/bne.w instead of bne.l to the
# runtime. The lowering emits RM; module_text names the
# trampoline nearest by estimated bytes, placed after a run that cannot fall
# through. Any choice is correct: vasm sizes the branch.
RM = "__ret_mismatch"
RMF = "__ret_far_mismatch"
NEAR = 96  # estimated bytes within which bne.s is chosen (real 0.69-1.18x; reach 126)
# estimated bytes within which .w is chosen (real at most 1.18x; reach 32767), else .l:
# a copy can lie more than 32 KB from its exact code (variant far_branches)
FAR = 24000 if port.variant("far_branches") else None
SIZED = ".?"  # a guarded copy's branch, sized at the end of module_text (same rule)


def size_branches(lines: list[str]) -> None:
    """Resolve SIZED branches to .s within NEAR estimated bytes of their label,
    else .w, or with FAR .w within FAR and else .l (vasm runs out of passes relaxing
    them itself)."""
    at, pos = {}, [0]
    for x in lines:
        if not x.startswith("\t"):
            at[x.split(":")[0]] = len(pos) - 1
        pos.append(pos[-1] + est_bytes(x))
    for k, x in enumerate(lines):
        if SIZED + " " in x:
            dist = abs(pos[at[x.split()[-1]]] - pos[k])
            lines[k] = x.replace(SIZED, ".s" if dist <= NEAR else ".w" if FAR is None or dist <= FAR else ".l")


UNCONDITIONAL = re.compile(r"^\t(bra\S*|jmp|rts|rte)(\s|$)")
# vasm runs out of passes relaxing one very long section (measured: 650k lines
# failed, 612k assembled); a module longer than SECTION_LINES continues in further
# code sections, each started at a label after an unconditional transfer. The linker
# keeps them adjacent (one object, `.text.*` after `.text`) and range-checks every branch
# that crosses (a truncated displacement fails the link).
SECTION_LINES = 400_000


SECTION_BRANCH = re.compile(r"^\t(b(?:ra|sr|hi|ls|cc|cs|ne|eq|vc|vs|pl|mi|ge|lt|gt|le|hs|lo))(\.[bswl?])?"
                 r"\s+([A-Za-z_]\w*)\s*(;.*)?$")
PCREL = re.compile(r"\b([A-Za-z_]\w*)\(pc")


def split_sections(lines: list[str], tag: str, stats: Counter) -> None:
    parts = -(-len(lines) // SECTION_LINES)
    if parts < 2:
        return
    out, part, where = [], 0, {}
    for k, x in enumerate(lines):
        if (part + 1 < parts and k >= (part + 1) * len(lines) // parts
                and LABEL_ONLY.match(x) and k and UNCONDITIONAL.match(lines[k - 1])):
            part += 1
            out.append(f"\tsection\t.text.{tag}{part},code")
        if not x.startswith(("\t", ".", ";")) and ":" in x:
            where[x.split(":")[0]] = part
        out.append((part, x))
    if not part:
        return
    lines[:] = []
    for item in out:
        if isinstance(item, str):
            lines.append(item)
            continue
        p, x = item
        m = SECTION_BRANCH.match(x)
        if m and where.get(m.group(3), p) != p:
            # a branch into another section: a 32-bit displacement (68020)
            x = f"\t{m.group(1)}.l {m.group(3)}"
            stats["cross-section branch"] += 1
        elif x.startswith("\tdb") or PCREL.search(x):
            t = x.split()[-1].split(",")[-1] if x.startswith("\tdb") else PCREL.search(x).group(1)
            if where.get(t, p) != p:
                raise LowerError(f"{x.strip()}: a PC-relative reference across code sections")
        lines.append(x)
    lines.append("\tsection\t.text,code")
    stats["code section"] += part
LABEL_ONLY = re.compile(r"^[^\s;][^:\s]*:\s*(;.*)?$")
ALIGN = "\tds.b\t0\t; align "   # an unexecuted even-sized pad, set by gen.pad


BRANCH = re.compile(r"^\t(bra(\.[swl])?|jmp)\s+([\w.]+)\s*(;.*)?$")


def skippable(line: str) -> bool:
    """A line that emits no code: a label alone, blank, or a comment."""
    return bool(LABEL_ONLY.match(line)) or not line.strip() or line.strip().startswith(";")


def drop_next_branches(lines: list[str], stats: Counter) -> None:
    """A `bra`/`jmp` to a label that follows it with no code between goes:
    execution falls through to the same instruction. vasm runs out of passes
    on some images that have one. Backwards, so a chain of
    them goes too (outlined ranges ending in jumps to one target). Before
    `align`, so no pad follows a dropped branch."""
    dropped = 0
    for k in range(len(lines) - 1, -1, -1):
        m = BRANCH.match(lines[k])
        if not m:
            continue
        j = k + 1
        while j < len(lines) and skippable(lines[j]):
            if LABEL_ONLY.match(lines[j]) and lines[j].split(":")[0] == m.group(3):
                del lines[k]
                dropped += 1
                break
            j += 1
    stats["branch to the next line dropped"] += dropped


def align(lines: list[str], residues: dict[str, int], stats: Counter) -> None:
    """An alignment pad before each listed label that only transfers reach
    (the instruction before it, past label-only and comment lines, is
    unconditional), so the pad never runs (annotations/align.csv, from
    the port's alignment tool). gen.pad sizes the pads (vasm's cnop does not
    converge in this program)."""
    at = []
    for k, x in enumerate(lines):
        if not LABEL_ONLY.match(x):
            continue
        name = x.split(":")[0]
        r = residues.get(name)
        if r is None:
            continue
        j = k - 1
        while j >= 0 and skippable(lines[j]):
            j -= 1
        if j >= 0 and UNCONDITIONAL.match(lines[j]):
            at.append((j + 1, f"{r} {name}"))
            stats["alignment pad"] += 1
        else:
            stats["alignment not applied"] += 1
    for j, r in reversed(at):
        lines.insert(j, ALIGN + r)


# A forward jcc listed in annotations/outline.csv branches, inverted, to its
# fall-through range, placed out of line; the range ends in cold_return.
INVERT = {"eq": "ne", "ne": "eq", "cs": "cc", "cc": "cs", "vs": "vc", "vc": "vs", "mi": "pl",
          "pl": "mi", "lt": "ge", "ge": "lt", "le": "gt", "gt": "le", "hi": "ls", "ls": "hi"}
BCC = re.compile(r"^\tb(" + "|".join(INVERT) + r")(\.[swl])?\s+(\S+)$")


def fuse_jumps(lines: list[str], candidates: dict, stats: Counter) -> dict:
    """Invert a conditional over a sole non-entry JMP. Candidates are proved
    from the guest CFG; the text check also preserves every intervening hook,
    guard and out-of-line body. Keep the unused JMP label as a zero-code alias.
    """
    fused = {}
    for k in range(len(lines) - 1, -1, -1):
        branch = BCC.match(lines[k])
        if not branch:
            continue
        j, labels = k + 1, []
        while j < len(lines) and skippable(lines[j]):
            if LABEL_ONLY.match(lines[j]):
                labels.append(lines[j].split(":")[0])
            j += 1
        if len(labels) != 1 or labels[0] not in candidates or j == len(lines):
            continue
        source, skip, target = candidates[labels[0]]
        jump = BRANCH.match(lines[j])
        if not jump or jump.group(3) != target or branch.group(3) != skip:
            continue
        # The branch must belong to the proved conditional, not a later stub.
        before = k - 1
        while before >= 0 and not LABEL_ONLY.match(lines[before]):
            before -= 1
        if before < 0 or lines[before].split(":")[0] != source:
            continue
        after, following = j + 1, []
        while after < len(lines) and skippable(lines[after]):
            if LABEL_ONLY.match(lines[after]):
                following.append(lines[after].split(":")[0])
            after += 1
        if skip not in following:
            continue
        lines[k] = f"\tb{INVERT[branch.group(1)]} {target}"
        del lines[j]
        fused[source] = labels[0]
    stats["conditional over jump fused"] += len(fused)
    return fused


def retarget_jump_aliases(lines: list[str], fused: dict, candidates: dict) -> None:
    """A bypassed JMP's zero-code entry means its original destination. Move
    its label there so direct entry retains exactly the JMP's semantics.
    Targets cannot themselves be bypassed JMPs: a jump target is a leader.
    """
    destinations = {jump: candidates[jump][2] for jump in fused.values()}
    assert not destinations.keys() & set(destinations.values())
    aliases, body = {}, []
    for line in lines:
        name = line.split(":")[0] if LABEL_ONLY.match(line) else None
        if name in destinations:
            aliases.setdefault(destinations[name], []).append(line)
        else:
            body.append(line)
    assert sum(map(len, aliases.values())) == len(destinations)
    out = []
    for line in body:
        name = line.split(":")[0] if LABEL_ONLY.match(line) else None
        out.extend(aliases.pop(name, []))
        out.append(line)
    assert not aliases, aliases  # never silently discard an unresolved entry
    lines[:] = out


def cold_return(lab: str) -> list[str]:
    """The end of an outlined fall-through range: on to the jcc's target."""
    return [f"\tbra {lab}"]


def mismatch_stub(lab: str, far: bool = False) -> list[str]:
    return [f"{lab}:", "\tjmp " + ("rt_ret_far_mismatch" if far else "rt_ret_mismatch")]


def est_bytes(line: str) -> int:
    """Rough encoded size of one emitted line (labels 0): picks trampolines only."""
    if not line.startswith("\t"):
        return 0
    op, _, args = line.strip().partition(" ")
    n = 2 + 2 * args.count("#") + 2 * args.count("(") + 2 * args.count("G_")
    if op.endswith(".l") and "#" in args:
        n += 2
    if op.split(".")[0] in ("jsr", "jmp", "bra", "bsr") or op[0] == "b" and "." not in op:
        n = max(n, 4)
    return n


# Lowering counters gen.py audits (tests/audit.csv). audit_copies_apart: a guarded copy
# lowers guest instructions the exact code lowers too: its counts stay out of the totals,
# and a copy may hold no audited event its exact instruction lacks ("guarded copy audit
# excess").
LOWER_AUDITED = ("spill", "full-flag materialization", "PF store", "AF store", "dispatcher exit",
                 "stop_unknown site")


def copy_audit_excess(exact: dict, copies: dict) -> int:
    """Audited events in copies beyond their exact instruction's: `exact` maps
    (mod, off) and `copies` (mod, off, comp) to Counters of LOWER_AUDITED."""
    return sum(max(0, n - exact.get(k[:2], Counter())[c])
               for k, st in copies.items() for c, n in st.items())


def copy_label(mod: str, off: int) -> str:
    """The instruction in its BP component's guarded copy."""
    return f"{TAG[mod]}_{off:05X}_bp"


def cs_expr(cs: int, mod: str = "") -> str:
    """The run-time CS of link paragraph `cs` (a driver's: its load paragraph)."""
    return f"LOADSEG+{hx(cs + DRIVER_SEG.get(mod, 0))}"


def lin_expr(seg: str, off: int) -> str:
    """Linear address of seg:off (assemble-time)."""
    return f"(({seg})*16+{hx(off)})"


def byte_at(lin: str) -> str:
    """Guest byte at a linear address (reversed RAM: TOP - L)."""
    return f"(-{lin},a6)"


def word_at(lin: str) -> str:
    """Little-endian guest word at a linear address (native word at TOP - L - 1)."""
    return f"(-{lin}-1,a6)"


def stub_seg(o) -> str:
    return f"LOADSEG+{hx(o.stub >> 4)}"


def cs_slot(o) -> str:
    """An overlay's run-time CS: its stub's word 10h."""
    return word_at(lin_expr(stub_seg(o), 0x10))


def cell_label(o, k: int | None) -> str:
    """A stub cell: entry k (`CD 3F off 00` / `EA off seg`) or the header (k None)."""
    return f"{TAG[M.ROOT]}_{o.stub + (0 if k is None else 0x20 + 5 * k):05X}_cell"


EMS_RESTORE_CONTROL = ("call", "callf", "ret", "int", "int3", "into", "loop", "loope", "loopne", "hlt")


def ems_restore_problem(u, off: int) -> str | None:
    """An ems-ds.csv restore row is a POP DS whose straight-line run to its far
    exit (IRET, JMPF, RETF) or to the next DS load accesses nothing through DS,
    so the pages of the DS it loads are not needed before the handler returns
    (the runtime's rt_ems_restore, whose condition is that the POP runs inside the
    timer handler with the DS the handler interrupted; the exit's target is the
    row's reason). None, or what fails."""
    i = u.insns.get(off) if u else None
    if i is None or i.op != "pop" or getattr(i.operands[0], "name", None) != "ds":
        return f"is no POP DS: {i}"
    at = off
    while True:
        at += i.size
        i = u.insns.get(at)
        if i is None:
            return f"has no instruction at +{at:05X} before its exit"
        if i.op in ("movs", "cmps", "lods", "outs", "xlat") and (i.seg or "ds") == "ds" or any(
                isinstance(o, Mem) and o.seg == "ds" for o in i.operands):
            return f"accesses DS at +{at:05X} ({i}) before its exit"
        if i.op in ("iret", "jmpf", "retf") or i.op == "lds" or i.op in ("pop", "mov") and \
                getattr(i.operands[0], "name", None) == "ds":
            return None
        if i.op.startswith("j") or i.op in EMS_RESTORE_CONTROL:
            return f"transfers at +{at:05X} ({i}) before its exit"


class Program:
    ovls: list = []   # stub-managed overlays (the model's overlays); set in __init__
    hle: dict = {}   # (mod, first) -> ((mod, resume), service); set from hle.csv
    compute_resumes: dict = {}  # compute hook -> its resumes (returns, root loop heads); set in __init__
    compute_dropped: dict = {}  # compute hook -> the loop heads it takes out of the sync set
    compute_shared: dict = {}   # compute hook -> those of them code outside the row also reaches

    def __init__(self, units: dict[str, cfg.Unit] | None = None, components: bool = True,
                 diagnostic_hooks: dict[tuple[str, int], int] | None = None,
                 diagnostic_reps: dict[tuple[str, int], int] | None = None,
                 sync: dict[tuple[str, int], str] | None = None,
                 held: set[tuple[str, int]] | None = None):
        # Sync points (irq.Proof.sync_points; default: make gen's poll-points.csv)
        # and the sync instructions run under rt_irq_hold (irq.Proof.check_atomic;
        # default: make gen's irq-hold.csv with its poll points, none without them)
        self.held = (held_points() if sync is None else set()) if held is None else held
        self.sync = sync_points() if sync is None else sync
        self.diagnostic_hooks = diagnostic_hooks or {}
        self.diagnostic_reps = diagnostic_reps or {}
        self.units = units or cfg.build()
        self.align = {r["label"]: int(r["residue"]) for r in image.rows("align.csv")}
        self.outline = {r["label"] for r in image.rows("outline.csv")}
        self.seg_repeat = {r["label"] for r in image.rows("seg-repeat.csv")}
        # calls on a deferred interrupt-level path (irq-stops.csv): the call stops
        self.irq_stops = {(r["module"], int(r["offset"], 16)) for r in image.rows("irq-stops.csv")}
        # near indirect calls the handler follows to their traced targets (irq-hooks.csv,
        # irq.hooks): the generated call stops on any other target
        self.irq_hooks = {(r["module"], int(r["offset"], 16)) for r in image.rows("irq-hooks.csv")}
        for n in sorted(self.irq_hooks):
            i = self.node_insn(n) if n[0] in self.units else None
            if i is None or i.op != "call" or not i.operands or isinstance(i.operands[0], Rel):
                raise LowerError(f"irq-hooks.csv: {n[0]}+{n[1]:05X} is no near indirect call ({i})")
        self.outline_sites: dict[str, tuple] = {}  # outline_cold
        self.offsets: dict[str, list[int]] = {}   # sorted instruction offsets (outline_cold)
        self.run_last: dict[str, dict[int, int]] = {}  # each run's last offset by its first
        self.fixups: dict[str, list[int]] = {}    # sorted fixup offsets per module (ctx)
        self.indirect: dict[tuple[str, int], tuple[list, list]] = {}
        for r in image.rows("indirect.csv"):
            def parse(col):
                # "(isr)" marks the target before it as an interrupt handler the trace
                # entered there, not a target of the site
                ts = r[col].split()
                return list(dict.fromkeys(
                    (t.split("+")[0], int(t.split("+")[1], 16)) for k, t in enumerate(ts)
                    if t != "(isr)" and ts[k + 1:k + 2] != ["(isr)"]))
            self.indirect[(r["module"], int(r["offset"], 16))] = (parse("switch_targets"),
                                                                  parse("traced_targets"))
        # near returns by an indirect jump through a saved return IP (jump-returns.csv)
        self.jump_returns = {(r["module"], int(r["offset"], 16)) for r in image.rows("jump-returns.csv")}
        for mod, off in self.jump_returns:
            i = self.units[mod].insns.get(off) if mod in self.units else None
            if i is None or i.op != "jmp" or isinstance(i.operands[0], Rel):
                raise LowerError(f"jump-returns.csv: {mod}+{off:05X} is no indirect near jmp")
        # RETFs that are far jumps (far-jumps.csv)
        self.far_jumps = {(r["module"], int(r["offset"], 16)) for r in image.rows("far-jumps.csv")}
        for mod, off in self.far_jumps:
            i = self.units[mod].insns.get(off) if mod in self.units else None
            if i is None or i.op != "retf" or i.operands:
                raise LowerError(f"far-jumps.csv: {mod}+{off:05X} is no retf")
        # The video memory sites (vga-sites.csv): the VGA device lowering
        self.vga_sites = {(r["module"], int(r["offset"], 16)) for r in image.rows("vga-sites.csv")}
        # near calls that push a continuation the callee consumes (push-calls.csv)
        self.push_calls = {(r["module"], int(r["offset"], 16)) for r in image.rows("push-calls.csv")}
        for mod, off in self.push_calls:
            i = self.units[mod].insns.get(off) if mod in self.units else None
            if i is None or i.op != "call" or not isinstance(i.operands[0], Rel):
                raise LowerError(f"push-calls.csv: {mod}+{off:05X} is no direct near call")
        # POPs that discard the innermost call's return IP (frame-pops.csv)
        self.frame_pops = {(r["module"], int(r["offset"], 16)) for r in image.rows("frame-pops.csv")}
        for mod, off in self.frame_pops:
            i = self.units[mod].insns.get(off) if mod in self.units else None
            pop = i is not None and i.op == "pop" and getattr(i.operands[0], "name", None) in \
                ("ax", "bx", "cx", "dx", "si", "di", "bp")
            add = i is not None and i.op == "add" and getattr(i.operands[0], "name", None) == "sp" \
                and getattr(i.operands[1], "value", 0) >= 2
            if not (pop or add):
                raise LowerError(f"frame-pops.csv: {mod}+{off:05X} is no pop of a general register "
                                 "or add sp,imm (imm at least 2)")
        self.succ: dict[tuple[str, int], list] = {}
        self.fall: dict[tuple[str, int], tuple[str, int] | None] = {}
        self.ret_sites: set[tuple[str, int]] = set()
        self.calls: list[tuple[tuple[str, int], tuple[str, int], list]] = []  # node, site, targets
        self.seeds = {(n, off) for n, u in self.units.items() for off in u.seeds}
        self.entries: set = set(self.seeds)
        # run-time dispatch table rows: the static seeds (cfg.seeds)
        seeds = [(m, o, why) for m, o, why in cfg.seeds(image.load())
                 if m in self.units and o in self.units[m].insns]
        self.dispatch = {(m, o) for m, o, _ in seeds}
        # Rows a far transfer may enter: every seed but those that are only
        # targets of indirect near jmp/call sites (rt_dispatch_far stops at the rest)
        self.far_rows = {(m, o) for m, o, why in seeds if not self.near_only(why)}
        # PUSHF ... POPF pairs that only save and restore FLAGS (annotations/flags.csv):
        # the save reads what is live after the restore.
        self.saves = {}
        for r in image.rows("flags.csv"):
            mod, save, restore = r["module"], int(r["save"], 16), int(r["restore"], 16)
            u = self.units.get(mod)
            si, ri = (u.insns.get(save), u.insns.get(restore)) if u else (None, None)
            if si is None or si.op != "pushf" or ri is None or ri.op != "popf":
                raise LowerError(f"flags.csv: {mod}+{save:05X}..{restore:05X} is no PUSHF ... POPF")
            if (mod, save) in self.saves:
                raise LowerError(f"flags.csv: {mod}+{save:05X} has two rows (one restore a save)")
            self.saves[(mod, save)] = (mod, restore)
        # es-guard EMS: code whose DS accesses are guarded, and restores of the
        # interrupted DS (annotations/ems-ds.csv; lower.py ems_guard, putseg)
        self.ems_ds: dict[str, list[tuple[int, int]]] = {}
        self.ems_restores: set[tuple[str, int]] = set()
        for r in image.rows("ems-ds.csv"):
            if not EMS_GUARD:
                raise LowerError("ems-ds.csv: DS guards need the es-guard EMS option")
            first, last = int(r["first"], 16), int(r["last"], 16)
            if r["kind"] == "restore":
                if first != last:
                    raise LowerError(f"ems-ds.csv: {r['module']}+{first:05X} restore is one instruction")
                self.ems_restores.add((r["module"], first))
            elif r["kind"] == "guard":
                self.ems_ds.setdefault(r["module"], []).append((first, last))
            else:
                raise LowerError(f"ems-ds.csv: kind {r['kind']!r}")
        self.check_ems_restores()
        self.hle: dict[tuple[str, int], tuple[tuple[str, int], str]] = {}
        self.hle_args: dict[tuple[str, int], list[str]] = {}
        self.compute_rows: set[tuple[str, int]] = set()
        self.compute_end: dict[tuple[str, int], int] = {}   # range end past the return
        self.compute_start: dict[tuple[str, int], int] = {}   # range start below the entry
        self.compute_sync_head: set[tuple[str, int]] = set()   # entry kept as a sync point
        self.compute_endpoints: set[tuple[str, int]] = set()
        self.compute_exits: dict[tuple[str, int], tuple] = {}
        self.compute_entries: dict[tuple[str, int], tuple] = {}   # row -> re-entry hooks
        self.compute_ports: dict[tuple[str, int], tuple] = {}   # row -> declared ports
        self.entry_of: dict[tuple[str, int], tuple] = {}   # re-entry -> (row, d7 index)
        self.compute_callees: dict[tuple[str, int], tuple] = {}   # row -> callees computed in place
        self.compute_syncs: dict[tuple[str, int], set] = {}   # row -> sync accesses admitted
        for r in image.rows("hle.csv"):
            mod, first, last = r["module"], int(r["first"], 16), int(r["last"], 16)
            u = self.units[mod]
            resume = last + u.insns[last].size if last in u.insns else None
            if first not in u.insns or resume not in u.insns:
                raise LowerError(f"hle.csv: {mod}+{first:05X}..{last:05X} is no instruction range")
            self.hle[(mod, first)] = ((mod, resume), "rt_hle_" + r["service"])
            args = (r.get("args") or "").split()
            if len(args) > 2 or any(a not in GREG or a in MIRROR for a in args):
                raise LowerError(f"hle.csv: {mod}+{first:05X} args {args}: two plain word registers at most")
            self.hle_args[(mod, first)] = args
            if r.get('polls'):
                raise LowerError('hle.csv: polls are retired: rows are poll-free')
            kind = r.get('kind') or 'hook'
            continuation = r.get('resume') or ''
            if continuation not in {'', 'continue'}:
                raise LowerError('hle.csv: resume must be empty or continue')
            if continuation:
                if kind != 'compute':
                    raise LowerError('hle.csv: continuation needs a compute row')
                self.compute_endpoints.add((mod, first))
            if r.get('exits'):
                if not continuation:
                    raise LowerError('hle.csv: exits need continuation endpoints')
                try:
                    exits = tuple((mod, int(x, 16)) for x in r['exits'].split())
                except ValueError as error:
                    raise LowerError('hle.csv: invalid continuation exits') from error
                if any(o not in u.insns for _, o in exits):
                    raise LowerError('hle.csv: continuation exit is no instruction')
                self.compute_exits[(mod, first)] = exits
            if r.get('entries'):
                # The row resumes in its native at these instructions (after a
                # continuation exit's call returns); the hook passes 1 + k in d7.
                if not continuation:
                    raise LowerError('hle.csv: entries need continuation endpoints')
                try:
                    entries = tuple((mod, int(x, 16)) for x in r['entries'].split())
                except ValueError as error:
                    raise LowerError('hle.csv: invalid entries') from error
                if any(o not in u.insns for _, o in entries) or len(set(entries)) != len(entries) \
                        or (mod, first) in entries:
                    raise LowerError('hle.csv: entry is no distinct instruction')
                self.compute_entries[(mod, first)] = entries
                for k, e in enumerate(entries):
                    self.entry_of[e] = ((mod, first), 1 + k)
            if r.get('computes'):
                # the callees of continuation-exit calls that the native computes in
                # place: atomic to the interrupt like the row's body
                if not r.get('exits'):
                    raise LowerError('hle.csv: computes needs continuation exits')
                try:
                    callees = tuple((mod, int(x, 16)) for x in r['computes'].split())
                except ValueError as error:
                    raise LowerError('hle.csv: invalid computes') from error
                if any(o not in u.insns for _, o in callees):
                    raise LowerError('hle.csv: computed callee is no instruction')
                self.compute_callees[(mod, first)] = callees
            if r.get('syncs'):
                # the owner admits these instructions' sync accesses in the row: the
                # reference takes no interrupt inside it once re-recorded
                if kind != 'compute':
                    raise LowerError('hle.csv: syncs needs a compute row')
                try:
                    admitted = {(mod, int(x, 16)) for x in r['syncs'].split()}
                except ValueError as error:
                    raise LowerError('hle.csv: invalid syncs') from error
                if any(o not in u.insns for _, o in admitted):
                    raise LowerError('hle.csv: admitted sync access is no instruction')
                self.compute_syncs[(mod, first)] = admitted
            if kind not in {'hook', 'compute'}:
                raise LowerError(f'hle.csv: unknown kind {kind}')
            if r.get('ports'):
                # The ports the row's OUT DX,AL may write (compute.port_write)
                if kind != 'compute':
                    raise LowerError('hle.csv: ports need a compute row')
                try:
                    ports = tuple(int(x, 16) for x in r['ports'].split())
                except ValueError as error:
                    raise LowerError('hle.csv: invalid ports') from error
                if any(not 0 <= x <= 0xffff for x in ports) or len(set(ports)) != len(ports):
                    raise LowerError('hle.csv: invalid ports')
                self.compute_ports[(mod, first)] = ports
            if kind == 'compute':
                if args or not r.get('reason') or not r.get('oracle'):
                    raise LowerError('hle.csv: compute needs reason/oracle and no args')
                self.compute_rows.add((mod, first))
                if r.get('end'):    # the routine's code continues past the return
                    self.compute_end[(mod, first)] = int(r['end'], 16)
                if r.get('start'):  # its code begins below the entry
                    self.compute_start[(mod, first)] = int(r['start'], 16)
                if r.get('sync') == 'head':   # its loop head polls
                    self.compute_sync_head.add((mod, first))
                elif r.get('sync'):
                    raise LowerError(f"hle.csv: {mod}+{first:05X} sync must be empty or head")
            elif r.get('end') or r.get('start') or r.get('sync'):
                raise LowerError(f"hle.csv: {mod}+{first:05X} end, start and sync need kind compute")
        int0 = [r for r in image.rows("runtime.csv") if r["name"] == "ZeroDivision"]
        self.int0 = (int0[0]["module"], int(int0[0]["offset"], 16)) if int0 else None
        # Self-modified regions; only modules in scope are lowered
        # A region the image holds one form of is decoded code behind an entry
        # guard (guard_text, cfg.Unit.guards); the others are cell walks: the cached
        # walk where its forms are the cached ones (smc.FORMS), else the exact walk over the
        # region's cells (smc.cells, cell_text). A run-time operand region (kind
        # `operand`, and a guarded form's `ww`/`bb`) is read from guest RAM by the
        # instruction holding it (operand_insn).
        self.smc_guard = {k: v for k, v in image.guard_forms().items() if k[0] in image.SCOPE}
        walks = {k: v for k, v in image.walk_forms().items() if k[0] in image.SCOPE}
        self.smc_forms = {k: v for k, v in walks.items() if set(v) <= set(smc.FORMS)}
        self.smc_cells = {k: v for k, v in walks.items() if k not in self.smc_forms}
        # smc_form_switch: those regions are a switch over their whole-instruction forms
        # (smc_switch_text) instead of an exact walk
        self.smc_switch = {}
        if V("smc_form_switch"):
            self.smc_switch, self.smc_cells = self.smc_cells, {}
        for mod, off in self.vga_sites:
            u = self.units.get(mod)
            if u is None or (off not in u.insns and not any(
                    m == mod and lo <= off <= hi for m, lo, hi in list(self.smc_cells) + list(self.smc_guard))):
                raise LowerError(f"vga-sites.csv: {mod}+{off:05X} is no instruction or self-modified cell")
        self.smc_operands = {(r["module"], int(r["first"], 16), int(r["last"], 16))
                             for r in image.rows("self-modifying.csv")
                             if r["kind"] == "operand" and r["module"] in image.SCOPE}
        for (mod, lo, hi), fs in self.smc_guard.items():
            for f in fs:
                self.smc_operands |= {(mod, lo + p, lo + p + n - 1) for p, n in image.form_operands(f)}
        self.walk_preserves_flags = not self.smc_cells and all(
            smc.preserves_flags(forms) for forms in self.smc_forms.values())
        self.guard_nodes = {(m, lo) for m, lo, _ in self.smc_guard}
        self.cell_regions()
        # Jumps into the per-frame graphics call (none yet)
        self.driver_jumps: set[int] = set()
        # Far calls from the game into graphics drivers, `call far [mem]` sites
        # whose traced targets lie in VRAM_MODULES: the bracket counts them in
        # rt_vdrv_depth and the outermost return publishes (rt_vdrv_return)
        self.driver_calls = {(m, o) for (m, o), (sw, tr) in self.indirect.items()
                             if m in self.units and m not in VRAM_MODULES
                             and o in self.units[m].insns and self.units[m].insns[o].op == "callf"
                             and any(t[0] in VRAM_MODULES for t in sw + tr)}
        # ... and every other `call far [V]` through a pointer V (no base or index) that a
        # traced driver call reads: a game's driver table slots may be read by sites
        # no trace ran
        slots = {(m, v) for (m, o) in self.driver_calls
                 if (v := self.pointer_slot(self.units[m].insns[o])) is not None}
        # ... and through every slot the game's driver loader fills (driver-slots.csv),
        # which a trace may never read
        slots |= {(r["module"], ("ds", int(r["slot"], 16))) for r in image.rows("driver-slots.csv")}
        self.driver_calls |= {(m, o) for m, u in self.units.items() if m not in VRAM_MODULES
                              for o, i in u.insns.items()
                              if i.op == "callf" and (m, self.pointer_slot(i)) in slots}
        # ... and the game's own per-frame graphics calls (frame-calls.csv): a direct far call
        # into the routine that copies a finished frame to video memory
        for r in image.rows("frame-calls.csv"):
            m, o = r["module"], int(r["offset"], 16)
            i = self.units[m].insns.get(o) if m in self.units else None
            if i is None or i.op != "callf":
                raise LowerError(f"frame-calls.csv: {m}+{o:05X} is no far call")
            self.driver_calls.add((m, o))
        # VROOMM: overlays by their code range, the stub cells far transfers reach
        self.ovls = image.overlays() if M.ROOT in self.units else []
        self.ovl_of = {f"O{o.stub >> 4:04X}": o for o in self.ovls}
        self.ovl_id = {o.stub: k + 1 for k, o in enumerate(self.ovls)}
        self.stub_ovl = {o.stub: o for o in self.ovls}
        self.build_edges()
        # VROOMM: the return sites, in overlay code, of far calls (and `push cs; call
        # near`): a return the manager redirected to the stub's trap comes back there by
        # IRET, so they are far rows; their check compares the CS word too (far_calls)
        self.far_calls = {n for n, _, _ in self.calls if self.far_call(n)}
        self.trap_sites = {site for n, site, _ in self.calls
                           if n in self.far_calls and self.overlay(*n) is not None}
        self.dispatch |= self.trap_sites
        self.far_rows |= self.trap_sites
        self.guest_calls = self.read_guest_calls()
        # Poll points: where tests and the reference take a pending hardware
        # interrupt (production: at the CIA tick). The sync points and, so the
        # reference keeps the original's timing, the loop heads:
        # targets of backward branches in the same module (`loop`, sync builds only).
        loops = {s for n, ss in self.succ.items()
                 if self.node_insn(n).op not in ("call", "callf")
                 for s in ss if isinstance(s, tuple) and s not in (RET, UNKNOWN, SMC)
                 and s[0] == n[0] and s[1] <= n[1]}
        self.sync = {**dict.fromkeys(loops, "loop"), **self.sync}
        missing = [n for n in self.sync if n not in self.succ]
        if missing:
            raise LowerError(f"sync point is no reached instruction: {missing[:4]} (rerun make gen)")
        self.loops = loops
        self.loop_heads = set(self.sync)
        self.live_in: dict = {}
        self.live_out: dict = {}
        self.fused_jumps: dict = {}    # conditional label -> removed direct JMP
        self.ccr_only: dict = {}    # label -> live flags only the CCR holds there
        self.audit_exact: dict = {}  # audit_copies_apart: (mod, off) -> LOWER_AUDITED events in the exact code
        self.audit_copies: dict = {}  # (mod, off, comp) -> the same in a guarded copy
        self.ret_of: dict = {}
        self.returns()
        for n, site, targets in self.calls:   # `push cs; call near`: its callee returns far
            if n in self.far_calls and self.node_insn(n).op == "call":
                cache: dict = {}
                near = [r for t in targets if t not in (RET, UNKNOWN, SMC)
                        for r in self.reach(t, cache)[0] if self.node_insn(r).op != "retf"]
                if near:
                    raise LowerError(f"{n[0]}+{n[1]:05X}: push cs; call reaches a near ret at "
                                     f"{near[0][0]}+{near[0][1]:05X}")
        self.compute_bodies = {n: compute.validate(self, n, self.hle[n][0], self.compute_end.get(n),
                                                    n in self.compute_endpoints,
                                                    self.compute_exits.get(n, ()),
                                                    self.compute_entries.get(n, ()),
                                                    bool(self.compute_ports.get(n)),
                                                    self.compute_start.get(n))
                               for n in self.compute_rows}
        for n, row in self.compute_bodies.items():
            if bool(row.outs) != bool(self.compute_ports.get(n)):
                raise LowerError(f'hle.csv: {n[0]}+{n[1]:05X} declares ports its root does not write')
        # Nothing observes a row's intermediate state, so the loop heads in
        # its body leave the sync set (the references are recorded without
        # them). Every root return or endpoint is a resume; a native may
        # also continue at a root loop head. A row with several dispatches on d7.
        # A row declared `sync` head keeps its entry, a loop head, in the sync set;
        # its poll runs before the hook, and in the sync image the native resumes
        # there at each iteration. A callee's loop head that code outside the row
        # also reaches (a call or jump from a node outside the body) leaves the sync
        # set too: the reference tracer counts every visit, the row's own included,
        # which the native skips, so a kept head could not be replayed (host
        # lockstep). Those outside callers lose their poll there; compute_shared
        # names the heads (compute.callee_shared). compute_dropped: the heads each
        # row takes out of the sync set.
        self.compute_resumes: dict[tuple[str, int], list] = {}
        self.compute_dropped: dict[tuple[str, int], frozenset] = {}
        self.compute_shared: dict[tuple[str, int], frozenset] = {}
        self.compute_callee_nodes = {n: set().union(*(self.callee_body(c) for c in cs))
                                     for n, cs in self.compute_callees.items()}
        preds = compute.predecessors(self)
        for n, row in self.compute_bodies.items():
            if n in self.compute_sync_head and n not in row.loops:
                raise LowerError(f"hle.csv: {n[0]}+{n[1]:05X} sync head: the entry is no root loop head")
            shared = compute.callee_shared(self, n, row.body, preds)
            dropped = set()
            for h in (row.body | self.compute_callee_nodes.get(n, set())) & loops:
                if self.sync.get(h) == "loop" and not (h == n and n in self.compute_sync_head):
                    del self.sync[h]
                    dropped.add(h)
            self.compute_dropped[n] = frozenset(dropped)
            self.compute_shared[n] = frozenset(dropped & shared)
            for a in self.compute_syncs.get(n, set()) & row.body:
                if self.sync.get(a) == "access":
                    del self.sync[a]    # hle.csv syncs: no delivery inside the row
            if len(row.returns) + len(row.loops) > 1 or n in self.compute_entries:
                self.compute_resumes[n] = [*row.returns, *row.loops]
        self.loop_heads = set(self.sync)
        self.liveness()
        self.seg_w: dict = {}
        self.seg_recheck: dict = {}
        if EMS_WRITE_BITS:
            self.seg_liveness()
        elif image.rows("ems-deferred.csv"):
            raise LowerError("ems-deferred.csv without the ems_write_bits variant (ems=\"loads\")")
        self.leaders = self.find_leaders()
        for mod, off in self.diagnostic_hooks:
            if mod not in self.units or off not in self.units[mod].insns:
                raise ValueError(f"diagnostic hook is not an instruction: {(mod, off)}")
        # A diagnostic stop/input inside a block needs the exact guest state,
        # so lowering may not fuse across it. Production leaders are unchanged.
        self.leaders.update(self.diagnostic_hooks)
        # An HLE hook clobbers the CCR and branches: both ends are leaders.
        for n, (resume, _) in self.hle.items():
            self.leaders |= {n, resume}
        self.hle_resumes = {resume for resume, _ in self.hle.values()}
        for resumes in self.compute_resumes.values():
            self.leaders |= set(resumes)
            self.hle_resumes |= set(resumes)
        self.leaders |= set(self.entry_of)
        self.components(components)

    # -- graph ----------------------------------------------------------------
    def overlay(self, mod: str, off: int):
        """The VROOMM overlay holding mod+off, or None (root, drivers)."""
        if mod != M.ROOT:
            return None
        r = self.units[mod].range_at(off)
        return self.ovl_of.get(r.name) if r is not None else None

    def stub_cell(self, mod: str, off: int):
        """(CS, IP, label) of the stub cell at mod+off (an entry or the header), else None."""
        if mod != M.ROOT or not self.ovls or not M.STUBS[0] <= off < M.STUBS[1]:
            return None
        o = self.stub_ovl[max(k for k in self.stub_ovl if k <= off)]
        k, rem = divmod(off - o.stub - 0x20, 5)
        if off == o.stub:
            return stub_seg(o), 0, cell_label(o, None)
        if rem or not 0 <= k < len(o.entries):
            raise LowerError(f"{mod}+{off:05X}: no stub cell")
        return stub_seg(o), off - o.stub, cell_label(o, k)

    def cs_of(self, mod: str, off: int) -> tuple[str, str]:
        """(CS expression, dynamic CS slot or "") of the instruction at mod+off."""
        o = self.overlay(mod, off)
        if o is not None:
            return stub_seg(o), cs_slot(o)
        u = self.units[mod]
        return cs_expr(u.cs[off] if off in u.cs else u.segment(off), mod), ""

    def near_only(self, why: str) -> bool:
        kind, _, site = why.partition(" ")
        if kind not in ("switch", "traced"):
            return False
        mod, _, off = site.partition("+")
        i = self.units[mod].insns.get(int(off, 16)) if mod in self.units else None
        return bool(i) and i.op in ("jmp", "call")

    def read_guest_calls(self) -> dict[str, list[tuple[str, int]]]:
        """guest-calls.csv: name, module, offset (a direct call site), reason. Each row
        is an entry `gc_NAME` a port's code calls (jsr) with the generated-code ABI
        live: it runs the call at the site as the site runs it (its pushes, the callee,
        the return check) and returns (rts) with the guest registers the callee left. A
        return to another IP (CS:IP) stops by name. Per module: [(name, offset)]."""
        out: dict[str, list[tuple[str, int]]] = {}
        names = set()
        for r in image.rows("guest-calls.csv"):
            name, m, where = r["name"], r["module"], f"guest-calls.csv: {r['module']}+{r['offset']}"
            if not r["reason"].strip():
                raise LowerError(f"{where}: no reason")
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name) or name in names:
                raise LowerError(f"{where}: name {name!r} is not a unique identifier")
            names.add(name)
            o = int(r["offset"], 16)
            i = self.units[m].insns.get(o) if m in self.units else None
            if i is None:
                raise LowerError(f"{where}: not a translated instruction")
            t = i.operands[0] if i.operands else None
            if not (i.op == "call" and isinstance(t, Rel) or i.op == "callf" and isinstance(t, Far)):
                raise LowerError(f"{where}: {i.op} is not a direct call")
            if (m, o) in self.push_calls:
                raise LowerError(f"{where}: a call that pushes a continuation (push-calls.csv) never returns")
            if self.overlay(m, o) is not None:
                raise LowerError(f"{where}: a call in overlay code (a dynamic CS)")
            if EMS_GUARD:
                raise LowerError(f"{where}: guest calls under ems=\"es-guard\" (an entry from "
                                 "outside guarded code)")
            out.setdefault(m, []).append((name, o))
        return out

    def guest_call_text(self, mod: str, stats: Counter) -> list[str]:
        """The entries of guest-calls.csv rows in `mod` (read_guest_calls)."""
        u = self.units[mod]
        lines = []
        for name, off in sorted(self.guest_calls.get(mod, ()), key=lambda x: x[1]):
            i = u.insns[off]
            c = self.ctx(mod, off, Counter())
            ret = i.next_ip
            lab = f"gc_{name}"
            lines += [f"{lab}:\t; guest call (guest-calls.csv): the call at {mod}+{off:05X} as it runs there"]
            far = i.op == "callf" or c.far_return
            if far:     # CS, then IP: the site's `push cs` (or the far call's own push)
                lines += ["\taddq.w #2,d4", f"\tmove.w #{c.cs},-1(a2,d4.w)"]
            lines += ["\taddq.w #2,d4", f"\tmove.w #{hx(ret)},-1(a2,d4.w)"]
            if i.op == "callf":
                t = i.operands[0]
                seg = f"LOADSEG+{hx(t.seg)}" if i.size - 2 in c.reloc else hx(t.seg)
                target = c.far((seg, t.off))
                what = f"{seg}:{t.off:04X}"
            else:
                target = c.near(i.operands[0].target)
                what = f"{i.operands[0].target:04X}"
            if not target:
                raise LowerError(f"guest-calls.csv: {mod}+{off:05X}: callee {what} unresolved")
            if c.driver_call:   # as op_callf: the outermost return publishes the frame
                lines += ["\taddq.w #1,rt_vdrv_depth", f"\tjsr {target}", "\tjsr rt_vdrv_return"]
            else:
                lines.append(f"\tjsr {target}")
            if far:
                lines += [f"\tcmp.l #(({c.cs})<<16)|{hx(ret)},d7", f"\tbne.s {lab}_x", "\trts",
                          f"{lab}_x:", "\tmove.l d7,d6", "\tswap d6"]
            else:
                lines += [f"\tcmp.w #{hx(ret)},d7", f"\tbne.s {lab}_x", "\trts",
                          f"{lab}_x:", f"\tmove.l #{c.cs},d6"]
            lines.append("\tjmp rt_ret_mismatch")   # a stop, never a redirect
            stats["guest call entry"] += 1
        return lines

    def far_call(self, n) -> bool:
        """A call that pushes CS:IP: callf, or a near call right after `push cs`
        (Borland's call of a far routine in the same segment)."""
        i = self.node_insn(n)
        if i.op == "callf":
            return True
        p = self.node_insn((n[0], n[1] - 1))
        return i.op == "call" and p is not None and p.op == "push" and \
            getattr(p.operands[0], "name", "") == "cs" and self.fall.get((n[0], n[1] - 1)) == n

    def node_insn(self, n):
        return self.units[n[0]].insns.get(n[1])

    def near_node(self, mod: str, off: int, ip: int):
        u = self.units[mod]
        return (mod, u.off_of(u.cs[off], ip))

    @staticmethod
    def pointer_slot(i):
        """The (segment, offset) of a `call far [V]` operand with no base or index."""
        m = i.operands[0] if i.operands else None
        if isinstance(m, Mem) and m.base is None and m.index is None:
            return m.seg, m.disp
        return None

    def build_edges(self) -> None:
        for mod, u in self.units.items():
            for off, i in u.insns.items():
                n = (mod, off)
                nxt = off + i.size + (2 if off in u.manager_calls else 0)
                fall = (mod, nxt) if i.op not in TERMINAL else None
                s: list = []
                op = i.op
                t = i.operands[0] if i.operands else None
                if n in self.far_jumps:
                    s = [UNKNOWN]   # a far jump through the far rows
                elif op in ("ret", "retf") or n in self.jump_returns:
                    s = [RET]
                elif op in ("iret", "hlt"):
                    s = []
                elif isinstance(t, Rel) and n in self.push_calls:
                    s = [self.near_node(mod, off, t.target)]   # push IP; jmp: no return site
                    fall = None
                elif isinstance(t, Rel):
                    s = [self.near_node(mod, off, t.target)]
                    if op == "call":
                        self.ret_sites.add((mod, nxt))
                        self.entries.add(s[0])
                elif op in ("jmpf", "callf"):
                    if isinstance(t, Far) and off in u.far_targets:
                        s = [u.far_targets[off]]
                        self.entries.add(s[0])
                    elif isinstance(t, Far):
                        s = []  # out-of-scope overlay: stops
                    else:
                        s = self.indirect_succ(mod, off, far=True)
                    if op == "callf":
                        self.ret_sites.add((mod, nxt))
                elif op in ("jmp", "call"):
                    s = self.indirect_succ(mod, off, far=False)
                    if op == "call":
                        self.ret_sites.add((mod, nxt))
                if op in ("call", "callf") and n not in self.push_calls:
                    # a call into a cell walk targets SMC
                    self.calls.append((n, (mod, nxt), [x if x in (RET, UNKNOWN, SMC)
                                                       or self.node_insn(x) else SMC for x in s]))
                if fall and op != "call" and op != "callf":
                    s = s + [fall]
                if (op in ("div", "idiv") or op == "aam" and i.operands[0].value == 0) \
                        and self.int0:
                    s = s + [self.int0]
                self.succ[n] = [x if x in (RET, UNKNOWN, SMC) or self.node_insn(x) else SMC
                                for x in s]
                self.fall[n] = fall if fall and self.node_insn(fall) else None

    def indirect_succ(self, mod: str, off: int, far: bool) -> list:
        sw, tr = self.indirect.get((mod, off), ([], []))
        self.entries.update(sw + tr)
        return list(sw) if sw else [UNKNOWN] + ([SMC] if not far and self.near_walks(mod, off) else [])

    def callee_body(self, entry) -> set:
        """hle.csv computes: a callee computed in place, its flow from the entry to
        its returns; it may make no call, interrupt, far jump or fault, nor leave
        resolved flow (the native stands for all of it)."""
        seen, stack = {entry}, [entry]
        while stack:
            n = stack.pop()
            if self.is_ret(n):
                continue
            i = self.node_insn(n)
            if i.op in ("call", "callf", "int", "into", "jmpf", "iret", "hlt", "div", "idiv", "aam"):
                raise LowerError(f"hle.csv computes {entry[0]}+{entry[1]:05X}: {i.op} at "
                                 f"{n[0]}+{n[1]:05X}")
            for x in self.succ[n]:
                if x in (UNKNOWN, SMC) or (x != RET and x not in self.succ):
                    raise LowerError(f"hle.csv computes {entry[0]}+{entry[1]:05X}: unresolved "
                                     f"flow at {n[0]}+{n[1]:05X}")
                if x != RET and x not in seen:
                    seen.add(x)
                    stack.append(x)
        return seen

    def reach(self, t, cache: dict) -> tuple[set, set]:
        """rets reachable from entry t without entering a call (a call continues at
        its return site), and the dispatch keys (dispatch_key) of the unresolved
        transfers that leave the walk."""
        if t in cache:
            return cache[t]
        seen, stack, rets, escapes = {t}, [t], set(), set()
        call_site = self.call_site
        while stack:
            n = stack.pop()
            if self.is_ret(n):
                rets.add(n)
                continue
            # a call continues at its return site; the divide-error edge is an
            # interrupt (the INT 00h handler returns with IRET), not flow
            nexts = [call_site[n]] if n in call_site else self.succ[n]
            for x in nexts:
                if x == self.int0 and self.node_insn(n).op in ("div", "idiv", "aam"):
                    continue
                if x == UNKNOWN:
                    escapes.add(self.dispatch_key(n))
                elif x not in (RET, SMC) and x not in seen and x in self.succ:
                    seen.add(x)
                    stack.append(x)
        cache[t] = (rets, escapes)
        return cache[t]

    def is_ret(self, n) -> bool:
        """A return: RET, RETF or a near return by jump (jump-returns.csv)."""
        return (self.node_insn(n).op in ("ret", "retf") and n not in self.far_jumps) \
            or n in self.jump_returns

    def dispatch_key(self, n) -> int | None:
        """The rows an unresolved transfer at n may reach through the runtime
        table: a near one looks up its own CS (the link CS), a far one any far
        row (None)."""
        return None if self.node_insn(n).op in ("jmpf", "callf") or n in self.far_jumps \
            else self.units[n[0]].cs[n[1]]

    def returns(self) -> None:
        """ret node -> the return sites it can continue at."""
        self.call_site = {c: site for c, site, _ in self.calls}
        cache: dict = {}
        ret_of: dict = {}
        # Return sites of calls that may run dispatch-table entries, by the
        # entries' link CS (None: the far rows); an entry that leaves through the
        # table passes its sites on to the entries it may reach
        seeds = [e for e in self.dispatch if e in self.succ]
        by_cs: dict = {}
        for e in seeds:
            by_cs.setdefault(self.units[e[0]].cs[e[1]], []).append(e)
        far = [e for e in seeds if e in self.far_rows]

        def rows(keys):
            out = far if None in keys else []
            return out + [e for k in keys if k is not None for e in by_cs.get(k, ())]

        sites_of = {e: set() for e in seeds}
        for c, site, targets in self.calls:
            for t in targets:
                if t == SMC:
                    continue
                keys = {self.dispatch_key(c)} if t == UNKNOWN else self.reach(t, cache)[1]
                if t != UNKNOWN:
                    for r in self.reach(t, cache)[0]:
                        ret_of.setdefault(r, set()).add(site)
                for e in rows(keys):
                    sites_of[e].add(site)
        changed = True
        while changed:
            changed = False
            for e in seeds:
                for e2 in rows(self.reach(e, cache)[1]):
                    if not sites_of[e] <= sites_of[e2]:
                        sites_of[e2] |= sites_of[e]
                        changed = True
        for e in seeds:
            for r in self.reach(e, cache)[0]:
                ret_of.setdefault(r, set()).update(sites_of[e])
        every = frozenset(self.ret_sites)
        # A ret after a frame pop returns from a caller further out, to a site
        # no call analysis names: every return site (frame-pops.csv)
        for n in self.frame_pops:
            for r in self.reach(n, cache)[0]:
                ret_of.setdefault(r, set()).update(every)
        self.ret_fallback = 0
        for n in self.succ:
            if self.is_ret(n):
                sites = ret_of.get(n)
                if not sites:
                    self.ret_fallback += 1
                self.ret_of[n] = tuple(sites) if sites else tuple(every)

    def taken_live(self, n) -> set | None:
        """Live-in of a conditional jump's target; None for other nodes."""
        if self.node_insn(n).op != "jcc":
            return None
        t = self.succ[n][0]
        return set(ALL) if t in (RET, UNKNOWN, SMC) else set(self.live_in[t])

    def ret_live_of(self, n) -> set:
        out = set()
        for r in self.ret_of[n]:
            out |= self.live_in.get(r, ALL)
        return out

    def walk_calls(self) -> None:
        """Direct near calls into a cell walk (smc_cells): call node -> region. Such
        a call enters the walk's call copy (cells_text), whose RET goes back to one
        of these calls (another site stops at its return check), so its cells need
        only the flags any cell reads and those live at these calls' return sites;
        every other entry runs the copy with every flag live."""
        self.walk_call: dict = {}
        self.walk_call_entries: set = set()
        self.walk_reads: dict = {}
        for n, site, targets in self.calls:
            i = self.node_insn(n)
            if i.op != "call" or not isinstance(i.operands[0], Rel) or SMC not in targets:
                continue
            u = self.units[n[0]]
            t = u.off_of(u.cs[n[1]], i.operands[0].target)
            r = next(((m, lo, hi) for m, lo, hi in self.smc_cells if m == n[0] and lo <= t <= hi), None)
            if r and t in u.smc_entries:
                self.walk_call[n] = r
                self.walk_call_entries.add((n[0], t))
        for r in set(self.walk_call.values()):
            reads = set()
            for form in self.smc_cells[r]:
                reads |= transfer(decode(image.form_bytes(form, self.units[r[0]].module.data), 0),
                                  set(), program=True)
            self.walk_reads[r] = reads

    def walk_exit_live(self, r) -> set:
        out = set(self.walk_reads[r])
        for c, rr in self.walk_call.items():
            if rr == r:
                out |= self.live_in[self.call_site[c]]
        return out

    def liveness(self) -> None:
        self.walk_calls()
        nodes = sorted(self.succ, key=lambda n: (n[0], -n[1]))
        for n in nodes:
            self.live_in[n] = set()
        # Overlay stub cells are rows too: they continue at their overlay's entry, and
        # through the trap at that entry or a redirected return site with the flags the
        # trap pushed (the manager's handler only moves its FLAGS word and IRET restores
        # it; the frame's copy is dead stack): their continuations' flags
        entries = [e for e in self.dispatch if e in self.live_in] + \
            [(M.ROOT, o.code + e) for o in self.ovls for e in o.entries if (M.ROOT, o.code + e) in self.live_in]
        changed = True
        while changed:
            changed = False
            unknown = set()
            for e in entries:
                unknown |= self.live_in[e]
            self.unknown_live = unknown
            for n in nodes:
                out = set()
                for s in self.succ[n]:
                    if s == RET:
                        out |= self.ret_live_of(n)
                    elif s == UNKNOWN:
                        out |= unknown
                    elif s == SMC and n in self.walk_call:
                        # a direct call into a cell walk runs its call walk
                        # (cells_text): the flags its cells read and those
                        # live at its direct calls' return sites
                        out |= self.walk_exit_live(self.walk_call[n])
                    elif s == SMC:
                        # A matched walk that defines/reads no flags passes its
                        # caller's requirements through unchanged. The return
                        # check stops if it does not return to that call site.
                        out |= (self.live_in.get(self.call_site[n], ALL)
                                if n in self.call_site and self.walk_preserves_flags else ALL)
                    else:
                        out |= self.live_in[s]
                i = self.node_insn(n)
                new = transfer(i, out, program=True)
                if n in self.guard_nodes:   # any listed form may run here (guard_text)
                    new = set(ALL)
                if n in self.saves:
                    new = (new - ALL) | out | self.live_out.get(self.saves[n], set())
                if n in self.hle:   # the hook may skip to the resume instruction
                    new |= self.live_in[self.hle[n][0]]
                # A re-entry keeps its own liveness: the native defines every
                # flag live at a resume it reaches from there (a re-entry is a
                # call's return site; the union would flow into the callee).
                for r in self.compute_resumes.get(n, ()):
                    new |= self.live_in[r]
                self.live_out[n] = out
                if new != self.live_in[n]:
                    self.live_in[n] = new
                    changed = True

    def seg_liveness(self) -> None:
        """ems_write_bits: the segment registers (SEGBIT) a store may go through before
        their next load, after each instruction (seg_w). Backward over the program: a
        store through a register (sem.lift's store ops) makes it live, a load of it (a
        put) ends it. A return continues at its return sites, an unknown transfer at
        every entry, a cell walk or a guarded form with every register live. IRET ends
        it: it returns into the runtime, which restores the bits with the interrupted
        values. Nothing in a compute row's body ends it: a native keeps the outer
        registers across the loads it stands for. The lowering passes each load's bit
        to the runtime (lower.py putseg, rt_ems_ds_w/_r).

        A load in annotations/ems-deferred.csv takes its bit without its routine's
        returns (the pass without the RET edges): what runs after a return is the
        caller's, and the union of every caller's would set it for all (a `mov ds,dx;
        ret` loading the segment its caller passed, some callers storing through
        another DS after it). Each return site such a load reaches before its next
        load re-checks the register there when a store may follow before a return,
        and passes it on to the next return's sites when the register is live only
        through them (seg_recheck: lower.py ems_recheck). Only the rows: deferring
        every load puts the compare on every return site."""
        every = 7
        effect = {}
        for n in self.succ:
            i = self.node_insn(n)
            try:
                ops = sem.lift(i)
            except Exception:               # nothing known: every store, no load
                effect[n] = (every, 0)
                continue
            got, stores, puts = {}, 0, 0
            for o in ops:
                if o.op == "get" and o.args[0] in SEGBIT:
                    got[o.dst] = SEGBIT[o.args[0]]
                elif o.op == "get" and o.args[0] == "cs":
                    got[o.dst] = 0          # translated code, never the frame
                elif o.op == "store":
                    stores |= got.get(o.args[0], every)
                elif o.op == "put" and o.args[0] in SEGBIT:
                    puts |= SEGBIT[o.args[0]]
            effect[n] = (stores, puts)
        body = set()
        for row in self.compute_bodies.values():
            body |= row.body
        entries = [e for e in self.dispatch if e in self.succ] + \
            [(M.ROOT, o.code + e) for o in self.ovls for e in o.entries if (M.ROOT, o.code + e) in self.succ]
        nodes = sorted(self.succ, key=lambda n: (n[0], -n[1]))

        def solve(rets: bool) -> tuple[dict, dict]:
            live_in, seg_w = dict.fromkeys(nodes, 0), {}
            changed = True
            while changed:
                changed = False
                unknown = 0
                for e in entries:
                    unknown |= live_in[e]
                for n in nodes:
                    out = 0
                    for s in self.succ[n]:
                        if s == RET:
                            if rets:
                                for r in self.ret_of[n]:
                                    out |= live_in.get(r, every)
                        elif s == UNKNOWN:
                            out |= unknown
                        elif s == SMC:
                            out = every
                        else:
                            out |= live_in[s]
                    if n in self.hle:
                        out |= live_in[self.hle[n][0]]
                    for r in self.compute_resumes.get(n, ()):
                        out |= live_in[r]
                    stores, puts = effect[n]
                    new = stores | (out if n in body else out & ~puts)
                    if n in self.guard_nodes:
                        new = every
                    seg_w[n] = out | stores
                    if new != live_in[n]:
                        live_in[n] = new
                        changed = True
            return live_in, seg_w

        deferred = {(r["module"], int(r["offset"], 16)) for r in image.rows("ems-deferred.csv")}
        for n in deferred:
            if n not in self.succ or not effect[n][1]:
                raise LowerError(f"ems-deferred.csv: {n[0]}+{n[1]:05X} is no segment load")
        live_full, full = solve(True)
        live_local, local = solve(False)
        self.seg_w = dict(full)
        for n in deferred:
            self.seg_w[n] = local[n]
        # forward from each load whose bit the returns alone set: the return
        # sites it reaches, before its next load, where the register is live
        for b in SEGBIT.values():
            todo = [n for n in deferred if effect[n][1] & b and n not in body
                    and full[n] & b and not local[n] & b]
            seen = set()
            while todo:
                n = todo.pop()
                nxt = [*self.compute_resumes.get(n, ())]
                if n in self.hle:
                    nxt.append(self.hle[n][0])
                for s in self.succ[n]:
                    if s == RET:
                        for r in self.ret_of[n]:
                            # a store before the next return: re-checked there; live
                            # only through further returns: on to their sites
                            if r not in self.succ or live_local[r] & b:
                                self.seg_recheck[r] = self.seg_recheck.get(r, 0) | b
                            elif live_full[r] & b:
                                nxt.append(r)
                    elif s == UNKNOWN:
                        nxt += entries
                    elif s != SMC:
                        nxt.append(s)
                for x in nxt:
                    # a load of the register ends it (its own stores are in the pass)
                    if x not in seen and x in self.succ:
                        seen.add(x)
                        if not (effect[x][1] & b and x not in body):
                            todo.append(x)

    def components(self, enabled: bool) -> None:
        """The BP-stable components chosen by profile (annotations/bp-regions.csv)
        get a guarded copy; their entries and the instructions after a call or
        software interrupt in them become leaders (a guard clobbers the CCR)."""
        chosen = {(r["module"], int(r["writer"], 16))
                  for r in (image.rows("bp-regions.csv") if enabled else ())}
        for n in chosen - region.writers(self) if chosen else ():
            raise LowerError(f"bp-regions.csv: {n[0]}+{n[1]:05X} is no BP write")
        self.comps = []
        for ws, starts, nodes in region.components(self, chosen):
            rng = region.bp_range([self.node_insn(n) for n in nodes])
            if rng is None:
                raise LowerError(f"bp-regions.csv: {sorted(ws)} has no direct access")
            self.comps.append((ws, starts, nodes, rng))
        self.guard_at = {w: k for k, c in enumerate(self.comps) for w in c[0]}
        for ws, starts, nodes, _ in self.comps:
            self.leaders |= starts
            self.leaders |= {self.fall[n] for n in nodes if self.node_insn(n).op in region.REGUARD
                             and self.fall.get(n) in nodes}
            self.leaders |= copy_exits(self, nodes)

    def find_leaders(self) -> set:
        jump_preds = Counter()
        fall_preds = Counter()
        for n, ss in self.succ.items():
            for s in ss:
                if s in (RET, UNKNOWN, SMC):
                    continue
                if s == self.fall[n]:
                    fall_preds[s] += 1
                else:
                    jump_preds[s] += 1
        leaders = set(self.ret_sites) | self.entries
        for (mod, off), (sw, tr) in self.indirect.items():
            leaders.update(sw)
            leaders.update(tr)
        for n in self.succ:
            if jump_preds[n] or not fall_preds[n] or retried(self.node_insn(n)):
                leaders.add(n)
        return leaders | self.loop_heads | self.guard_nodes

    # -- generation -------------------------------------------------------------
    def cell_regions(self) -> None:
        """Cell caches: per region its segment, first IP and covered bytes; the
        lowest segment whose 64 KiB window (the byte past it too) reaches none."""
        self.cells = []     # (walk label, segment, first IP, span)
        for mod, lo, hi in sorted(self.smc_forms):
            u = self.units.get(mod)
            if not u or u.segment(lo) != u.segment(hi):
                continue
            first, last = u.ip_of(lo), u.ip_of(hi)
            if first + smc.span(first, last) > 0x10000:
                raise LowerError(f"{mod}+{lo:05X}: cell cache past its segment")
            self.cells.append((walk_label(mod, lo), u.segment(lo), first, smc.span(first, last)))
        lins = [((LOADSEG + seg) * 16 + first, (LOADSEG + seg) * 16 + first + n - 1)
                for _, seg, first, n in self.cells]
        self.smc_bounds = (min(a for a, _ in lins), max(b for _, b in lins)) if lins else (1, 0)
        if lins and self.smc_bounds[0] > 0x10000:
            raise LowerError("cell cache: a segment check from below is not lowered")
        self.smc_limit = (self.smc_bounds[1] >> 4) + 1 if lins else 0

    def code_regions(self, cs: int) -> tuple:
        """Cell caches a CS-segment store in segment `cs` may reach: (offset to
        region offset, span, walk label), region offset = offset + the first."""
        out = []
        for lab, seg, first, n in self.cells:
            delta = (cs - seg) * 16 - first
            if delta < n and delta + 0x10000 >= 0:
                out.append((delta, n, lab))
        return tuple(out)

    def smc_text(self) -> tuple[list[str], list[str]]:
        """Code (smc_expose, the runtime's bounds and segment limit) and cache data."""
        lo, hi = self.smc_bounds
        code = smc.expose([lab for lab, *_ in self.cells]) + [
            "\tcnop\t0,4", f"smc_lo:\tdc.l\t{hx(lo)}", f"smc_hi:\tdc.l\t{hx(hi)}",
            f"smc_seg_limit:\tdc.w\t{hx(self.smc_limit)}"]
        data = []
        for (mod, lo_, hi_) in sorted(self.smc_forms):
            u = self.units.get(mod)
            if u and any(lab == walk_label(mod, lo_) for lab, *_ in self.cells):
                data += smc.tables(walk_label(mod, lo_), u.ip_of(lo_), u.ip_of(hi_))
        for (mod, lo_, hi_) in sorted(self.smc_cells):
            data += smc.cells_data(walk_label(mod, lo_))
        if len(self.cells) == 1:
            # A compute native's walk calls and code-store bookkeeping (native-compute
            # "Code writes and the cell walk"), by surface name, not guest address.
            lab = self.cells[0][0]
            data += [f"{a}\tequ\t{lab}{x}" for a, x in WALK_ALIASES]
        return code, data

    def region(self, mod: str, off: int) -> tuple[int, int] | None:
        """The cell-walk region holding mod+off."""
        return next(((lo, hi) for m, lo, hi in list(self.smc_forms) + list(self.smc_cells)
                     if m == mod and lo <= off <= hi), None)

    def dispatch_rows(self) -> list[tuple[str, int, int, int, str]]:
        """Run-time dispatch table: (CS, IP, overlay id, far, label), sorted by
        CS:IP. Root, drivers and stub cells: their CS, id 0. Overlay code (dynamic CS):
        its stub's segment and the overlay's id (1 + its index in file order); the
        runtime finds the overlay whose stub word 10h holds the CS asked for
        (the runtime's rt_lookup). Rows: the cfg seeds, every stub cell, and in
        overlays the return sites of far calls (a return redirected through the stub's
        trap comes back there by IRET)."""
        out = []
        for mod, off in self.dispatch:
            u = self.units.get(mod)
            if not u or off not in u.insns:
                continue
            o = self.overlay(mod, off)
            seg = (o.stub >> 4) if o is not None else u.cs[off] + DRIVER_SEG.get(mod, 0)
            out.append((seg, u.ip_of(off), self.ovl_id[o.stub] if o is not None else 0,
                        int((mod, off) in self.far_rows), label(mod, off)))
        out += self.alias_rows()
        for o in self.ovls:
            out.append((o.stub >> 4, 0, 0, 1, cell_label(o, None)))
            out += [(o.stub >> 4, 0x20 + 5 * k, 0, 1, cell_label(o, k)) for k in range(len(o.entries))]
        return [(f"LOADSEG+{hx(seg)}", ip, oid, far, lab) for seg, ip, oid, far, lab in sorted(out)]

    def alias_rows(self) -> list[tuple[int, int, int, int, str]]:
        """A far entry listed in annotations/far-aliases.csv: one the program reaches through
        another segment than the one its code is translated under (a far pointer naming it
        by an earlier segment base) gets a second dispatch row to the same code. Allowed
        only where that code cannot tell the CS apart: its instructions up to the first
        retf, iret or direct far jmp read no CS (no CS override or operand), push no
        return address and take no near transfer."""
        out = []
        for r in image.rows("far-aliases.csv"):
            mod, off, cs = r["module"], int(r["offset"], 16), int(r["cs"], 16)
            u = self.units.get(mod)
            if u is None:
                continue
            if off not in u.insns or self.overlay(mod, off) is not None:
                raise LowerError(f"far-aliases.csv: {mod}+{off:05X} is no root or driver instruction")
            ip = u.module.to_link(off) - cs * 16
            if not 0 <= ip <= 0xFFFF or cs == u.cs[off]:
                raise LowerError(f"far-aliases.csv: {mod}+{off:05X} is not in segment {cs:04X} "
                                 f"or is its own ({u.cs[off]:04X})")
            at = off
            while True:
                i = u.insns.get(at)
                if i is None:
                    raise LowerError(f"far-aliases.csv: {mod}+{off:05X} runs into no instruction")
                if i.seg == "cs" or any(getattr(o, "name", None) == "cs" or getattr(o, "seg", None) == "cs"
                                        for o in i.operands):
                    raise LowerError(f"far-aliases.csv: {mod}+{at:05X} reads CS")
                if i.op in ("retf", "iret") or (i.op == "jmpf" and not any(isinstance(o, Mem) for o in i.operands)):
                    break
                if i.op in ("call", "callf", "int", "into", "ret", "jmp", "jmpf", "jcc", "loop", "loope",
                            "loopne", "jcxz", "hlt") or i.op.startswith("push") and "cs" in str(i):
                    raise LowerError(f"far-aliases.csv: {mod}+{at:05X}: {i} under another CS")
                at += i.size
            out.append((cs + DRIVER_SEG.get(mod, 0), ip, 0, 1, label(mod, off)))
        return out

    def program_text(self, files: list[str]) -> str:
        """Assembly root of the Amiga/host link: equates, runtime imports, the module
        files and the dispatch table."""
        lines = ["\txref\t" + r for r in RUNTIME]
        if self.diagnostic_hooks:
            lines.append("\txref\trt_replay_point")
        if self.diagnostic_reps:
            lines.append("\txref\trt_replay_rep")
        lines += ["\txref\t" + s for s in sorted({s for _, s in self.hle.values()})]
        lines += ["\txdef\tdispatch_table", "\txdef\tdispatch_count", "\txdef\tload_segment", "\txdef\tpointer_guest",
                  "\txdef\toverlay_count", "\txdef\toverlay_stubs", "\txdef\tsmc_expose", "\txdef\tsmc_lo",
                  "\txdef\tsmc_hi", "\txdef\tsmc_seg_limit"]
        if len(self.cells) == 1:
            lines += ["\txdef\t" + a for a, _ in WALK_ALIASES]
        lines += [f"\txdef\tgc_{n}" for rows in self.guest_calls.values() for n, _ in sorted(rows)]
        lines += ["\tsection\t.text,code"]
        lines += [f'\tinclude\t"{f}"' for f in files]
        code, data = self.smc_text()
        lines += code
        rows = self.dispatch_rows()
        lines += ["\tcnop\t0,4", "load_segment:\tdc.l\tLOADSEG",
                  f"overlay_count:\tdc.l\t{len(self.ovls)}\t; VROOMM overlays, id 1 first",
                  "overlay_stubs:" + "".join(f"\n\tdc.w\t{stub_seg(o)}" for o in self.ovls),
                  "\tcnop\t0,4",
                  "pointer_guest:\tdc.w\t" + ",".join(hx(o) for o in pointer_guest()),
                  "\tcnop\t0,4", "dispatch_count:", f"\tdc.l\t{len(rows)}", "dispatch_table:"]
        lines += [f"\tdc.w\t{cs},{hx(ip)},{oid},{far}\n\tdc.l\t{lab}"
                  for cs, ip, oid, far, lab in rows]
        lines += ["\tsection\t.bss,bss"] + data
        return "\n".join(lines) + "\n"

    def near_walks(self, mod: str, off: int) -> set[tuple[int, int]]:
        """Walks reachable by a near indirect transfer. An incomplete target census
        cannot exclude a modified region in the same CS; a proved table, or an
        irq-hooks.csv site (its listed targets are all it runs), can."""
        u = self.units[mod]
        sw, tr = self.indirect.get((mod, off), ([], []))
        if sw or (mod, off) in self.irq_hooks:
            return {r for m, o in sw + tr if m == mod and (r := self.region(m, o))}
        return {(lo, hi) for m, lo, hi in list(self.smc_forms) + list(self.smc_cells)
                if m == mod and u.segment(lo) == u.segment(hi) == u.cs[off]}

    def operand_insn(self, mod: str, off: int):
        """The instruction at mod+off; one with a run-time operand region
        (self-modifying.csv kind `operand`, or a guarded form's `ww`/`bb`) reads it from
        its code bytes in guest RAM (rt_operands)."""
        i = self.units[mod].insns[off]
        spans = [(lo, hi) for m, lo, hi in self.smc_operands
                 if m == mod and hi >= off and lo < off + i.size]
        if spans and V("smc_operand_cs_load"):
            return self.operand_cs_load(mod, off, i, spans)
        return self.rt_operands(mod, off, i, spans) if spans else i

    def operand_cs_load(self, mod: str, off: int, i, spans):
        """smc_operand_cs_load: a run-time immediate of a mov, read as `mov r, cs:[the
        immediate's offset]` (same size and flags)."""
        for lo, hi in spans:
            w = hi - lo + 1
            if i.op != "mov" or len(i.operands) != 2 or not hasattr(i.operands[1], "value") \
                    or lo != off + i.size - w or w * 8 != i.operands[0].width:
                raise LowerError(f"{mod}+{off:05X}: run-time operand {mod}+{lo:05X} is not "
                                 f"the immediate of a mov ({i})")
            u = self.units[mod]
            return dataclasses.replace(i, operands=(i.operands[0], Mem(
                i.operands[0].width, "cs", None, None, u.ip_of(off) + i.size - w, True)))
        return i

    def rt_operands(self, mod: str, off: int, i, spans):
        """`i` at mod+off with each run-time byte span replaced: its immediate
        (decode.RtImm: the instruction's last bytes) or the displacement of a direct
        memory operand (Mem.disp_at). Each span is proved by re-decoding the instruction
        with other bytes there: only that operand may change, and it takes them."""
        u = self.units[mod]
        cs_e, slot = self.cs_of(mod, off)
        if slot:
            raise LowerError(f"{mod}+{off:05X}: a run-time operand in overlay code")
        ops = list(i.operands)
        for lo, hi in spans:
            n, pos = hi - lo + 1, lo - off
            if pos < 0 or pos + n > i.size or n not in (1, 2):
                raise LowerError(f"{mod}+{off:05X}: run-time operand {mod}+{lo:05X} is not "
                                 f"inside {i}")
            probe = bytearray(i.raw)
            probe[pos:pos + n] = (0xA5, 0x5A)[:n]
            j = decode(bytes(probe), i.ip)
            changed = [k for k, (a, b) in enumerate(zip(i.operands, j.operands)) if a != b]
            want = 0x5AA5 if n == 2 else 0xA5
            lin = lin_expr(cs_e, u.ip_of(off) + pos)
            at = word_at(lin) if n == 2 else byte_at(lin)
            if (j.op, j.size, j.width) != (i.op, i.size, i.width) or len(changed) != 1:
                raise LowerError(f"{mod}+{off:05X}: run-time operand {mod}+{lo:05X} of {i} "
                                 f"is no single operand")
            k = changed[0]
            o = j.operands[k]
            if isinstance(o, Imm) and pos + n == i.size:
                sx = n == 1 and i.width == 16
                if o.value & 0xFFFF != (want if not sx else 0xFFA5):
                    raise LowerError(f"{mod}+{off:05X}: run-time immediate {mod}+{lo:05X} of {i}")
                ops[k] = RtImm(o.width, at, n, sx)
            elif isinstance(o, Mem) and n == 2 and o.disp == want and not (o.base or o.index):
                ops[k] = dataclasses.replace(ops[k], disp_at=at)
            else:
                raise LowerError(f"{mod}+{off:05X}: run-time operand {mod}+{lo:05X} of {i} "
                                 f"is neither its immediate nor a direct displacement")
        return dataclasses.replace(i, operands=tuple(ops))

    def ems_guarded(self, mod: str, off: int) -> bool:
        return any(lo <= off <= hi for lo, hi in self.ems_ds.get(mod, ()))

    def ems_whole(self, mod: str) -> bool:
        """A guard range covers every instruction of the module (a driver): its
        near and indirect near transfers stay in its own CS, so inside."""
        u = self.units[mod]
        return any(lo <= min(u.insns) and max(u.insns) <= hi for lo, hi in self.ems_ds.get(mod, ()))

    def check_ems_restores(self) -> None:
        """ems-ds.csv restore rows (ems_restore_problem), outside guarded code."""
        for mod, off in sorted(self.ems_restores):
            problem = ems_restore_problem(self.units.get(mod), off)
            if problem is None and self.ems_guarded(mod, off):
                problem = "lies in guarded code"
            if problem:
                raise LowerError(f"ems-ds.csv: {mod}+{off:05X} restore {problem}")

    def ems_ctx(self, mod: str, off: int, i, cs: int) -> dict:
        """ems-ds.csv: listed code guards its DS accesses and checks DS at every
        transfer that may leave it (lower.py EMS_EXITS, ems_exit). A near RET in
        listed code returns inside it, so no near call from outside enters it and
        no direct near transfer leaves it; an indirect near transfer is refused
        but in a range that covers its whole module. Jumps in are safe: the pages
        of a DS at the frame are live outside, or guarded."""
        u = self.units[mod]
        guarded = self.ems_guarded(mod, off)
        if i.operands and isinstance(i.operands[0], Rel):
            inside = self.ems_guarded(mod, u.off_of(cs, i.operands[0].target))
            if guarded and not inside or i.op == "call" and inside and not guarded:
                raise LowerError(f"ems-ds.csv: {mod}+{off:05X} {i} "
                                 f"{'leaves' if guarded else 'enters'} the guarded code")
        if guarded and i.op in ("jmp", "call") and not isinstance(i.operands[0], Rel) \
                and not self.ems_whole(mod):
            raise LowerError(f"ems-ds.csv: {mod}+{off:05X} indirect {i} in guarded code")
        far_inside = False
        if guarded and i.op in ("callf", "jmpf") and isinstance(i.operands[0], Far) \
                and i.operands[0].seg == cs:
            far_inside = self.ems_guarded(mod, u.off_of(cs, i.operands[0].off))
        exit_after = guarded and any(hi == off for lo, hi in self.ems_ds[mod])
        return dict(ems_ds=guarded, ems_far_inside=far_inside, ems_exit_after=exit_after,
                    ems_restore=(mod, off) in self.ems_restores)

    def ctx(self, mod: str, off: int, stats: Counter, insn=None) -> Ctx:
        u = self.units[mod]
        i = insn or u.insns[off]
        cs = u.cs[off] if off in u.cs else u.segment(off)
        ems = self.ems_ctx(mod, off, i, cs) if EMS_GUARD else {}

        def near(ip):
            t = u.off_of(cs, ip)
            if t in u.insns:
                return label(mod, t)
            if t in u.smc_entries:
                return smc_call_label(mod, t) if (mod, off) in self.walk_call else smc_label(mod, t)
            return None

        site = u.far_targets.get(off)

        def far(key):
            if (mod, off) in self.irq_stops:
                return stop_label(mod, off)
            if key in far_map:
                return far_map[key]
            if off in u.stub_calls:     # through the overlay's stub cell
                stub, k = u.stub_calls[off]
                return cell_label(self.stub_ovl[stub], k)
            if site:
                return label(*site) if self.node_insn(site) else smc_label(*site)
            return stop_label(mod, off)

        far_map = {}
        near_t, far_t, smc_t = (), (), set()
        sw, tr = self.indirect.get((mod, off), ([], []))
        if i.op in ("jmp", "call") and not isinstance(i.operands[0], Rel):
            ts = [o for m, o in dict.fromkeys(sw + tr) if m == mod and not self.region(m, o)]
            # a target translated at another link CS (the same bytes reached through a
            # different CS) is no label for this site: the dispatcher looks it up, and
            # with no row for this CS it stops
            other = [o for o in ts if (u.cs[o] if o in u.cs else u.segment(o)) != cs]
            stats["near target in another CS"] += len(other)
            near_t = tuple(u.ip_of(o) for o in ts if o not in other)
            smc_t = self.near_walks(mod, off)
        if i.op in ("jmpf", "callf") and not isinstance(i.operands[0], Far):
            keys = []
            for m, o in sw + tr:
                cell = self.stub_cell(m, o)
                if cell is not None:
                    k = cell[:2]
                    far_map[k] = cell[2]
                    keys.append(k)
                    continue
                if m not in self.units or o not in self.units[m].insns:
                    continue
                if self.overlay(m, o) is not None:
                    continue    # dynamic CS: the runtime's table (rt_dispatch_far)
                k = (cs_expr(self.units[m].cs[o], m), self.units[m].ip_of(o))
                far_map[k] = label(m, o)
                keys.append(k)
            far_t = tuple(keys)
        if mod not in self.fixups:
            self.fixups[mod] = sorted(u.module.fixups)
        fx = self.fixups[mod]
        k = bisect.bisect_left(fx, off)
        rel = frozenset(f - off for f in fx[k:k + i.size] if f < off + i.size)
        cs_e, slot = self.cs_of(mod, off)
        return Ctx(cs=cs_e, cs_slot=slot, label=label(mod, off), reloc=rel, near=near, far=far,
                   near_targets=near_t, complete=bool(sw) or (mod, off) in self.irq_hooks,
                   far_targets=far_t,
                   smc_targets=tuple(sorted((u.ip_of(lo), u.ip_of(hi), walk_label(mod, lo))
                                            for lo, hi in smc_t)),
                   code_regions=() if slot else self.code_regions(cs), seg_limit=self.smc_limit,
                   seg_repeat=label(mod, off) in self.seg_repeat,
                   program=True, vram=mod in VRAM_MODULES, ems=bool(EMS), **ems, ega=(mod, off) in self.vga_sites,
                   far_return=i.op == "call" and (mod, off) in self.far_calls,
                   jump_return=(mod, off) in self.jump_returns,
                   push_call=(mod, off) in self.push_calls,
                   frame_pop=(mod, off) in self.frame_pops,
                   ems_w=self.seg_w.get((mod, off), 7),
                   ems_recheck=self.seg_recheck.get((mod, off), 0),
                   far_jump=(mod, off) in self.far_jumps,
                   driver_call=(mod == M.ROOT and off in self.driver_jumps) or (mod, off) in self.driver_calls,
                   ret_mismatch=RM,
                   far_ret_mismatch=RMF,
                   rep_hook=((self.diagnostic_reps[(mod, off)], label(mod, off))
                             if (mod, off) in self.diagnostic_reps else None))

    def runs(self, mod: str) -> list[list[int]]:
        u = self.units[mod]
        out, cur = [], []
        for off in sorted(u.insns):
            if cur and (self.fall.get((mod, cur[-1])) != (mod, off)):
                out.append(cur)
                cur = []
            cur.append(off)
        if cur:
            out.append(cur)
        return out

    def copy_ctx(self, mod: str, off: int, stats: Counter, comp: int) -> Ctx:
        """A guarded copy's instruction: targets in the component stay in
        the copy, [bp+d] is direct, a divide error re-executes in the exact code."""
        c = self.ctx(mod, off, stats)
        u, nodes, near = self.units[mod], self.comps[comp][2], c.near
        cs = u.cs[off]

        def near_copy(ip):
            t = u.off_of(cs, ip)
            return copy_label(mod, t) if (mod, t) in nodes else near(ip)

        c.near, c.label, c.retry, c.bp_direct = near_copy, copy_label(mod, off), label(mod, off), True
        return c

    def copy_runs(self, mod: str, comp: int) -> list[list[int]]:
        out, cur = [], []
        for o in sorted(o for _, o in self.comps[comp][2]):
            if cur and self.fall.get((mod, cur[-1])) != (mod, o):
                out.append(cur)
                cur = []
            cur.append(o)
        return out + [cur]

    def compute_resume(self, resume, tag, stubs):
        """Native state may change BP: re-prove a copy's range at its continuation."""
        for _, _, nodes, rng in self.comps:
            if resume in nodes:
                # A cold stub can be far from either copy. Use full-range
                # transfers; never inherit the native entry's BP guard.
                stubs += [tag + ':'] + region.guard(rng, label(*resume), '.l')
                stubs += [f'\tjmp {copy_label(*resume)}']
                return tag
        return label(*resume)

    def run_text(self, mod: str, run: list[int], stats: Counter, stubs: list[str],
                 comp: int | None = None, next_start: int | None = None) -> tuple[list[str], bool]:
        """One run (exact, or in component `comp`'s copy): its lines and whether it
        ends without falling through. Poll stubs and out-of-line code go to `stubs`."""
        u = self.units[mod]
        insns = [self.operand_insn(mod, o) for o in run]
        lives = [self.live_out[(mod, o)] for o in run]
        taken = [self.taken_live((mod, o)) for o in run]
        leaders = {k for k, o in enumerate(run) if (mod, o) in self.leaders}
        ctx = ((lambda k: self.ctx(mod, run[k], stats)) if comp is None
               else (lambda k: self.copy_ctx(mod, run[k], stats, comp)))
        fences = {k + 1 for k, o in enumerate(run)
                  if (comp is None and (mod, o) in self.guard_at)
                  or (comp is not None and u.insns[o].op in region.REGUARD)}
        fences |= {k for k, o in enumerate(run) if (mod, o) in self.guard_nodes}
        try:
            lws = plan(insns, lives, leaders, ctx, program=True, fences=fences, taken=taken)
        except LowerError as e:
            raise LowerError(f"{mod}+{run[0]:05X} run: {e}") from None
        lab = label if comp is None else copy_label
        lines: list[str] = []
        starts: list[int] = []      # each instruction's first line

        def visit(o):   # a poll point
            assert (mod, o) in self.leaders, (mod, o)
            always = self.sync.get((mod, o)) == "if"
            lines.extend(poll(lab(mod, o), always))
            cs_e, slot = self.cs_of(mod, o)
            stub = poll_stub(lab(mod, o), u.ip_of(o), cs_e, always, (mod, o) in self.loops, slot)
            if comp is not None:    # a handler may change BP: on in the exact code
                stub[-1 if always else -2] = f"\tbra {label(mod, o)}_np"
            stubs.extend(stub)
            stats["interrupt poll"] += 1

        at = len(stubs)             # this run's stubs start here
        for o, lw in zip(run, lws):
            n = u.insns[o]
            starts.append(len(lines))
            lines.append(f"{lab(mod, o)}:\t; {u.cs[o]:04X}:{n.ip:04X} {n}")
            if (mod, o) in self.diagnostic_hooks:
                point = self.diagnostic_hooks[(mod, o)]
                assert 0 <= point < 32768
                # Diagnostic build only. The hook preserves registers/CCR;
                # the original poll and every production guard remain below.
                lines += [f"\tpea {point}.w", "\tjsr rt_replay_point"]
                if comp is not None and (mod, o) in self.loop_heads:
                    # As in poll_stub: an IRQ handler may change BP, so a
                    # delivered diagnostic IRQ must leave the guarded copy.
                    lines += ["\ttst.l (sp)+", f"\tbne {label(mod, o)}_np"]
                else:
                    lines.append("\tlea 4(sp),sp")
            # A row's entry kept in the sync set polls before
            # its hook, so the native's resume there polls again (sync builds only)
            polled = (mod, o) in self.loop_heads and (mod, o) in self.compute_sync_head
            if polled:
                visit(o)
            row, index = self.entry_of.get((mod, o), ((mod, o), 0))
            resumes = self.compute_resumes.get(row) if (mod, o) in self.hle or index else None
            if resumes:
                _, service = self.hle[row]
                if row in self.compute_entries:
                    lines.append(f"\tmoveq #{index},d7")
                lines += compute.hook(service, f"{lab(mod, o)}_cx", *self.cs_of(mod, o))
                targets = [self.compute_resume(x, f"{lab(mod, o)}_cr{k}", stubs)
                           for k, x in enumerate(resumes)]
                stubs += compute.resume_dispatch(f"{lab(mod, o)}_cx", targets, hx(u.ip_of(o)))
                stats["HLE hook"] += 1
            elif (mod, o) in self.hle:
                resume, service = self.hle[(mod, o)]
                if (mod, o) in self.compute_rows:
                    target = self.compute_resume(resume, f"{lab(mod, o)}_cr", stubs)
                    lines += compute.hook(service, target, *self.cs_of(mod, o))
                else:
                    lines += [f"\tmove.w {GREG[a]},{d}" for a, d in zip(self.hle_args[(mod, o)], ("d7", "d6"))]
                    lines += [f"\tjsr {service}", f"\tbne {label(*resume)}"]
                stats["HLE hook"] += 1
            if ((mod, o) in self.hle or (mod, o) in self.hle_resumes or (mod, o) in self.entry_of) \
                    and lw.ccr_only:
                raise LowerError(f"{mod}+{o:05X}: HLE hook where the CCR holds live flags")
            if (mod, o) in self.loop_heads and not polled:
                visit(o)
            if (mod, o) in self.guard_nodes:   # after a poll point's test: every form polls
                # (a reference may take IRQ0 there in any of its forms), and the stub's return to `_np` re-reads the form.
                if comp is not None or lw.ccr_only:
                    raise LowerError(f"{mod}+{o:05X}: a guarded region in a copy or with live "
                                     "flags in the CCR")
                hot, cold = self.guard_text(mod, o, stats)
                lines += hot
                stubs += cold
            if (mod, o) in self.held:   # the CIA tick waits across it (st/sf keep the CCR)
                from .irq import hold_span
                k = hold_span(lw.out)
                if k is None:
                    raise LowerError(f"{mod}+{o:05X}: held sync access with no hold span")
                lines += ["\tst rt_irq_hold", *lw.out[:k], "\tsf rt_irq_hold", *lw.out[k:]]
                stats["held sync access"] += 1
            else:
                lines.extend(lw.out)
            stubs += lw.cold
            if lw.ccr_only:
                self.ccr_only[lab(mod, o)] = set(lw.ccr_only)
            if port.variant("audit_copies_apart"):
                audited = Counter({c: lw.stats[c] for c in LOWER_AUDITED if lw.stats[c]})
                if comp is None:
                    self.audit_exact[(mod, o)] = audited
                    stats.update(lw.stats)
                else:
                    self.audit_copies[(mod, o, comp)] = audited
                    stats.update(lw.stats - audited)
            else:
                stats.update(lw.stats)
            f = self.fall.get((mod, o))
            if comp is None and (mod, o) in self.guard_at:
                k = self.guard_at[(mod, o)]
                lines.append(f"{label(*f)}_bpg:")
                lines += region.entry(self.comps[k][3], copy_label(*f), label(*f), SIZED)
                stats["region guard"] += 1
            elif comp is not None and n.op in region.REGUARD and f in self.comps[comp][2]:
                lines.append(f"{label(*f)}_bpr:")   # guest code ran: BP may have changed
                lines += region.guard(self.comps[comp][3], label(*f), SIZED)
                stats["region guard"] += 1
        opened = False
        if comp is None:
            lines, opened = self.outline_cold(mod, run, starts, lines, stubs, at, stats)
        # fall-through out of the run into something not decoded here (or, from a
        # copy, into the exact code)
        last = run[-1]
        i = u.insns[last]
        closed = i.op in TERMINAL and not opened
        if not closed and not opened:
            nxt = last + i.size + (2 if last in u.manager_calls else 0)
            if nxt not in u.insns:
                lines.append(f"\tbra {smc_label(mod, nxt) if nxt in u.smc_entries else stop_label(mod, last)}")
                closed = True
            elif comp is not None or nxt != next_start:
                # a copy, or the next run is a two-form cell inside this one
                lines.append(f"\tbra{SIZED} {label(mod, nxt)}")
                closed = True
        return lines, closed

    def outline_cold(self, mod: str, run: list[int], starts: list[int], lines: list[str],
                     stubs: list[str], at: int, stats: Counter) -> tuple[list[str], bool]:
        """A jcc listed in annotations/outline.csv (the port's outline tool: the
        meter takes it more often than not) whose target follows its fall-through
        range F, in the run or (F ending in a transfer) as the next run's first
        instruction, branches, inverted, to F. F moves out of line, first among
        the run's stubs (after the next closing transfer), and goes on to the
        target (cold_return) unless it ends in a transfer. Every instruction keeps
        its lowering: both edges see the same registers and CCR. Each eligible
        site goes to outline_sites (gen.py writes them for the tool), with the
        instruction whose run's end receives F. Returns the lines and whether
        they now fall into the next run."""
        u = self.units[mod]
        pos = {o: k for k, o in enumerate(run)}
        if mod not in self.offsets:
            self.offsets[mod] = sorted(u.insns)
        offs = self.offsets[mod]
        nxt = bisect.bisect_right(offs, run[-1])
        place = {}
        if u.insns[run[-1]].op in TERMINAL and nxt < len(offs):
            pos[offs[nxt]] = len(run)   # the next run starts at the target
            if mod not in self.run_last:
                self.run_last[mod] = {r[0]: r[-1] for r in self.runs(mod)}
            lasts = self.run_last[mod]
            place[len(run)] = label(mod, lasts[offs[nxt]])
        starts = starts + [len(lines)]
        cuts, end = [], 0
        for k, o in enumerate(run):
            if u.insns[o].op != "jcc":
                continue
            t = self.succ[(mod, o)][0]
            j = pos.get(t[1]) if t in self.succ and t[0] == mod else None
            m = BCC.match(lines[starts[k + 1] - 1])
            if j is None or j <= k + 1 or not m or m.group(3) != label(*t) \
                    or any((mod, x) in self.guard_at for x in run[k:j]):
                continue
            on = label(mod, o) in self.outline and k >= end
            self.outline_sites[label(mod, o)] = (label(mod, run[k + 1]), label(mod, run[j - 1]),
                                                 label(*t), u.insns[run[j - 1]].op in TERMINAL,
                                                 place.get(j, label(mod, run[-1])), on)
            if on:
                cuts.append((k, j, m.group(1)))
                end = j
        if not cuts:
            return lines, False
        out, last, chunks = [], 0, []
        for k, j, cc in cuts:
            b = starts[k + 1]
            out += lines[last:b - 1] + [f"\tb{INVERT[cc]} {label(mod, run[k + 1])}"]
            chunks += lines[b:starts[j]]
            if u.insns[run[j - 1]].op not in TERMINAL:
                chunks += cold_return(label(*self.succ[(mod, run[k])][0]))
            last = starts[j]
        stubs[at:at] = chunks
        stats["cold side outlined"] += len(cuts)
        return out + lines[last:], end == len(run)

    def guard_text(self, mod: str, lo: int, stats: Counter) -> tuple[list[str], list[str]]:
        """The entry guard of a self-modified region the image holds one form
        of (cfg.Unit.guards; flow enters it only at `lo`, a leader with every flag in the
        state block). Its fixed bytes in guest RAM are compared with the image's form,
        which then runs as the decoded code after the guard; out of line, with each
        other listed form: a whole instruction is lowered there (its run-time operands
        from guest RAM; every flag stored) and continues at its successor, a template
        (`@OFFSET+LEN`) runs the template's own code (the same code at another address,
        cfg.check_templates). No form matches: stop. (hot lines, cold lines)"""
        u = self.units[mod]
        hi, forms = u.guards[lo]
        cs_e, slot = self.cs_of(mod, lo)
        if slot:
            raise LowerError(f"{mod}+{lo:05X}: self-modified region in overlay code")
        ip = u.ip_of(lo)
        lab = f"{label(mod, lo)}_g"
        region = u.module.data[lo:hi + 1]

        def fixed(form):
            code = image.form_bytes(form, u.module.data)
            hole = {p + d for p, n in image.form_operands(form) for d in range(n)}
            return code, [p for p in range(len(code)) if p not in hole]

        def compare(form, miss):
            code, fx = fixed(form)
            out, k = [], 0
            while k < len(fx):
                p = fx[k]
                if k + 1 < len(fx) and fx[k + 1] == p + 1:
                    out += [f"\tcmp.w #{hx(code[p + 1] << 8 | code[p])},{word_at(lin_expr(cs_e, ip + p))}",
                            f"\tbne {miss}"]
                    k += 2
                else:
                    out += [f"\tcmp.b #{hx(code[p])},{byte_at(lin_expr(cs_e, ip + p))}", f"\tbne {miss}"]
                    k += 1
            return out

        def image_form(form):
            code, fx = fixed(form)
            return len(code) == len(region) and all(region[p] == code[p] for p in fx)

        held = [f for f in forms if image_form(f)]
        if len(held) != 1:
            raise LowerError(f"{mod}+{lo:05X}: the image holds {len(held)} of its forms")
        others = [f for f in forms if f not in held]
        hot = [f"\t; self-modified region {mod}+{lo:05X}..{hi:05X} (D16): one of its {len(forms)} forms"]
        hot += compare(held[0], f"{lab}1")
        cold = []
        for k, form in enumerate(others, 1):
            nxt = f"{lab}{k + 1}"
            cold.append(f"{lab}{k}:\t; form {form}")
            cold += compare(form, nxt if k < len(others) else f"{lab}x")
            if form.startswith("@"):
                t = int(form[1:].split("+")[0], 16)
                cold.append(f"\tbra {label(mod, t)}")
                stats["self-modified template"] += 1
                continue
            code, _ = fixed(form)
            i = decode(code, ip)
            spans = [(lo + p, lo + p + n - 1) for p, n in image.form_operands(form)]
            if spans:
                i = self.rt_operands(mod, lo, dataclasses.replace(i, raw=code), spans)
            ctx = dataclasses.replace(self.ctx(mod, lo, stats, insn=i), label=f"{lab}{k}f",
                                      ega=any(m == mod and lo <= o <= hi for m, o in self.vga_sites))
            lw, = plan([i], [set(ALL)], {0}, lambda _: ctx, program=True)
            cold += lw.out + lw.cold
            stats.update(lw.stats)
            if i.op not in TERMINAL:
                t = (mod, lo + i.size)
                if t[1] not in u.insns:
                    raise LowerError(f"{mod}+{lo:05X}: form {form} falls into no instruction")
                cold.append(f"\tbra {label(*t)}")
        cold += [f"{lab}x:", f"\tmove.l #{hx(ip)},d7", f"\tmove.l #{cs_e},d6", "\tjmp rt_stop_unknown"]
        stats["self-modified guard"] += 1
        return hot, cold

    def smc_switch_text(self, mod: str, off: int, lo: int, hi: int, stats: Counter) -> list[str]:
        """smc_form_switch: a self-modified region whose listed forms are whole
        instructions: compare the region's bytes in guest RAM with each form and run that
        form's lowering (a leader: flags from the state block; every flag live after
        it); no form matches: stop."""
        if off != lo:
            raise LowerError(f"{mod}+{off:05X}: entry inside self-modified region {mod}+{lo:05X}")
        u = self.units[mod]
        cs_e, slot = self.cs_of(mod, lo)
        if slot:
            raise LowerError(f"{mod}+{lo:05X}: self-modified region in overlay code")
        lab = smc_label(mod, lo)
        out = [f"{lab}:\t; self-modified code (D16): one of its listed forms"]
        cold = []
        for k, form in enumerate(self.smc_switch[(mod, lo, hi)]):
            code = bytes.fromhex(form)
            i = decode(code, u.ip_of(lo))
            if i.size != hi - lo + 1:
                raise LowerError(f"{mod}+{lo:05X}: form {form} does not fill its region")
            nxt = f"{lab}_f{k + 1}"
            for p, b in enumerate(code):
                out += [f"\tcmp.b #{hx(b)},{byte_at(lin_expr(cs_e, u.ip_of(lo) + p))}", f"\tbne {nxt}"]
            lw, = plan([i], [set(ALL)], {0}, lambda _: self.ctx(mod, lo, stats, insn=i), program=True)
            out += [f"{lab}_{form}:\t; {i}"] + lw.out
            if i.op not in TERMINAL:
                t = (mod, u.off_of(u.segment(lo), i.next_ip))
                if t[1] not in u.insns:
                    raise LowerError(f"{mod}+{lo:05X}: form {form} falls into no instruction")
                out.append(f"\tbra {label(*t)}")
            cold += lw.cold
            stats.update(lw.stats)
            out.append(f"{nxt}:")
        out += [f"\tmove.l #{hx(u.ip_of(lo))},d7", f"\tmove.l #{cs_e},d6", "\tjmp rt_stop_unknown"]
        stats["self-modified switch"] += 1
        return out + cold

    def cells_text(self, mod: str, lo: int, hi: int, forms: list[str], stats: Counter) -> list[str]:
        """The exact walk over a region's listed cells (smc.cells): each cell's
        decoded instruction lowered with every flag live (a byte operand read from the
        walk's `_imm`); and, when direct calls enter it (walk_calls), its call copy
        `_call`, the same cells lowered with only walk_exit_live live (the same
        `_ip` and `_imm`)."""
        u = self.units[mod]
        if u.ip_of(lo) > u.ip_of(hi) or u.segment(lo) != u.segment(hi):
            raise LowerError(f"{mod}+{lo:05X}: self-modified region crosses a segment")
        wl = walk_label(mod, lo)
        region = (mod, lo, hi)
        copies = [(wl, set(ALL))]
        if region in self.walk_reads:
            copies.append((f"{wl}_call", self.walk_exit_live(region)))
        lines = []
        codes = [image.form_bytes(f, u.module.data) for f in forms]
        adds = [c[2] + 1 for f, c in zip(forms, codes)
                if len(c) == 3 and c[:2] == b"\x83\xc6" and not image.form_operands(f)]
        vga = any(m == mod and lo <= o <= hi for m, o in self.vga_sites)
        for label, live in copies:
            # movsb; add si,n pairs as one strided copy to a VGA plane
            # where no flag is live (smc.vga_run)
            run = adds[0] if vga and b"\xa4" in codes and len(adds) == 1 and not live else 0
            if run:
                stats["VGA strided run"] += 1
            out = []
            for k, form in enumerate(forms):
                code = image.form_bytes(form, u.module.data)
                ops = image.form_operands(form)
                hole = {p + d for p, n in ops for d in range(n)}
                i = decode(code, 0)
                if i.size != len(code):
                    raise LowerError(f"{mod}+{lo:05X}: walk cell {form} is not one instruction")
                if ops:
                    (p, n), = ops
                    if p + n != len(code) or n != 1:
                        raise LowerError(f"{mod}+{lo:05X}: walk cell {form}: only a final byte operand")
                    o = i.operands[-1]
                    i = dataclasses.replace(i, operands=i.operands[:-1] + (
                        RtImm(o.width, f"{wl}_imm", 1, i.width == 16),))
                ctx = dataclasses.replace(self.ctx(mod, lo, stats, insn=i), label=f"{label}_c{k}",
                                          ega=any(m == mod and lo <= o <= hi for m, o in self.vga_sites),
                                          reloc=frozenset(), code_regions=())
                lw, = plan([i], [set(live)], {0}, lambda _: ctx, program=True)
                if lw.ccr_only:
                    raise LowerError(f"{mod}+{lo:05X}: walk cell {form} leaves flags in the CCR")
                stats.update(lw.stats)
                out.append((code, [p for p in range(len(code)) if p not in hole], (lw.out, lw.cold), ops))
            stats["self-modified cell walk"] += 1
            lines += smc.cells(label, cs_expr(u.segment(lo)), u.ip_of(lo), u.ip_of(hi), out, state=wl, run=run)
        return lines

    def stub_cells_text(self, stats: Counter) -> list[str]:
        """The overlay stub cells (Borland VROOMM), read in guest RAM: the header's
        return trap `CD 3F`, and each entry, `CD 3F off 00` while the overlay is out
        (INT 3Fh: the manager loads it and IRETs to the entry, which the far-return
        re-dispatch reaches as a row) or `EA off seg` while it is in the buffer: `off`
        must be the entry's and `seg` the stub's word 10h (the CS overlay code reads);
        then the overlay's native entry. Anything else stops."""
        out = []
        for o in self.ovls:
            seg = stub_seg(o)
            for k in [None] + list(range(len(o.entries))):
                lab = cell_label(o, k)
                ip = 0 if k is None else 0x20 + 5 * k
                at = lambda d: lin_expr(seg, ip + d)  # noqa: E731
                out.append(f"{lab}:\t; VROOMM stub {o.stub >> 4:04X} "
                           + ("header (return trap)" if k is None else f"entry {k}"))
                if k is not None:
                    e = o.code + o.entries[k]
                    if e not in self.units[M.ROOT].insns:
                        raise LowerError(f"stub {o.stub >> 4:04X} entry {k}: {M.ROOT}+{e:05X} not decoded")
                    out += [f"\tcmp.b #$ea,{byte_at(at(0))}", f"\tbne.s {lab}_t",
                            f"\tcmp.w #{hx(o.entries[k])},{word_at(at(1))}", f"\tbne.s {lab}_x",
                            f"\tmove.w {word_at(at(3))},d7", f"\tcmp.w {cs_slot(o)},d7",
                            f"\tbne.s {lab}_x", f"\tjmp {label(M.ROOT, e)}",
                            f"{lab}_t:", f"\tcmp.w #$3fcd,{word_at(at(0))}", f"\tbne.s {lab}_x",
                            f"\tcmp.w #{hx(o.entries[k])},{word_at(at(2))}", f"\tbne.s {lab}_x"]
                else:
                    out += [f"\tcmp.w #$3fcd,{word_at(at(0))}", f"\tbne.s {lab}_x"]
                out += [f"\tmove.l #{hx(ip + 2)},d7", f"\tmove.l #(({seg})<<16)|$3f,d6",
                        "\tjsr rt_int",   # comes back only to the IP after the INT: no code there
                        f"{lab}_x:", f"\tmove.l #{hx(ip)},d7", f"\tmove.l #{seg},d6",
                        "\tjmp rt_stop_unknown"]
                stats["stub cell"] += 1
        return out

    def module_text(self, mod: str) -> tuple[list[str], Counter]:
        u = self.units[mod]
        stats = Counter()
        lines: list[str] = []
        stubs: list[str] = []  # poll stubs, cold code: after the next run that cannot fall through
        copies: list[int] = []  # guarded copies, placed there too
        copied: set[int] = set()
        tramps = 0             # return-check trampolines placed (RM)
        last_tramp = {}        # marker -> (line index, label) of its latest stub
        pending = {RM: [], RMF: []}

        def place(start: int, closed: bool) -> None:
            nonlocal tramps
            for marker in pending:
                pending[marker] += [k for k in range(start, len(lines))
                                    if lines[k] == f"\tbne {marker}"]
            for marker, waiting in pending.items():
                if not closed or not waiting:
                    continue
                previous = last_tramp.get(marker)
                base = waiting[0] if previous is None else previous[0]
                at = [0]  # estimated byte position of lines[base + j]
                for x in lines[base:]:
                    at.append(at[-1] + est_bytes(x))
                here = f"{TAG[mod]}_rm{tramps}"
                for k in waiting:
                    back = at[k - base] if previous is not None else 1 << 30
                    fwd = at[-1] - at[k - base]
                    lines[k] = f"\tbne.{'s' if min(back, fwd) <= NEAR else 'w'} " \
                               f"{previous[1] if back < fwd else here}"
                last_tramp[marker] = (len(lines), here)
                lines.extend(mismatch_stub(here, marker == RMF))
                tramps += 1
                waiting.clear()

        runs = self.runs(mod)
        for k, run in enumerate(runs):
            start = len(lines)
            text, closed = self.run_text(mod, run, stats, stubs,
                                         next_start=runs[k + 1][0] if k + 1 < len(runs) else None)
            lines += text
            copies += [self.guard_at[(mod, o)] for o in run if (mod, o) in self.guard_at
                       and self.guard_at[(mod, o)] not in copies]
            place(start, closed)
            if closed:
                start = len(lines)
                lines += stubs      # outlined ranges may hold return checks
                stubs = []
                place(start, True)
                for k in copies:
                    if k in copied:
                        continue
                    copied.add(k)
                    for crun in self.copy_runs(mod, k):
                        start = len(lines)
                        text, cclosed = self.run_text(mod, crun, stats, stubs, k)
                        assert cclosed, (mod, crun)
                        lines += text
                        place(start, True)
                    lines += stubs
                    stubs = []
                    stats["guarded copy"] += 1
                copies = []
        assert not copies, (mod, copies)
        start = len(lines)
        lines += stubs  # after the last run, with the entries below
        place(start, False)
        for marker, waiting in pending.items():
            if not waiting:
                continue
            here = f"{TAG[mod]}_rm{tramps}"
            for k in waiting:
                lines[k] = f"\tbne.w {here}"
            lines += mismatch_stub(here, marker == RMF)
            tramps += 1
        for off in sorted(u.smc_entries):
            sw = next(((lo, hi) for m, lo, hi in self.smc_switch if m == mod and lo <= off <= hi), None)
            if sw is not None:
                lines += self.smc_switch_text(mod, off, *sw, stats)
                continue
            lo, _ = self.region(mod, off)
            lines += [f"{smc_label(mod, off)}:\t; self-modified code (D16)",
                      f"\tmove.l #{hx(u.ip_of(off))},d7", f"\tbra {walk_label(mod, lo)}"]
            if (mod, off) in self.walk_call_entries:
                lines += [f"{smc_call_label(mod, off)}:\t; a direct call's entry (walk_calls)",
                          f"\tmove.l #{hx(u.ip_of(off))},d7", f"\tbra {walk_label(mod, lo)}_call"]
        if mod == M.ROOT:
            lines += self.stub_cells_text(stats)
        for (m, lo, hi), forms in sorted(self.smc_forms.items()):
            if m == mod:
                if u.ip_of(lo) > u.ip_of(hi) or u.segment(lo) != u.segment(hi):
                    raise LowerError(f"{mod}+{lo:05X}: self-modified region crosses a segment")
                lines += smc.walk(walk_label(mod, lo), cs_expr(u.segment(lo)), u.ip_of(lo),
                                  u.ip_of(hi), forms, self.smc_limit)
                stats["self-modified walk"] += 1
        for (m, lo, hi), forms in sorted(self.smc_cells.items()):
            if m == mod:
                lines += self.cells_text(mod, lo, hi, forms, stats)
        lines += self.guest_call_text(mod, stats)
        stops = {w.strip("()") for x in lines for w in x.replace(",", " ").split()
                 if w.endswith("_stop")}
        for s in sorted(stops):
            off = int(s.split("_")[1], 16)
            if (mod, off) in self.irq_stops:
                lines += [f"{s}:\t; a deferred interrupt-level path (irq-stops.csv)",
                          f"\tmove.l #{hx(u.ip_of(off))},d7",
                          f"\tmove.l #{cs_expr(u.segment(off), mod)},d6", "\tjmp rt_stop_unknown"]
            else:
                lines += [f"{s}:\t; transfer out of the translated modules",
                          f"\tmove.l #{hx(u.ip_of(off))},d7", "\tjmp rt_stop_unknown"]
            stats["stop_unknown site"] += 1
        candidates = {}
        for node in self.succ:
            if node[0] != mod or self.node_insn(node).op != "jcc":
                continue
            jump = self.fall.get(node)
            if jump not in self.succ or jump in self.leaders:
                continue
            ji = self.node_insn(jump)
            if ji.op != "jmp" or not isinstance(ji.operands[0], Rel):
                continue
            skip = (mod, jump[1] + ji.size)
            if self.succ[node][0] != skip or skip not in self.succ:
                continue
            for lab, ctx in ((label, self.ctx), (copy_label, None)):
                if ctx is None:
                    comp = next((k for k, c in enumerate(self.comps) if node in c[2] and jump in c[2]), None)
                    if comp is None:
                        continue
                    target = self.copy_ctx(mod, jump[1], stats, comp).near(ji.operands[0].target)
                    skip_label = self.copy_ctx(mod, node[1], stats, comp).near(self.node_insn(node).operands[0].target)
                else:
                    target = ctx(mod, jump[1], stats).near(ji.operands[0].target)
                    skip_label = label(*skip)
                candidates[lab(*jump)] = (lab(*node), skip_label, target)
        fused = fuse_jumps(lines, candidates, stats)
        retarget_jump_aliases(lines, fused, candidates)
        self.fused_jumps.update(fused)
        drop_next_branches(lines, stats)
        align(lines, self.align, stats)
        size_branches(lines)
        if port.variant("code_sections"):
            split_sections(lines, TAG[mod], stats)
        if port.variant("audit_copies_apart"):
            mine = {k: v for k, v in self.audit_copies.items() if k[0] == mod}
            stats["guarded copy audit excess"] += copy_audit_excess(self.audit_exact, mine)
            stats["audited events in guarded copies"] += sum(sum(v.values()) for v in mine.values())
        stats["guest instructions"] += len(u.insns)
        stats["68k lines"] += sum(1 for x in lines if x.startswith("\t"))
        return lines, stats
