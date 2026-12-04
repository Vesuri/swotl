/* INT 10h video BIOS as the reference machine answers it: chained mode 13h
 * at A000:0000 (guest RAM) and the DAC (docs/external-surface.md); mode 0Eh
 * (the EGA version, docs/ecs-plan.md E4) in the EGA model's planes (ega.c)
 * with the attribute palette. Display (D9): the graphics driver's stores to
 * A000h mark changed rows (rt_vram_mark; in mode 0Eh the model's stores to
 * page 0, in bytes). The game's mouse poll (INT 33h AX=3, once per pass of its
 * loop, after the frame's drawing) is the frame boundary: the frame is
 * presented there if a vertical blank is due, else at the next blank unless
 * a driver call changed rows first (then the next poll's frame). Between
 * polls nothing is shown, so a cockpit gauge's erase and redraw (two driver
 * calls) never reach the screen apart. Before the first poll and once a
 * second of IRQ0 ticks passes without one, a frame is published when the
 * outermost driver call returns and presented at the first vertical blank
 * after that while no driver call runs. A platform that counts vertical
 * blanks may cap the loop at one pass per field (rt_frame_cap). DAC block
 * sets reach the platform at once, as on the VGA, after the rows stored
 * before them (rt_palette_rows). The vertical blank's work runs at a poll
 * point or in the platform's field task (an interrupt, docs/irq-plan.md
 * I5); `busy` keeps it off the main thread's display path. */
#include "runtime.h"
#include "platform.h"

__attribute__((aligned(4))) uint8_t rt_dac[768];            /* 6-bit R, G, B per entry */

/* IBM VGA BIOS default 256-colour palette, entries 0-247; mode 13h set leaves
 * 248-255 as they were (zero from power-on). Checked against the reference
 * DAC after the mode set. */
