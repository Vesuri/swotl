/* SWOTL runtime: the machine the generated code runs on (DOS 5 / BIOS / EMS /
 * ports as the DOSBox-X reference presents them) and the rt_* entries of the
 * generated-code contract (docs/translator-design.md). Platform services
 * (files, log, exit) come from platform.h. */
#ifndef SWOTL_RUNTIME_H
#define SWOTL_RUNTIME_H

#include <stdint.h>

/* Guest registers in the order rt_entry.s stores them (d0-d5, a4, a5). */
struct rt_regs {
    uint16_t ax, cx, dx, bx, sp, bp, si, di;
};

extern struct rt_regs rt_r;
extern uint8_t *rt_guest;          /* a6: TOP, guest linear 0 (reversed); state block above */

#define RT_GUEST_BYTES 0x110000u   /* 1 MiB + HMA (A20 on) */
#define RT_STATE_BYTES 16u
/* EMS pages (ems.c): the reference's 164 (16 KiB, memsize = 4) are counted and
 * allocated; the store after guest RAM holds only the first 35, the most the
 * game allocates (SWOTL.EXE+046BA: at most 15, then 8, then 12 pages). */
#define RT_EMS_PAGES 0x00a4u
#define RT_EMS_STORE_PAGES 35u
#define RT_EMS_PAGE 0x4000u
#define RT_EMS_BYTES (RT_EMS_STORE_PAGES * RT_EMS_PAGE)

/* State block (translator/lower.py STATE_EQU), native big-endian. */
#define G_CCR  (rt_guest[16])      /* C=CF V=OF Z=ZF N=SF */
#define G_PF   (rt_guest[14])
#define G_AF   (rt_guest[13])
#define G_DF   (rt_guest[12])
#define G_IF   (rt_guest[11])
#define G_TF   (rt_guest[10])
#define G_IRQ  (rt_guest[9])       /* poll points call rt_irq (RT_RAISE_IRQ, machine.c) */
#define G_FX   (*(uint16_t *)(rt_guest + 7))
#define G_ES   (*(uint16_t *)(rt_guest + 5))
#define G_SS   (*(uint16_t *)(rt_guest + 3))
#define G_DS   (*(uint16_t *)(rt_guest + 1))

#define CCR_C 1
#define CCR_Z 4

static inline uint32_t lin(uint16_t seg, uint16_t off) { return ((uint32_t)seg << 4) + off; }

/* Guest memory: the runtime reaches it only through these (docs/speed-plan.md
 * R1). It is reversed (translator/lower.py): the byte at linear a lives at
 * rt_guest - a. A span is the host bytes holding guest a..a+n-1 (in reverse),
 * for platform I/O and opaque page copies; rt_span_order puts a span in guest
 * order and back (the same call both ways). */
/* Self-modified regions (translator/smc.py): a store into one drops their
 * cell caches. smc_lo..smc_hi: the generated program's bounds, linear. */
extern const uint32_t smc_lo, smc_hi;
void smc_expose(void);
static inline void rt_wrote(uint32_t a, uint32_t n)
{
    if (n && a <= smc_hi && a + n - 1 >= smc_lo) {
        smc_expose();
    }
}
static inline uint8_t rd8(uint32_t a) { return *(rt_guest - a); }
static inline void wr8(uint32_t a, uint8_t v) { rt_wrote(a, 1); *(rt_guest - a) = v; }
/* A guest word or dword is a native one ending at the guest address, at any
 * alignment (the 68020's; gcc would split it into bytes). */
