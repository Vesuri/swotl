#!/usr/bin/env python3
"""Derive copy-free 68030 C2Ps from Kalms' c2p1x1_8_c5_030_2.s (unchanged).

  c2p_reversed.py KALMS.s OUT.s [--mode network|swap] [--prefix NAME]

The game keeps guest memory byte-reversed (runtime.h; pixel i of the view at
host TOP - i, TOP + 1 long-aligned): a long read at descending addresses holds
pixels i+3..i, its byte index inverted. Both modes read pass 1's chunky with
`move.l -(a0),dN` from a0 = TOP - x + 1 down to a2 = a0 - pixels; pass 2
reads the kernel's own buffer as before.

swap:    each load is byte-swapped (ror.w #8 / swap / ror.w #8).
network: no swap. The inverted byte-index bits (16 and 8 within a long) reach
         the register index at the 16x2 and 8x2 stages (an exchanged pair)
         and the pixel position at the 2x2 and 1x2 stages over the same
         pairs, so those merges take their operands the other way round.
         The merged registers then hold plane p ^ 2 (the 16x2/2x2 exchange;
         the 1x2 outputs stay in place; measured with the bench's plane dump),
         so each pass's base moves from plane 1 (5) to plane 3 (7) and the
         stores take the mirrored offsets. Same instruction count; two fused
         1x2 tails reorder a store or prefetch and take a free register as
         their temporary.

Both modes: the pass-1 buffer (CHUNKYXMAX * CHUNKYYMAX / 2 bytes, then 4 for
the final prefetch) is the caller's, its address in PREFIX_fastbuf (a long), so
a program that converts only in some modes allocates it only then.

Users: the game (amiga/Makefile, src/platform/amiga/c2p_view.s) and
tools/c2p_bench. Edits are by line of the pinned source (AmigaXDev manifest/kalms-c2p.sha256),
each line's text checked first: another revision fails loudly.
"""
import argparse
import re
from pathlib import Path

NAME = 'c2p1x1_8_c5_030_2'


def norm(line):
    return ' '.join(line.split(';')[0].split())


def derive(src, mode, prefix):
    lines = src.splitlines()
    done = set()

    def edit(no, old, new):
        """Replace 1-based line `no` (normalised text `old`) by `new` lines."""
        assert norm(lines[no - 1]) == old, f'line {no}: {norm(lines[no - 1])!r} != {old!r}'
        assert no not in done
        done.add(no)
        lines[no - 1] = '\n'.join(new) if isinstance(new, list) else new

    # pass 1: the end pointer runs down
    edit(122, f'move.l {NAME}_pixels,a2', ['\tmove.l\ta0,a2', f'\tsub.l\t{NAME}_pixels,a2'])
    edit(123, 'add.l a0,a2', [])
    edit(127, 'addq.l #4,a2', '\tsubq.l\t#4,a2')
    loads = [n for n in range(112, 306) if re.match(r'^move\.l \(a0\)\+,d[0-7]$', norm(lines[n - 1]))]
    assert len(loads) == 16, loads
    for n in loads:
        r = norm(lines[n - 1])[-2:]
        new = [f'\tmove.l\t-(a0),{r}']
        if mode == 'swap':
            new += [f'\tror.w\t#8,{r}', f'\tswap\t{r}', f'\tror.w\t#8,{r}']
        if mode == 'network' and n == 301:
            continue                        # moved below the swapped 1x2 merge
        edit(n, f'move.l (a0)+,{r}', new)
    edit(120, f'lea {NAME}_fastbuf,a3', f'\tmove.l\t{NAME}_fastbuf,a3')
    edit(320, f'lea {NAME}_fastbuf,a0', f'\tmove.l\t{NAME}_fastbuf,a0')
    edit(457, f'{NAME}_fastbuf ds.b CHUNKYXMAX*CHUNKYYMAX/2', [f'\tXDEF\t{NAME}_fastbuf', f'{NAME}_fastbuf\tds.l\t1'])
    if mode == 'swap':
        edit(186, 'bra.s .start1', '\tbra.w\t.start1')     # the swaps put it out of byte range
    else:
        network(lines, edit)
    for n, line in enumerate(lines, 1):
        if n not in done and '(a0)+' in line and n < 306:
            raise AssertionError(f'pass-1 load left at line {n}')
    text = '\n'.join(l for l in lines) + '\n'
    return text.replace(NAME, prefix)


