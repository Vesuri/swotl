/* Paula backend: plays the FM re-hoster's voice commands (fm_paula.h) and the platform's sample
 * voices on Paula's four channels. Plain C, no Amiga headers: the platform gives it the audio
 * registers and two calls (DMACON and a wait in lines), and a host test runs it.
 *
 * Every command plays a fixed number of fields after the field that made it, so its parts keep
 * one latency: a field's commands take effect at the vertical blank `delay` + 1 after the field
 * task that made them (delay 0: the next one), their steps (fm_voice.step) at their times
 * within the field, and a key-on's restart at its tick's time plus delay + 1.5 fields, from the
 * first tick (po_tick) less than half a tick before it or other interrupt (po_step) at or after
 * it: the timer's rhythm, not the fields'. Key-offs and envelopes come as late as the starts, so notes keep their lengths.
 * A restart without a key-on edge (a voice moved to another channel), or whose key-on's tick
 * is no longer kept, starts at its field's vertical blank; one whose time has passed when its
 * field arrives starts at the next interrupt (late). A restart's steps run from its start, a
 * continuing command's from its vertical blank, a quarter of a field each (the last held).
 *
 * A key-on's time is the tick its delivery was owed at: rt_opl_keyon_at stamps count IRQ0
 * deliveries, which fall behind the ticks while the runtime holds or posts them; po_tick
 * records the deliveries owed (rt_irq0_owed: run, and posted not yet taken) and the time at each
 * tick's entry, and a stamp finds the tick it was posted at, so a tick held by a service and
 * run a tick later starts its notes on the beat. (Given rt_irq0_runs instead, the tick it ran in.)
 * Time is the beam's: fields since po_start and the line within the field (VPOSR's V8 and
 * VHPOSR's line, 0-312 PAL, 0-262 NTSC with fm_ntsc).
 *
 * Voices lent to samples (the platform's effect or speech player, sb_play.c) bypass the delay:
 * their commands take effect at the next vertical blank, and the FM commands made while a voice
 * was lent never play on it. Restarts happen with the channel's DMA off for up to two outgoing
 * periods (Paula idles only at a period's end), the restarts of one interrupt in one wait.
 *
 * Calls: po_init once (it sets fm_steps and fm_keep: call it before fm_init); po_start when the
 * platform takes Paula, po_stop when it gives it back; po_field after fm_field and the sample
 * players, po_vblank at each vertical blank and po_step from any other interrupt, all three
 * with po_tick held off (Disable, or the tick's level); po_tick at each tick's entry, before
 * that tick's IRQ0 delivery. Steps need an interrupt at least every quarter field (po_tick at
 * the game's timer, or po_step from a timer of the platform's own). */
#ifndef RT_PAULA_OUT_H
#define RT_PAULA_OUT_H

#include <stdint.h>
#include "fm_paula.h"

#define PO_DELAY_MAX 3              /* fields */
#define PO_RING 64                  /* ticks remembered: a key-on older than that starts untimed */
#define PO_LINES_PAL 313
#define PO_LINES_NTSC 263
#define PO_PERIOD_FLOOR 124
#define PO_SILENCE_BYTES 4
#define PO_RESTART_LINES_MAX 16

/* Paula's AUDx registers, 16 bytes a channel (custom chip $A0 on). */
struct po_channel {
    const int8_t *volatile lc;
    volatile uint16_t len, per, vol, dat;
    uint16_t pad[2];
};

/* The platform's: a DMACON write (DMAF_SETCLR 0x8000 with bits to set, else bits to clear;
 * DMAF_AUD0 is 1) and a busy wait of `lines` raster lines. */
void plat_paula_dma(uint16_t dmacon);
void plat_paula_wait(uint16_t lines);

struct po_stats {
    uint32_t fields;                /* vertical blanks that staged a field */
    uint32_t restarts;              /* channel restarts */
    uint32_t timed;                 /* key-on restarts started on their time */
    uint32_t late;                  /* key-on restarts whose time had passed when they came */
    uint32_t untimed;               /* key-on restarts with no tick kept: at the vertical blank */
    uint32_t lines_max;             /* the latest a timed start came after its time, lines */
    uint32_t steps;                 /* steps applied */
    uint32_t stale;                 /* fields whose commands came after their vertical blank */
    uint32_t scans;                 /* services that looked at the queue (the rest had nothing due) */
    /* the latest timed start (lines_max): its field, its line, and the lines since the tick or
     * vertical blank before the one that started it (a field or more: interrupts held off) */
    uint32_t max_field, max_line, max_gap;
};
extern struct po_stats po_stats;

/* regs: AUD0 on; silence: PO_SILENCE_BYTES zero bytes in Chip RAM; delay: fields
 * (0-PO_DELAY_MAX); steps: 1 the re-hoster's steps (fm_steps) played (smoother attacks at about twice the
 * renders); pass 0, performance first. */
void po_init(volatile struct po_channel *regs, const int8_t *silence, uint8_t delay, uint8_t steps);
void po_start(void);
void po_stop(void);
/* v: the field's FM_VOICES commands; lent: the voices (bit v) the platform gave samples this
 * field; keyon and keyon_at the field's copies of rt_opl_keyon (FM_KEYS) and rt_opl_keyon_at
 * (FM_SOURCES). */
void po_field(const struct fm_voice *v, uint8_t lent, const uint8_t *keyon, const uint32_t *keyon_at);
void po_tick(uint32_t irq0_runs, uint16_t line);
void po_step(uint16_t line);
void po_vblank(void);

#endif
