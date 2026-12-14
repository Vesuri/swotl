"""Program mode: global flag liveness, block leaders and the 68020 `.s` of every
module (Motorola syntax, vasm). Generated text is G1-guarded like the IR listing.

The second lineage (port.VARIANTS "lineage_b"): module tags (modules.csv); the overlay
manager's thunks (a `jmp far` after the manager call, no inline id to skip); CS
expressions per module (the translated driver's from DRVSEG); dispatch rows tagged with
the overlay segment's descriptor index; store marking in the code that writes A000h
(VRAM_MODULES); the INT 00h handler from entries.csv. No graphics-driver frame
boundary.

Successors: fall-through, direct
near/far targets (cfg), statically resolved switch tables; a `ret`/`retf`
continues at the return sites of the calls whose targets reach it without
crossing a call (native rts; a mismatch stops; a call through the dispatcher
returns from any ret reached by a row it may dispatch to: one of its own CS
for a near call, a far row for a far one (R14e: rt_dispatch_far stops at a
row only indirect near jmp/call sites target), and on through the rows those
leave to; a ret no call target reaches falls back
to every return site), an
unresolved indirect transfer at some row of the runtime dispatch table (the
cfg seeds: MZ entry, manager thunks, runtime.csv, indirect.csv targets; any
other target stops), so each sees the live-in union of that set; a divide
error continues in the guest INT 00h handler; a flag-preserving cell walk passes its caller continuation's live flags
through (other self-modified flow sees every flag live); an annotated PUSHF/POPF save reads what is live after
its POPF. Leaders: seeds, call and far targets, transfer targets, return
sites, sync points and starts without a fall-through predecessor.
"""

from __future__ import annotations

import bisect
import csv
import re
from collections import Counter
from pathlib import Path

from . import cfg, compute, image, port, region, smc
from .decode import Far, Rel
from .flags import ALL, plan, transfer
from .lower import DRVSEG, GREG, LOADSEG, MIRROR, Ctx, LowerError, hx

M = image.M
# annotations/modules.csv: each module's label tag
TAG = {r["module"]: r["tag"] for r in image.rows("modules.csv")}
DRIVER = cfg.DRIVER
# The overlay files: the scope but the root and the driver
OVERLAY_FILES = tuple(m for m in image.SCOPE if m not in (M.ROOT, DRIVER))
# The assembler symbol a sync build defines (port.SYNC_SYMBOL)
SYNC_SYMBOL = port.get("SYNC_SYMBOL")
RET, UNKNOWN, SMC = "ret", "unknown", "smc"
TERMINAL = {"jmp", "jmpf", "ret", "retf", "iret", "hlt"}
# The overlay scheme (port.OPTIONS["overlays"]): "plink" or "thunks" (cfg.py)
PLINK = cfg.PLINK
# The EMS model (port.OPTIONS["ems"]): "es-guard", or none
EMS = bool(port.OPTIONS["ems"])
# The modules whose ES/DS operands go to the EGA model (port.EGA_MODULES), and the
# graphics drivers a return from a call into which publishes a frame (port.FRAME_DRIVERS)
EGA_MODULES = tuple(port.get("EGA_MODULES"))
FRAME_DRIVERS = tuple(port.get("FRAME_DRIVERS"))
RUNTIME = ("rt_int", "rt_irq", "rt_fault", "rt_halt", "rt_trap", "rt_in8", "rt_in16", "rt_out8", "rt_out16",
           "rt_ret_mismatch", "rt_ret_far_mismatch", "rt_dispatch_near", "rt_dispatch_far", "rt_stop_unknown",
           "rt_vram_mark") + (("rt_vram_mark_short",) if port.variant("vram_window") else ()) + (
           "rt_vdrv_depth", "rt_vdrv_return", "rt_irq_pending") + (
           ("rt_ems_es", "rt_ems_seg", "rt_ems_ds", "rt_ems_ds_leave", "rt_vram_ds",
            "rt_ems_es_miss", "rt_ems_ds_miss", "rt_ems_cache_es", "rt_ems_cache_ds") if EMS else ()) + (
           ("rt_ega_read8", "rt_ega_read16", "rt_ega_write8", "rt_ega_write16", "rt_ega_string")
           if EGA_MODULES else ())
# G3 native replacements (annotations/hle.csv): runtime service rt_hle_<service>
# at a range's first instruction; NE skips the range to the instruction after
# `last`, EQ runs the guest code. `args`: up to two guest word registers, in
# d7 and d6 for the service.
HLE_SERVICES = tuple(sorted({"rt_hle_" + r["service"] for r in image.rows("hle.csv")}))
# Hardware-sprite pointer: DGROUP offsets of the guest's
# pointer state (annotations/pointer.csv) as the table pointer_guest, in this
# order (src/runtime/pointer.c POINTER_*).
POINTER_NAMES = ("x", "y", "width", "height", "hot_x", "hot_y", "image", "x_min", "x_end", "y_min",
                 "y_end", "buffer")


def pointer_guest() -> list[int]:
    """Empty until the game's pointer state is annotated (pointer.csv)."""
    if not (image.ANNOTATIONS / "pointer.csv").exists():
        return []
    rows = image.rows("pointer.csv")
    if tuple(r["name"] for r in rows) != POINTER_NAMES:
        raise LowerError(f"pointer.csv: names must be {', '.join(POINTER_NAMES)} in order")
    return [int(r["offset"], 16) for r in rows]


# The modules whose code writes video memory (port.VRAM_MODULES): their stores check
# for A000h and mark rows.
VRAM_MODULES = tuple(port.get("VRAM_MODULES"))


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


# The one cell cache's entry points and data, exported to the runtime's natives.
# assembly_units: the entry points go in their module file's unit head (unit_aliases),
# the data stays in program.s (each file one assembly unit: an alias goes where its label is)
WALK_CODE = ("", "_wb")
UNITS = port.variant("assembly_units")
WALK_ALIASES = (("smc_walk", ""), ("smc_walk_wb", "_wb"), ("smc_walk_plant", "_plant"),
                ("smc_walk_cov", "_cov"))


def stop_label(mod: str, off: int) -> str:
    return f"{TAG[mod]}_{off:05X}_stop"


SYNC = "build/gen/poll-points.csv"   # make gen: module, offset, kind (irq.Proof.sync_points)


def sync_points(path=None) -> dict[tuple[str, int], str]:
    with (Path(path) if path else image.REPO / SYNC).open() as f:
        return {(r["module"], int(r["offset"], 16)): r["kind"] for r in csv.DictReader(f)}


def poll(lab: str, always: bool = False) -> list[str]:
    """D8 safe point at a sync point (a block leader: live flags are in the state
    block, so the CCR is free): a posted interrupt branches to the poll's stub
    (poll_stub), the common case falls through. Only sync builds (SYNC_SYMBOL: host
    runs, replays, the bench) test, but at an IF 0→1 point (always): production
    takes ticks at the CIA interrupt (irq-plan I8)."""
    test = ["\ttst.b G_IRQ(a6)", f"\tbne {lab}_irq"]
    return (test if always else [f"\tifd {SYNC_SYMBOL}", *test, "\tendif"]) + [f"{lab}_np:"]


