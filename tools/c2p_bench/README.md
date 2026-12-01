# C2P bench

The game's VGA present path outside the game, for quick C2P iteration on the
emulated machines (fsuae_common `AMIGA_SETUP`). `bench.cpp` replays captured
presents (both bitmaps' dirty rows, `DisplayQueue.h`; the guest view as the
runtime holds it, byte-reversed) on the game's display (8 planes, 320x200, AGA
wide fetch; interrupts off, copper and bitplane DMA on) once per variant. It
times copy and conversion with CIA-B TOD (64 us lines) and hashes the back
bitmap after every present. `report.py` checks every hash against a bit-level
reference and prints the times (minimum of the repetitions after the first).

    . amiga/env.sh && make -C amiga && make -C tools/c2p_bench
    tools/c2p_bench/run.sh a1200-030 tmp/c2p/results/A.bin   # or a1200-fast: 68020 + 8 MB Fast
    python3 tools/c2p_bench/report.py tmp/c2p/results/A.bin

Inputs (`CAPTURE`, default `tmp/c2p/capture`): per present `pNN.vram` (the
64000 reversed guest bytes of the view) and `pNN.rect` (its `plat_rect` list),
captured in the game at `plat_present` by `capture.gdb` (from the attract
demo's drawn frame 12, as `amiga/perf_flyby.gdb`):

    cd amiga && ./debug.sh "" ../tools/c2p_bench/capture.gdb

Variants:

| Name | Path |
|---|---|
| `game` | the game's path before `030net`: the runtime's byte-swapping copy, F10's gather, `c2p1x1_8_c5_bm` |
| `030` | the copy, Kalms `c2p1x1_8_c5_030_2`; full-width runs one call, narrower rows one each |
| `hybrid` | `030` for full-width runs, `game` for the rest |
| `030swap` | no copy: `tools/c2p_reversed.py --mode swap` (each long byte-swapped) |
| `030net` | no copy: `tools/c2p_reversed.py` (the swap folded into the merges; the game's since this kernel) |

Debugging a variant: `make -C tools/c2p_bench DUMP_AT=0xVVKKKK` (variant V,
present K) and `DUMP=1 tools/c2p_bench/run.sh SETUP OUT` save that back bitmap
(8 planes of 8000 bytes) in place of the results.

Emulated 68030+ speed is not the real machines' (`tools/run_whdload.py`): FS-UAE's
68030 Chip store costs about 39 clocks where Kalms' Blizzard 1230 figure implies
about 60. Rank kernels whose difference is the store schedule on hardware.