static const uint8_t default_palette[248 * 3] = {
    0x00,0x00,0x00,0x00,0x00,0x2a,0x00,0x2a,0x00,0x00,0x2a,0x2a,0x2a,0x00,0x00,0x2a,0x00,0x2a,0x2a,0x15,0x00,0x2a,0x2a,0x2a,
    0x15,0x15,0x15,0x15,0x15,0x3f,0x15,0x3f,0x15,0x15,0x3f,0x3f,0x3f,0x15,0x15,0x3f,0x15,0x3f,0x3f,0x3f,0x15,0x3f,0x3f,0x3f,
    0x00,0x00,0x00,0x05,0x05,0x05,0x08,0x08,0x08,0x0b,0x0b,0x0b,0x0e,0x0e,0x0e,0x11,0x11,0x11,0x14,0x14,0x14,0x18,0x18,0x18,
    0x1c,0x1c,0x1c,0x20,0x20,0x20,0x24,0x24,0x24,0x28,0x28,0x28,0x2d,0x2d,0x2d,0x32,0x32,0x32,0x38,0x38,0x38,0x3f,0x3f,0x3f,
    0x00,0x00,0x3f,0x10,0x00,0x3f,0x1f,0x00,0x3f,0x2f,0x00,0x3f,0x3f,0x00,0x3f,0x3f,0x00,0x2f,0x3f,0x00,0x1f,0x3f,0x00,0x10,
    0x3f,0x00,0x00,0x3f,0x10,0x00,0x3f,0x1f,0x00,0x3f,0x2f,0x00,0x3f,0x3f,0x00,0x2f,0x3f,0x00,0x1f,0x3f,0x00,0x10,0x3f,0x00,
    0x00,0x3f,0x00,0x00,0x3f,0x10,0x00,0x3f,0x1f,0x00,0x3f,0x2f,0x00,0x3f,0x3f,0x00,0x2f,0x3f,0x00,0x1f,0x3f,0x00,0x10,0x3f,
    0x1f,0x1f,0x3f,0x27,0x1f,0x3f,0x2f,0x1f,0x3f,0x37,0x1f,0x3f,0x3f,0x1f,0x3f,0x3f,0x1f,0x37,0x3f,0x1f,0x2f,0x3f,0x1f,0x27,
    0x3f,0x1f,0x1f,0x3f,0x27,0x1f,0x3f,0x2f,0x1f,0x3f,0x37,0x1f,0x3f,0x3f,0x1f,0x37,0x3f,0x1f,0x2f,0x3f,0x1f,0x27,0x3f,0x1f,
    0x1f,0x3f,0x1f,0x1f,0x3f,0x27,0x1f,0x3f,0x2f,0x1f,0x3f,0x37,0x1f,0x3f,0x3f,0x1f,0x37,0x3f,0x1f,0x2f,0x3f,0x1f,0x27,0x3f,
    0x2d,0x2d,0x3f,0x31,0x2d,0x3f,0x36,0x2d,0x3f,0x3a,0x2d,0x3f,0x3f,0x2d,0x3f,0x3f,0x2d,0x3a,0x3f,0x2d,0x36,0x3f,0x2d,0x31,
    0x3f,0x2d,0x2d,0x3f,0x31,0x2d,0x3f,0x36,0x2d,0x3f,0x3a,0x2d,0x3f,0x3f,0x2d,0x3a,0x3f,0x2d,0x36,0x3f,0x2d,0x31,0x3f,0x2d,
    0x2d,0x3f,0x2d,0x2d,0x3f,0x31,0x2d,0x3f,0x36,0x2d,0x3f,0x3a,0x2d,0x3f,0x3f,0x2d,0x3a,0x3f,0x2d,0x36,0x3f,0x2d,0x31,0x3f,
    0x00,0x00,0x1c,0x07,0x00,0x1c,0x0e,0x00,0x1c,0x15,0x00,0x1c,0x1c,0x00,0x1c,0x1c,0x00,0x15,0x1c,0x00,0x0e,0x1c,0x00,0x07,
    0x1c,0x00,0x00,0x1c,0x07,0x00,0x1c,0x0e,0x00,0x1c,0x15,0x00,0x1c,0x1c,0x00,0x15,0x1c,0x00,0x0e,0x1c,0x00,0x07,0x1c,0x00,
    0x00,0x1c,0x00,0x00,0x1c,0x07,0x00,0x1c,0x0e,0x00,0x1c,0x15,0x00,0x1c,0x1c,0x00,0x15,0x1c,0x00,0x0e,0x1c,0x00,0x07,0x1c,
    0x0e,0x0e,0x1c,0x11,0x0e,0x1c,0x15,0x0e,0x1c,0x18,0x0e,0x1c,0x1c,0x0e,0x1c,0x1c,0x0e,0x18,0x1c,0x0e,0x15,0x1c,0x0e,0x11,
    0x1c,0x0e,0x0e,0x1c,0x11,0x0e,0x1c,0x15,0x0e,0x1c,0x18,0x0e,0x1c,0x1c,0x0e,0x18,0x1c,0x0e,0x15,0x1c,0x0e,0x11,0x1c,0x0e,
    0x0e,0x1c,0x0e,0x0e,0x1c,0x11,0x0e,0x1c,0x15,0x0e,0x1c,0x18,0x0e,0x1c,0x1c,0x0e,0x18,0x1c,0x0e,0x15,0x1c,0x0e,0x11,0x1c,
    0x14,0x14,0x1c,0x16,0x14,0x1c,0x18,0x14,0x1c,0x1a,0x14,0x1c,0x1c,0x14,0x1c,0x1c,0x14,0x1a,0x1c,0x14,0x18,0x1c,0x14,0x16,
    0x1c,0x14,0x14,0x1c,0x16,0x14,0x1c,0x18,0x14,0x1c,0x1a,0x14,0x1c,0x1c,0x14,0x1a,0x1c,0x14,0x18,0x1c,0x14,0x16,0x1c,0x14,
    0x14,0x1c,0x14,0x14,0x1c,0x16,0x14,0x1c,0x18,0x14,0x1c,0x1a,0x14,0x1c,0x1c,0x14,0x1a,0x1c,0x14,0x18,0x1c,0x14,0x16,0x1c,
    0x00,0x00,0x10,0x04,0x00,0x10,0x08,0x00,0x10,0x0c,0x00,0x10,0x10,0x00,0x10,0x10,0x00,0x0c,0x10,0x00,0x08,0x10,0x00,0x04,
    0x10,0x00,0x00,0x10,0x04,0x00,0x10,0x08,0x00,0x10,0x0c,0x00,0x10,0x10,0x00,0x0c,0x10,0x00,0x08,0x10,0x00,0x04,0x10,0x00,
    0x00,0x10,0x00,0x00,0x10,0x04,0x00,0x10,0x08,0x00,0x10,0x0c,0x00,0x10,0x10,0x00,0x0c,0x10,0x00,0x08,0x10,0x00,0x04,0x10,
    0x08,0x08,0x10,0x0a,0x08,0x10,0x0c,0x08,0x10,0x0e,0x08,0x10,0x10,0x08,0x10,0x10,0x08,0x0e,0x10,0x08,0x0c,0x10,0x08,0x0a,
    0x10,0x08,0x08,0x10,0x0a,0x08,0x10,0x0c,0x08,0x10,0x0e,0x08,0x10,0x10,0x08,0x0e,0x10,0x08,0x0c,0x10,0x08,0x0a,0x10,0x08,
    0x08,0x10,0x08,0x08,0x10,0x0a,0x08,0x10,0x0c,0x08,0x10,0x0e,0x08,0x10,0x10,0x08,0x0e,0x10,0x08,0x0c,0x10,0x08,0x0a,0x10,
    0x0b,0x0b,0x10,0x0c,0x0b,0x10,0x0d,0x0b,0x10,0x0f,0x0b,0x10,0x10,0x0b,0x10,0x10,0x0b,0x0f,0x10,0x0b,0x0d,0x10,0x0b,0x0c,
    0x10,0x0b,0x0b,0x10,0x0c,0x0b,0x10,0x0d,0x0b,0x10,0x0f,0x0b,0x10,0x10,0x0b,0x0f,0x10,0x0b,0x0d,0x10,0x0b,0x0c,0x10,0x0b,
    0x0b,0x10,0x0b,0x0b,0x10,0x0c,0x0b,0x10,0x0d,0x0b,0x10,0x0f,0x0b,0x10,0x10,0x0b,0x0f,0x10,0x0b,0x0d,0x10,0x0b,0x0c,0x10,
};

