#!/usr/bin/env python3
"""Dirty inheritance and queue races against an independent complete image.

Execute the production queue with a VBI before/during/after updates, including
repeated replacement of a pending image and palette-only publications. Then
the production runtime display path (src/runtime/video.c) with the field
task (docs/irq-plan.md I5) interrupting the main thread inside graphics
driver calls, presents and video BIOS calls: it never presents there, and a
published frame is shown by the next field task outside them. With mouse
polls (INT 33h AX=3, the game's frame boundary) inside the last second of
IRQ0 deliveries, nothing published after the last poll is presented, and the
poll's frame is shown by the next field task.
"""
import argparse
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HARNESS = r'''
#include "DisplayQueue.h"
#include <cassert>
#include <cstring>
#include <random>
static unsigned char want[200][320], planes[2][200][320];
int main() {
    DisplayQueue q;
    std::mt19937 rng(14);
    unsigned flips = 0, replacements = 0;
    for (unsigned step = 0; step < 4000; ++step) {
        if (q.pending >= 0 && (rng() & 1)) {
            int b = q.flip();
            assert(!std::memcmp(planes[b], want, sizeof want));
            ++flips;
        }
        if (q.pending >= 0) ++replacements;
        unsigned b = q.begin();
        assert(b != q.shown);
        assert(q.flip() == -1); // ISR while conversion is under way.
        // Includes empty updates (e.g. palette changes), non-adjacent row
        // bands, alternating sparse columns, and changes on the last row.
        unsigned n = step % 7;
        for (unsigned k = 0; k < n; ++k) {
            unsigned x0 = (rng() % 10) * 32, x1 = x0 + 32;
            unsigned y0 = rng() % 200, y1 = y0 + 1 + rng() % (200 - y0);
            q.mark(x0, y0, x1, y1);
            for (unsigned y = y0; y < y1; ++y)
                for (unsigned x = x0; x < x1; ++x) want[y][x] = rng();
        }
        for (unsigned y = 0; y < 200; ++y) {
            const auto r = q.rows[b][y];
            if (r.hi) std::memcpy(&planes[b][y][r.lo], &want[y][r.lo], r.hi-r.lo);
            q.clear(b, y);
            assert(q.flip() == -1);
        }
        q.queue(b);
    }
    assert(!std::memcmp(planes[q.flip()], want, sizeof want));
    assert(flips > 100 && replacements > 100);
}
'''


