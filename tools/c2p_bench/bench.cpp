// C2P bench outside the game (tools/c2p_bench/README.md): the game's display
// (8 planes, 320x200, AGA wide fetch; SWotL.cpp) and its present path replayed
// on captured presents (p00..pNN: the reversed guest view and the rectangle
// list at plat_present), per variant: the dirty rows of both bitmaps
// (DisplayQueue.h), the conversion, and a hash of the back bitmap after each
// present. Interrupts off, copper and bitplane DMA on; time from CIA-B TOD
// (horizontal sync, 64 us). Results in `results` for bench.gdb at bench_done.
#include <proto/exec.h>
#include <proto/dos.h>
#include <proto/graphics.h>
#include <exec/memory.h>
#include <graphics/gfx.h>
#include <hardware/dmabits.h>
#include <hardware/intbits.h>
#include "AmigaHardware.h"
#include "Bitmap.h"
#include "CopperList.h"

#define W 320
#define H 200
#define PLANES 8
#define PLANE_BYTES (W / 8 * H)
#define VIEW 64000u
#define MAX_PRESENTS 64
#define MAX_RECTS 200
#define REPS 3
#define VARIANTS 5

struct Box { uint16_t x0, y0, x1, y1; };
struct Row { uint16_t lo, hi; };

struct Result {
    uint32_t presents, reps, variants;
    uint32_t copy[VARIANTS][REPS], convert[VARIANTS][REPS];  // TOD lines, summed per present
    uint32_t total[VARIANTS][REPS];                          // TOD lines, the whole sequence
    uint32_t hash[VARIANTS][MAX_PRESENTS];
    uint32_t pixels[MAX_PRESENTS];                           // converted per present
};
__attribute__((aligned(4))) Result results;

extern "C" void __attribute__((noinline)) bench_done(void) { __asm__ volatile("" ::: "memory"); }
// Debugging a variant (make DUMP_AT=0xVVKKKK (V << 16 | K), run.sh DUMP=1): bench_dump
// after variant V's present K, the back bitmap at dump_planes. (The gdb stub
// drops memory writes, so the choice is built in.)
#ifndef DUMP_AT
#define DUMP_AT 0xffffffffu
#endif
__attribute__((aligned(4))) const uint8_t* dump_planes;
extern "C" void __attribute__((noinline)) bench_dump(void) { __asm__ volatile("" ::: "memory"); }

// Setup failed (no Fast RAM, a missing capture): stop at bench_done anyway, so
// run.sh gets results it rejects instead of waiting out its deadline.
static int fail(uint32_t code)
{
    results.variants = 0xbad00000u | code;
    bench_done();
    return 20;
}

static uint8_t* vram[MAX_PRESENTS];           // reversed: pixel i at vram[k][VIEW - 1 - i]
static Box* rects[MAX_PRESENTS];
static uint16_t count[MAX_PRESENTS];
__attribute__((aligned(4))) static uint32_t frame[16000 + 8];
#define STAGING_BYTES 8192
__attribute__((aligned(4))) static uint8_t staging[STAGING_BYTES + 32];
static Row rows[2][H];
static struct BitMap bm[2];
static uint8_t* screen[2];

static volatile uint8_t* const cia_b = (volatile uint8_t*)0xbfd000;
static uint32_t tod()
{
    uint32_t hi = cia_b[0xa00], mid = cia_b[0x900], lo = cia_b[0x800];   // hi latches until lo
    return hi << 16 | mid << 8 | lo;
}

// Kalms c2p1x1_8_c5_bm (the game's): d0/d1 width/height, d2/d3 x/y, a0 chunky, a1 BitMap.
static void c2p_bm(const void* chunky, int32_t w, int32_t h, int32_t x, int32_t y, struct BitMap* b)
{
    register int32_t d0 __asm("d0") = w;
    register int32_t d1 __asm("d1") = h;
    register int32_t d2 __asm("d2") = x;
    register int32_t d3 __asm("d3") = y;
    register const void* a0 __asm("a0") = chunky;
    register struct BitMap* a1 __asm("a1") = b;
    __asm volatile("jsr c2p1x1_8_c5_bm" : "+r"(d0), "+r"(d1), "+r"(a0), "+r"(a1)
                   : "r"(d2), "r"(d3) : "cc", "memory");
}