def network(lines, edit):
    edit(116, 'add.w #BPLSIZE,a1', '\tadd.w\t#BPLSIZE*3,a1')
    # 2x2 merges: operands the other way round (A<->B within each block)
    for start, a, b in ((250, 'd0', 'd2'), (258, 'd1', 'd3'), (343, 'd0', 'd2'), (351, 'd1', 'd3'),
                        (380, 'd0', 'd2'), (389, 'd1', 'd3')):
        body = [norm(lines[n - 1]) for n in range(start, start + 8)]
        want = [f'move.l {b},d7', 'lsr.l #2,d7', f'eor.l {a},d7', 'and.l d5,d7', f'eor.l d7,{a}', 'lsl.l #2,d7',
                f'eor.l d7,{b}']
        got = [x for x in body if x and not x.startswith('move.l a4')][:7]
        assert got == want, (start, got)
        n, k = start, 0
        while k < 7:
            t = norm(lines[n - 1])
            if t and not t.startswith('move.l a4'):
                swapped = re.sub(rf'\b({a}|{b})\b', lambda m: b if m.group(1) == a else a, t)
                op, args = swapped.split(' ', 1)
                edit(n, t, f'\t{op}\t{args}')
                k += 1
            n += 1
    # 1x2, pass 1, first pair (A d0, B d1): A' now in d1, stored to plane 3's mirror
    for n, old, new in ((277, 'move.l d1,d7', 'move.l d0,d7'), (279, 'eor.l d0,d7', 'eor.l d1,d7'),
                        (281, 'eor.l d7,d0', 'eor.l d7,d1'),
                        (282, 'move.l d0,BPLSIZE*2(a1)', 'move.l d1,-BPLSIZE*2(a1)'),
                        (285, 'eor.l d1,d7', 'eor.l d0,d7')):
        edit(n, old, '\t' + new.replace(' ', '\t', 1))
    # 1x2, pass 1, second pair (A d2, B d3, temporary d1, d5 the mask then t):
    # the prefetch into d2 waits until d2 has been read
    for n, old, new in ((295, 'move.l d3,d1', ['move.l d2,d1']), (297, 'eor.l d2,d1', ['eor.l d3,d1']),
                        (299, 'eor.l d5,d2', ['eor.l d5,d3']), (300, 'move.l d2,a4', ['move.l d3,a4']),
                        (301, 'move.l (a0)+,d2', []),
                        (303, 'eor.l d3,d5', ['eor.l d2,d5', 'move.l -(a0),d2'])):
        edit(n, old, ['\t' + x.replace(' ', '\t', 1) for x in new])
    # 1x2, pass 2 (A d0, B d1 with t d7; then the 8x2 and 1x2 of d2/d3 with d0
    # as the temporary instead of d1, which now holds A')
    for n, old, new in ((409, 'move.l d1,d7', 'move.l d0,d7'), (411, 'eor.l d0,d7', 'eor.l d1,d7'),
                        (413, 'eor.l d7,d0', 'eor.l d7,d1'), (415, 'eor.l d1,d7', 'eor.l d0,d7'),
                        (417, 'move.l d3,d1', 'move.l d3,d0'),
                        (418, 'move.l d0,BPLSIZE*2(a1)', 'move.l d1,-BPLSIZE*2(a1)'),
                        (420, 'lsr.l #8,d1', 'lsr.l #8,d0'), (421, 'eor.l d2,d1', 'eor.l d2,d0'),
                        (422, 'and.l d6,d1', 'and.l d6,d0'), (423, 'eor.l d1,d2', 'eor.l d0,d2'),
                        (424, 'lsl.l #8,d1', 'lsl.l #8,d0'), (425, 'eor.l d1,d3', 'eor.l d0,d3'),
                        (427, 'move.l d3,d1', 'move.l d2,d0'), (428, 'lsr.l #1,d1', 'lsr.l #1,d0'),
                        (429, 'eor.l d2,d1', 'eor.l d3,d0'), (430, 'and.l d4,d1', 'and.l d4,d0'),
                        (431, 'eor.l d1,d2', 'eor.l d0,d3'), (432, 'add.l d1,d1', 'add.l d0,d0'),
                        (433, 'eor.l d1,d3', 'eor.l d0,d2'),
                        (436, 'move.l d2,a4', 'move.l d3,a4'), (437, 'move.l d3,a5', 'move.l d2,a5')):
        edit(n, old, '\t' + new.replace(' ', '\t', 1))
    # stores of plane p into plane p ^ 2's place, from base plane 3 (7):
    # p+1 -> -3, p+2 -> -2 (the 1x2 stores above), p-1 and (a1)+ unchanged
    for n in (191, 308, 366, 442):
        edit(n, 'move.l d7,BPLSIZE(a1)', '\tmove.l\td7,-BPLSIZE*3(a1)')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('kalms', type=Path)
    ap.add_argument('out', type=Path)
    ap.add_argument('--mode', choices=('network', 'swap'), default='network')
    ap.add_argument('--prefix', default=None)
    a = ap.parse_args()
    a.out.write_text(derive(a.kalms.read_text(), a.mode, a.prefix or f'c2p030{a.mode[0]}'))


if __name__ == '__main__':
    main()
