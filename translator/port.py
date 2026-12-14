"""The port package: the game's facts and hooks, outside the shared translator.

The translator holds no game fact. A port gives them in three places: its
`annotations/*.csv` (tables), its image model (a module of its own tools) and
`port/`, a Python package at the project root. This module finds the project,
imports `port/` and checks that every name the selected contract options need is
present; a missing name or an option value the translator does not implement
fails generation here, before any module is read.

The project root is, in order:
- `$X86TR_PORT`, when set (and then nothing else);
- the directory above this tree, when it holds `port/` (the vendored copy:
  `<project>/translator/port.py`);
- the current directory, when it holds `port/`.

`port/` exposes:
- `MODEL`: the image model module (the names in MODEL_NAMES and the option rows);
- `OPTIONS`: the contract options (OPTION_VALUES);
- `VERSION`: the generator name in the generated-file header;
- `GEN_INPUTS`: the ignored files and trees `make gen` reads (project-relative);
- `LOADSEG`: the load segment the generated code adds to every link paragraph;
- `GUEST_VECTORS`: the interrupt vectors the game installs handlers for;
- the facts the options need (OPTION_NAMES), and optional facts with a default
  here (DEFAULTS);
- hooks (HOOKS): functions the translator calls at named points, each with a
  default below;
- `VARIANTS` (optional): the transitional variants (VARIANT_DEFAULTS) where the
  port's translator chose differently from the canonical one, until the ports
  converge on one.
The options, the model's names and every annotation file are described in the
translator's ANNOTATIONS.md (share/x86-translator/ANNOTATIONS.md in AmigaXDev).
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path


class PortError(Exception):
    pass


# Each option and the values the translator implements.
OPTION_VALUES = {
    "cpu": ("8086", "8086+186"),    # 8086 only, or with the 80186 forms (decode.py)
    "overlays": ("none", "stubs", "thunks", "plink"),  # none, a stub-based manager (stub
                                    # cells and its trap), the game's own manager reached
                                    # through thunks, or PLINK (`call far manager; dw id`)
    "interrupts": ("async",),       # asynchronous, behind the handler footprint proof
    "drivers": (True, False),       # loaded drivers translated as modules
    "ems": (False, "loads", "es-guard"),  # the EMS page-frame model (lower.py EMS_GUARD)
}
# Names every port gives.
BASE_NAMES = ("MODEL", "OPTIONS", "VERSION", "GEN_INPUTS", "LOADSEG", "GUEST_VECTORS")
# Names every model gives.
MODEL_NAMES = ("ROOT", "SCOPE", "X86_SCOPE", "OUT_OF_SCOPE", "REF", "Module", "load_modules",
               "module_path", "image_file", "mz", "entry", "executed", "runs", "residency",
               "code_ranges")
# (option, value) -> (port names, model names) it needs.
OPTION_NAMES = {
    ("overlays", "stubs"): ((), ("STUBS", "overlays", "root_code_segs", "ROOT_CODE_END")),
    ("overlays", "thunks"): ((), ("MANAGER_SEG", "OVL_AREA", "OVL_TABLE", "segments", "thunks")),
    ("overlays", "plink"): ((), ("MANAGER", "OVL_TABLE", "thunks", "link_owners")),
}
# A lineage_b module (VARIANT_DEFAULTS) -> the port names it needs, and those it needs
# with drivers=True (the one translated driver).
LINEAGE_B_NAMES = {"irq": ("irq_facts",)}
LINEAGE_B_DRIVER_NAMES = {
    "cfg": ("DRIVER",),
    "emit": ("DRIVER", "driver_layout"),
    "gen": ("DRIVER", "DRIVERS"),
    "irq": ("DRIVER",),
}
# A canonical module -> the model names only it needs (not required while the module
# comes from lineage_b).
CANONICAL_MODEL_NAMES = {"cfg": ("code_ranges",)}
# Transitional variants: where a port's translator differs from the canonical one in
# a shared function, each a named switch whose default is the canonical behaviour. A
# port lists the ones it differs in, in port.VARIANTS; each goes when the ports
# converge on one behaviour (ANNOTATIONS.md, "Variants").
VARIANT_DEFAULTS: dict = {
    # modules loaded from lineage_b/ instead (translator/__init__.py)
    "lineage_b": (),
    # self-modified code
    "smc_form_switch": False,       # every form region entered whole at its first byte, a
                                    # switch over its whole-instruction forms (no entry guard,
                                    # no exact cell walk)
    "smc_operand_cs_load": False,   # a run-time immediate only of a mov, read as a CS load
    # emit.py and gen.py, the 68020 text
    "vga_xrefs": True,              # the VGA device lowering's runtime entries imported
    "far_branches": False,          # a sized copy branch beyond FAR estimated bytes is .l
    "code_sections": True,          # a module over SECTION_LINES split into code sections
    "audit_copies_apart": False,    # guarded copies' audited events outside the totals, each
                                    # matched in the exact code
    "sync_sizes": False,            # unsized branches take the sizes vasm chose in the sync image
    "outline_unfused": False,       # outline-sites.csv without the jcc fused over a jump
    # lower.py
    "lower_rep_short": False,       # REP MOVS/STOS up to REP_SHORT run the element body
    "ems_write_bits": False,        # ems="loads": each segment load's entry says whether a store
                                    # may go through the register before its next load
                                    # (rt_ems_{ds,ss,es}_{w,r}, for write-backs of written pages
                                    # only); the loads in ems-deferred.csv re-checked at their
                                    # routines' return sites (emit.seg_liveness)
    # irq.py, the handler footprint proof
    "irq_ctx_limit": 16,            # exact input contexts per function before one joined one
    "irq_joined_consts": True,      # constant arguments split a joined context (CTX_LIMIT times)
    "irq_kept_facts": True,         # constant-address facts kept across calls from the handler
                                    # body, set by constant-address stores, apart by class
    "irq_huge_pointers": True,      # lineage_b: a segment plus a carry keeps its class
    "irq_known_low_byte": True,     # lineage_b: a known low byte under an unknown high one
                                    # stays known (`q`)
    "irq_call_facts": True,         # constant-address facts enter a callee and leave it
    "irq_signed_bytes": True,       # a signed word's high byte stays signed (-1..0) across
                                    # a low-byte write
    "irq_fact_paths": True,         # states apart by their constant-address byte facts' values
    "irq_dec_calls": True,          # a `dec R; jne` loop (DX too) calling direct functions runs
                                    # unrolled up to UNROLL counts
    "irq_narrow": True,             # a low byte's compare bounds its word; a fixed-class word
                                    # compared as a number
    "irq_if_kept_pairs": False,     # a flags.csv pair's POPF that restores the IF it finds (no
                                    # instruction between can change IF) is no sync point
    # sem.py (and lineage_b lower.py)
    "far_pointer_unwrapped": False, # far CALL/JMP [m]: the segment word at linear offset+2
    # lineage_b only: the default is the lineage's own (its later) behaviour
    "vram_window": True,            # video stores marked where the segment's window meets
                                    # the frame, DS outside vram-ds.csv and SS unmarked
    "atomic_shift": True,           # a constant-address byte shift as one CAS loop
    "far_pair_long": True,          # a constant-address far pointer read as one long
    "dispatch_chain_sizes": False,  # compare chains size their own branches
    "far_complete_stops": True,     # a complete far target set stops on any other target
    "smc_window": True,             # the cell cache: a segment window (low and limit), the
                                    # clear over the decoded extent, hooks skip a dropped cache
    "module_sections": True,        # one code section per module in program.s
    "assembly_units": False,        # every generated .s file an assembly unit of its own (equates,
                                    # section, imports and exports in its head), program.s without
                                    # the module includes: the port assembles and links them apart
    "async_handler_table": True,    # program.s irq0_async_handler (the proved INT 08h handler)
    "compute_resume_reach": False,  # only a compute row's resumes its body does not reach
                                    # join the hook's flag liveness
}
# Optional facts and their defaults.
DEFAULTS = {
    "VRAM_MODULES": (),     # modules whose stores to A000h mark display rows
    "IRQ_ENTRY": {},        # handler -> ({register: class}, {flag: class}) beyond its vector's
    "SYNC_SYMBOL": "X86_SYNC",  # the assembler symbol a sync build defines
    "BIOS_ENTRY": None,     # linear address of the BIOS INT 08h handler a timer handler chains to
    "BIOS_INT15": None,     # linear address of the BIOS INT 15h a keyboard hook chains to
    "VRAM_PLANT": False,    # lineage_b: the video DS fallback's plant (lower.py)
    "DRIVER": None,         # lineage_b, drivers=True: the one translated loaded driver
    "DRIVERS": (),          # lineage_b, drivers=True: the drivers a build may translate
    "EGA_MODULES": (),      # lineage_b: modules whose ES/DS operands go to the EGA model
    "FRAME_DRIVERS": (),    # lineage_b, plink: graphics drivers; a return from a call into
                            # one through its thunks publishes a frame
}


def coverage_checks(traces) -> list[str]:
    """Hook: extra coverage failures of the trace corpus, one message each."""
    return []


def annotation_rows(name: str, rows: list[dict]) -> list[dict]:
    """Hook: an annotation file's rows as this build reads them (image.rows)."""
    return rows


