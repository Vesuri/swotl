"""`make gen`: translate every in-scope module.

Output per module `build/gen/<module>.ir` (decoded IR listing) and
`build/gen/<module>.s` (68020, Motorola syntax, translator/emit.py), plus
`build/gen/support.s` (flag/BCD helpers) and `build/gen/program.s` (assembly root:
state equates, runtime xrefs, module includes, dispatch table); never edited by hand
(G1). Header: generator version (port.VERSION), SHA-256 of the inputs (translator
sources, port/ and the image model, annotations/ with prose columns as presence only,
the module file) and of the body.
Alignment pads (emit.align) are sized here: the program is assembled
with vasm and pads grown in two-byte steps until every requested residue
is verified in the assembled object. Nonconvergence fails generation.
Prints the audit (spills, flag materializations, dispatcher exits, stop
sites, return checks) against tests/audit.csv, where a count above its
expected value fails, and the coverage report (G6): executed instruction
starts of the trace corpus as translated / self-modified (not yet
lowered) / HLE / unclassified; unclassified ones fail. Writes
build/gen/irq-footprint.csv (translator/irq.py, the footprint proof); a
footprint violation fails generation.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import csv
from collections import Counter

from . import cfg, emit, image, irq, port, support
from .sem import lift

VERSION = port.VERSION
# translator/irq.py's footprint proof of the game's handlers (the asynchronous interrupt
# option): it writes irq-footprint.csv and gives the sync points.
IRQ_PROOF = port.OPTIONS["interrupts"] == "async"
AUDIT = image.REPO / "tests/audit.csv"
SUPPORT = "support"
POLLS = "poll-points.csv"
HOLD = "irq-hold.csv"
OUTLINE = "outline-sites.csv"
DROPPED = "compute-dropped.csv"
FOOTPRINT = "irq-footprint.csv"
PROGRAM = "program"  # assembly root: equates, runtime xrefs, includes, dispatch table
OUT = image.REPO / "build/gen"
M = image.M


def inputs_digest(module: str) -> str:
    h = hashlib.sha256()
    files = sorted(f for f in Path(__file__).resolve().parent.rglob("*.py") if "__pycache__" not in f.parts) + port.files()
    files += sorted(image.ANNOTATIONS.glob("*.csv"))
    if module not in (SUPPORT, PROGRAM):
        files.append(M.module_path(module))
    for f in files:
        h.update(rel(f).encode() + b"\0")
        h.update(digest_bytes(f))
    return h.hexdigest()


def rel(f: Path) -> str:
    """A digested file's name: project-relative, the translator's as translator/NAME
    wherever the tree is (vendored or canonical)."""
    f = Path(f)
    if f.resolve().parent == Path(__file__).resolve().parent:
        return f"translator/{f.name}"
    return f.relative_to(image.REPO).as_posix()


# Prose columns the generator reads only for presence (emit.py: a
# compute row needs a reason and an oracle): their text is digested as present or
# absent, so editing it leaves the generated files fresh.
PROSE = {"hle.csv": ("reason", "oracle")}


def digest_bytes(f) -> bytes:
    cols = PROSE.get(f.name) if f.parent == image.ANNOTATIONS else None
    if not cols:
        return f.read_bytes()
    with f.open(newline="") as fh:
        rows = list(csv.reader(fh))
    at = [rows[0].index(c) for c in cols]
    for r in rows[1:]:
        for i in at:
            if i < len(r):
                r[i] = "1" if r[i] else ""
    return "\n".join("\0".join(r) for r in rows).encode()


def header(module: str, body: bytes) -> bytes:
    return (f"; {VERSION}\n; module {module}\n; inputs {inputs_digest(module)}\n"
            f"; body {hashlib.sha256(body).hexdigest()}\n").encode()


def listing(u: cfg.Unit) -> bytes:
    out = []
    for off in sorted(u.smc_entries):
        out.append(f"; self-modified entry {u.name}+{off:05X} ({u.smc_entries[off]})")
    for off in sorted(u.insns):
        n = u.insns[off]
        out.append(f"{u.name}+{off:05X} {u.cs[off]:04X}:{n.ip:04X} {n.raw.hex():<14} {n}")
        if off in u.manager_calls:
            out.append(f"    ; PLINK manager call, overlay {u.manager_calls[off]}")
            continue
        out.extend(f"    {o}" for o in lift(n))
    return ("\n".join(out) + "\n").encode()


VASM = os.environ.get("VASM") or str(Path.home() / ".local/vasmm68k_mot")
PAD_ROUNDS = 64


def symbols(elf: bytes) -> dict[str, int]:
    """Symbol values of a big-endian ELF32 object (section offsets): the symbols it defines,
    not those it imports (SHN_UNDEF, value 0)."""
    shoff, = struct.unpack(">I", elf[32:36])
    shentsize, shnum = struct.unpack(">HH", elf[46:50])
    secs = [struct.unpack(">10I", elf[shoff + k * shentsize:shoff + k * shentsize + 40])
            for k in range(shnum)]
    out = {}
    for sec in (x for x in secs if x[1] == 2):      # SHT_SYMTAB
        strtab = secs[sec[6]][4]
        for k in range(sec[5] // 16):
            name, value = struct.unpack(">II", elf[sec[4] + 16 * k:sec[4] + 16 * k + 8])
            shndx, = struct.unpack(">H", elf[sec[4] + 16 * k + 14:sec[4] + 16 * k + 16])
            if shndx == 0:                                  # SHN_UNDEF: an import
                continue
            end = elf.index(b"\0", strtab + name)
            out[elf[strtab + name:end].decode()] = value
    return out


def pad(texts: dict[str, list[str]], stats: Counter) -> None:
    """Size the alignment pads (emit.ALIGN) of the module texts in place: assemble,
    set each pad so the label after it lands on its residue, assuming the code
    after it moves with it, and repeat. Grow monotonically: toggling 0/2 can
    oscillate when adding the pad also widens a branch across it. In that
    case four bytes are needed. Never publish unverified final padding."""
    marks, label = [], {}
    for f, lines in texts.items():
        for k, x in enumerate(lines):
            if x.startswith(emit.ALIGN):
                r, label[(f, k)] = x[len(emit.ALIGN):].split()
                marks.append((f, k, int(r)))
    if not marks:
        return
    size = {(f, k): 0 for f, k, _ in marks}
    with tempfile.TemporaryDirectory() as tmp:
        for _ in range(PAD_ROUNDS):
            for f, lines in texts.items():
                (Path(tmp) / f).write_text("\n".join(lines) + "\n")
            if widen_out_of_range(texts, tmp, stats):
                continue
            at = symbols((Path(tmp) / "p.o").read_bytes())
            shift, off = 0, 0
            for f, k, r in sorted(marks, key=lambda m: at[label[m[:2]]]):
                if (at[label[(f, k)]] + shift) % 4 != r:
                    new = size[(f, k)] + 2
                    shift += new - size[(f, k)]
                    size[(f, k)] = new
                    texts[f][k] = f"\tds.b\t{new}\t; align {r} {label[(f, k)]}"
                    off += 1
            if not off:
                break
        else:
            raise RuntimeError(f"alignment did not converge after {PAD_ROUNDS} assemblies")
    stats["aligned label"] = len(marks)
    stats["alignment missed"] = off


OUT_OF_RANGE = re.compile(r'^error 2029 in line (\d+) of "([^"]+)": branch destination out of range')
WIDER = {".s": ".w", ".w": ".l"}


def widen_out_of_range(texts: dict[str, list[str]], tmp: str, stats: Counter) -> bool:
    """Assemble the production image in tmp; widen each sized branch vasm reports out
    of range (the pads grew the gap past the sync image's size) one step. True when
    one was widened (assemble again); a failure of any other kind raises."""
    r = subprocess.run([VASM, "-quiet", "-m68020", "-Felf", "-x", "-nowarn=62", "-o", "p.o",
                        "program.s"], cwd=tmp, capture_output=True, text=True)
    if r.returncode == 0:
        return False
    hits = [OUT_OF_RANGE.match(x) for x in r.stdout.splitlines() + r.stderr.splitlines()]
    hits = [h for h in hits if h]
    widened = 0
    for h in hits:
        lines, k = texts.get(h.group(2)), int(h.group(1)) - 1
        m = SIZED.match(lines[k]) if lines is not None and k < len(lines) else None
        if m and m.group(2) in WIDER:
            lines[k] = f"\t{m.group(1)}{WIDER[m.group(2)]}{m.group(3)}"
            widened += 1
    if not hits or widened != len(hits):
        sys.stderr.write(r.stdout + r.stderr)
        raise subprocess.CalledProcessError(r.returncode, r.args)
    stats["branch widened across a pad"] += widened
    return True


SIZED = re.compile(r"^\t(b(?:ra|eq|ne|lt|gt|le|ge|cc|cs|hi|ls|mi|pl|vc|vs))(\.[sw])(\s.*)$")
UNSIZED = re.compile(r"^\t(b(?:ra|eq|ne|lt|gt|le|ge|cc|cs|hi|ls|mi|pl|vc|vs))\s+([\w.]+)\s*(;.*)?$")
LISTED = re.compile(r"^[0-9A-F]{2}:[0-9A-F]{8} ([0-9A-F]+)\s+(\d+): ")
SUFFIX = {2: ".s", 4: ".w", 6: ".l"}


def sync_only_gap(lines: list[str], k: int, target: str) -> bool:
    """Only sync-image blocks, labels and comments lie between line k and `target`'s
    label, and at least one block: production branches to the next line there."""
    j, sync = k + 1, False
    while j < len(lines):
        x = lines[j].strip()
        if x == f"ifd {emit.SYNC_SYMBOL}":
            while j < len(lines) and lines[j].strip() != "endif":
                j += 1
            j, sync = j + 1, True
            continue
        if not emit.skippable(lines[j]):
            return False
        if emit.LABEL_ONLY.match(lines[j]) and lines[j].split(":")[0] == target:
            return sync
        j += 1
    return False


def sync_sizes(texts: dict[str, list[str]], modules: list[str], stats: Counter) -> None:
    """Give each unsized branch of the module texts the size vasm chooses for it in
    the sync image, so production assembles with fixed branch sizes: vasm 1.9 can run
    out of passes sizing the production image (large modules with guarded copies),
    while the sync image converges. Production removes only
    sync-image code (`ifd` the sync symbol), so its distances are no longer and each size
    stays in range; the sync image assembles as vasm sized it. Left unsized: a branch
    vasm dropped (no bytes) and one whose gap is sync-only (production: next line)."""
    with tempfile.TemporaryDirectory() as tmp:
        for f, lines in texts.items():
            (Path(tmp) / f).write_text("\n".join(lines) + "\n")
        subprocess.run([VASM, "-quiet", "-m68020", "-Felf", "-x", "-nowarn=62", f"-D{emit.SYNC_SYMBOL}=1",
                        "-L", "p.lst", "-Lnf", "-o", "p.o", "program.s"], cwd=tmp, check=True)
        size, src = {}, None
        with open(Path(tmp) / "p.lst") as lst:
            for x in lst:
                if x.startswith("Source: "):
                    src = x[len("Source: "):].strip().strip('"')
                    continue
                m = LISTED.match(x)
                if m and src in modules:
                    size[(src, int(m.group(2)) - 1)] = len(m.group(1)) // 2
    for f in modules:
        lines = texts[f]
        for k, x in enumerate(lines):
            m = UNSIZED.match(x)
            if not m:
                continue
            n = size.get((f, k))
            if n not in SUFFIX or sync_only_gap(lines, k, m.group(2)):
                stats["branch left to vasm"] += 1
                continue
            lines[k] = f"\t{m.group(1)}{SUFFIX[n]} {m.group(2)}" + (f"\t{m.group(3)}" if m.group(3) else "")
            stats["branch sized from the sync image"] += 1


def write(out: Path, file: str, module: str, body: bytes) -> None:
    (out / file).write_bytes(header(module, body) + body)


def generate(out: Path, program: emit.Program | None = None) -> tuple[dict[str, cfg.Unit], Counter, dict[str, Counter]]:
    units = program.units if program is not None else cfg.build()
    out.mkdir(parents=True, exist_ok=True)
    proof = None
    if program is None and units and IRQ_PROOF:
        # The footprint proof on the program with loop heads only gives the
        # sync points (irq.Proof.sync_points); they are leaders of the generated one
        proof = irq.prove(emit.Program(units, sync={}), gen=True)
    prog = program if program is not None else emit.Program(
        units, sync=proof.sync_points() if proof else {}, held=proof.held if proof else set())
    total, per = Counter(), {}
    files: list[str] = []
    texts: dict[str, list[str]] = {}
    for name, u in units.items():
        if not u.insns and not u.smc_entries:
            continue  # a data-only module (DGROUP): no code
        write(out, f"{name}.ir", name, listing(u))
        lines, stats = prog.module_text(name)
        texts[f"{name}.s"] = lines
        files.append(f"{name}.s")
        per[name] = stats
        total.update(stats)
    files.append("support.s")
    texts["support.s"] = support.HELPERS.rstrip("\n").split("\n")
    texts["program.s"] = (support.equates() + prog.program_text(files)).rstrip("\n").split("\n")
    pads = Counter()
    if port.variant("sync_sizes"):
        sync_sizes(texts, files[:-1], pads)
        print(f"branches sized from the sync image {pads['branch sized from the sync image']}, "
              f"left to vasm {pads['branch left to vasm']}")
    pad(texts, pads)
    if pads["aligned label"]:
        print(f"aligned labels {pads['aligned label']}, missed {pads['alignment missed']}; "
              f"branches widened across a pad {pads['branch widened across a pad']}")
    total.update(pads)
    for f in files[:-1]:
        write(out, f, f.removesuffix(".s"), ("\n".join(texts[f]) + "\n").encode())
    write(out, "support.s", SUPPORT, support.HELPERS.encode())
    write(out, "program.s", PROGRAM, (support.equates() + prog.program_text(files)).encode())
    # the state-block equates for the native compute rows (compute_native.s)
    write(out, "equates.i", PROGRAM, support.equates().encode())
    # sync points for the reference tracer: the reference emulator takes
    # hardware interrupts only there, so the host can replay them exactly
    (out / POLLS).write_text("module,offset,kind\n" + "".join(
        f"{m},0x{o:05x},{prog.sync[(m, o)]}\n" for m, o in sorted(prog.loop_heads)))
    # the loop heads each compute row takes out of the sync set (a host lockstep
    # defers the reference's interrupts there to the row's end); `shared`: code
    # outside the row also reaches the head, and loses its poll there
    (out / DROPPED).write_text("row_module,row_offset,module,offset,shared\n" + "".join(
        f"{r[0]},0x{r[1]:05x},{m},0x{o:05x},{int((m, o) in prog.compute_shared.get(r, ()))}\n"
        for r, hs in sorted(prog.compute_dropped.items()) for m, o in sorted(hs)))
    shared = sum(len(hs) for hs in prog.compute_shared.values())
    if shared:
        print(f"compute rows: {shared} dropped loop heads also reached from outside their row "
              f"(those callers do not poll there; {DROPPED} column shared)")
    # the sync instructions emitted under rt_irq_hold (irq.Proof.check_atomic)
    (out / HOLD).write_text("module,offset\n" + "".join(f"{m},0x{o:05x}\n" for m, o in sorted(prog.held)))
    # outline sites for the port's outline tool: jcc, its fall-through range, target,
    # the instruction after whose run the range goes
    (out / OUTLINE).write_text("label,first,last,target,ends,place,outlined\n" + "".join(
        f"{lab},{a},{b},{t},{int(e)},{pl},{int(on)}\n"
        for lab, (a, b, t, e, pl, on) in sorted(prog.outline_sites.items())
        if not port.variant("outline_unfused") or lab not in prog.fused_jumps))
    if proof is not None:
        # The IRQ0 handler's footprint and every main-code access classified
        # against it (translator/irq.py); a violation fails generation
        (out / FOOTPRINT).write_text("kind,class,first,last,access,where\n"
                                     + "".join(r + "\n" for r in proof.rows()))
        print(proof.summary())
    return units, total, per


AUDITED = emit.LOWER_AUDITED + (("guarded copy audit excess",) if port.variant("audit_copies_apart") else ())


def audit(total: Counter, per: dict[str, Counter]) -> int:
    expected = {}
    if AUDIT.exists():     # no tests/audit.csv: every audited counter is expected 0
        with AUDIT.open() as f:
            expected = {r["counter"]: (int(r["expected"]), r["reason"]) for r in csv.DictReader(f)}
    cols = ("guest instructions", "68k lines", "CCR fused", "flag store", "flag merge",
            "flag load", "return check", "dispatcher exit", "stop_unknown site")
    print(f"{'module':13}" + "".join(f"{c.split()[0][:10]:>11}" for c in cols))
    for name, st in per.items():
        print(f"{name:13}" + "".join(f"{st[c]:11}" for c in cols))
    bad = 0
    for c in sorted(set(AUDITED) | set(expected)):
        want, why = expected.get(c, (0, "not in tests/audit.csv"))
        got = total[c]
        mark = "FAIL" if got > want else "ok" if got == want else "below (update tests/audit.csv)"
        bad += got > want
        print(f"audit {c:28} {got:7} expected {want:7} {mark}: {why}")
    if port.variant("audit_copies_apart"):
        print(f"guarded copies {total['guarded copy']}: {total['audited events in guarded copies']} "
              "audited events, outside the totals above, each matched in the exact code")
    return bad


def coverage(units: dict[str, cfg.Unit]) -> int:
    traces = M.runs()
    executed = M.executed(traces)
    smc = image.smc_regions()
    hle = image.rows("hle.csv")
    stubs = port.OPTIONS["overlays"] == "stubs"
    print(f"{'module':13} {'executed':>9} {'translated':>10} {'self-mod':>9} {'HLE':>5} {'unclass':>8}")
    bad = 0
    for name, u in units.items():
        starts = executed.get(name, set())
        tr = sm = hl = un = 0
        for off in starts:
            if any(lo <= off <= hi for lo, hi in smc.get(name, ())) or \
                    stubs and name == M.ROOT and M.STUBS[0] <= off < M.STUBS[1]:
                sm += 1     # a self-modified region or an overlay stub cell (two forms)
            elif any(r["module"] == name and int(r["first"], 16) <= off <= int(r["last"], 16)
                     for r in hle):
                hl += 1
            elif off in u.insns:
                tr += 1
            else:
                un += 1
        bad += un
        if starts:
            print(f"{name:13} {len(starts):9} {tr:10} {sm:9} {hl:5} {un:8}")
    print(f"HLE table entries: {len(hle)}; traces: {len(traces)} (counts are instruction starts)")
    for msg in port.hook("coverage_checks")(traces):     # the port's own coverage rules
        print(msg)
        bad += 1
    return bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--no-coverage", action="store_true")
    ap.add_argument("--fresh", action="store_true",
                    help="generate nothing: exit 1 unless every module in --out is generated from the "
                         "current inputs (a ledger --tool: a stale build/gen stops a check)")
    args = ap.parse_args()
    if args.fresh:
        from . import fresh
        return fresh.main(args.out, inputs_digest)
    units, total, per = generate(args.out)
    failed = audit(total, per)
    if args.no_coverage:
        return 1 if failed else 0
    bad = coverage(units)
    if bad:
        print(f"{bad} executed instructions unclassified")
    return 1 if bad or failed else 0


if __name__ == "__main__":
    sys.exit(main())
