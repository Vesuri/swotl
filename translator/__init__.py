"""The shared offline x86 -> IR -> 68020 translator. A port gives its game's facts in
`port/` (translator/port.py), its image model and its annotations.

Transitional lineage: the modules a port lists in its `lineage_b` variant
(translator/port.py VARIANT_DEFAULTS) are loaded from `lineage_b/` under their own names
(`translator.irq` is then lineage_b/irq.py), so the rest of the tree imports them as
usual. They are a second line of the same modules, kept whole where they differ
too far to switch function by function, until the ports converge on one (ANNOTATIONS.md,
"Variants").
"""

import importlib.abc
import importlib.util
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent


class _Lineage(importlib.abc.MetaPathFinder):
    def __init__(self, modules):
        self.modules = frozenset(modules)

    def find_spec(self, name, path=None, target=None):
        pkg, _, mod = name.rpartition(".")
        if pkg != __name__ or mod not in self.modules:
            return None
        return importlib.util.spec_from_file_location(name, _HERE / "lineage_b" / f"{mod}.py")


def _install():
    """The port's lineage_b modules; none without a port (the decoder and the lifter
    alone need none; any module that reads the port fails there instead)."""
    try:
        from . import port
    except Exception:       # no port package, or one the next port import reports
        return
    mods = tuple(port.variant("lineage_b"))
    bad = [m for m in mods if not (_HERE / "lineage_b" / f"{m}.py").is_file()]
    if bad:
        raise port.PortError(f"port.VARIANTS['lineage_b']: no lineage_b module {', '.join(bad)}")
    if mods:
        sys.meta_path.insert(0, _Lineage(mods))


_install()