def poll_stub(lab: str, ip: int, cs: str, always: bool = False, loop: bool = False) -> list[str]:
    """Out of line, after an unconditional transfer: rt_irq takes a pending
    hardware interrupt with d6 = CS << 16 (| 1 at a loop head: the bench's spin
    rule counts those, the pre-I8 poll set), d7 = the poll point's IP, then back
    past the test (`{lab}_np`; tools fold it into `lab`): a return to the label
    would be another visit, and loop while the bench watch keeps G_IRQ set."""
    stub = [f"{lab}_irq:", f"\tmove.l #{hx(ip)},d7", f"\tmove.l #({cs})<<16{'|1' if loop else ''},d6",
            "\tjsr rt_irq", f"\tbra {lab}_np"]
    return stub if always else [f"\tifd {SYNC_SYMBOL}", *stub, "\tendif"]


# A return check's mismatch branch (lower.return_check) targets a module-local
# trampoline, so vasm can encode it as bne.s/bne.w instead of bne.l to the
# runtime (speed-plan R5). The lowering emits RM; module_text names the
# trampoline nearest by estimated bytes, placed after a run that cannot fall
# through. Any choice is correct: vasm sizes the branch.
RM = "__ret_mismatch"
RMF = "__ret_far_mismatch"
NEAR = 96  # estimated bytes within which bne.s is chosen (real 0.69-1.18x; reach 126)
SIZED = ".?"  # a guarded copy's branch (R6), sized at the end of module_text (same rule)


def size_branches(lines: list[str]) -> None:
    """Resolve SIZED branches to .s within NEAR estimated bytes of their label,
    else .w (vasm runs out of passes relaxing them itself)."""
    at, pos = {}, [0]
    for x in lines:
        if not x.startswith("\t"):
            at[x.split(":")[0]] = len(pos) - 1
        pos.append(pos[-1] + est_bytes(x))
    for k, x in enumerate(lines):
        if SIZED + " " in x:
            dist = abs(pos[at[x.split()[-1]]] - pos[k])
            lines[k] = x.replace(SIZED, ".s" if dist <= NEAR else ".w")


UNCONDITIONAL = re.compile(r"^\t(bra\S*|jmp|rts|rte)(\s|$)")
LABEL_ONLY = re.compile(r"^[^\s;][^:\s]*:\s*(;.*)?$")
ALIGN = "\tds.b\t0\t; align "   # an unexecuted even-sized pad, set by gen.pad (R8)


BRANCH = re.compile(r"^\t(bra(\.[swl])?|jmp)\s+([\w.]+)\s*(;.*)?$")


def skippable(line: str) -> bool:
    """A line that emits no code: a label alone, blank, or a comment."""
    return bool(LABEL_ONLY.match(line)) or not line.strip() or line.strip().startswith(";")