HOOKS = {"coverage_checks": coverage_checks, "annotation_rows": annotation_rows}


def _root() -> Path:
    env = os.environ.get("X86TR_PORT")
    if env:
        cands = [Path(env)]
    else:
        cands = [Path(__file__).resolve().parent.parent, Path.cwd()]
    for c in cands:
        if (c / "port" / "__init__.py").is_file():
            return c.resolve()
    raise PortError("no port package: looked for port/__init__.py in "
                    + ", ".join(str(c) for c in cands) + " (set X86TR_PORT to the project)")


def _load(root: Path):
    mod = sys.modules.get("port")
    if mod is not None and Path(getattr(mod, "__file__", "") or "").resolve() == root / "port" / "__init__.py":
        return mod
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    spec = importlib.util.spec_from_file_location(
        "port", root / "port" / "__init__.py", submodule_search_locations=[str(root / "port")])
    mod = importlib.util.module_from_spec(spec)
    sys.modules["port"] = mod
    spec.loader.exec_module(mod)
    return mod


def check(p) -> list[str]:
    """The names the port's options need that it lacks, and unknown option values."""
    bad = [f"port.{n}" for n in BASE_NAMES if not hasattr(p, n)]
    if bad:
        return bad
    opts, model = p.OPTIONS, p.MODEL
    for k, vals in OPTION_VALUES.items():
        if k not in opts:
            bad.append(f"port.OPTIONS[{k!r}]")
        elif opts[k] not in vals:
            bad.append(f"port.OPTIONS[{k!r}] = {opts[k]!r} (implemented: {vals})")
    bad += [f"port.OPTIONS[{k!r}] (unknown option)" for k in opts if k not in OPTION_VALUES]
    lineage = getattr(p, "VARIANTS", {}).get("lineage_b", ())
    lineage = lineage if isinstance(lineage, tuple) else ()
    only = {n for m, names in CANONICAL_MODEL_NAMES.items() if m in lineage for n in names}
    bad += [f"port.MODEL.{n}" for n in MODEL_NAMES if n not in only and not hasattr(model, n)]
    for n in ("SCOPE", "X86_SCOPE", "OUT_OF_SCOPE"):      # module names, a list or a tuple
        v = getattr(model, n, [])
        if not isinstance(v, (list, tuple)) or not all(isinstance(m, str) for m in v):
            bad.append(f"port.MODEL.{n} = {v!r} (a list or tuple of module names)")
    for m in lineage:
        names = LINEAGE_B_NAMES.get(m, ()) + (LINEAGE_B_DRIVER_NAMES.get(m, ()) if opts.get("drivers") else ())
        bad += [f"port.{n} (lineage_b {m})" for n in names if not hasattr(p, n)]
    for v in ("thunks", "plink"):
        if opts.get("overlays") == v and not {"cfg", "emit"} <= set(lineage):
            bad.append(f"port.OPTIONS['overlays'] = {v!r} (implemented by lineage_b cfg and emit only)")
    for (k, v), (names, mnames) in OPTION_NAMES.items():
        if opts.get(k) == v:
            bad += [f"port.{n} (option {k}={v!r})" for n in names if not hasattr(p, n)]
            bad += [f"port.MODEL.{n} (option {k}={v!r})" for n in mnames if not hasattr(model, n)]
    for k, v in getattr(p, "VARIANTS", {}).items():
        if k not in VARIANT_DEFAULTS:
            bad.append(f"port.VARIANTS[{k!r}] (unknown variant)")
        elif type(v) is not type(VARIANT_DEFAULTS[k]):
            bad.append(f"port.VARIANTS[{k!r}] = {v!r} (a {type(VARIANT_DEFAULTS[k]).__name__})")
    for n, f in HOOKS.items():
        if hasattr(p, n) and not callable(getattr(p, n)):
            bad.append(f"port.{n} is not callable")
    return bad


