#!/usr/bin/env python3
"""Check and report a C2P bench run (README.md).

  report.py RESULTS.bin... [--capture DIR] [--names a,b,...]

Every variant's back-bitmap hash after every present must equal a bit-level
reference: the same rows (both bitmaps' marks, DisplayQueue.h) converted from
the captured view (pNN.vram: reversed guest bytes, pixel i at VIEW - 1 - i).
Times: CIA-B TOD lines (64 us), minimum over the repetitions after the first
(the first one also hashes).
"""
import argparse
import struct
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
MAX_PRESENTS, REPS = 64, 3
LINE_US = 64.0


def parse(blob, variants):
    u = struct.unpack(f'>{len(blob) // 4}I', blob[:len(blob) // 4 * 4])
    presents, reps, nv = u[0:3]
    assert nv >> 20 != 0xbad, f'bench setup failed: code {nv & 0xfffff} (1 dos, 2 Chip RAM, 3 copper or no captures)'
    assert (reps, nv) == (REPS, variants), (reps, nv)
    at = 3
    def take(n):
        nonlocal at
        v = u[at:at + n]
        at += n
        return v
    copy = [take(REPS) for _ in range(nv)]
    convert = [take(REPS) for _ in range(nv)]
    total = [take(REPS) for _ in range(nv)]
    hashes = [take(MAX_PRESENTS)[:presents] for _ in range(nv)]
    pixels = take(MAX_PRESENTS)[:presents]
    return dict(presents=presents, copy=copy, convert=convert, total=total, hash=hashes, pixels=pixels)


def bitmap_hash(planes):
    h = 0
    for w in struct.unpack('>16000I', planes.tobytes()):
        h = ((h << 5 | h >> 27) & 0xffffffff) ^ w
    return h


def reference(capture, presents):
    rows = [[None] * 200, [None] * 200]
    planes = [np.zeros((8, 200, 40), np.uint8) for _ in range(2)]
    hashes, pixels = [], []
    for k in range(presents):
        view = np.frombuffer((capture / f'p{k:02d}.vram').read_bytes(), np.uint8)[::-1].reshape(200, 320)
        b = (capture / f'p{k:02d}.rect').read_bytes()
        back = k & 1
        for x0, y0, x1, y1 in (struct.unpack('>4H', b[i:i + 8]) for i in range(0, len(b), 8)):
            for y in range(y0, y1):
                for r in rows:
                    r[y] = (x0, x1) if r[y] is None else (min(r[y][0], x0), max(r[y][1], x1))
        pixels.append(sum(hi - lo for lo, hi in filter(None, rows[back])))
        for y, span in enumerate(rows[back]):
            if span is None:
                continue
            lo, hi = span
            px = view[y, lo:hi]
            for p in range(8):
                planes[back][p, y, lo // 8:hi // 8] = np.packbits((px >> p) & 1)
            rows[back][y] = None
        hashes.append(bitmap_hash(planes[back]))
    return hashes, pixels


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('results', nargs='+', type=Path)
    ap.add_argument('--capture', type=Path, default=ROOT / 'tmp/c2p/capture')
    ap.add_argument('--names', default='game,030,hybrid,030swap,030net')
    a = ap.parse_args()
    names = a.names.split(',')
    ref = None
    bad = 0
    for path in a.results:
        r = parse(path.read_bytes(), len(names))
        if ref is None:
            ref = reference(a.capture, r['presents'])
        assert list(r['pixels']) == ref[1], 'converted pixels differ from the reference queue'
        area = sum(r['pixels'])
        print(f'{path.name}: {r["presents"]} presents, {area:,} pixels converted ({area // r["presents"]:,} a present)')
        base = None
        for v, name in enumerate(names):
            wrong = [k for k, h in enumerate(r['hash'][v]) if h != ref[0][k]]
            bad += bool(wrong)
            tot = min(r['total'][v][1:])
            cp, cv = min(r['copy'][v][1:]), min(r['convert'][v][1:])
            base = base or tot
            print(f'  {name:12s} total {tot * LINE_US / 1000:8.2f} ms ({100 * (tot - base) / base:+6.1f}%)'
                  f'  copy {cp * LINE_US / 1000:7.2f}  convert {cv * LINE_US / 1000:7.2f} ms'
                  f'  {1000 * cv * LINE_US / area:6.1f} ns/px  reps {list(r["total"][v])}'
                  f'  {"hashes ok" if not wrong else f"WRONG at presents {wrong[:8]}"}')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