/* BIOS data area */
#define BDA_MODE      0x449
#define BDA_COLUMNS   0x44a
#define BDA_PAGE_SIZE 0x44c
#define BDA_PAGE_OFF  0x44e
#define BDA_CURSOR    0x450
#define BDA_PAGE      0x462
#define BDA_ROWS      0x484
#define BDA_CHAR_H    0x485

static void bda_mode(uint8_t mode, uint16_t columns, uint16_t page_size, uint16_t char_h)
{
    wr8(BDA_MODE, mode);
    wr16(BDA_COLUMNS, columns);
    wr16(BDA_PAGE_SIZE, page_size);
    wr16(BDA_PAGE_OFF, 0);
    for (uint32_t a = BDA_CURSOR; a < BDA_CURSOR + 16; ++a) {
        wr8(a, 0);
    }
    wr8(BDA_PAGE, 0);
    wr8(BDA_ROWS, 24);
    wr16(BDA_CHAR_H, char_h);
}

/* Mode 0Eh's DAC entries 0-63 as the reference's mode set leaves them: the
 * CGA colours (bit 0 blue, 1 green, 2 red at 2Ah, bit 4 intensity 15h, bits
 * 3 and 5 ignored; colour 6 brown) for each attribute value; 64-255 as they
 * were (zero from power-on). */
static void ega_dac(void)
{
    for (int k = 0; k < 64; ++k) {
        uint8_t i = (k & 0x10) ? 0x15 : 0;
        rt_dac[k * 3] = (uint8_t)((k & 4 ? 0x2a : 0) + i);
        rt_dac[k * 3 + 1] = (uint8_t)((k & 0x17) == 6 ? 0x15 : (k & 2 ? 0x2a : 0) + i);
        rt_dac[k * 3 + 2] = (uint8_t)((k & 1 ? 0x2a : 0) + i);
    }
}

static int ega_mode(void)
{
    return rd8(BDA_MODE) == 0x0e;
}

/* Mode 0Eh: the 16 colours, each the DAC entry its attribute palette
 * register selects (attribute mode 09h, colour select 0). */