VIDEO_RUNTIME = r'''
#pragma once
#include <stdint.h>
struct rt_regs { uint16_t ax, bx, cx, dx; };
extern struct rt_regs rt_r;
extern uint8_t *rt_guest;
extern uint16_t g_es;
#define G_ES g_es
#define AL(r) ((uint8_t)(r))
#define AH(r) ((uint8_t)((r) >> 8))
#define SET_AH(r, v) ((r) = ((r) & 0x00ff) | (uint16_t)((uint8_t)(v)) << 8)
static inline uint32_t lin(uint16_t seg, uint16_t off) { return ((uint32_t)seg << 4) + off; }
static inline uint8_t rd8(uint32_t a) { return *(rt_guest - a); }
static inline void wr8(uint32_t a, uint8_t v) { *(rt_guest - a) = v; }
static inline void wr16(uint32_t a, uint16_t v) { wr8(a, (uint8_t)v); wr8(a + 1, (uint8_t)(v >> 8)); }
uint8_t *rt_span(uint32_t a, uint32_t n);
void rt_stop(const char *what, uint32_t a, uint32_t b) __attribute__((noreturn));
void rt_unsupported(const char *what, uint16_t vector, uint16_t cs, uint16_t ip) __attribute__((noreturn));
extern uint8_t rt_dac[768];
extern volatile uint8_t rt_present_due;
extern volatile uint32_t rt_irq0_runs, rt_irq0_bios;
extern uint32_t rt_pit_divisor;
extern volatile uint32_t rt_fields;
extern uint8_t rt_frame_cap;
extern volatile uint8_t rt_irq0_running, rt_irq_mask;
#define RT_POINTER_SIZE 16
struct rt_pointer { uint16_t masked_x0, masked_y0, masked_x1, masked_y1; uint8_t shown; };
extern struct rt_pointer rt_pointer;
void rt_pointer_mask(uint8_t *frame);
void rt_pointer_patch(uint8_t *box, int16_t x0, int16_t y0, uint16_t stride);
void rt_video_refresh(void);
void rt_video_frame(void);
void rt_int10(void);
void maybe_field(void);
#define RT_FIELD_POINT() maybe_field()
struct vram_row { uint16_t lo, hi; };
extern struct vram_row rt_vram_rows[200];
extern uint16_t rt_vram_top, rt_vram_bottom, rt_vdrv_depth;
void rt_vram_stray(void) __attribute__((noreturn));
struct rt_ega_regs {
    uint8_t seq_index, map_mask, gc_index, set_reset, enable_set_reset, color_compare,
            data_rotate, read_map, mode, misc, color_dont_care, bit_mask;
    uint8_t latch[4];
    uint8_t attr[16], overscan;
};
extern uint8_t *rt_ega_planes;
extern struct rt_ega_regs rt_ega_regs;
void rt_ega_mode(void);
'''
VIDEO_PLATFORM = r'''
#pragma once
#include <stdint.h>
struct plat_rect { uint16_t x0, y0, x1, y1; };
struct plat_patch { uint16_t x0, y0, x1, y1; const uint8_t *pixels; };
void plat_present(const uint8_t *view, const struct plat_rect *rects, int32_t n, const struct plat_patch *patch);
void plat_palette(const uint8_t *dac);
void plat_service(void);
void plat_present_ega(const uint8_t *planes, const struct plat_rect *rects, int32_t n);
void plat_palette_ega(const uint8_t *colours);
'''
VIDEO_HARNESS = r'''
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "runtime.h"
#include "platform.h"
void rt_video_publish(void);
/* Mode 13h only: the EGA path is never taken. */
uint8_t *rt_ega_planes;
struct rt_ega_regs rt_ega_regs;
void rt_ega_mode(void) { abort(); }
void plat_present_ega(const uint8_t *planes, const struct plat_rect *rects, int32_t n) { abort(); }
void plat_palette_ega(const uint8_t *colours) { abort(); }
static uint8_t memory[0x110000];
uint8_t *rt_guest = memory + 0x10ffff;
struct rt_regs rt_r;
uint16_t g_es;
volatile uint32_t rt_irq0_runs, rt_irq0_bios;
uint32_t rt_pit_divisor = 65536;    /* 18 deliveries a second */
volatile uint8_t rt_irq0_running, rt_irq_mask;
struct rt_pointer rt_pointer;
void rt_pointer_mask(uint8_t *frame) {}
void rt_pointer_patch(uint8_t *box, int16_t x0, int16_t y0, uint16_t stride) {}
static uint8_t shown[64000];
static unsigned seed = 14, fielding, driving, spanning, display;
static unsigned fields, raced, presents, owed, polls, framed_presents;
static unsigned polled, poll_irq0, since_poll, poll_owed, deferred, blanked;
/* inside a palette call (AX=1012h, a mode set): its pending rows show first (rt_palette_rows) */
static unsigned palette_call, palette_presents;
static unsigned rate = 3;           /* 1 in rate field points takes a field; 30: the game outpaces fields */
static unsigned waiting, opened, capped, capped_polls, capped_waits, last_return; /* rt_frame_cap: polls return once per field */
/* the frame boundary holds: a poll within the last second of IRQ0 */
static int framed(void) { return polled && rt_irq0_runs - poll_irq0 < 18; }
static unsigned next(unsigned n) { seed = seed * 1103515245u + 12345u; return (seed >> 8) % n; }
void rt_stop(const char *what, uint32_t a, uint32_t b) { fprintf(stderr, "stop %s\n", what); abort(); }
void rt_unsupported(const char *what, uint16_t v, uint16_t cs, uint16_t ip) { rt_stop(what, v, 0); }
/* The field task: a level-1 interrupt, never nested in itself. */
static void field(void)
{
    if (fielding) return;
    fielding = 1;
    ++fields;
    ++rt_fields;
    blanked = 1;
    opened += waiting && !rt_irq_mask;
    raced += driving || spanning || display;
    rt_video_refresh();
    fielding = 0;
}
void maybe_field(void) { if (!next(rate)) field(); }
void plat_service(void) {}
uint8_t *rt_span(uint32_t a, uint32_t n)
{
    assert(!spanning);              /* a present inside a present */
    spanning = 1;
    maybe_field();
    spanning = 0;
    return rt_guest - a - n + 1;
}
void plat_present(const uint8_t *view, const struct plat_rect *r, int32_t n, const struct plat_patch *patch)
{
    assert(!display && !driving);   /* inside a display update or a driver call */
    if (framed()) {
        if (since_poll && !palette_call) {
            fprintf(stderr, "a frame published after the last poll was presented\n");
            exit(1);
        }
        ++framed_presents;
        palette_presents += palette_call;
    }
    display = 1;
    for (int32_t k = 0; k < n; ++k)
        for (unsigned y = r[k].y0; y < r[k].y1; ++y)
            for (unsigned x = r[k].x0; x < r[k].x1; ++x) shown[y * 320 + x] = view[-1 - (int32_t)(y * 320 + x)];
    ++presents;
    owed = poll_owed = blanked = 0;
    maybe_field();
    display = 0;
}
void plat_palette(const uint8_t *dac)
{
    assert(!display);
    if (rt_vram_top < rt_vram_bottom) {     /* a VGA shows them before its DAC changes */
        fprintf(stderr, "a palette change with stored rows not presented\n");
        exit(1);
    }
    display = 1;
    maybe_field();
    display = 0;
}
static void video_bios(uint16_t ax)
{
    rt_r.ax = ax;
    rt_r.bx = (uint16_t)next(200);
    rt_r.cx = (uint16_t)next(56);
    rt_r.dx = 0;
    g_es = 0x1000;
    palette_call = ax == 0x1012 || ax == 0x0013;
    rt_int10();
    palette_call = 0;
}
/* A graphics driver call (possibly nested) as rt_vram_mark and rt_vdrv_return. */
static void driver(unsigned depth)
{
    ++rt_vdrv_depth;
    ++driving;
    for (unsigned k = next(4); k--;) {
        unsigned y = next(200), x0 = next(320), x1 = x0 + 1 + next(320 - x0);
        for (unsigned x = x0; x < x1; ++x) wr8(0xa0000 + y * 320 + x, (uint8_t)next(256));
        struct vram_row *row = &rt_vram_rows[y];
        if (!row->hi || x0 < row->lo) row->lo = (uint16_t)x0;
        if (x1 > row->hi) row->hi = (uint16_t)x1;
        if (y < rt_vram_top) rt_vram_top = (uint16_t)y;
        if (y + 1 > rt_vram_bottom) rt_vram_bottom = (uint16_t)(y + 1);
        owed = 1;
        maybe_field();
        if (depth < 2 && !next(4)) driver(depth + 1);
    }
    --driving;
    maybe_field();
    if (!--rt_vdrv_depth && rt_vram_bottom) {
        since_poll = 1;
        poll_owed = 0;              /* drawing over the poll's frame: superseded */
        rt_video_publish();
    }
}
/* INT 33h AX=3 after a frame's drawing. */
static void poll(void)
{
    ++polls;
    polled = 1;
    poll_irq0 = rt_irq0_runs;
    poll_owed = owed;
    since_poll = 0;
    unsigned before = presents, due = blanked, at = fields, open = opened;
    unsigned wait = rt_frame_cap && capped && at == last_return;   /* no field since the last return */
    rt_irq_mask = 1;                /* inside the INT 33h service */
    waiting = rt_frame_cap;
    rt_video_frame();
    waiting = 0;
    if (rt_irq_mask != 1) {
        fprintf(stderr, "the service's tick hold was not restored\n");
        exit(1);
    }
    rt_irq_mask = 0;
    if (rt_frame_cap) {
        if (capped && fields == last_return) {
            fprintf(stderr, "two capped polls returned in one field\n");
            exit(1);
        }
        if (wait && opened == open) {
            fprintf(stderr, "a capped poll waited holding the tick\n");
            exit(1);
        }
        ++capped;
        ++capped_polls;
        capped_waits += wait;
    }
    last_return = fields;
    if (owed && due && presents == before) {
        fprintf(stderr, "a poll after a field held its frame\n");
        exit(1);
    }
    deferred += owed && presents == before;
}
int main(void)
{
    video_bios(0x0013);
    unsigned checked = 0;
    for (unsigned step = 0; step < 28000; ++step) {
        unsigned what = next(100);
        if (what < 60) driver(0);
        else if (what < 75) video_bios(0x1012);
        else if (what < 76) video_bios(0x0013);
        else if (step > 2000 && what < 90 && (step / 4000) % 2 == 0) poll();
        if (!next(40)) ++rt_irq0_runs;
        rt_frame_cap = step >= 24000;     /* a poll phase of its own */
        if (!rt_frame_cap) capped = 0;
        rate = (step / 4000) % 2 == 0 && (step / 1000) % 2 ? 30 : 3;
        if (next(rate == 3 ? 2 : 10)) continue;
        field();
        /* outside every display path: what was published (or, with frames,
         * ended by a poll) is shown */
        if (framed() ? poll_owed : owed) {
            fprintf(stderr, "step %u: a %s frame was not shown\n", step, framed() ? "polled" : "published");
            return 1;
        }
        if (presents != checked && !rt_vram_bottom) {   /* no rows left to present */
            checked = presents;
            for (unsigned k = 0; k < 64000; ++k) assert(shown[k] == rd8(0xa0000 + k));
        }
    }
    printf("fields %u, %u inside the main display path, presents %u (%u framed by %u polls, %u deferred, "
           "%u before a palette), %u capped polls (%u waited)\n",
           fields, raced, presents, framed_presents, polls, deferred, palette_presents, capped_polls, capped_waits);
    assert(raced > 1000 && presents > 1000 && framed_presents > 500 && presents - framed_presents > 1000);
    assert(palette_presents > 0);       /* the palette rule is exercised */
    assert(deferred > 100);
    assert(capped_waits > 100);
    return 0;
}
'''