typedef uint16_t __attribute__((may_alias)) rt_u16;
typedef uint32_t __attribute__((may_alias)) rt_u32;
static inline uint16_t rd16(uint32_t a)
{
    uint16_t v;
    __asm__("move.w %1,%0" : "=d"(v) : "m"(*(const rt_u16 *)(rt_guest - a - 1)));
    return v;
}
static inline void wr16(uint32_t a, uint16_t v)
{
    rt_wrote(a, 2);
    __asm__("move.w %1,%0" : "=m"(*(rt_u16 *)(rt_guest - a - 1)) : "d"(v));
}
static inline uint32_t rd32(uint32_t a)
{
    uint32_t v;
    __asm__("move.l %1,%0" : "=d"(v) : "m"(*(const rt_u32 *)(rt_guest - a - 3)));
    return v;
}
static inline void wr32(uint32_t a, uint32_t v)
{
    rt_wrote(a, 4);
    __asm__("move.l %1,%0" : "=m"(*(rt_u32 *)(rt_guest - a - 3)) : "d"(v));
}
static inline uint8_t *rt_span(uint32_t a, uint32_t n) { return rt_guest - a - n + 1; }
/* A span the runtime stores into. */
static inline uint8_t *rt_span_w(uint32_t a, uint32_t n) { rt_wrote(a, n); return rt_span(a, n); }
static inline void rt_span_order(uint8_t *span, uint32_t n)
{
    for (uint8_t *lo = span, *hi = span + n; hi - lo > 1; ) {
        uint8_t t = *lo;
        *lo++ = *--hi;
        *hi = t;
    }
}
static inline void rt_fill(uint32_t a, uint8_t v, uint32_t n)
{
    for (uint8_t *p = rt_span_w(a, n); n--; ) {
        *p++ = v;
    }
}

static inline void set_cf(int on) { G_CCR = on ? (G_CCR | CCR_C) : (G_CCR & ~CCR_C); }
static inline void set_zf(int on) { G_CCR = on ? (G_CCR | CCR_Z) : (G_CCR & ~CCR_Z); }
#define AL(r) ((uint8_t)(r))
#define AH(r) ((uint8_t)((r) >> 8))
#define SET_AL(r, v) ((r) = ((r) & 0xff00) | (uint8_t)(v))
#define SET_AH(r, v) ((r) = ((r) & 0x00ff) | (uint16_t)((uint8_t)(v)) << 8)

/* Generated program (build/gen/program.s). */
struct rt_dispatch_row {
    uint16_t cs, ip, overlay, far;    /* far: a far transfer may enter (R14e) */
    void *code;
};
extern const uint32_t dispatch_count;
extern const struct rt_dispatch_row dispatch_table[];
extern const uint32_t load_segment;
extern const uint32_t overlay_table;

/* Reference: environment block; its MCB is the first one DOS gives programs. */
#define RT_ENV_SEG 0x07ca

/* Reference: INT 21h AH=1Bh returns DS:BX here, at the media descriptor byte. */
#define MEDIA_SEG 0x0410
#define MEDIA_OFF 0x0059

/* machine.c */
uint16_t rt_flags_word(void);
void rt_set_flags_word(uint16_t f);
/* Machine model, EXEC of SWOTL.EXE. `mem`: RT_GUEST_BYTES + RT_STATE_BYTES +
 * RT_EMS_BYTES (guest RAM reversed, the state block, the EMS store). */
void rt_start(uint8_t *mem);
extern uint16_t rt_entry_cs, rt_entry_ip;

/* services */
void rt_int21(uint16_t cs, uint16_t ip);
void rt_int10(void);
extern uint8_t rt_dac[768];      /* video.c: 6-bit R, G, B */
/* video.c: set to 1 (with RT_RAISE_IRQ) at each vertical blank by a platform
 * without a field task (rt_video_refresh at the next poll point; the host);
 * a published frame's changed rows are presented at the game's mouse poll,
 * or outside the graphics driver or when it returns while the game does not
 * poll (D9); 2: due, the platform's per-blank work done */
extern volatile uint8_t rt_present_due;
void rt_video_refresh(void);
void rt_video_frame(void);      /* INT 33h AX=3: the game's frame boundary */
/* D9 marks (video.c): per row the changed columns [lo, hi) (hi 0: none) over
 * rows [top, bottom); pixels in mode 13h (rt_entry.s rt_vram_mark), bytes
 * of page 0 in mode 0Eh (ega.c). A mark outside a driver call stops. */