static void ega_palette(void)
{
    __attribute__((aligned(4))) static uint8_t colours[16 * 3];
    for (int k = 0; k < 16; ++k) {
        uint8_t c = rt_ega_regs.attr[k] & 0x3f;
        for (int g = 0; g < 3; ++g) {
            colours[k * 3 + g] = rt_dac[c * 3 + g];
        }
    }
    plat_palette_ega(colours);
}

static void set_mode(void)
{
    if (AL(rt_r.ax) == 0x0e) {
        bda_mode(0x0e, 80, 0x4000, 8);
        rt_ega_mode();
        ega_dac();
        return;
    }
    if (AL(rt_r.ax) != 0x13) {
        rt_unsupported("video mode", 0x10, 0, 0);
    }
    bda_mode(0x13, 40, 0x2000, 8);
    for (uint32_t a = 0xa0000; a < 0xb0000; ++a) {
        wr8(a, 0);
    }
    for (int k = 0; k < 248 * 3; ++k) {
        rt_dac[k] = default_palette[k];
    }
}

/* Changed columns [lo, hi) per row (hi 0: none) over rows [top, bottom);
 * written by rt_vram_mark (rt_entry.s) and ega.c (runtime.h) */
__attribute__((aligned(4))) struct vram_row rt_vram_rows[200];
uint16_t rt_vram_top = 200, rt_vram_bottom = 0;
uint16_t rt_vdrv_depth;          /* calls into the graphics driver in progress */
static uint8_t published;        /* a driver call that changed rows has returned */
static uint8_t polled;           /* the game polls the mouse: frames end there */
static uint8_t ready;            /* rows unchanged since the poll's frame */
__attribute__((aligned(4))) static uint32_t poll_irq0;       /* IRQ0 deliveries at the last poll */
volatile uint8_t rt_present_due;
__attribute__((aligned(4))) volatile uint32_t rt_fields;
uint8_t rt_frame_cap;
__attribute__((aligned(4))) static uint32_t frame_field;     /* rt_fields when the last poll returned */
static volatile uint8_t busy;    /* the main thread presents or sets the video mode or DAC */
__attribute__((aligned(4))) static struct plat_rect rects[200];
/* Mode 0Eh: the shown page's four planes, plane p at p * 16000. */
__attribute__((aligned(4))) static uint32_t frame[16000];
/* Mode 13h: the masked pointer's box (platform.h plat_patch), at most two
 * 32-pixel groups by RT_POINTER_SIZE rows, plus 32 bytes of C2P lookahead. */
__attribute__((aligned(4))) static uint32_t patch_pixels[RT_POINTER_SIZE * 64 / 4 + 8];
static struct plat_patch patch;

/* The display path's memory accesses stay inside busy (a compiler barrier on
 * each side). */
static inline void set_busy(uint8_t on)
{
    __asm__ volatile("" ::: "memory");
    busy = on;
    __asm__ volatile("" ::: "memory");
}

void rt_vram_stray(void)
{
    rt_stop("video memory store outside a graphics driver call", 0, 0);
}

static void vram_all(void)
{
    for (int r = 0; r < 200; ++r) {
        rt_vram_rows[r].lo = 0;
        rt_vram_rows[r].hi = ega_mode() ? 80 : 320;
    }
    rt_vram_top = 0;
    rt_vram_bottom = 200;
}

/* The changed rows as rectangles of whole 32-pixel groups (the c2p's
 * unit; in mode 0Eh whole words of plane bytes), rows with equal columns
 * merged; the marks are cleared. */
