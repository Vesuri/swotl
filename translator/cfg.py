"""Recursive descent over a scope of modules with the translator's own decoder.

A recursive descent over stub-managed overlays and loaded drivers, with one unit per
module. `build()` covers image.SCOPE (68020 generation) unless given another
scope; the decoder and IR checks use image.X86_SCOPE.

Code ranges (the model's `code_ranges`): the root (its offsets 0..ROOT_CODE_END),
each overlay (its code at its image offsets, relocated at load segment 0) and the
loaded entry of each driver. A root instruction runs with the highest root code
segment at or below it; an overlay with the paragraph of its image offset (its run-time
buffer segment is dynamic), so IP 0 is its first byte; a driver with
CS 0 and IP 0 at its entry's first byte.

Seeds (all from annotations/ and the images, no traces): the MZ entry, every stub entry
(the overlay's entry k), `entries.csv` (the sweep's start-up table, far pointers, the
functions after a RETF, the driver entry tables, the interrupt handlers), `runtime.csv`,
and the switch and traced targets of `indirect.csv`. Follows fall-through and direct
near and far transfers; stops at returns and indirect jumps, after a near call to a
routine of `noreturn.csv`, and after an indirect near call whose `indirect.csv` targets
(switch and traced, `(isr)` aside) are all `noreturn.csv` routines (a site without
targets, or with any other, falls through). A far target in a stub segment at an entry (20h + 5k) is the
overlay's entry k (`stub_calls` keeps the stub cell it goes through, emit.py); in a root code segment, the root; anything else (no literal far
transfer in a driver; `jmp far FFFF:0000` in the root) is not followed. A start is
reached with one CS; a seed without one takes the CS its runtime.csv row names, else
its unit's (Unit.segment). Self-modified regions (image.guard_forms and
walk_forms):
- a region the image holds one form of (its longest form fills it) is decoded as code
  behind an entry guard (`Unit.guards`, emit.py): flow may enter it only at its first
  byte; each other form's successors are followed, and a template form's
  (`@OFFSET+LEN`) code is decoded where the original holds it (position-independent:
  no near transfer leaves it, no call);
- any other region is a cell walk (smc.py), never decoded: flow into it is recorded as
  an entry of the region (`smc_entries`).
Two-form cells: the Miles sound library's hidden IRET (the `CF` byte of
`80 CF 00 0E E8 FA FF`, reached by the call after it) and a start inside the immediate
of `test al/ax,imm` that ends where the TEST ends are starts inside another instruction
(`Unit.hidden`). Overlaps, flow outside its code range, undecodable bytes, two CS values
for one start and far targets at a stub offset that is no entry raise CfgError (all of
them, at the end).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import image, port
from .decode import DecodeError, Far, Insn, Rel, decode

M = image.M
HIDDEN_IRET = b"\x80\xcf\x00\x0e\xe8\xfa\xff"
TRANSFERS = ("jmp", "jmpf", "jcc", "call", "callf", "ret", "retf", "iret", "loop", "loope",
             "loopne", "jcxz", "int", "int3", "into", "hlt")


class CfgError(Exception):
    pass


@dataclass
class Unit:
    name: str
    module: M.Module
    ranges: list                                                # M.CodeRange of the module
    root_segs: list[int]
    insns: dict[int, Insn] = field(default_factory=dict)
    cs: dict[int, int] = field(default_factory=dict)          # offset -> CS link paragraph
    manager_calls: dict[int, str] = field(default_factory=dict)  # a PLINK-style manager's calls
    smc_entries: dict[int, str] = field(default_factory=dict)  # region entry -> reason
    far_targets: dict[int, tuple[str, int]] = field(default_factory=dict)  # site -> (module, offset)
    stub_calls: dict[int, tuple[int, int]] = field(default_factory=dict)  # site -> (stub, entry k)
    seeds: dict[int, str] = field(default_factory=dict)
    guards: dict[int, tuple[int, list[str]]] = field(default_factory=dict)  # lo -> (hi, forms)
    hidden: dict[int, int] = field(default_factory=dict)      # two-form cell -> its host

    @property
    def bases(self) -> list[int]:
        return sorted(set(self.root_segs if self.name == M.ROOT else []) |
                      {r.base for r in self.ranges if r.base is not None})

    def range_at(self, off: int):
        return next((r for r in self.ranges if r.has(off)), None)

    def segment(self, off: int) -> int:
        """CS of an entry seeded without one (module docstring)."""
        r = self.range_at(off)
        if r is None:
            raise CfgError(f"{self.name}+{off:05X}: outside every code range")
        if r.base is not None:
            return r.base
        return max(b for b in self.root_segs if b * 16 <= off)

    def ip_of(self, off: int) -> int:
        seg = self.cs[off] if off in self.cs else self.segment(off)
        return self.module.to_link(off) - seg * 16

    def off_of(self, seg: int, ip: int) -> int:
        return self.module.from_link(seg * 16 + ip)


def stub_entries() -> list[tuple[str, int, str, int]]:
    return [(M.ROOT, o.code + e, f"stub {o.stub >> 4:04X} entry {k}", o.code >> 4)
            for o in image.overlays() for k, e in enumerate(o.entries)]


def seeds(mods: dict[str, M.Module], scope=None) -> list[tuple[str, int, str]]:
    """Seeds without a CS (the dispatch rows of emit.py; build() adds the stub entries)."""
    scope = image.SCOPE if scope is None else scope
    out = [(M.ROOT, M.entry(), "MZ entry")]
    for r in image.rows("entries.csv"):
        out.append((r["module"], int(r["offset"], 16), r["reason"]))
    for r in image.rows("runtime.csv"):
        out.append((r["module"], int(r["offset"], 16), f"runtime {r['name']}"))
    for r in image.rows("indirect.csv"):
        site = f"{r['module']}+{r['offset']}"
        for col in ("switch_targets", "traced_targets"):
            for t in r[col].split():
                if t == "(isr)":
                    continue
                mod, off = t.split("+")
                out.append((mod, int(off, 16), f"{col[:-8]} {site}"))
    return [s for s in out if s[0] in scope]


def noreturn_calls(noreturn: set) -> set[tuple[str, int]]:
    """indirect.csv sites whose targets (switch and traced, `(isr)` aside) are all
    noreturn.csv routines: an indirect call there does not return."""
    out = set()
    for r in image.rows("indirect.csv"):
        targets = [t for col in ("switch_targets", "traced_targets") for t in r[col].split()
                   if t != "(isr)"]
        if targets and all((t.split("+")[0], int(t.split("+")[1], 16)) in noreturn for t in targets):
            out.add((r["module"], int(r["offset"], 16)))
    return out


class _Descent:
    def __init__(self, mods, scope):
        self.mods = mods
        ovls = image.overlays()
        ranges = image.code_ranges(ovls)
        segs = image.root_code_segs()
        self.root_end = image.root_code_end(ranges)
        self.stub_lo, self.stub_hi = image.stubs()
        self.units = {n: Unit(n, mods[n], [r for r in ranges if r.module == n], segs) for n in scope}
        self.stubs = {o.stub >> 4: o for o in ovls}
        self.root_segs = set(segs)
        self.smc = image.walk_regions()
        self.forms = image.walk_forms()
        self.guards = {k: v for k, v in image.guard_forms().items() if k[0] in self.units}
        for (mod, lo, hi), forms in self.guards.items():
            self.units[mod].guards[lo] = (hi, forms)
        self.noreturn = {(r["module"], int(r["offset"], 16)) for r in image.rows("noreturn.csv")}
        self.noreturn_calls = noreturn_calls(self.noreturn)
        # runtime.csv rows name their CS (seg_ip): a routine below a later root code
        # segment (a near target from it) runs with that segment's CS
        self.known_cs: dict[tuple[str, int], int] = {}
        for r in image.rows("runtime.csv"):
            if r["module"] not in self.units or not r.get("seg_ip"):
                continue
            seg, ip = (int(x, 16) for x in r["seg_ip"].split(":"))
            off = int(r["offset"], 16)
            if seg * 16 + ip != mods[r["module"]].to_link(off):
                self.errors.append(f"{r['module']}+{off:05X}: runtime.csv seg_ip {r['seg_ip']} is not its offset")
            self.known_cs[(r["module"], off)] = seg
        self.work: list[tuple[str, int, str, int | None]] = []
        self.body: dict[str, dict[int, int]] = {n: {} for n in scope}  # byte -> start
        self.errors: list[str] = []
        self.templates: list[tuple[str, int, int, int, int]] = []
        self.inside: dict[tuple[str, int], str] = {}   # flow into a guarded region past its first byte

    def seed(self, mod, off, why, cs=None):
        if mod == M.ROOT and self.stub_lo <= off < self.stub_hi:
            # a traced transfer to a stub entry runs the overlay's entry (its far jump)
            o = self.stubs[max(k for k in self.stubs if k * 16 <= off)]
            k, rem = divmod(off - o.stub - 0x20, 5)
            if rem or not 0 <= k < len(o.entries):
                self.errors.append(f"{mod}+{off:05X}: seed in stub {o.stub >> 4:04X} is no entry ({why})")
                return
            off, cs, why = o.code + o.entries[k], o.code >> 4, f"stub {o.stub >> 4:04X} entry {k} ({why})"
        if mod in self.units:
            self.work.append((mod, off, why, cs))
            self.units[mod].seeds.setdefault(off, why)

    def region(self, mod, off):
        return next(((lo, hi) for lo, hi in self.smc.get(mod, ()) if lo <= off <= hi), None)

    def guarded(self, mod, off):
        """The first byte of the guarded region holding mod+off, else None."""
        return next((lo for lo, (hi, _) in self.units[mod].guards.items() if lo <= off <= hi), None)

    def far(self, mod, at, f: Far):
        o = self.stubs.get(f.seg)
        if o is not None:
            k, rem = divmod(f.off - 0x20, 5)
            if rem or not 0 <= k < len(o.entries):
                raise CfgError(f"{mod}+{at:05X}: far target {f} in stub {f.seg:04X} is no entry")
            target, cs = (M.ROOT, o.code + o.entries[k]), o.code >> 4
            self.units[mod].stub_calls[at] = (o.stub, k)
        elif f.seg in self.root_segs and f.seg * 16 + f.off < self.root_end:
            target, cs = (M.ROOT, f.seg * 16 + f.off), f.seg
        else:
            return
        self.units[mod].far_targets[at] = target
        self.seed(*target, f"far {mod}+{at:05X}", cs)

    def run(self):
        while self.work:
            try:
                self.flow(*self.work.pop())
            except CfgError as e:
                self.errors.append(str(e))

    def smc_entry(self, mod, off, why, cs):
        """Flow into a cell-walk region: an entry of the walk, which matches each cell
        at run time (smc.py); its cells end in RET, so no flow leaves it."""
        u = self.units[mod]
        u.smc_entries.setdefault(off, why)
        lo, hi = self.region(mod, off)
        if port.variant("smc_form_switch"):
            self.switch_entry(mod, off, lo, hi, cs)
            return
        for form in self.forms.get((mod, lo, hi), ()):
            n = decode(image.form_bytes(form, u.module.data), 0)
            if n.op in TRANSFERS and n.op not in ("ret", "retf"):
                raise CfgError(f"{mod}+{lo:05X}: walk cell {form} transfers ({n})")

    def switch_entry(self, mod, off, lo, hi, cs):
        """smc_form_switch: flow into a form region at its first byte follows every
        whole-instruction form's successors (emit.py smc_switch_text); `ww` forms are
        the cell walk's."""
        u = self.units[mod]
        if off != lo:
            return
        for form in self.forms.get((mod, lo, hi), ()):
            if "ww" in form:
                continue
            seg = u.segment(off) if cs is None else cs
            n = decode(bytes.fromhex(form), u.module.to_link(off) - seg * 16)
            if lo + n.size != hi + 1:
                raise CfgError(f"{mod}+{off:05X}: form {form} does not fill its region")
            if n.op not in ("ret", "retf", "iret", "hlt", "jmp"):
                self.seed(mod, lo + n.size, f"after form {form} at {mod}+{off:05X}", seg)
            if n.operands and isinstance(n.operands[0], Rel):
                self.seed(mod, u.off_of(seg, n.operands[0].target), f"form {form} at {mod}+{off:05X}", seg)

    def guard_forms(self, mod, lo, seg):
        """A guarded region entered at its first byte: every form other than the image's
        is followed (a whole-instruction form: its successors; a template: its code
        where the original holds it, which must not leave it, check_templates)."""
        u = self.units[mod]
        hi, forms = u.guards[lo]
        ip = u.module.to_link(lo) - seg * 16
        for form in forms:
            code = image.form_bytes(form, u.module.data)
            if form.startswith("@"):
                t = int(form[1:].split("+")[0], 16)
                if u.range_at(t) is None or u.segment(t) != seg:
                    raise CfgError(f"{mod}+{lo:05X}: template {form} outside CS {seg:04X}")
                self.seed(mod, t, f"template {form} of {mod}+{lo:05X}", seg)
                self.templates.append((mod, lo, t, len(code), seg))
                continue
            n = decode(code, ip)
            if n.size != len(code):
                raise CfgError(f"{mod}+{lo:05X}: form {form} is not one instruction")
            ends = n.op in ("ret", "retf", "iret", "hlt", "jmp")
            if n.size != hi - lo + 1 and not ends:
                raise CfgError(f"{mod}+{lo:05X}: form {form} falls through inside its region")
            if n.op in ("jmp", "call", "jmpf", "callf") and not (
                    n.operands and isinstance(n.operands[0], Rel)):
                raise CfgError(f"{mod}+{lo:05X}: form {form} is a far or indirect transfer")
            if not ends:
                self.seed(mod, lo + n.size, f"after form {form} at {mod}+{lo:05X}", seg)
            if n.operands and isinstance(n.operands[0], Rel):
                self.seed(mod, u.off_of(seg, n.operands[0].target), f"form {form} at {mod}+{lo:05X}", seg)

    def check_templates(self):
        """A template's code runs in place of the slot's: the same code at another
        address, so straight-line code to a RET inside its bytes (the copy may take a
        byte past it), nothing that transfers or pushes its IP."""
        for mod, lo, t, n, seg in self.templates:
            u = self.units[mod]
            off = t
            while True:
                i = u.insns.get(off)
                if i is None or off + i.size > t + n:
                    self.errors.append(f"{mod}+{t:05X}: template of {mod}+{lo:05X} has no RET "
                                       f"inside its {n} bytes")
                    break
                if i.op == "ret" and not i.operands:
                    break
                if i.op in TRANSFERS:
                    self.errors.append(f"{mod}+{off:05X}: template of {mod}+{lo:05X} is not "
                                       f"position-independent ({i})")
                    break
                off += i.size

    def check_code_stores(self):
        """A store to a fixed CS offset (no base or index) whose bytes meet a
        decoded instruction must fall in a listed self-modified region
        (self-modifying.csv, any kind): otherwise the translation of that instruction
        would silently keep the image's bytes. Stores through registers (the manager,
        the generators, the slot's copy) are the reference's to show (the
        reference's code-write trace)."""
        from .lower import mem_dests
        listed = {}
        for r in image.rows("self-modifying.csv"):
            listed.setdefault(r["module"], []).append((int(r["first"], 16), int(r["last"], 16)))
        for mod, u in self.units.items():
            body = self.body[mod]
            for off, i in u.insns.items():
                for m in mem_dests(i):
                    if m.seg != "cs" or m.base or m.index:
                        continue
                    for k in range(max(1, m.width // 8)):
                        t = u.off_of(u.cs[off], (m.disp + k) & 0xFFFF)
                        hit = t in u.insns or t in body
                        if hit and not any(lo <= t <= hi for lo, hi in listed.get(mod, ())):
                            host = t if t in u.insns else body[t]
                            self.errors.append(f"{mod}+{off:05X}: {i} stores into {mod}+{host:05X} "
                                               f"({u.insns[host]}), outside annotations/self-modifying.csv")

    def hidden_ok(self, u, host, inner, cs):
        """A two-form cell (module docstring): the hidden IRET, or a start in a TEST's
        immediate that ends where the TEST ends and does not transfer."""
        data = u.module.data
        h = u.insns.get(host)
        if h is None:
            return False
        if data.startswith(HIDDEN_IRET, host) and inner == host + 1:
            return True
        if data[host] in (0xA8, 0xA9) and host < inner < host + h.size:
            try:
                j = decode(data, u.module.to_link(inner) - cs * 16, inner)
            except DecodeError:
                return False
            return inner + j.size == host + h.size and j.op not in TRANSFERS
        return False

    def flow(self, mod, off, why, cs):
        u = self.units[mod]
        data = u.module.data
        r = u.range_at(off)
        if r is None:
            raise CfgError(f"{mod}+{off:05X}: flow outside code ({why})")
        while True:
            if not r.has(off):
                raise CfgError(f"{mod}+{off:05X}: flow past the end of {r.name} ({why})")
            if off in u.insns:
                if cs is not None and u.cs[off] != cs:
                    raise CfgError(f"{mod}+{off:05X}: reached with CS {cs:04X} and {u.cs[off]:04X} ({why})")
                return
            if self.region(mod, off):
                self.smc_entry(mod, off, why, cs)
                return
            if cs is None:
                cs = self.known_cs.get((mod, off))
            seg = cs = u.segment(off) if cs is None else cs
            g = self.guarded(mod, off)
            if g is not None and off != g and not why.startswith("template "):
                pred = why[len(mod) + 1:] if why.startswith(f"{mod}+") else ""
                inner = len(pred) == 5 and g <= int(pred, 16) <= u.guards[g][0]
                if not inner:
                    self.inside[(mod, off)] = why
            if off in self.body[mod]:
                host = self.body[mod][off]
                if not self.hidden_ok(u, host, off, seg):
                    raise CfgError(f"{mod}+{off:05X}: start inside {mod}+{host:05X} ({why})")
                u.hidden[off] = host
            ip = u.module.to_link(off) - seg * 16
            if not 0 <= ip < 0x10000:
                raise CfgError(f"{mod}+{off:05X}: outside CS {seg:04X} ({why})")
            try:
                n = decode(data, ip, off)
            except DecodeError as e:
                raise CfgError(f"{mod}+{off:05X}: {e} ({why})") from None
            if not r.has(off + n.size - 1):
                raise CfgError(f"{mod}+{off:05X}: instruction past the end of {r.name} ({why})")
            u.insns[off], u.cs[off] = n, seg    # hidden_ok reads the host
            for k in range(off + 1, off + n.size):
                if k in u.insns:
                    if not self.hidden_ok(u, off, k, seg):
                        del u.insns[off], u.cs[off]
                        raise CfgError(f"{mod}+{off:05X}: overlaps {mod}+{k:05X} ({why})")
                    u.hidden[k] = off
                elif k in self.body[mod] and off not in u.hidden:
                    del u.insns[off], u.cs[off]
                    raise CfgError(f"{mod}+{off:05X}: overlaps {mod}+{k:05X} ({why})")
            for k in range(off + 1, off + n.size):
                self.body[mod].setdefault(k, off)
            if off in u.guards:
                self.guard_forms(mod, off, seg)
            why = f"{mod}+{off:05X}"
            if n.op in ("ret", "retf", "iret", "hlt"):
                return
            if n.op in ("callf", "jmpf") and isinstance(n.operands[0], Far):
                self.far(mod, off, n.operands[0])
                if n.op == "jmpf" or u.far_targets.get(off) in self.noreturn:
                    return  # a far call of a noreturn.csv routine (`__terminate`)
            elif n.operands and isinstance(n.operands[0], Rel):
                t = u.off_of(seg, n.operands[0].target)
                if not r.has(t):
                    raise CfgError(f"{mod}+{off:05X}: near target {mod}+{t:05X} outside {r.name}")
                self.seed(mod, t, why, seg)
                if n.op == "jmp" or (n.op == "call" and (mod, t) in self.noreturn):
                    return
            elif n.op in ("jmp", "jmpf"):
                return
            elif n.op == "call" and (mod, off) in self.noreturn_calls:
                return  # an indirect near call of noreturn.csv routines only
            off += n.size


def build(mods: dict[str, M.Module] | None = None, scope=None) -> dict[str, Unit]:
    scope = image.SCOPE if scope is None else scope
    if not scope:
        return {}  # an empty scope generates no module
    mods = mods or image.load()
    d = _Descent(mods, scope)
    cs, _ = M.mz(M.REF / M.ROOT)[2]
    d.seed(M.ROOT, M.entry(), "MZ entry", cs)
    for s in stub_entries():
        d.seed(*s)
    for s in seeds(mods, scope):
        d.seed(*s)
    d.run()
    d.check_templates()
    d.check_code_stores()
    for (mod, off), why in d.inside.items():
        d.errors.append(f"{mod}+{off:05X}: flow into guarded region {mod}+{d.guarded(mod, off):05X} "
                        f"past its first byte ({why})")
    if d.errors:
        raise CfgError("\n".join(sorted(set(d.errors))))
    return d.units