struct vram_row { uint16_t lo, hi; };
extern struct vram_row rt_vram_rows[200];
extern uint16_t rt_vram_top, rt_vram_bottom;
extern uint16_t rt_vdrv_depth;
void rt_vram_stray(void) __attribute__((noreturn));
/* EGA (ega.c, docs/ecs-plan.md E4). rt_ega: set by the platform before
 * rt_start, the launch's first argument is E (the EGA version, mode 0Eh).
 * rt_ega_planes: 4 x 64 KiB, plane p at p << 16 (allocated at the mode set).
 * rt_ega_regs: as tests/host_run.py reads them (EGA_REGS). */
struct rt_ega_regs {
    uint8_t seq_index, map_mask, gc_index, set_reset, enable_set_reset, color_compare,
            data_rotate, read_map, mode, misc, color_dont_care, bit_mask;
    uint8_t latch[4];
    uint8_t attr[16], overscan;
};
extern uint8_t rt_ega;
extern uint8_t *rt_ega_planes;
extern struct rt_ega_regs rt_ega_regs;
void rt_ega_mode(void);
int rt_ega_out(uint32_t port, uint32_t value, uint32_t width);
void rt_ega_read_c(uint32_t a, uint32_t n);
void rt_ega_write_c(uint32_t a, uint32_t n);
int rt_ega_string_c(uint32_t descriptor);
/* Production platforms with a vertical blank counter (rt_fields) set
 * rt_frame_cap: the frame boundary returns at most once per field, so each
 * frame takes at least one field of mouse motion (translator-design D9). Sync
 * builds and the host leave it 0. */
extern volatile uint32_t rt_fields;
extern uint8_t rt_frame_cap;
/* Production platforms set rt_mouse_scale: in flight, AX=0Bh motion is scaled
 * to a fixed frame time (input.c MOUSE_FRAME_MS). Sync builds and the host
 * leave it 0. */
extern uint8_t rt_mouse_scale;
/* Vertical mickeys per platform count (input.c): 2 as DOSBox-X, the
 * reference; production platforms with a real mouse set 1 (a PC driver's
 * AX=0Bh counts are equal per inch on both axes). */
extern uint8_t rt_mickeys_y;
/* Where a field task may interrupt the display path: empty; a test seam
 * (tests/test_display_queue.py runs the field task there). */
#define RT_FIELD_POINT() ((void)0)
void rt_int67(void);
void rt_dos_init(void);
void rt_dos_close(void);
uint16_t rt_psp(void);

/* hardware interrupts (machine.c): the platform appends a vector (08h tick,
 * 09h key make, 89h key break) at rt_irq_tail, then RT_RAISE_IRQ. While the
 * guest has IF = 0, rt_irq clears G_IRQ but keeps rt_irq_pending; every path
 * that sets IF copies rt_irq_pending into G_IRQ (sti, __set_flags,
 * rt_set_flags_word), so G_IRQ is never set without rt_irq_pending. */
#define RT_IRQ_RING 32
extern volatile uint8_t rt_irq_ring[RT_IRQ_RING];
extern volatile uint8_t rt_irq_tail;
extern volatile uint8_t rt_irq_pending;
#define RT_RAISE_IRQ() (rt_irq_pending = 1, *(volatile uint8_t *)&G_IRQ = 1)
void rt_bios_int08(void);
/* Async IRQ0 (docs/irq-plan.md I6): the platform's tick interrupt calls
 * rt_irq_interrupt (rt_entry.s) when rt_irq0_ready, else posts vector 08h;
 * production (I8) then runs the posted ticks it may take (rt_irq0_take).
 * rt_irq0_running: a handler runs (either entry); rt_irq_mask: runtime services
 * in progress; rt_opl_pair: the main thread's OPL index/data pair is open. */
extern volatile uint8_t rt_irq0_running, rt_irq_mask, rt_opl_pair, rt_irq_interrupting;
int rt_irq0_ready(void);
int rt_irq0_take(void);
void rt_irq_interrupt(void);
void rt_irq_abort(void) __attribute__((noreturn));
/* IRQ0 entry (rt_entry.s rt_irq_async, docs/irq-plan.md I4): the guest handler
 * of IVT 08h runs on a private guest stack, below a frame whose CS:IP is this
 * sentinel (B000:8000 down: backed, outside the compared RAM, unused by the
 * reference in mode 13h); the interrupted registers, state block and rt_r are
 * restored after it. rt_entry.s IRQ_SS/IRQ_SP. */