static void present(void)
{
    int32_t n = 0;
    int ega = ega_mode();
    uint16_t group = ega ? 2 : 32;
    /* The pointer masked at the last present: from video memory again
     * (pointer.c; in mode 0Eh a logical pixel is two hires pixels). */
    for (uint16_t y = rt_pointer.masked_y0; y < rt_pointer.masked_y1; ++y) {
        struct vram_row *row = &rt_vram_rows[y];
        uint16_t lo = rt_pointer.masked_x0, hi = rt_pointer.masked_x1;
        if (ega) {
            lo = (uint16_t)(lo / 4);
            hi = (uint16_t)((hi + 3) / 4);
        }
        row->lo = row->hi && row->lo < lo ? row->lo : lo;
        row->hi = row->hi > hi ? row->hi : hi;
    }
    if (rt_pointer.masked_y1) {
        rt_vram_top = rt_vram_top < rt_pointer.masked_y0 ? rt_vram_top : rt_pointer.masked_y0;
        rt_vram_bottom = rt_vram_bottom > rt_pointer.masked_y1 ? rt_vram_bottom : rt_pointer.masked_y1;
        rt_pointer.masked_y1 = 0;
    }
    for (int r = rt_vram_top; r < rt_vram_bottom; ++r) {
        RT_FIELD_POINT();
        struct vram_row *row = &rt_vram_rows[r];
        if (!row->hi) {
            continue;
        }
        uint16_t x0 = row->lo & (uint16_t)-group, x1 = (row->hi + group - 1) & (uint16_t)-group;
        row->hi = 0;
        if (n && rects[n - 1].y1 == r && rects[n - 1].x0 == x0 && rects[n - 1].x1 == x1) {
            rects[n - 1].y1 = (uint16_t)(r + 1);
        } else {
            rects[n++] = (struct plat_rect){x0, (uint16_t)r, x1, (uint16_t)(r + 1)};
        }
    }
    rt_vram_top = 200;
    rt_vram_bottom = 0;
    published = 0;
    ready = 0;
    rt_present_due = 0;
    if (n && rd8(BDA_MODE) == 0x13) {
        /* The view as it is; the masked pointer's box of whole 32-pixel
         * groups in guest order. Guest memory is reversed at a long-aligned
         * TOP + 1 (runtime.h): each long, byte-swapped, is four pixels. */
        rt_pointer_mask(0);
        const struct plat_patch *masked = 0;
        if (rt_pointer.shown) {
            patch.x0 = rt_pointer.masked_x0 & (uint16_t)-32;
            patch.x1 = (uint16_t)((rt_pointer.masked_x1 + 31) & -32);
            patch.y0 = rt_pointer.masked_y0;
            patch.y1 = rt_pointer.masked_y1;
            uint32_t w = (uint32_t)(patch.x1 - patch.x0) / 4;
            uint32_t *d = patch_pixels;
            for (uint16_t y = patch.y0; y < patch.y1; ++y) {
                const uint32_t *s = (const uint32_t *)rt_span(0xa0000 + y * 320u + patch.x0, w * 4);
                d += w;
                for (uint32_t c = w; c; --c) {
                    *--d = __builtin_bswap32(*s++);
                }
                d += w;
            }
            rt_pointer_patch((uint8_t *)patch_pixels, (int16_t)patch.x0, (int16_t)patch.y0,
                             (uint16_t)(patch.x1 - patch.x0));
            patch.pixels = (const uint8_t *)patch_pixels;
            masked = &patch;
        }
        plat_present(rt_span(0xa0000, 1) + 1, rects, n, masked);
    } else if (n && ega) {
        /* Page 0 (the CRTC start never changes) per plane. */
        uint8_t *f = (uint8_t *)frame;
        for (int32_t k = 0; k < n; ++k) {
            for (uint16_t y = rects[k].y0; y < rects[k].y1; ++y) {
                for (uint32_t p = 0; p < 4; ++p) {
                    const uint8_t *s = rt_ega_planes + (p << 16) + y * 80u;
                    uint8_t *d = f + p * 16000u + y * 80u;
                    for (uint16_t x = rects[k].x0; x < rects[k].x1; ++x) {
                        d[x] = s[x];
                    }
                }
            }
        }
        rt_pointer_mask(f);
        plat_present_ega(f, rects, n);
    }
}

/* Before a palette change: the rows stored since the last frame, as a VGA
 * shows them before its DAC changes. The game draws a new screen's picture
 * and then loads its palette, with no poll between; were the rows left for
 * the poll, the palette would show with the previous screen's pixels. Its
 * own symbol: tests/host_run.py plants it away (SABOTAGE palette-rows). */
void rt_palette_rows(void);
__attribute__((noinline)) void rt_palette_rows(void)
{
    if (rt_vram_top < rt_vram_bottom) {
        present();
    }
}