def drop_next_branches(lines: list[str], stats: Counter) -> None:
    """A `bra`/`jmp` to a label that follows it with no code between goes:
    execution falls through to the same instruction. vasm runs out of passes
    on some images that have one (speed-plan R7, R9). Backwards, so a chain of
    them goes too (outlined ranges ending in jumps to one target, R27). Before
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
    """R8: an alignment pad before each listed label that only transfers reach
    (the instruction before it, past label-only and comment lines, is
    unconditional), so the pad never runs (annotations/align.csv,
    tools/align_targets.py). gen.pad sizes the pads (vasm's cnop does not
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


# R27: a forward jcc listed in annotations/outline.csv branches, inverted, to its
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
    """The end of an outlined fall-through range (R27): on to the jcc's target."""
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


def copy_label(mod: str, off: int) -> str:
    """The instruction in its BP component's guarded copy (R6)."""
    return f"{TAG[mod]}_{off:05X}_bp"


def loadseg(mod: str) -> str:
    """The run-time segment a module's link segments and relocated words add."""
    return "DRVSEG" if mod == DRIVER else "LOADSEG"


def cs_expr(cs: int, mod: str = "") -> str:
    return f"{loadseg(mod)}+{hx(cs)}"


class Program:
    hle: dict = {}   # (mod, first) -> ((mod, resume), service); set from hle.csv
    compute_resumes: dict = {}  # compute hook -> its resumes (returns, root loop heads); set in __init__
    compute_dropped: dict = {}  # compute hook -> the loop heads it takes out of the sync set
    compute_shared: dict = {}   # compute hook -> those of them code outside the row also reaches

    def __init__(self, units: dict[str, cfg.Unit] | None = None, components: bool = True,
                 diagnostic_hooks: dict[tuple[str, int], int] | None = None,
                 diagnostic_reps: dict[tuple[str, int], int] | None = None,
                 sync: dict[tuple[str, int], str] | None = None):
        # I8 sync points (irq.Proof.sync_points; default: make gen's poll-points.csv)
        self.sync = sync_points() if sync is None else sync
        self.diagnostic_hooks = diagnostic_hooks or {}
        self.diagnostic_reps = diagnostic_reps or {}
        self.units = units or cfg.build()
        self.align = {r["label"]: int(r["residue"]) for r in image.rows("align.csv")}
        self.outline = {r["label"] for r in image.rows("outline.csv")}
        self.seg_repeat = {r["label"] for r in image.rows("seg-repeat.csv")}
        # EMS model: code whose DS accesses are guarded, and restores of the
        # interrupted DS (annotations/ems-ds.csv; lower.py ems_guard, putseg)
        self.ems_ds: dict[str, list[tuple[int, int, str]]] = {}   # module: (first, last, kind)
        self.ems_keep: dict[tuple[str, int], int] = {}   # (module, RETF): entry (check_ems_keep)
        for r in image.rows("ems-ds.csv"):
            first, last = int(r["first"], 16), int(r["last"], 16)
            if r["kind"] == "keep":
                self.ems_keep[(r["module"], last)] = first
            elif r["kind"] in ("guard", "restore"):
                self.ems_ds.setdefault(r["module"], []).append((first, last, r["kind"]))
            else:
                raise LowerError(f"ems-ds.csv: kind {r['kind']!r}")
        # Video stores through DS: code whose DS
        # stores mark rows (annotations/vram-ds.csv; lower.py vram_mark,
        # vram_exit, putseg)
        self.vram_ds: dict[str, list[tuple[int, int]]] = {}   # module: (first, last)
        for r in image.rows("vram-ds.csv"):
            if r["kind"] != "mark" or r["module"] not in VRAM_MODULES:
                raise LowerError(f"vram-ds.csv: {r['module']} {r['first']} kind {r['kind']!r}")
            self.vram_ds.setdefault(r["module"], []).append((int(r["first"], 16), int(r["last"], 16)))
        self.outline_sites: dict[str, tuple] = {}  # R27, outline_cold
        self.offsets: dict[str, list[int]] = {}   # sorted instruction offsets (outline_cold)
        self.run_last: dict[str, dict[int, int]] = {}  # each run's last offset by its first
        self.fixups: dict[str, list[int]] = {}    # sorted fixup offsets per module (ctx)
        self.indirect: dict[tuple[str, int], tuple[list, list]] = {}
        for r in image.rows("indirect.csv"):
            def parse(col):
                return [(t.split("+")[0], int(t.split("+")[1], 16)) for t in r[col].split()
                        if t != "(isr)"]
            self.indirect[(r["module"], int(r["offset"], 16))] = (parse("switch_targets"),
                                                                  parse("traced_targets"))
        self.ret_jumps = cfg.ret_jumps()          # near RET -> its pushed continuation
        # indirect calls the IRQ0 handler reaches: their traced targets are complete
        self.irq_hooks = {(r["module"], int(r["offset"], 16)) for r in image.rows("irq-hooks.csv")}
        # calls on a deferred interrupt-level path (irq-stops.csv): the call stops
        self.irq_stops = {(r["module"], int(r["offset"], 16)) for r in image.rows("irq-stops.csv")}
        # poll points production tests too (irq-polls.csv): ticks for a handler the
        # CIA interrupt may not run, taken with the guest registers live
        self.prod_polls = {(r["module"], int(r["offset"], 16)) for r in image.rows("irq-polls.csv")}

        self.succ: dict[tuple[str, int], list] = {}
        self.fall: dict[tuple[str, int], tuple[str, int] | None] = {}
        self.ret_sites: set[tuple[str, int]] = set()
        self.calls: list[tuple[tuple[str, int], tuple[str, int], list]] = []  # node, site, targets
        self.seeds = {(n, off) for n, u in self.units.items() for off in u.seeds}
        self.entries: set = set(self.seeds)
        # run-time dispatch table rows: the static seeds (cfg.seeds)
        seeds = [(m, o, why) for m, o, why, _ in cfg.seeds(image.load())
                 if m in self.units and o in self.units[m].insns]
        self.dispatch = {(m, o) for m, o, _ in seeds}
        # R14e: rows a far transfer may enter: every seed but those that are only
        # targets of indirect near jmp/call sites (rt_dispatch_far stops at the rest)
        self.far_rows = {(m, o) for m, o, why in seeds if not self.near_only(why)}
        self.check_ems_keep()
        # PUSHF ... POPF pairs that only save and restore FLAGS (annotations/flags.csv):
        # the save reads what is live after the restore.
        self.saves = {(r["module"], int(r["save"], 16)): (r["module"], int(r["restore"], 16))
                      for r in image.rows("flags.csv")}
        self.hle: dict[tuple[str, int], tuple[tuple[str, int], str]] = {}
        self.hle_args: dict[tuple[str, int], list[str]] = {}
        self.compute_rows: set[tuple[str, int]] = set()
        self.compute_end: dict[tuple[str, int], int] = {}   # U8: range end past the return
        self.compute_endpoints: set[tuple[str, int]] = set()
        self.compute_exits: dict[tuple[str, int], tuple] = {}
        self.compute_entries: dict[tuple[str, int], tuple] = {}   # row -> re-entry hooks
        self.compute_through: dict[tuple[str, int], tuple] = {}   # row -> exits it may run past
        self.compute_stops: dict[tuple[str, int], tuple] = {}     # row -> nodes its native never runs
        # device rows: compute rows of an EGA_MODULES module whose bodies may `out` to
        # the EGA model
        self.device_rows: set[tuple[str, int]] = set()
        self.entry_of: dict[tuple[str, int], tuple] = {}   # re-entry -> (row, d7 index)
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
                raise LowerError('hle.csv: polls retired at irq-plan I9 (RC5): rows are poll-free')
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
                # `+` after an exit: the native may also run past it (compute.validate)
                try:
                    exits = tuple((mod, int(x.rstrip('+'), 16)) for x in r['exits'].split())
                except ValueError as error:
                    raise LowerError('hle.csv: invalid continuation exits') from error
                if any(o not in u.insns for _, o in exits):
                    raise LowerError('hle.csv: continuation exit is no instruction')
                self.compute_exits[(mod, first)] = exits
                self.compute_through[(mod, first)] = tuple(
                    e for e, x in zip(exits, r['exits'].split()) if x.endswith('+'))
            if r.get('stops'):
                # nodes the native never runs (compute.validate): MODULE+OFFSET each
                if not self.compute_through.get((mod, first)):
                    raise LowerError('hle.csv: stops need a run-through exit')
                try:
                    stops = tuple((m, int(o, 16)) for m, o in (x.split('+') for x in r['stops'].split()))
                except ValueError as error:
                    raise LowerError('hle.csv: invalid stops') from error
                if any(m not in self.units or o not in self.units[m].insns for m, o in stops):
                    raise LowerError('hle.csv: stop is no instruction')
                self.compute_stops[(mod, first)] = stops
            if r.get('entries'):
                # I10: the row resumes in its native at these instructions (after a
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
            if kind not in {'hook', 'compute'} | ({'device'} if EGA_MODULES else set()):
                raise LowerError(f'hle.csv: unknown kind {kind}')
            if kind == 'device':
                if mod not in EGA_MODULES or r.get('end') or args or not r.get('reason') or not r.get('oracle'):
                    raise LowerError('hle.csv: a device row is an EGA driver routine with reason/oracle, '
                                     'no args, end or continuation')
                self.device_rows.add((mod, first))
                self.compute_rows.add((mod, first))
            if kind == 'compute':
                if args or not r.get('reason') or not r.get('oracle'):
                    raise LowerError('hle.csv: compute needs reason/oracle and no args')
                self.compute_rows.add((mod, first))
                if r.get('end'):    # U8: the routine's code continues past the return
                    self.compute_end[(mod, first)] = int(r['end'], 16)
            elif r.get('end'):
                raise LowerError(f"hle.csv: {mod}+{first:05X} end needs kind compute")
        # the guest's INT 00h handler: an entries.csv row `INT 00h`, else the MS C
        # run-time's (runtime.csv __cintDIV)
        int0 = [r for r in image.rows("entries.csv") if r["reason"].startswith("INT 00h")] or \
            [r for r in image.rows("runtime.csv") if r["name"] == "__cintDIV"]
        self.int0 = (int0[0]["module"], int(int0[0]["offset"], 16)) if int0 else None
        # D16: self-modified regions, each lowered as one cell walk
        self.smc_forms = image.smc_forms()
        self.walk_preserves_flags = all(smc.preserves_flags(forms)
                                        for forms in self.smc_forms.values())
        self.cell_regions()
        # D9: the `jmp far` of each PLINK thunk into a graphics driver (thunk: call far
        # manager, dw id, jmp far); none under "thunks"
        self.driver_jumps: set[int] = {at + 7 for at, mod, _ in M.thunks(image.load())
                                       if mod in FRAME_DRIVERS} if PLINK else set()
        self.build_edges()
        # D8 poll points: where tests and the reference take a pending hardware
        # interrupt (production: at the CIA tick). The I8 sync points and, so the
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
        missing = sorted(n for n in self.prod_polls if n not in self.sync)
        if missing:
            raise LowerError(f"irq-polls.csv: no poll point at {missing}")
        self.live_in: dict = {}
        self.live_out: dict = {}
        self.fused_jumps: dict = {}    # conditional label -> removed direct JMP
        self.ccr_only: dict = {}    # label -> live flags only the CCR holds there (R14d)
        self.ret_of: dict = {}
        self.returns()
        self.compute_bodies = {n: compute.validate(self, n, self.hle[n][0], self.compute_end.get(n),
                                                    n in self.compute_endpoints,
                                                    self.compute_exits.get(n, ()),
                                                    self.compute_entries.get(n, ()),
                                                    through=self.compute_through.get(n, ()),
                                                    device=n in self.device_rows,
                                                    stops=self.compute_stops.get(n, ()))
                               for n in self.compute_rows}
        # RC5: nothing observes a row's intermediate state, so the loop heads and
        # the sync accesses its excludes admit (`row-access`) in its body leave the
        # sync set (RC3: the references are recorded without them; the reference
        # cannot tell the entries the native declines). U8: every root return or endpoint is a resume; a native may
        # also continue at a root loop head. A row with several dispatches on d7.
        # A callee's loop head that code outside the row also reaches leaves the
        # sync set too: the reference tracer counts every visit, the row's own
        # included, which the native skips, so a kept head could not be replayed
        # (host lockstep). Those outside callers lose their poll there;
        # compute_shared names the heads (compute.callee_shared). compute_dropped:
        # the heads each row takes out of the sync set.
        self.compute_resumes: dict[tuple[str, int], list] = {}
        self.compute_dropped: dict[tuple[str, int], frozenset] = {}
        self.compute_shared: dict[tuple[str, int], frozenset] = {}
        preds = compute.predecessors(self)
        for n, row in self.compute_bodies.items():
            shared = compute.callee_shared(self, n, row.body, preds)
            dropped = set()
            for h in row.body & loops:
                if self.sync.get(h) == "loop":
                    del self.sync[h]
                    dropped.add(h)
            self.compute_dropped[n] = frozenset(dropped)
            self.compute_shared[n] = frozenset(dropped & shared)
            for h in row.body:
                if self.sync.get(h) == "row-access":
                    del self.sync[h]
            if len(row.returns) + len(row.loops) > 1 or n in self.compute_entries:
                self.compute_resumes[n] = [*row.returns, *row.loops]
        self.loop_heads = set(self.sync)
        self.liveness()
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
    def near_only(self, why: str) -> bool:
        kind, _, site = why.partition(" ")
        if kind not in ("switch", "traced"):
            return False
        mod, _, off = site.partition("+")
        i = self.units[mod].insns.get(int(off, 16)) if mod in self.units else None
        return bool(i) and i.op in ("jmp", "call")

    def node_insn(self, n):
        return self.units[n[0]].insns.get(n[1])

    def near_node(self, mod: str, off: int, ip: int):
        u = self.units[mod]
        return (mod, u.off_of(u.cs[off], ip, off))

    def build_edges(self) -> None:
        for mod, u in self.units.items():
            for off, i in u.insns.items():
                n = (mod, off)
                nxt = off + i.size + (2 if PLINK and off in u.manager_calls else 0)
                fall = (mod, nxt) if i.op not in TERMINAL else None
                s: list = []
                op = i.op
                t = i.operands[0] if i.operands else None
                if n in self.ret_jumps:
                    s = [(mod, self.ret_jumps[n])]
                elif op in ("ret", "retf"):
                    s = [RET]
                elif op in ("iret", "hlt"):
                    s = []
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
                if op in ("call", "callf"):
                    self.calls.append((n, (mod, nxt), list(s)))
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
            if self.node_insn(n).op in ("ret", "retf") and n not in self.ret_jumps:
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

    def dispatch_key(self, n) -> int | None:
        """The rows an unresolved transfer at n may reach through the runtime
        table: a near one looks up its own CS (the link CS), a far one any far
        row (None)."""
        return None if self.node_insn(n).op in ("jmpf", "callf") else self.units[n[0]].cs[n[1]]

    def returns(self) -> None:
        """ret node -> the return sites it can continue at."""
        self.call_site = {c: site for c, site, _ in self.calls}
        cache: dict = {}
        ret_of: dict = {}
        # R14e: return sites of calls that may run dispatch-table entries, by the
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
        self.ret_fallback = 0
        for n in self.succ:
            if self.node_insn(n).op in ("ret", "retf") and n not in self.ret_jumps:
                sites = ret_of.get(n)
                if not sites:
                    self.ret_fallback += 1
                self.ret_of[n] = tuple(sites) if sites else tuple(every)

    def taken_live(self, n) -> set | None:
        """Live-in of a conditional jump's target (R14d); None for other nodes."""
        if self.node_insn(n).op != "jcc":
            return None
        t = self.succ[n][0]
        return set(ALL) if t in (RET, UNKNOWN, SMC) else set(self.live_in[t])

    def undecoded_live(self, n) -> frozenset:
        """Flags live at an undecoded return site: every flag where the walk of a
        self-modified region continues; none where the run ends in a stop
        (run_text: `bra <label>_stop`, e.g. after a noreturn.csv call)."""
        return ALL if n[1] in self.units[n[0]].smc_entries else frozenset()

    def ret_live_of(self, n) -> set:
        out = set()
        for r in self.ret_of[n]:
            out |= self.live_in.get(r, self.undecoded_live(r))
        return out

    def passes_flags(self, t, cache: dict) -> bool:
        """Entry t saves FLAGS first and every return it reaches restores them
        just before (`pushf` ... `popf; retf`): the PLINK manager."""
        rets = self.reach(t, cache)[0]
        return (self.node_insn(t).op == "pushf" and bool(rets) and
                all(self.node_insn(r).op == "retf" and (r[0], r[1] - 1) in self.succ
                    and self.node_insn((r[0], r[1] - 1)).op == "popf" for r in rets))

    def liveness(self) -> None:
        nodes = sorted(self.succ, key=lambda n: (n[0], -n[1]))
        for n in nodes:
            self.live_in[n] = set()
        # overlays="plink": a manager call (thunk: call far manager, dw id, jmp far)
        # whose manager passes FLAGS through reads what its own return site reads, not
        # the union over every thunk's target (each driver entry would make its
        # flags live at every overlay call).
        cache: dict = {}
        self.flag_passing = {c: site for c, site, targets in getattr(self, "calls", ())
                             if c[1] in self.units[c[0]].manager_calls and targets
                             and all(t not in (RET, UNKNOWN, SMC) and self.passes_flags(t, cache)
                                     for t in targets)} if PLINK else {}
        entries = [e for e in self.dispatch if e in self.live_in]
        # compute_resume_reach: a compute row's native resumes with the flags the
        # original body leaves there; a resume the body reaches from the hook already
        # passes its liveness back through that body (flags the body defines on every
        # path are the native's, not the caller's). Only a resume the body does not
        # reach joins the hook's liveness.
        jumps = {}
        reach = port.variant("compute_resume_reach")
        for n in getattr(self, "compute_rows", ()) if reach else ():
            seen, todo = {n}, [n]
            while todo:
                for s in self.succ.get(todo.pop(), ()):
                    if s in self.live_in and s not in seen:
                        seen.add(s)
                        todo.append(s)
            rs = [self.hle[n][0], *self.compute_resumes.get(n, ())]
            jumps[n] = [r for r in rs if r not in seen]
        changed = True
        while changed:
            changed = False
            unknown = set()
            for e in entries:
                unknown |= self.live_in[e]
            self.unknown_live = unknown
            for n in nodes:
                out = set()
                for s in () if n in self.flag_passing else self.succ[n]:
                    if s == RET:
                        out |= self.ret_live_of(n)
                    elif s == UNKNOWN:
                        out |= unknown
                    elif s == SMC:
                        # A matched walk that defines/reads no flags passes its
                        # caller's requirements through unchanged. The return
                        # check stops if it does not return to that call site.
                        out |= (self.live_in.get(self.call_site[n], self.undecoded_live(self.call_site[n]))
                                if n in self.call_site and self.walk_preserves_flags else ALL)
                    else:
                        out |= self.live_in[s]
                if n in self.flag_passing:
                    out = set(self.live_in[self.flag_passing[n]])
                i = self.node_insn(n)
                new = transfer(i, out, program=True)
                if n in self.saves:
                    new = (new - ALL) | out | self.live_out.get(self.saves[n], set())
                if n in jumps:
                    for r in jumps[n]:
                        new |= self.live_in[r]
                elif n in self.hle:   # the hook may skip to the resume instruction
                    new |= self.live_in[self.hle[n][0]]
                # A re-entry keeps its own liveness: the native defines every
                # flag live at a resume it reaches from there (a re-entry is a
                # call's return site; the union would flow into the callee).
                for r in () if reach else self.compute_resumes.get(n, ()):
                    new |= self.live_in[r]
                self.live_out[n] = out
                if new != self.live_in[n]:
                    self.live_in[n] = new
                    changed = True

    def components(self, enabled: bool) -> None:
        """R6: the BP-stable components chosen by profile (annotations/bp-regions.csv)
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
        return leaders | self.loop_heads

    # -- generation -------------------------------------------------------------
    def cell_regions(self) -> None:
        """D3 cell caches: per region its segment, first IP and covered bytes; the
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
        if any(mod == DRIVER for mod, _, _ in self.smc_forms):
            raise LowerError("cell cache: a self-modified region in the driver is not lowered")
        lins = [((LOADSEG + seg) * 16 + first, (LOADSEG + seg) * 16 + first + n - 1)
                for _, seg, first, n in self.cells]
        self.smc_bounds = (min(a for a, _ in lins), max(b for _, b in lins)) if lins else (1, 0)
        self.smc_limit = (self.smc_bounds[1] >> 4) + 1 if lins else 0
        if lins and self.smc_bounds[0] > 0x10000 and not port.variant("smc_window"):
            raise LowerError("cell cache: a segment check from below is not lowered")
        # a segment below this one ends its window (the byte past it too) before the cells
        self.smc_seg_lo = max(0, (self.smc_bounds[0] - 0x10000 + 15) >> 4) if lins else 0
        self.smc_window = (self.smc_seg_lo, self.smc_limit)

    def code_regions(self, cs: int, mod: str) -> tuple:
        """Cell caches a CS-segment store in segment `cs` of module `mod` may reach:
        (offset to region offset, span, walk label), region offset = offset + the
        first. Code of one overlay file never runs while a segment of another is
        resident (the overlay files' base segments share the overlay area; a child
        keeps its base resident), so its stores reach only its own file's cells."""
        out = []
        for lab, seg, first, n in self.cells:
            other = next(m for m in TAG if lab.startswith(TAG[m] + "_"))
            if not PLINK and other != mod and other in OVERLAY_FILES and mod in OVERLAY_FILES:
                continue
            delta = (cs - seg) * 16 - first
            if delta < n and delta + 0x10000 >= 0:
                out.append((delta, n, lab))
        return tuple(out)

    def smc_text(self) -> tuple[list[str], list[str]]:
        """Code (smc_expose, the runtime's bounds and segment limit) and cache data."""
        lo, hi = self.smc_bounds
        code = smc.expose([lab for lab, *_ in self.cells]) + [
            "\tcnop\t0,4", f"smc_lo:\tdc.l\t{hx(lo)}", f"smc_hi:\tdc.l\t{hx(hi)}",
            f"smc_seg_limit:\tdc.w\t{hx(self.smc_limit)}"] + (
            [f"smc_seg_lo:\tdc.w\t{hx(self.smc_seg_lo)}"] if port.variant("smc_window") else [])
        data = []
        for (mod, lo_, hi_) in sorted(self.smc_forms):
            u = self.units.get(mod)
            if u and any(lab == walk_label(mod, lo_) for lab, *_ in self.cells):
                data += smc.tables(walk_label(mod, lo_), u.ip_of(lo_), u.ip_of(hi_))
        if len(self.cells) == 1:
            # A compute native's walk calls and code-store bookkeeping (native-compute
            # "Code writes and the cell walk"), by surface name, not guest address.
            lab = self.cells[0][0]
            data += [f"{a}\tequ\t{lab}{x}" for a, x in WALK_ALIASES
                     if not (UNITS and x in WALK_CODE)]
        return code, data

    def region(self, mod: str, off: int) -> tuple[int, int] | None:
        return next(((lo, hi) for m, lo, hi in self.smc_forms if m == mod and lo <= off <= hi),
                    None)

    def async_handler(self) -> str:
        """CS,IP of the INT 08h handler the footprint proof covers (entries.csv), the
        only one the CIA interrupt may run (machine.c rt_irq0_ready)."""
        rows = [r for r in image.rows("entries.csv") if r["reason"].startswith("INT 08h handler")]
        if len(rows) != 1:
            raise ValueError("entries.csv: one INT 08h handler row expected")
        mod, off = rows[0]["module"], int(rows[0]["offset"], 16)
        u = self.units[mod]
        return f"{cs_expr(u.cs[off], mod)},{hx(u.ip_of(off))}"

    def dispatch_rows(self) -> list[tuple[str, int, int, int, str]]:
        """Run-time dispatch table: (CS expression, IP, overlay id, far (R14e), label)
        of every decoded entry, sorted by run-time CS:IP (the runtime searches it
        by the absolute key; the driver's rows follow the root's). The overlay id is the
        overlay segment's descriptor index + 1 (root and driver 0). Segments sharing
        an area share CS:IP, so the runtime picks the row whose segment is resident."""
        out = []
        for mod, off in self.dispatch:
            u = self.units.get(mod)
            if not u or off not in u.insns:
                continue
            r = u.range_at(off).name
            oid = u.module.index + 1 if PLINK else int(r.split("#")[1]) + 1 if "#" in r else 0
            base = DRVSEG if mod == DRIVER else LOADSEG
            out.append((base + u.cs[off], u.ip_of(off), oid, loadseg(mod), u.cs[off],
                        int((mod, off) in self.far_rows), label(mod, off)))
        return [(f"{b}+{hx(cs)}", ip, oid, far, lab)
                for _, ip, oid, b, cs, far, lab in sorted(out)]

    def program_text(self, files: list[str]) -> str:
        """Assembly root of the Amiga/host link: equates, runtime imports, the module
        files and the dispatch table. assembly_units: the program's own unit, without the
        module files (gen.py unit_heads adds the imports of their labels)."""
        lines = ["\txref\t" + r for r in RUNTIME]
        if self.diagnostic_hooks:
            lines.append("\txref\trt_replay_point")
        if self.diagnostic_reps:
            lines.append("\txref\trt_replay_rep")
        lines += ["\txref\t" + s for s in sorted({s for _, s in self.hle.values()})]
        lines += ["\txdef\tdispatch_table", "\txdef\tdispatch_count", "\txdef\tload_segment"]
        if DRIVER:
            lines += ["\txdef\tdriver_segment", "\txdef\tdriver_name", "\txdef\tdriver_layout"]
        if port.variant("async_handler_table"):
            lines += ["\txdef\tirq0_async_handler"]
        lines += ["\txdef\tpointer_guest", "\txdef\toverlay_table", "\txdef\tsmc_expose", "\txdef\tsmc_lo",
                  "\txdef\tsmc_hi", "\txdef\tsmc_seg_limit"]
        if port.variant("smc_window"):
            lines += ["\txdef\tsmc_seg_lo"]
        if len(self.cells) == 1:
            lines += ["\txdef\t" + a for a, x in WALK_ALIASES if not (UNITS and x in WALK_CODE)]
        # One section per module: vasm sizes branches per section, and one
        # section holding every module does not converge (no cross-module
        # branches; calls between files are absolute and relocated).
        if UNITS:
            # the module files are units of their own, linked before this one in
            # `files` order (the port's assembly of build/gen)
            lines += ["\tsection\t.text,code"]
        elif port.variant("module_sections"):
            for f in files:
                lines += [f"\tsection\t.text.{f.split('.')[0].lower()},code", f'\tinclude\t"{f}"']
            lines += ["\tsection\t.text,code"]
        else:
            lines += ["\tsection\t.text,code"]
            lines += [f'\tinclude\t"{f}"' for f in files]
        code, data = self.smc_text()
        lines += code
        rows = self.dispatch_rows()
        lines += ["\tcnop\t0,4", "load_segment:\tdc.l\tLOADSEG"]
        if DRIVER:
            layout = port.need("driver_layout")()     # the effect capture's driver layout
            lines += ["driver_segment:\tdc.l\tDRVSEG\t; AX=4B03h must load driver_name here (dos.c)",
                      f'driver_name:\tdc.b\t"{DRIVER}",0\t; the one music driver translated (image.DRIVER)', "\tcnop\t0,4",
                      "driver_layout:\tdc.w\t" + ",".join(hx(v) for _, v in layout)
                      + "\t; " + " ".join(n for n, _ in layout) + " (translator/driver.py CAPTURE; sfx.c)"]
        if port.variant("async_handler_table"):
            lines += ["irq0_async_handler:\tdc.w\t" + self.async_handler() + "\t; the proved INT 08h handler (machine.c)"]
        lines += [f"overlay_table:\tdc.l\t{hx(M.OVL_TABLE)}\t; "
                  + ("PLINK records" if PLINK else "descriptors") + ", id 1 first (root offset)",
                  "pointer_guest:" + ("\tdc.w\t" + ",".join(hx(o) for o in pointer_guest())
                                      if pointer_guest() else "\t; no pointer state (P5)"),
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
        return {(lo, hi) for m, lo, hi in self.smc_forms
                if m == mod and u.segment(lo) == u.segment(hi) == u.cs[off]}

    def check_ems_keep(self) -> None:
        """An ems-ds.csv keep row (entry, RETF) is a far function in guarded code
        whose RETF needs no exit check: it writes no DS, so DS at the RETF is its
        caller's, and only guarded code calls it, which the RETF returns into."""
        writes_ds = ("lds", "pop", "mov")
        for (mod, ret), entry in self.ems_keep.items():
            u = self.units[mod]
            why = f"ems-ds.csv: {mod} keep {entry:05X}-{ret:05X}"
            if ret not in u.insns or u.insns[ret].op != "retf":
                raise LowerError(f"{why}: last is no RETF")
            if entry not in u.insns or self.ems_kind(mod, entry) != "guard" or self.ems_kind(mod, ret) != "guard" \
                    or any(lo <= entry <= hi and not lo <= ret <= hi for lo, hi, k in self.ems_ds[mod]):
                raise LowerError(f"{why}: not inside one guard range")
            for o in (o for o in u.insns if entry <= o <= ret):
                i = u.insns[o]
                if i.op in writes_ds and getattr(i.operands[0], "name", None) == "ds":
                    raise LowerError(f"{why}: {mod}+{o:05X} {i} writes DS")
            if (mod, entry) in self.dispatch:
                raise LowerError(f"{why}: the entry is a dispatch row")
            seg, ip = u.cs[entry] if entry in u.cs else u.segment(entry), u.ip_of(entry)
            for m, w in self.units.items():
                for o, i in w.insns.items():
                    if i.op in ("callf", "jmpf") and i.operands and isinstance(i.operands[0], Far) \
                            and (i.operands[0].seg, i.operands[0].off) == (seg, ip) \
                            and not (m == mod and self.ems_kind(m, o) == "guard"):
                        raise LowerError(f"{why}: called from {m}+{o:05X} outside guarded code")

    def ems_kind(self, mod: str, off: int) -> str | None:
        return next((k for lo, hi, k in self.ems_ds.get(mod, ()) if lo <= off <= hi), None)

    def vram_listed(self, mod: str, off: int) -> bool:
        return any(lo <= off <= hi for lo, hi in self.vram_ds.get(mod, ()))

    def vram_ctx(self, mod: str, off: int, i, u, cs) -> tuple[bool, bool, bool]:
        """(listed, far transfer inside, last of a range) for vram-ds.csv, its
        ranges shaped as ems-ds.csv's guard ranges: a near RET returns inside,
        so no near call enters from outside and no direct near transfer leaves;
        no indirect near transfer; every other way out is checked (lower.py
        EMS_EXITS, vram_exit)."""
        listed = self.vram_listed(mod, off)
        if i.operands and isinstance(i.operands[0], Rel):
            inside = self.vram_listed(mod, u.off_of(cs, i.operands[0].target, off))
            if listed and not inside or i.op == "call" and inside and not listed:
                raise LowerError(f"vram-ds.csv: {mod}+{off:05X} {i} "
                                 f"{'leaves' if listed else 'enters'} the listed code")
        if not listed:
            return False, False, False
        if i.op in ("jmp", "call") and not isinstance(i.operands[0], Rel):
            raise LowerError(f"vram-ds.csv: {mod}+{off:05X} indirect {i} in listed code")
        far_inside = False
        if i.op in ("callf", "jmpf") and isinstance(i.operands[0], Far) and i.operands[0].seg == cs:
            t = u.off_of(i.operands[0].seg, i.operands[0].off, off)
            far_inside = t is not None and self.vram_listed(mod, t)
        last = any(hi == off for lo, hi in self.vram_ds[mod])
        return True, far_inside, last

    def ctx(self, mod: str, off: int, stats: Counter) -> Ctx:
        u = self.units[mod]
        i = u.insns[off]
        cs = u.cs[off]
        ems_kind = self.ems_kind(mod, off)
        if ems_kind == "restore" and not (i.op == "pop" and getattr(i.operands[0], "name", None) == "ds"):
            raise LowerError(f"ems-ds.csv: {mod}+{off:05X} restore is no POP DS: {i}")
        if i.operands and isinstance(i.operands[0], Rel):
            # a near RET in listed code returns inside it: no near call enters
            # it, no direct near transfer leaves it (jumps in are safe: the
            # pages of a DS at the frame are live outside, or guarded)
            t = u.off_of(cs, i.operands[0].target, off)
            inside = self.ems_kind(mod, t) == "guard"
            if ems_kind == "guard" and not inside or i.op == "call" and inside and ems_kind != "guard":
                raise LowerError(f"ems-ds.csv: {mod}+{off:05X} {i} "
                                 f"{'leaves' if ems_kind == 'guard' else 'enters'} the guarded code")
        far_inside = False
        if ems_kind == "guard" and i.op in ("callf", "jmpf") and isinstance(i.operands[0], Far):
            t = u.off_of(i.operands[0].seg, i.operands[0].off, off) if i.operands[0].seg == cs else None
            far_inside = t is not None and self.ems_kind(mod, t) == "guard"
        far_inside = far_inside or (mod, off) in self.ems_keep   # returns into guarded code
        exit_after = ems_kind == "guard" and any(hi == off for lo, hi, k in self.ems_ds[mod] if k == "guard")
        if ems_kind == "guard" and i.op in ("jmp", "call") and not isinstance(i.operands[0], Rel):
            raise LowerError(f"ems-ds.csv: {mod}+{off:05X} indirect {i} in guarded code")
        vram_ds, vram_far_inside, vram_exit_after = self.vram_ctx(mod, off, i, u, cs)

        def near(ip):
            t = u.off_of(cs, ip, off)
            if t in u.insns:
                return label(mod, t)
            if t in u.smc_entries:
                return smc_label(mod, t)
            return None

        site = u.far_targets.get(off)

        def far(key):
            if key in far_map:
                return far_map[key]
            if site:
                return label(*site) if self.node_insn(site) else smc_label(*site)
            return stop_label(mod, off)

        far_map = {}
        near_t, far_t, smc_t = (), (), set()
        sw, tr = self.indirect.get((mod, off), ([], []))
        if i.op in ("jmp", "call") and not isinstance(i.operands[0], Rel):
            near_t = tuple(u.ip_of(o) for m, o in sw + tr if m == mod and not self.region(m, o))
            smc_t = self.near_walks(mod, off)
        if i.op in ("jmpf", "callf") and not isinstance(i.operands[0], Far):
            keys, shared = [], set()
            for m, o in sw + tr:
                if m not in self.units or o not in self.units[m].insns:
                    continue
                k = (cs_expr(self.units[m].cs[o], m), self.units[m].ip_of(o))
                if k in far_map and far_map[k] != label(m, o):
                    shared.add(k)
                far_map[k] = label(m, o)
                keys.append(k)
            # Overlays loaded in one area share CS:IP (dispatch_rows): such a
            # target is the resident overlay's, which rt_dispatch_far picks.
            if shared and (bool(sw) or (mod, off) in self.irq_hooks):
                raise LowerError(f"{mod}+{off:05X}: a complete far target set shares CS:IP "
                                 f"between overlays ({sorted(shared)})")
            far_t = tuple(dict.fromkeys(k for k in keys if k not in shared))
            for k in shared:
                del far_map[k]
        if mod not in self.fixups:
            self.fixups[mod] = sorted(u.module.fixups)
        fx = self.fixups[mod]
        k = bisect.bisect_left(fx, off)
        rel = frozenset(f - off for f in fx[k:k + i.size] if f < off + i.size)
        return Ctx(cs=cs_expr(cs, mod), label=label(mod, off), reloc=rel, near=near, far=far,
                   loadseg=loadseg(mod),
                   near_targets=near_t, complete=bool(sw) or (mod, off) in self.irq_hooks or (mod, off) in self.irq_stops,
                   far_targets=() if (mod, off) in self.irq_stops else far_t,
                   smc_targets=tuple(sorted((u.ip_of(lo), u.ip_of(hi), walk_label(mod, lo))
                                            for lo, hi in smc_t)),
                   code_regions=self.code_regions(cs, mod), seg_limit=self.smc_limit, seg_lo=self.smc_seg_lo,
                   seg_repeat=label(mod, off) in self.seg_repeat,
                   program=True, vram=mod in VRAM_MODULES, ems=EMS, atomic_carry=mod == DRIVER,
                   manager=PLINK and off in u.manager_calls, ega=mod in EGA_MODULES,
                   ems_ds=ems_kind == "guard", ems_restore=ems_kind == "restore",
                   ems_far_inside=far_inside, ems_exit_after=exit_after,
                   vram_ds=vram_ds, vram_far_inside=vram_far_inside, vram_exit_after=vram_exit_after,
                   driver_call=mod == M.ROOT and off in self.driver_jumps, ret_mismatch=RM,
                   far_ret_mismatch=RMF,
                   ret_jump=(u.ip_of(self.ret_jumps[(mod, off)]) if (mod, off) in self.ret_jumps else None),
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
        """A guarded copy's instruction (R6): targets in the component stay in
        the copy, [bp+d] is direct, a divide error re-executes in the exact code."""
        c = self.ctx(mod, off, stats)
        u, nodes, near = self.units[mod], self.comps[comp][2], c.near
        cs = u.cs[off]

        def near_copy(ip):
            t = u.off_of(cs, ip, off)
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
                 comp: int | None = None) -> tuple[list[str], bool]:
        """One run (exact, or in component `comp`'s copy): its lines and whether it
        ends without falling through. Poll stubs and out-of-line code go to `stubs`."""
        u = self.units[mod]
        insns = [u.insns[o] for o in run]
        lives = [self.live_out[(mod, o)] for o in run]
        taken = [self.taken_live((mod, o)) for o in run]
        leaders = {k for k, o in enumerate(run) if (mod, o) in self.leaders}
        ctx = ((lambda k: self.ctx(mod, run[k], stats)) if comp is None
               else (lambda k: self.copy_ctx(mod, run[k], stats, comp)))
        fences = {k + 1 for k, o in enumerate(run)
                  if (comp is None and (mod, o) in self.guard_at)
                  or (comp is not None and u.insns[o].op in region.REGUARD)}
        hooks = {k for k, o in enumerate(run) if (mod, o) in self.diagnostic_hooks or (mod, o) in self.hle
                 or (mod, o) in self.hle_resumes or (mod, o) in self.entry_of}
        try:
            lws = plan(insns, lives, leaders, ctx, program=True, fences=fences, taken=taken, hooks=hooks)
        except LowerError as e:
            raise LowerError(f"{mod}+{run[0]:05X} run: {e}") from None
        lab = label if comp is None else copy_label
        lines: list[str] = []
        starts: list[int] = []      # each instruction's first line

        def visit(o):   # D8 poll point
            assert (mod, o) in self.leaders, (mod, o)
            always = self.sync.get((mod, o)) == "if" or (mod, o) in self.prod_polls
            lines.extend(poll(lab(mod, o), always))
            stub = poll_stub(lab(mod, o), u.ip_of(o), cs_expr(u.cs[o], mod), always, (mod, o) in self.loops)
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
            row, index = self.entry_of.get((mod, o), ((mod, o), 0))
            resumes = self.compute_resumes.get(row) if (mod, o) in self.hle or index else None
            if resumes:
                _, service = self.hle[row]
                if row in self.compute_entries:
                    lines.append(f"\tmoveq #{index},d7")
                lines += compute.hook(service, f"{lab(mod, o)}_cx", cs_expr(u.cs[o], mod))
                targets = [self.compute_resume(x, f"{lab(mod, o)}_cr{k}", stubs)
                           for k, x in enumerate(resumes)]
                stubs += compute.resume_dispatch(f"{lab(mod, o)}_cx", targets, hx(u.ip_of(o)))
                stats["HLE hook"] += 1
            elif (mod, o) in self.hle:
                resume, service = self.hle[(mod, o)]
                if (mod, o) in self.compute_rows:
                    target = self.compute_resume(resume, f"{lab(mod, o)}_cr", stubs)
                    lines += compute.hook(service, target, cs_expr(u.cs[o], mod))
                else:
                    lines += [f"\tmove.w {GREG[a]},{d}" for a, d in zip(self.hle_args[(mod, o)], ("d7", "d6"))]
                    lines += [f"\tjsr {service}", f"\tbne {label(*resume)}"]
                stats["HLE hook"] += 1
            if ((mod, o) in self.hle or (mod, o) in self.hle_resumes or (mod, o) in self.entry_of) \
                    and lw.ccr_only:
                raise LowerError(f"{mod}+{o:05X}: HLE hook where the CCR holds live flags")
            if (mod, o) in self.loop_heads:
                visit(o)
            lines.extend(lw.out)
            stubs += lw.cold
            if lw.ccr_only:
                self.ccr_only[lab(mod, o)] = set(lw.ccr_only)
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
            nxt = last + i.size + (2 if PLINK and last in u.manager_calls else 0)
            if nxt not in u.insns:
                lines.append(f"\tbra {smc_label(mod, nxt) if nxt in u.smc_entries else stop_label(mod, last)}")
                closed = True
            elif comp is not None:
                lines.append(f"\tbra{SIZED} {label(mod, nxt)}")
                closed = True
        return lines, closed

    def outline_cold(self, mod: str, run: list[int], starts: list[int], lines: list[str],
                     stubs: list[str], at: int, stats: Counter) -> tuple[list[str], bool]:
        """R27: a jcc listed in annotations/outline.csv (tools/outline_sites.py: the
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
        if mod not in self.offsets:     # once per module (setdefault would sort each call)
            self.offsets[mod] = sorted(u.insns)
        offs = self.offsets[mod]
        nxt = bisect.bisect_right(offs, run[-1])
        place = {}
        if u.insns[run[-1]].op in TERMINAL and nxt < len(offs):
            pos[offs[nxt]] = len(run)   # the next run starts at the target
            if mod not in self.run_last:   # once per module (setdefault would rebuild it)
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

    def module_text(self, mod: str) -> tuple[list[str], Counter]:
        u = self.units[mod]
        stats = Counter()
        lines: list[str] = []
        stubs: list[str] = []  # poll stubs, cold code: after the next run that cannot fall through
        copies: list[int] = []  # guarded copies (R6), placed there too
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

        for run in self.runs(mod):
            start = len(lines)
            text, closed = self.run_text(mod, run, stats, stubs)
            lines += text
            copies += [self.guard_at[(mod, o)] for o in run if (mod, o) in self.guard_at
                       and self.guard_at[(mod, o)] not in copies]
            place(start, closed)
            if closed:
                start = len(lines)
                lines += stubs      # outlined ranges (R27) may hold return checks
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
            lo, _ = self.region(mod, off)
            lines += [f"{smc_label(mod, off)}:\t; self-modified code (D16)",
                      f"\tmove.l #{hx(u.ip_of(off))},d7", f"\tbra {walk_label(mod, lo)}"]
        for (m, lo, hi), forms in sorted(self.smc_forms.items()):
            if m == mod:
                if u.ip_of(lo) > u.ip_of(hi) or u.segment(lo) != u.segment(hi):
                    raise LowerError(f"{mod}+{lo:05X}: self-modified region crosses a segment")
                lines += smc.walk(walk_label(mod, lo), cs_expr(u.segment(lo), mod), u.ip_of(lo),
                                  u.ip_of(hi), forms, self.smc_window)
                stats["self-modified walk"] += 1
        stops = {w.strip("()") for x in lines for w in x.replace(",", " ").split()
                 if w.endswith("_stop")}
        for s in sorted(stops):
            off = int(s.split("_")[1], 16)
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
        stats["guest instructions"] += len(u.insns)
        stats["68k lines"] += sum(1 for x in lines if x.startswith("\t"))
        return lines, stats

    def unit_aliases(self, mod: str) -> list[str]:
        """assembly_units: the cell cache's entry point aliases (WALK_ALIASES) if its
        walk is this module's: they go to the module file's unit head (gen.py unit_heads)."""
        if len(self.cells) != 1 or not any(walk_label(m, lo) == self.cells[0][0]
                                           for m, lo, _ in self.smc_forms if m == mod):
            return []
        return [f"{a}\tequ\t{self.cells[0][0]}{x}" for a, x in WALK_ALIASES if x in WALK_CODE]