#define RT_IRQ_SS 0xb000
#define RT_IRQ_SP 0x8000
extern uint8_t rt_irq_saved[RT_STATE_BYTES + sizeof(struct rt_regs)];

/* Frame bench (docs/speed-plan.md M2): set by the platform at startup, never
 * in release or fixture runs. PIT ticks then follow guest progress instead
 * of a timer, so every build does the same guest work:
 * - RT_BENCH_FRAME_TICKS per RT_BENCH_FRAME_SERVICES runtime services, spread
 *   over them (the flight makes 4 services per frame; the m4 reference draws
 *   a frame every 9 ticks);
 * - in a spin (RT_BENCH_SPIN or more consecutive visits with IF set to one
 *   loop-head poll point, other sync points not counted): one per
 *   RT_BENCH_POLLS such visits. Poll visits are watched
 *   from each service, PIT channel 0 reload or such tick, for at most
 *   RT_BENCH_WATCH visits outside spins and until a spin ends (SPAZ's rate
 *   calibration counts loop iterations between two ticks: the reference
 *   count; the flight demo waits for a tick after loading its replay). */
#define RT_BENCH_FRAME_TICKS 9
#define RT_BENCH_FRAME_SERVICES 4
#define RT_BENCH_POLLS 8956
#define RT_BENCH_SPIN 8
#define RT_BENCH_WATCH 64
extern uint8_t rt_bench;
void rt_bench_watch(void);

/* input.c: the platform appends keyboard events (PC set 1 scan code, bit 7
 * break, RT_KEY_E0 for E0-prefixed keys), in sync builds (SWOTL_SYNC: host,
 * replay, bench) one per 09h interrupt it posts; production posts none and
 * rt_int_c drains them at service entry with IF set (docs/irq-plan.md I8) */
#define RT_KEY_RING 16
#define RT_KEY_E0 0x100
extern volatile uint16_t rt_key_ring[RT_KEY_RING];
extern volatile uint8_t rt_key_tail;
void rt_input_init(void);
void rt_keyboard_irq(void);
void rt_keyboard_drain(void);
int rt_key_available(void);
uint16_t rt_key_take(void);
void rt_int16(void);
void rt_int33(void);

/* ports.c */
extern volatile uint32_t rt_irq0_runs, rt_irq0_bios;  /* machine.c: IRQ0 deliveries */
extern uint32_t rt_pit_divisor;    /* channel 0 reload, 1..65536 */
extern uint8_t rt_opl[256];         /* AdLib registers as written (rt_entry.s rt_out8) */
extern uint8_t rt_opl_index;
extern uint8_t rt_opl_keyon[15];    /* FM_KEYS: per channel key-on edges, wrapping (the drums' 9-14 unused) */
extern uint32_t rt_opl_keyon_at[10]; /* FM_SOURCES: rt_irq0_runs at each source's last key-on edge */
extern uint8_t rt_music_skip;        /* 1: HLE music_skip skips song starts */
extern uint8_t rt_sfx_id[3];         /* per SPAZ slot: the effect id last started (HLE sfx_start) */
extern uint8_t rt_sfx_starts[3];     /* per SPAZ slot: starts, wrapping */
/* Effect capture (sfx.c, docs/sound-plan.md R1): at SPAZ init's return, when
 * the platform set rt_sfx_prerender_on, every id plat_sfx_wanted asks for is
 * played through SPAZ with the timer stepped by hand. Its OPL data writes
 * (tick 0: during play, n: during the n-th handler call) are
 * rt_sfx_capture[rt_sfx_first[id]..] (rt_sfx_writes[id] of them, the last in
 * tick rt_sfx_ticks[id] - 1), from the registers rt_sfx_opl; then
 * plat_sfx_captured. rt_sfx_capturing: the capture runs (no tick delivered,
 * OPL writes captured instead of reaching rt_opl). */
