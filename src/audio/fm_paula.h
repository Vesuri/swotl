/* FM re-hoster: the AdLib register file as the game wrote it (runtime.h rt_opl) ->
 * commands for the four Paula voices, once per field (PAL, or NTSC with fm_ntsc). Plain C,
 * no Amiga headers: an FM checker runs it on the host against Nuked OPL. The effect tick
 * rate is the port's (port_config.h FM_EFFECT_TICK_*, port.h lists the audio constants). */
#ifndef RT_FM_PAULA_H
#define RT_FM_PAULA_H

#include <stdint.h>
#include "port_config.h"

#if !defined(FM_EFFECT_TICK_NUM) || !defined(FM_EFFECT_TICK_DEN) || !defined(FM_EFFECT_TAIL_TICKS) || \
    !defined(FM_EFFECT_TICK_HZ) || !defined(FM_EFFECT_FIXES) || !defined(FM_STATICS_ALIGNED) || \
    !defined(FM_LEVEL_SHIFT) || !defined(FM_RESERVE_SLOTS) || !defined(FM_LOOP_INDEX) || \
    !defined(FM_EFFECT_ATTACK_END) || !defined(FM_EFFECT_SHORT_FADE)
#error "port_config.h: an audio constant is missing (port.h lists them)"
#endif
#ifndef FM_FIELD_LFO
#define FM_FIELD_LFO 1              /* optional (port.h) */
#endif
#ifndef FM_RHYTHM
#define FM_RHYTHM 0                 /* optional (port.h): the rhythm-mode drums */
#endif
#ifndef FM_DRUM_LEVEL_SHIFT
#define FM_DRUM_LEVEL_SHIFT 0       /* optional (port.h): the drum samples' level, shifted right */
#endif

/* The audio's state long-aligned (port.h FM_STATICS_ALIGNED): m68k GCC aligns 32-bit data to 2,
 * and a misaligned longword costs a 68020 a second bus cycle. */
#if FM_STATICS_ALIGNED
#define FM_ALIGNED __attribute__((aligned(4)))
#else
#define FM_ALIGNED
#endif

#define FM_VOICES 4
#define FM_PAULA_CLOCK 3546895      /* PAL */
#define FM_FIELD_HZ 49.92           /* PAL field: 313 lines of 227 colour clocks */
#define FM_POOL_BYTES 65536         /* production loop cache */
#define FM_POOL_PAGE 256            /* loop pool unit, bytes */

/* A step of a field's command: the loop and volume from k / FM_STEPS of a field after the
 * command takes effect (its vertical blank, or its start for a restart), the envelope at
 * (2k + 1) / (2 FM_STEPS) of the field; the period holds for the field. */
#define FM_STEPS 4
struct fm_step {
    const int8_t *loop;
    uint16_t bytes;
    uint8_t volume;
};

struct fm_voice {
    const int8_t *loop;     /* 0: silent */
    uint16_t bytes;         /* loop length, even */
    uint16_t period;
    uint8_t volume;         /* 0..64 */
    uint8_t restart;        /* key-on or new channel: start from the first sample */
    int8_t channel;         /* source: OPL channel, FM_DRUMS the rhythm drums, -1 none */
    uint8_t steps;          /* 0: loop and volume hold the field (its middle's); FM_STEPS: step[] */
    struct fm_step step[FM_STEPS];
};

/* Key-on counts, wrapping (fm_field's keyon, runtime.h rt_opl_keyon): 0-8 the channels' key-on
 * edges (B0-B8 bit 5 rising); in rhythm mode (BDh bit 5) FM_DRUMS any drum's (a BDh bit 0-4
 * rising) and FM_DRUMS + 1 + b drum bit b's (hi-hat, top cymbal, tom, snare, bass drum).
 * Sources 0-8 are the channels, FM_DRUMS the rhythm drums: a voice's channel. */
#define FM_DRUMS 9
#define FM_SOURCES 10
#define FM_KEYS 15

/* Set before fm_init and tfh_init: 1 for NTSC fields and Paula clock, 0 (default) PAL. */
extern uint8_t fm_ntsc;
/* Set before fm_init: 1 fm_field fills a melodic voice's step[] (steps FM_STEPS) when its
 * envelope moves its loop or volume within the field, for a platform that plays them at their
 * times (audio/paula_out.c); 0 (default) every command holds its field (steps 0). */
extern uint8_t fm_steps;
/* Fields a loop stays after the last field that used it (default 1): a platform playing the
 * commands n fields late sets n + 1 (audio/paula_out.c). */