REPO = _root()
P = _load(REPO)
_bad = check(P)
if _bad:
    raise PortError(f"port package {REPO / 'port'} is incomplete: " + "; ".join(_bad))
MODEL = P.MODEL
OPTIONS = dict(P.OPTIONS)
VERSION = P.VERSION
GEN_INPUTS = tuple(P.GEN_INPUTS)
LOADSEG = P.LOADSEG
GUEST_VECTORS = frozenset(P.GUEST_VECTORS)
VARIANTS = {**VARIANT_DEFAULTS, **getattr(P, "VARIANTS", {})}


def required_annotations() -> set[str]:
    """The annotation files the options require; any other missing one is empty
    (share/x86-translator/ANNOTATIONS.md)."""
    out = {"modules.csv"}
    if OPTIONS["interrupts"] == "async":
        out.add("irq-handlers.csv")
    return out


def variant(name: str):
    """A transitional variant: the port's choice, else the canonical one."""
    return VARIANTS[name]


def get(name: str):
    """An optional fact: the port's, else its default."""
    return getattr(P, name, DEFAULTS[name])


def need(name: str):
    """A fact the port's options require (checked at load)."""
    return getattr(P, name)


def hook(name: str):
    return getattr(P, name, HOOKS[name])


def files() -> list[Path]:
    """The port's sources and its model: inputs of every generated file."""
    out = sorted(f for f in (REPO / "port").rglob("*.py") if "__pycache__" not in f.parts)
    return out + [Path(MODEL.__file__)]
