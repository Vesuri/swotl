"""Secret Weapons of the Luftwaffe's facts for the shared x86 translator (translator/port.py).

The tables are in annotations/ (modules.csv, irq-ports.csv and the older ones); the
image model is tools/swotl_model.py, with the names the translator's contract needs
added below. The translator is the second lineage (port.VARIANTS "lineage_b").
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import swotl_model as MODEL  # noqa: E402

# The contract's model names the model does not define itself.
MODEL.X86_SCOPE = MODEL.SCOPE
MODEL.module_path = lambda name: MODEL.REF / name
MODEL.image_file = lambda: MODEL.REF / MODEL.ROOT

# The generator name in the G1 header.
VERSION = "swotl-gen 2 (ir, 68020)"

OPTIONS = {
    "cpu": "8086",          # the 8086 forms only (docs/x86-notes.md)
    "overlays": "plink",    # PLINK: call far manager; dw id (docs/plink.md)
    "interrupts": "async",  # the footprint proof (docs/irq-plan.md)
    "drivers": False,       # the graphics and sound drivers are PLINK overlays
    "ems": False,
}

# The ignored inputs `make gen` reads: the pinned install (the model's REF) and the
# reference runs (its RUNS).
GEN_INPUTS = ("ref", "tmp/pc-runs")

LOADSEG = 0x0822        # load segment of every reference run (docs/source-inventory.md)

# The reference BIOS's INT 08h handler (F000:FEA5), the timer handler's chain.
BIOS_ENTRY = 0xFFEA5

# The graphics drivers: RTSVGA's stores mark rows, RTSEGA's ES/DS operands go to the
# EGA model; a return from a call into either through its PLINK thunks publishes a frame.
VRAM_MODULES = ("RTSVGA.OVL",)
EGA_MODULES = ("RTSEGA.OVL",)
FRAME_DRIVERS = ("RTSVGA.OVL", "RTSEGA.OVL")

# Divide error, print screen, timer, Ctrl-Break, critical error (docs/external-surface.md)
GUEST_VECTORS = frozenset({0x00, 0x05, 0x08, 0x23, 0x24})

SYNC_SYMBOL = "SWOTL_SYNC"

VARIANTS = {
    "lineage_b": ("cfg", "emit", "gen", "irq", "lower", "smc"),
    "vram_window": False,
    "atomic_shift": False,
    "far_pair_long": False,
    "far_pointer_unwrapped": True,
    "dispatch_chain_sizes": True,
    "far_complete_stops": False,
    "smc_window": False,
    "module_sections": False,
    "async_handler_table": False,
    "compute_resume_reach": True,
    "irq_huge_pointers": False,
    "irq_known_low_byte": False,
}


def irq_facts() -> dict:
    """The footprint proof's tables (translator/lineage_b/irq.py)."""
    slot = ("SPAZ.OVL", 0x188A, 0x162)   # SPAZ init +026E stores the caller's DS here
    return {
        "GAME_DS_SLOT": slot,
        # Segment words: (class, displacement) -> class of the segment they hold
        "SEGMENT_WORDS": {
            ("188A", 0x162): "G",       # SPAZ init +026E
            ("G", 0x613E): "S",         # song table far pointers (FLIGHT +0389B, +038D7)
            ("188A", 0x19C): "S",       # voice segments, copied from the song table (+0B18, +0B99)
        },
        "GAME_DS_PARA": None, "CLASS_ALIAS": {}, "SEGMENT_LOADS": {}, "IVT_SEGMENTS": set(),
        "DEAD_READS": {}, "CONST_TABLES": {}, "CONST_BASE": {},
    }