// Kalms c2p1x1_8_c5_030_2 (k030.s, BPLSIZE 8000): init d0 width, d1 rows, d3 0;
// then a0 chunky (width * rows contiguous), a1 plane 0's first byte.
static void c2p_030(const void* chunky, int32_t w, int32_t h, uint8_t* plane0)
{
    {
        register int32_t d0 __asm("d0") = w;
        register int32_t d1 __asm("d1") = h;
        register int32_t d3 __asm("d3") = 0;
        __asm volatile("jsr c2p1x1_8_c5_030_2_init" : "+r"(d0), "+r"(d1), "+r"(d3) : : "cc", "memory");
    }
    register const void* a0 __asm("a0") = chunky;
    register uint8_t* a1 __asm("a1") = plane0;
    __asm volatile("jsr c2p1x1_8_c5_030_2" : "+r"(a0), "+r"(a1) : : "d0", "d1", "cc", "memory");
}

static void mark(uint16_t x0, uint16_t y0, uint16_t x1, uint16_t y1)
{
    for (uint16_t y = y0; y < y1; ++y) {
        for (uint16_t b = 0; b < 2; ++b) {
            Row& r = rows[b][y];
            if (!r.hi) { r.lo = x0; r.hi = x1; }
            else { if (x0 < r.lo) r.lo = x0; if (x1 > r.hi) r.hi = x1; }
        }
    }
}

// video.c present(): each rectangle's longs byte-swapped into guest order.
static void copy_view(uint16_t k)
{
    for (uint16_t n = 0; n < count[k]; ++n) {
        const Box& r = rects[k][n];
        uint32_t w = (uint32_t)(r.x1 - r.x0) / 4;
        for (uint16_t y = r.y0; y < r.y1; ++y) {
            uint32_t o = y * 320u + r.x0;
            const uint32_t* s = (const uint32_t*)(vram[k] + VIEW - o - w * 4);
            uint32_t* d = frame + o / 4 + w;
            for (uint32_t c = w; c; --c) *--d = __builtin_bswap32(*s++);
        }
    }
}

typedef void (*Convert)(uint16_t back, uint16_t k);

// SWotL::finishDisplayUpdate (VGA): runs of rows with equal columns; a narrow
// run gathered into staging for one call (F10).
static void convert_game(uint16_t back, uint16_t)
{
    const uint8_t* f = (const uint8_t*)frame;
    for (uint16_t y = 0; y < H;) {
        Row r = rows[back][y];
        if (!r.hi) { ++y; continue; }
        uint16_t w = r.hi - r.lo, end = y + 1;
        uint32_t room = w == W ? H : STAGING_BYTES / w;
        while (end < H && end - y < room && rows[back][end].lo == r.lo && rows[back][end].hi == r.hi) ++end;
        const uint8_t* chunky = f + y * W + r.lo;
        if (w != W && end - y > 1) {
            uint32_t* d = (uint32_t*)staging;
            for (uint16_t k = y; k < end; ++k) {
                const uint32_t* s = (const uint32_t*)(f + k * W + r.lo);
                for (uint16_t c = w / 4; c; --c) *d++ = *s++;
            }
            chunky = staging;
        }
        c2p_bm(chunky, w, end - y, r.lo, y, &bm[back]);
        for (; y < end; ++y) rows[back][y].hi = 0;
    }
}

// The 68030 kernel: full-width runs in one call, narrower rows one by one.
static void convert_030(uint16_t back, uint16_t)
{
    const uint8_t* f = (const uint8_t*)frame;
    for (uint16_t y = 0; y < H;) {
        Row r = rows[back][y];
        if (!r.hi) { ++y; continue; }
        uint16_t w = r.hi - r.lo, end = y + 1;
        if (w == W) {
            while (end < H && rows[back][end].lo == 0 && rows[back][end].hi == W) ++end;
        }
        c2p_030(f + y * W + r.lo, w, end - y, screen[back] + y * (W / 8) + r.lo / 8);
        for (; y < end; ++y) rows[back][y].hi = 0;
    }
}