extern uint8_t fm_keep;
/* Loop storage (Chip RAM on the Amiga): `bytes` a multiple of 4 pages. */
void fm_init(int8_t *pool, uint32_t bytes);
/* One field: `opl` the 256 register bytes, `keyon` the FM_KEYS key-on counts. In rhythm mode
 * the drums keyed in one field are one sample, played once on one voice (channel FM_DRUMS,
 * muted with any of channels 6-8). mute_mask: bits 0-8 exclude
 * OPL channels owned by samples from every voice (envelopes still advance),
 * FM_RESERVE(v) leaves Paula voice v to a sample (voice[v] silent); with FM_RESERVE_SLOTS
 * (port.h) a muted channel of 3v..3v+2 does that for voice v < 3 instead. Fills
 * `voice[FM_VOICES]`. */
#define FM_RESERVE(v) (1u << (12 + (v)))
void fm_field(const uint8_t *opl, const uint8_t *keyon, uint16_t mute_mask, struct fm_voice *voice);
/* After fm_field, per source: the channels (bits 0-8) a voice playing it plays, a unison
 * group's members summed in power into it (its own bit always set; 0 for a member another
 * plays); FM_DRUMS its own bit. For a checker comparing a voice with the chip. */
extern uint16_t fm_layers[FM_SOURCES];
/* Rhythm-mode drum kit, rendered at startup. A drum sound (one drum with its patch, its level
 * aside) is the registers its sample depends on: reg[0] register 01h; reg[1 + 5k + r] operator
 * 12 + k's (channels 6-8) register 20h, 40h, 60h, 80h, E0h (r 0-4); then A6h-A8h, B6h-B8h,
 * C6h. A build-time tool (tools/fm-drum-kit) collects a game's drum sounds from OPL traces
 * of its songs into a table. fm_drum_kit renders the table's samples into `store` (Chip RAM on
 * the Amiga), after each fm_init: they are played from there for good, a drum sound missing
 * from it played as the kit's sound of the same drum (fm_drum_misses), or rendered at its first
 * strike when the kit has none of that drum (fm_drum_renders too). Returns the sounds kept: fewer than n
 * if `bytes` runs out or more than FM_DRUM_KIT_MAX are given. */
#define FM_DRUM_REGS 38
#define FM_DRUM_KIT_MAX 64
struct fm_drum_patch {
    uint8_t drum;           /* BDh bit: 0 hi-hat, 1 top cymbal, 2 tom, 3 snare, 4 bass drum */
    uint8_t reg[FM_DRUM_REGS];
};
uint16_t fm_drum_kit(const struct fm_drum_patch *kit, uint16_t n, int8_t *store, uint32_t bytes);
/* The bytes a drum sound's sample takes (even), after fm_init: a kit's store is their sum. */
uint16_t fm_drum_bytes(const struct fm_drum_patch *p);
/* Drum sound `drum` as registers `opl` (256 bytes) hold it (the build-time tool). */
void fm_drum_patch_of(const uint8_t *opl, uint8_t drum, struct fm_drum_patch *p);
/* Strikes of drum sounds not in the kit since fm_init; of those, the renders at a strike (the
 * kit has none of that drum: a slow 68020's field task stalls). */
extern uint32_t fm_drum_misses;
extern uint32_t fm_drum_renders;
#ifdef FM_DRUM_RECORD
/* Host builds only: called with each drum sound a strike plays (the build-time tool). */
void fm_drum_record(const uint8_t *opl, uint8_t drum, uint64_t key);
#endif
/* Prerendered effect, after fm_init: OPL data writes at the sound driver's
 * ticks (FM_EFFECT_TICK_NUM / FM_EFFECT_TICK_DEN output samples each; tick 0
 * the play call), the layout of a port's effect capture. */
#define FM_EFFECT_RATE 16572        /* the OPL rate / 3; Paula period 214 PAL */
struct fm_write { uint16_t tick; uint8_t reg, value; };
/* Renders the effect from registers `opl`, at most max samples: mixed in
 * buf[0..max) (16 bits), then signed 8-bit at full scale in place from
 * (int8_t *)buf; its peak in OPL units in *level (a full-scale voice is one
 * channel at 0 dB, FM_EFFECT_FULL). Returns the samples. The effect ends
 * FM_EFFECT_FADE samples after its last 20 ms window within FM_EFFECT_END_DB
 * of its loudest (mean |sample|), faded out linearly over them (a driver's slow
 * fades). Tunable; change FM_EFFECT_VERSION with them. */
#define FM_EFFECT_FULL 4095
#define FM_EFFECT_END_DB 30
#define FM_EFFECT_FADE (FM_EFFECT_RATE / 5)
/* Bumped whenever fm_effect's output for the same input changes: it keys the
 * Amiga's cache of rendered effects (the port's audio shell). */
#if FM_EFFECT_FIXES
#define FM_EFFECT_VERSION 3
#else
#define FM_EFFECT_VERSION 2
#endif
uint32_t fm_effect(const uint8_t *opl, const struct fm_write *w, uint32_t n, int16_t *buf, uint32_t max,
                   uint32_t *level);
/* Loops rendered since fm_init (cost statistics). */
extern uint32_t fm_renders;

#endif