def run(header, good):
    (ROOT / 'tmp').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='display-queue-', dir=ROOT / 'tmp') as name:
        p = Path(name)
        (p / 'DisplayQueue.h').write_text(header)
        (p / 'test.cpp').write_text(HARNESS)
        subprocess.run(['c++', '-std=c++17', '-O2', str(p / 'test.cpp'), '-o', str(p / 'test')], check=True)
        r = subprocess.run([str(p / 'test')], capture_output=True)
        assert (r.returncode == 0) == good, r.stderr.decode()
        print('display queue: ok' if good else 'display queue: planted fault caught')


def run_video(source, good):
    with tempfile.TemporaryDirectory(prefix='display-field-', dir=ROOT / 'tmp') as name:
        p = Path(name)
        (p / 'runtime.h').write_text(VIDEO_RUNTIME)
        (p / 'platform.h').write_text(VIDEO_PLATFORM)
        (p / 'video.c').write_text(source)
        (p / 'test.c').write_text(VIDEO_HARNESS)
        subprocess.run(['cc', '-std=c11', '-O2', '-I', str(p), str(p / 'video.c'), str(p / 'test.c'),
                        '-o', str(p / 'test')], check=True)
        r = subprocess.run([str(p / 'test')], capture_output=True)
        assert (r.returncode == 0) == good, (r.stdout + r.stderr).decode()
        print(f'field task: {r.stdout.decode().strip()}' if good else 'field task: planted fault caught')


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--sabotage', action='store_true')
    args = ap.parse_args()
    header = (ROOT / 'src/platform/amiga/DisplayQueue.h').read_text()
    run(header, True)
    if args.sabotage:
        for old, new in [('b < 2', 'b < 1'),
                         ('pending = -1;\n        return shown ^ 1;', 'return shown ^ 1;'),
                         ('return shown ^ 1;', 'return shown;')]:
            assert old in header
            run(header.replace(old, new, 1), False)
    video = (ROOT / 'src/runtime/video.c').read_text()
    run_video(video, True)
    if args.sabotage:
        # the field task presents during a publish, a video BIOS call, a driver call
        for old, new in [(' && !busy && ', ' && '),
                         ('    set_busy(1);\n    published = 1;', '    published = 1;'),
                         ('    set_busy(1);\n    switch', '    switch'),
                         ('published && !rt_vdrv_depth', 'published'),
                         # between polls: a publication presents; a poll's frame is not shown
                         ('    published = 1;\n    ready = 0;', '    published = 1;'),
                         ('if (rt_present_due && !framed()) {', 'if (rt_present_due) {'),
                         ('        } else {\n            ready = 1;', '        } else {\n            ready = 0;'),
                         # the cap: never waits, waits holding the tick, does not restore it, waits once
                         ('if (rt_frame_cap) {\n        pace();', 'if (0) {\n        pace();'),
                         ('        --rt_irq_mask;\n', ''),
                         ('        ++rt_irq_mask;\n', ''),
                         ('    frame_field = rt_fields;\n', ''),
                         # a palette change before the rows stored ahead of it (e24c11f)
                         ('    if (rt_vram_top < rt_vram_bottom) {\n        present();\n    }\n}', '}')]:
            assert old in video
            run_video(video.replace(old, new, 1), False)