#define RT_SFX_IDS 39
#define RT_SFX_WRITES 16384
struct rt_sfx_write { uint16_t tick; uint8_t reg, value; };
extern uint8_t rt_sfx_prerender_on;
extern volatile uint8_t rt_sfx_capturing;
extern struct rt_sfx_write rt_sfx_capture[RT_SFX_WRITES];
extern uint16_t rt_sfx_first[RT_SFX_IDS], rt_sfx_writes[RT_SFX_IDS], rt_sfx_ticks[RT_SFX_IDS];
extern uint8_t rt_sfx_opl[256];
extern uint16_t rt_deliver_cs, rt_deliver_ip;
extern void *rt_deliver_code;
/* Gameport (port 201h), set by the platform before rt_start: 0 answers as the
 * reference's absent joystick; 1 is stick A, whose axis one-shots time out
 * after rt_joystick_axis[] (X, Y) reads following the trigger and whose
 * buttons are rt_joystick_buttons (bit 0 button 1, bit 1 button 2). 1 also
 * makes the launch's joystick argument (4th) Y (docs/source-inventory.md). */
extern uint8_t rt_joystick;
extern volatile uint16_t rt_joystick_axis[2];
extern volatile uint8_t rt_joystick_buttons;

/* Hardware-sprite pointer (pointer.c, docs/pointer-plan.md). At each present,
 * shown: the guest's pointer was complete in VGA memory and is masked out of
 * the frame; then its top-left pixel (position + hotspot), size, shape (image
 * offset in DGROUP, pixels RT_POINTER_SIZE per row, FDh transparent), its
 * colour besides FEh and its hotspot. The masked box (ends exclusive; y1 0: none) is presented
 * from VGA memory again at the next present (video.c). */
#define RT_POINTER_SIZE 16
struct rt_pointer {
    uint8_t shown, w, h, other;
    int16_t x, y;
    uint16_t image;
    uint16_t masked_x0, masked_y0, masked_x1, masked_y1;
    uint8_t pixels[RT_POINTER_SIZE * RT_POINTER_SIZE];
    int8_t hot_x, hot_y;
};
extern struct rt_pointer rt_pointer;
extern uint32_t rt_pointer_field;    /* rt_fields at the last present with `shown` */
extern uint16_t rt_pointer_ds;       /* DGROUP, from the tracker's exit (HLE pointer_tracked); 0 before */
extern uint8_t rt_pointer_sprite;    /* set by a platform that shows the pointer as sprites */
/* At a present: rt_pointer; in mode 0Eh the frame masked. Mode 13h: then the
 * masked pixels into a guest-order box at (x0, y0), stride bytes a row. */
void rt_pointer_mask(uint8_t *frame);
void rt_pointer_patch(uint8_t *box, int16_t x0, int16_t y0, uint16_t stride);
/* Lead (pointer.c): AX=0Bh's motion (input.c), the tracker's exit (HLE
 * pointer_tracked; rt_pointer_predicted: valid, x, y the lead predicted for it,
 * for tests/host_run.py), and at the vertical blank the guest position with
 * the motion it has not applied, `dx`, `dy` the platform's counts not yet
 * taken by INT 33h. */
extern int16_t rt_mickey_x, rt_mickey_y;
extern int16_t rt_pointer_predicted[3];
void rt_pointer_open(void);
void rt_pointer_close(void);
void rt_pointer_read(int16_t mx, int16_t my);
void rt_pointer_tracked(void);
void rt_pointer_lead(int32_t dx, int32_t dy, int16_t *x, int16_t *y);
/* At each vertical blank, `shown` of the frame on display: the sprites' visibility,
 * which follows it once it has held at two blanks in a row (a field). */
uint8_t rt_pointer_visible(uint8_t shown);

/* stop: report and halt, never resumes */
void rt_stop(const char *what, uint32_t a, uint32_t b) __attribute__((noreturn));
void rt_unsupported(const char *what, uint16_t vector, uint16_t cs, uint16_t ip) __attribute__((noreturn));
void rt_log(const char *s);
void rt_log_hex(const char *label, uint32_t v);

#endif