// Full-width runs through the 68030 kernel, narrower ones as the game does.
static void convert_hybrid(uint16_t back, uint16_t)
{
    const uint8_t* f = (const uint8_t*)frame;
    for (uint16_t y = 0; y < H;) {
        Row r = rows[back][y];
        if (!r.hi) { ++y; continue; }
        uint16_t w = r.hi - r.lo, end = y + 1;
        uint32_t room = w == W ? H : STAGING_BYTES / w;
        while (end < H && end - y < room && rows[back][end].lo == r.lo && rows[back][end].hi == r.hi) ++end;
        if (w == W) {
            c2p_030(f + y * W, W, end - y, screen[back] + y * (W / 8));
        } else {
            const uint8_t* chunky = f + y * W + r.lo;
            if (end - y > 1) {
                uint32_t* d = (uint32_t*)staging;
                for (uint16_t k = y; k < end; ++k) {
                    const uint32_t* s = (const uint32_t*)(f + k * W + r.lo);
                    for (uint16_t c = w / 4; c; --c) *d++ = *s++;
                }
                chunky = staging;
            }
            c2p_bm(chunky, w, end - y, r.lo, y, &bm[back]);
        }
        for (; y < end; ++y) rows[back][y].hi = 0;
    }
}

// The copy-free 68030 kernels (reversed_kernel.py; k030s.s swaps each long,
// k030n.s folds the swap into the merges): a0 the host byte after pixel o's
// in the reversed view (TOP - o + 1), as the game's guest memory holds it.
#define C2P_REVERSED(name)                                                                   \
    static void name(const uint8_t* after, int32_t w, int32_t h, uint8_t* plane0)            \
    {                                                                                        \
        {                                                                                    \
            register int32_t d0 __asm("d0") = w;                                             \
            register int32_t d1 __asm("d1") = h;                                             \
            register int32_t d3 __asm("d3") = 0;                                             \
            __asm volatile("jsr " #name "_init" : "+r"(d0), "+r"(d1), "+r"(d3) : : "cc", "memory"); \
        }                                                                                    \
        register const void* a0 __asm("a0") = after;                                         \
        register uint8_t* a1 __asm("a1") = plane0;                                           \
        __asm volatile("jsr " #name : "+r"(a0), "+r"(a1) : : "d0", "d1", "cc", "memory");   \
    }
C2P_REVERSED(c2p030s)
C2P_REVERSED(c2p030n)
// Their pass-1 buffer is the caller's (c2p_reversed.py): a full screen's half,
// then 4 bytes for the final prefetch.
extern "C" uint8_t *c2p030s_fastbuf, *c2p030n_fastbuf;
__attribute__((aligned(4))) static uint8_t pass1[W * H / 2 + 4];

// No copy: full-width runs in one call, narrower rows one by one, straight
// from the view.
template <void (*kernel)(const uint8_t*, int32_t, int32_t, uint8_t*)>
static void convert_reversed(uint16_t back, uint16_t k)
{
    const uint8_t* top = vram[k] + VIEW;    // TOP + 1
    for (uint16_t y = 0; y < H;) {
        Row r = rows[back][y];
        if (!r.hi) { ++y; continue; }
        uint16_t w = r.hi - r.lo, end = y + 1;
        if (w == W) {
            while (end < H && rows[back][end].lo == 0 && rows[back][end].hi == W) ++end;
        }
        kernel(top - (y * W + r.lo), w, end - y, screen[back] + y * (W / 8) + r.lo / 8);
        for (; y < end; ++y) rows[back][y].hi = 0;
    }
}

static const Convert variants[VARIANTS] = {convert_game, convert_030, convert_hybrid, convert_reversed<c2p030s>,
                                           convert_reversed<c2p030n>};
static const bool copies[VARIANTS] = {true, true, true, false, false};

static uint32_t hash_bitmap(uint16_t b)
{
    const uint32_t* p = (const uint32_t*)screen[b];
    uint32_t h = 0;
    for (uint32_t n = PLANES * PLANE_BYTES / 4; n; --n) h = (h << 5 | h >> 27) ^ *p++;
    return h;
}

static uint32_t converted_pixels(uint16_t back)
{
    uint32_t n = 0;
    for (uint16_t y = 0; y < H; ++y) if (rows[back][y].hi) n += rows[back][y].hi - rows[back][y].lo;
    return n;
}

static bool load(struct DosLibrary* DOSBase, uint16_t k)
{
    char name[16] = "p00.vram";
    name[1] = (char)('0' + k / 10);
    name[2] = (char)('0' + k % 10);
    BPTR fh = Open((STRPTR)name, MODE_OLDFILE);
    if (!fh) return false;
    vram[k] = (uint8_t*)AllocMem(VIEW, MEMF_FAST);
    bool ok = vram[k] && Read(fh, vram[k], VIEW) == (LONG)VIEW;
    Close(fh);
    name[4] = 'r', name[5] = 'e', name[6] = 'c', name[7] = 't';
    fh = Open((STRPTR)name, MODE_OLDFILE);
    if (!ok || !fh) return false;
    rects[k] = (Box*)AllocMem(MAX_RECTS * sizeof(Box), MEMF_FAST);
    LONG got = rects[k] ? Read(fh, rects[k], MAX_RECTS * sizeof(Box)) : -1;
    Close(fh);
    if (got <= 0 || got % sizeof(Box)) return false;
    count[k] = (uint16_t)(got / sizeof(Box));
    return true;
}

int main(int, char**)
{
    struct DosLibrary* DOSBase = (struct DosLibrary*)OpenLibrary((STRPTR)"dos.library", 37);
    if (!DOSBase) return fail(1);
    uint16_t n = 0;
    while (n < MAX_PRESENTS && load(DOSBase, n)) ++n;
    results.presents = n;
    results.reps = REPS;
    results.variants = VARIANTS;
    c2p030s_fastbuf = c2p030n_fastbuf = pass1;
    static uint32_t copper[2][400];
    static CopperList* list;
    for (uint16_t b = 0; b < 2; ++b) {
        screen[b] = (uint8_t*)AllocMem(PLANES * PLANE_BYTES, MEMF_CHIP | MEMF_CLEAR);
        if (!screen[b]) return fail(2);
        bm[b].BytesPerRow = W / 8, bm[b].Rows = H, bm[b].Flags = 0, bm[b].Depth = PLANES;
        for (uint16_t p = 0; p < PLANES; ++p) bm[b].Planes[p] = screen[b] + p * PLANE_BYTES;
    }
    uint32_t* cop = (uint32_t*)AllocMem(sizeof copper[0], MEMF_CHIP | MEMF_CLEAR);
    if (!cop || !n) return fail(3);
    // SWotL.cpp's VGA display: the framework playfield, FMODE 3 from $38.
    AmigaHardware::hasAGAChipSet = true;
    Bitmap shown(screen[0], W, H, PLANES, false);
    list = new CopperList(cop, 400);
    uint32_t at = list->setPlayfield(1, W, H, PLANES, false, false, false, false, false, true, 0x38 + H / 2);
    cop[at++] = copperMove(ddfstrt, 0x38);
    cop[at++] = copperMove(ddfstop, 0xb0);
    list->showBitmap(at, shown);
    at += PLANES * 2;
    cop[at] = 0xfffffffe;

    Forbid();
    AmigaHardware::setInterrupts(INTF_ALL, false);
    AmigaHardware::clearInterruptRequests(INTF_ALL);
    AmigaHardware::setDMAChannels(DMAF_ALL, false);
    AmigaHardware::setCopperList(*list, true);
    AmigaHardware::setDMAChannels(DMAF_MASTER | DMAF_COPPER | DMAF_RASTER, true);

    for (uint16_t v = 0; v < VARIANTS; ++v) {
        for (uint16_t rep = 0; rep < REPS; ++rep) {
            for (uint16_t b = 0; b < 2; ++b) {
                uint32_t* p = (uint32_t*)screen[b];
                for (uint32_t c = PLANES * PLANE_BYTES / 4; c; --c) *p++ = 0;
                for (uint16_t y = 0; y < H; ++y) rows[b][y].hi = 0;
            }
            for (uint32_t c = 0; c < 16000; ++c) frame[c] = 0;
            uint32_t copy = 0, convert = 0, start = tod();
            for (uint16_t k = 0, back = 0; k < n; ++k, back ^= 1) {
                for (uint16_t r = 0; r < count[k]; ++r) {
                    const Box& q = rects[k][r];
                    mark(q.x0, q.y0, q.x1, q.y1);
                }
                if (!v && !rep) results.pixels[k] = converted_pixels(back);
                uint32_t t0 = tod();
                if (copies[v]) copy_view(k);
                uint32_t t1 = tod();
                variants[v](back, k);
                uint32_t t2 = tod();
                copy += (t1 - t0) & 0xffffff;
                convert += (t2 - t1) & 0xffffff;
                if (!rep) results.hash[v][k] = hash_bitmap(back);
                if (!rep && (uint32_t)(DUMP_AT) == ((uint32_t)v << 16 | k)) {
                    dump_planes = screen[back];
                    bench_dump();
                }
            }
            results.total[v][rep] = (tod() - start) & 0xffffff;   // rep 0 includes the hashes
            results.copy[v][rep] = copy;
            results.convert[v][rep] = convert;
        }
    }
    bench_done();
    for (;;) {}
}