/* Frames end at the game's mouse poll: polled within the last second of
 * IRQ0 deliveries at the programmed rate. */
static int framed(void)
{
    return polled && rt_irq0_runs + rt_irq0_bios - poll_irq0 < 1193182u / rt_pit_divisor;
}

/* After a vertical blank, at a poll point (rt_present_due 1) or in the field
 * task: the platform's own work once, then the frame if published, the main
 * thread is outside the driver and the display path, and (while frames end
 * at the poll) the rows are the poll's; otherwise it stays due (2). */
void rt_video_refresh(void)
{
    plat_service();
    rt_present_due = 2;
    if (published && !rt_vdrv_depth && !busy && (ready || !framed())) {
        present();
    }
}

/* rt_vdrv_return: the outermost driver call returned with rows changed. */
void rt_video_publish(void)
{
    set_busy(1);
    published = 1;
    ready = 0;
    if (rt_present_due && !framed()) {
        present();
    }
    set_busy(0);
}

/* Capped: a poll returns at most once per field. The wait holds no tick: the
 * guest's IRQ0 handler touches no runtime state (docs/irq-plan.md), and its
 * delivery saves the service's registers. */
static void pace(void)
{
    if (rt_fields == frame_field && rt_irq_mask == 1 && !rt_irq0_running) {
        --rt_irq_mask;
        while (rt_fields == frame_field) {
            RT_FIELD_POINT();
        }
        ++rt_irq_mask;
    }
}

/* INT 33h AX=3: the frame the game drew since its last poll is finished. */
void rt_video_frame(void)
{
    if (rt_frame_cap) {
        pace();
    }
    polled = 1;
    poll_irq0 = rt_irq0_runs + rt_irq0_bios;
    if (published) {
        set_busy(1);
        if (rt_present_due) {
            present();
        } else {
            ready = 1;
        }
        set_busy(0);
    }
    frame_field = rt_fields;
}

static void dac_block(int set)
{
    uint32_t first = rt_r.bx, n = rt_r.cx, a = lin(G_ES, rt_r.dx);
    if (first + n > 256) {
        rt_unsupported("DAC block past entry 255", 0x10, 0, 0);
    }
    for (uint32_t k = first * 3; k < (first + n) * 3; ++k, ++a) {
        if (set) {
            rt_dac[k] = rd8(a) & 0x3f;
        } else {
            wr8(a, rt_dac[k]);
        }
    }
}

void rt_int10(void)
{
    set_busy(1);
    switch (AH(rt_r.ax)) {
    case 0x00:
        if (AL(rt_r.ax) == 0x03) {
            /* The exit (SWOTL+047DD) restores the mode AH=0Fh read at start:
             * the BIOS fields as DOSBox-X sets them (c26); text memory and
             * the display are not modelled, nothing reads them after. */
            bda_mode(0x03, 80, 0x1000, 16);
            break;
        }
        set_mode();
        vram_all();
        rt_palette_rows();
        if (ega_mode()) {
            ega_palette();
        } else {
            plat_palette(rt_dac);
        }
        break;
    case 0x0f:  /* current mode, columns, page */
        rt_r.ax = (uint16_t)(rd8(BDA_COLUMNS) << 8 | rd8(BDA_MODE));
        SET_AH(rt_r.bx, rd8(BDA_PAGE));
        break;
    case 0x10:
        if (AL(rt_r.ax) == 0x02) {
            /* all attribute palette registers and the overscan from ES:DX */
            uint32_t a = lin(G_ES, rt_r.dx);
            for (int k = 0; k < 16; ++k) {
                rt_ega_regs.attr[k] = rd8(a + (uint32_t)k);
            }
            rt_ega_regs.overscan = rd8(a + 16);
            if (ega_mode()) {
                rt_palette_rows();
                ega_palette();
            }
        } else if (AL(rt_r.ax) == 0x12) {
            dac_block(1);
            rt_palette_rows();
            plat_palette(rt_dac);
        } else if (AL(rt_r.ax) == 0x17) {
            dac_block(0);
        } else {
            rt_unsupported("video BIOS palette function", 0x10, 0, 0);
        }
        break;
    default:
        rt_unsupported("video BIOS function", 0x10, 0, 0);
    }
    set_busy(0);
}
