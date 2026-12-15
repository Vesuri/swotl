/* FM re-hoster (fm_paula.h). Per OPL channel the
 * envelope of both operators is followed per field from the rates and the
 * key-on edges (Nuked OPL's rate law: 24858 Hz envelope clock); the carrier
 * level sets the Paula volume. The waveform is a loop rendered with the
 * chip's own operator math (log-sine and exponent tables, feedback, phase
 * modulation) from the patch registers and the modulator level, cached in
 * the pool: one fundamental period, a feedback loop's modulator at the
 * chip's own rate (feedback 6-7 is near chaotic, and its sound depends on the
 * rate its feedback runs at). The period plays a loop at the channel's pitch. A unison (channels
 * layered at one pitch) takes one voice; the loudest notes take the voices,
 * from all nine channels, and continuing notes stay on their physical
 * voices. Sample-owned voices remain reserved. */
#include "fm_paula.h"

/* OPL2 ROM tables: -log2(sin) quarter wave and 2^-x, x 1/256 steps (the
 * closed forms reproduce them exactly). Paula volume of an attenuation in
 * 0.1875 dB steps. */
FM_ALIGNED static const uint16_t logsin[256] = {
    2137, 1731, 1543, 1419, 1326, 1252, 1190, 1137, 1091, 1050, 1013, 979,
    949, 920, 894, 869, 846, 825, 804, 785, 767, 749, 732, 717,
    701, 687, 672, 659, 646, 633, 621, 609, 598, 587, 576, 566,
    556, 546, 536, 527, 518, 509, 501, 492, 484, 476, 468, 461,
    453, 446, 439, 432, 425, 418, 411, 405, 399, 392, 386, 380,
    375, 369, 363, 358, 352, 347, 341, 336, 331, 326, 321, 316,
    311, 307, 302, 297, 293, 289, 284, 280, 276, 271, 267, 263,
    259, 255, 251, 248, 244, 240, 236, 233, 229, 226, 222, 219,
    215, 212, 209, 205, 202, 199, 196, 193, 190, 187, 184, 181,
    178, 175, 172, 169, 167, 164, 161, 159, 156, 153, 151, 148,
    146, 143, 141, 138, 136, 134, 131, 129, 127, 125, 122, 120,
    118, 116, 114, 112, 110, 108, 106, 104, 102, 100, 98, 96,
    94, 92, 91, 89, 87, 85, 83, 82, 80, 78, 77, 75,
    74, 72, 70, 69, 67, 66, 64, 63, 62, 60, 59, 57,
    56, 55, 53, 52, 51, 49, 48, 47, 46, 45, 43, 42,
    41, 40, 39, 38, 37, 36, 35, 34, 33, 32, 31, 30,
    29, 28, 27, 26, 25, 24, 23, 23, 22, 21, 20, 20,
    19, 18, 17, 17, 16, 15, 15, 14, 13, 13, 12, 12,
    11, 10, 10, 9, 9, 8, 8, 7, 7, 7, 6, 6,
    5, 5, 5, 4, 4, 4, 3, 3, 3, 2, 2, 2,
    2, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0,
    0, 0, 0, 0,
};
FM_ALIGNED static const uint16_t exptab[256] = {
    4084, 4074, 4062, 4052, 4040, 4030, 4020, 4008, 3998, 3986, 3976, 3966,
    3954, 3944, 3932, 3922, 3912, 3902, 3890, 3880, 3870, 3860, 3848, 3838,
    3828, 3818, 3808, 3796, 3786, 3776, 3766, 3756, 3746, 3736, 3726, 3716,
    3706, 3696, 3686, 3676, 3666, 3656, 3646, 3636, 3626, 3616, 3606, 3596,
    3588, 3578, 3568, 3558, 3548, 3538, 3530, 3520, 3510, 3500, 3492, 3482,
    3472, 3464, 3454, 3444, 3434, 3426, 3416, 3408, 3398, 3388, 3380, 3370,
    3362, 3352, 3344, 3334, 3326, 3316, 3308, 3298, 3290, 3280, 3272, 3262,
    3254, 3246, 3236, 3228, 3218, 3210, 3202, 3192, 3184, 3176, 3168, 3158,
    3150, 3142, 3132, 3124, 3116, 3108, 3100, 3090, 3082, 3074, 3066, 3058,
    3050, 3040, 3032, 3024, 3016, 3008, 3000, 2992, 2984, 2976, 2968, 2960,
    2952, 2944, 2936, 2928, 2920, 2912, 2904, 2896, 2888, 2880, 2872, 2866,
    2858, 2850, 2842, 2834, 2826, 2818, 2812, 2804, 2796, 2788, 2782, 2774,
    2766, 2758, 2752, 2744, 2736, 2728, 2722, 2714, 2706, 2700, 2692, 2684,
    2678, 2670, 2664, 2656, 2648, 2642, 2634, 2628, 2620, 2614, 2606, 2600,
    2592, 2584, 2578, 2572, 2564, 2558, 2550, 2544, 2536, 2530, 2522, 2516,
    2510, 2502, 2496, 2488, 2482, 2476, 2468, 2462, 2456, 2448, 2442, 2436,
    2428, 2422, 2416, 2410, 2402, 2396, 2390, 2384, 2376, 2370, 2364, 2358,
    2352, 2344, 2338, 2332, 2326, 2320, 2314, 2308, 2300, 2294, 2288, 2282,
    2276, 2270, 2264, 2258, 2252, 2246, 2240, 2234, 2228, 2222, 2216, 2210,
    2204, 2198, 2192, 2186, 2180, 2174, 2168, 2162, 2156, 2150, 2144, 2138,
    2132, 2128, 2122, 2116, 2110, 2104, 2098, 2092, 2088, 2082, 2076, 2070,
    2064, 2060, 2054, 2048,
};
FM_ALIGNED static const uint8_t voltab[224] = {
    64, 63, 61, 60, 59, 57, 56, 55, 54, 53, 52, 50, 49, 48, 47, 46,
    45, 44, 43, 42, 41, 41, 40, 39, 38, 37, 36, 36, 35, 34, 33, 33,
    32, 31, 31, 30, 29, 29, 28, 27, 27, 26, 26, 25, 25, 24, 24, 23,
    23, 22, 22, 21, 21, 20, 20, 19, 19, 19, 18, 18, 17, 17, 17, 16,
    16, 16, 15, 15, 15, 14, 14, 14, 13, 13, 13, 13, 12, 12, 12, 12,
    11, 11, 11, 11, 10, 10, 10, 10, 10, 9, 9, 9, 9, 9, 8, 8,
    8, 8, 8, 7, 7, 7, 7, 7, 7, 7, 6, 6, 6, 6, 6, 6,
    6, 6, 5, 5, 5, 5, 5, 5, 5, 5, 5, 4, 4, 4, 4, 4,
    4, 4, 4, 4, 4, 4, 4, 3, 3, 3, 3, 3, 3, 3, 3, 3,
    3, 3, 3, 3, 3, 3, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2,
    2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 1, 1,
    1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
    1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
    1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
};
FM_ALIGNED static const uint8_t mt[16] = {1, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 20, 24, 24, 30, 30};
FM_ALIGNED static const uint8_t kslrom[16] = {0, 32, 40, 45, 48, 51, 53, 55, 56, 58, 59, 60, 61, 62, 63, 64};
FM_ALIGNED static const uint8_t kslshift[4] = {8, 1, 2, 0};
/* register offset of each channel's modulator; its carrier is 3 above */
static const uint8_t op_off[9] = {0, 1, 2, 8, 9, 10, 16, 17, 18};

/* fm_init sets them for PAL or NTSC (fm_ntsc) */
#define RATE_FIELD_PAL 31869u       /* envelope clock / 4 per field, 8.8 */
#define RATE_FIELD_NTSC 26592u
#define PERIOD_NUM_PAL 149617386u   /* Paula clock * 2^21 / OPL rate */
#define PERIOD_NUM_NTSC 150994649u
#define PERIOD_MIN 124
#define ATT_SILENT 224              /* voltab ends */
#define STICKY 16                   /* 3 dB before a voice changes channel */
/* Beyond level (0.1875 dB units off a score): the melody, the highest-pitched keyed note within
 * MELODY_WIN of the loudest keyed one (noise aside), MELODY to keep its voice or start on time,
 * never to start late; a note neither playing nor keyed in the last START_FIELDS fields LATE
 * more to take a voice (a note starting fields late sounds wrong, not quiet); a playing note
 * keyed in the last FRESH_FIELDS fields FRESH more to keep it (a drum cut new notes' attacks),
 * and so does the melody keyed in the last START_FIELDS fields but not this one, though not
 * playing: a driver's update split by a field read can leave the melody at its key-on another
 * pitch, quiet under its key scaling, and fresh notes keyed with it then held its voice for good.
 * By level alone a game's melody lost a bass's voice note after note, and notes came in late
 * and in pieces. */
#define MELODY 32
#define MELODY_WIN 128
#define LATE 32
#define FRESH 32
#define START_FIELDS 2
#define FRESH_FIELDS 4
/* A noise hit (noisy: a drum or cymbal) keyed in the last HIT_FIELDS fields, the loudest if two,
 * takes a voice before any other note (the melody keeps its own: a hit takes one of the other
 * three); the note it displaces may come back without LATE (hit_bumped) until it is keyed again
 * or voiced. By level a game's snare played on some beats and not others, which sounded like a
 * fault; every hit briefly is the drum part. */
#define HIT_FIELDS 3
/* Sub-bass: one instrument's notes whose lower operator's partial is under 60 Hz (F-number <<
 * block times the lower multiplier in halves, against SUB_PITCH) join one group, as layers do,
 * the newest key-on playing: booms struck in a row took every voice from the music. */
#define SUB_PITCH (60u * 2097152u / 49716u)
#define MOD_STEP 4                  /* 0.75 dB quantization; keys retain 0.1875 dB units */
#define MOD_SILENT 384               /* steps: 72 dB down, no modulation */
#define MOD_HOLD 0                  /* do not hold a stale timbre */
#if FM_LOOP_INDEX
/* a slot per pool page: most loops are a page, and a loop evicted while its key recurs costs a
 * render again (one game's chip-rate loops were half re-renders at 64 slots) */
#define CACHE 256
#else
#define CACHE 64                    /* each lookup scans every slot */
#endif
#define LOOP_LOG 12                  /* longest period loop, 4096 bytes */
#define RENDER_BUDGET FM_VOICES     /* every selected voice can follow its envelope */
/* An additive channel (C0 bit 0) outputs both operators; its key's high word
 * holds each one's level relative to the louder (0.1875 dB units, MOD_STEP
 * steps, MOD_SILENT at most): the modulator's in bits 32-40, the carrier's in
 * 41-49. The modulator's absolute level (bits 16-24) still sets its feedback;
 * the high word is 0 for FM. */
#define ADD_MOD 32
#define ADD_CAR 41
#define ADD_LEVELS ((uint64_t)0x3ffff << ADD_MOD)
#define ADD_HEADROOM 32             /* the halved sum's 6 dB, back in the volume */
#define FB_SETTLE 32                /* samples before a feedback loop's period */
/* A feedback loop's render runs the modulator at the chip's rate: key bits 50-57 hold its chip
 * samples per loop sample in eighths (RATE8_MIN-RATE8_MAX), from the loop's Paula period. Only
 * where the rate shows, a modulator loud enough for its feedback (attenuation `matt` under
 * chip_matt[fb]: feedback 4 under 6 dB, 5 under 9, 6 under 12, 7 always). Quieter, the loop's
 * own rate has the chip rate's harmonics within the chip rate's own spread over neighbouring
 * rates (feedback 1-3 within 0.25 dB), for a fraction of the render: most feedback renders are
 * of those. A loop shorter than 128 bytes shows it with a softer modulator (chip_matt_short:
 * feedback 1-6 under 21 dB, 7 always): 3-9 dB apart within 15 dB of full level, on average
 * within 0.1 dB from 21 dB down (on five games' traces; feedback 7 there up to 0.9 dB).
 * At most 2 chip samples per loop sample: 4 sounds the same on noise patches by ear and
 * doubles a high loop's chip-rate render. */
#define RATE8 50
/* A loud modulator with feedback 6-7 is noise on the chip: one period repeated is a buzz at the
 * note's pitch, and a loop of a few tens of ms a metallic flutter (a cymbal's). Its loop holds
 * 2^kp periods (key bits 58-61), at least NOISE_SPAN Paula clocks (100 ms; 200 ms sounded the
 * same), the longest loop's at PERIOD_MIN; its modulator's level in 6 dB steps and a chip sample a
 * loop sample, so a noise loop serves its patch at any pitch of its loop length and its few long
 * renders are a patch's, not a level's (a render of eight periods at two chip samples each was
 * 9% of one game's audio). */
#define NOISE_KP 58
#define NOISE_SPAN 354690u
#define RATE8_MIN 8
#define RATE8_MAX 16
FM_ALIGNED static const uint16_t chip_matt[8] = {0, 0, 0, 0, 32, 48, 64, 0xffff};
FM_ALIGNED static const uint16_t chip_matt_short[8] = {0, 112, 112, 112, 112, 112, 112, 0xffff};
#define CHIP_RATE(fb, lg, matt) ((fb) && (matt) < ((lg) < 7 ? chip_matt_short[fb] : chip_matt[fb]))
/* eighths of chip samples per Paula period unit, 16.16: 2^40 / PERIOD_NUM (folded at compile time) */
#define RATE_K_PAL ((uint32_t)((1ull << 40) / PERIOD_NUM_PAL))
#define RATE_K_NTSC ((uint32_t)((1ull << 40) / PERIOD_NUM_NTSC))

enum { ATTACK, DECAY, SUSTAIN, RELEASE };

/* Unison: audible channels within 1/UNISON_DIV of each other's frequency (F-number << block)
 * are one note layered (detuned by a few F-number units, or exact). The group takes one voice
 * and the members' levels sum in power into it (power_add: 0.1875 dB units to take from the
 * louder for a difference d). The voice stays on the member it plays while that one is held
 * (a layer keyed later, such as an attack layer, does not take it over); else it goes to a new
 * key-on (a repeated note moving to another channel), else to the voiced member releasing,
 * else to the loudest. Voices that toggled between the layers changed the note's timbre and
 * cut it in mid-waveform. */
#define UNISON_DIV 64
FM_ALIGNED uint16_t fm_layers[FM_SOURCES];
FM_ALIGNED static const uint8_t power_add[64] = {16, 16, 15, 15, 14, 14, 13, 13, 12, 12, 12, 11, 11, 10, 10, 10,
    9, 9, 9, 8, 8, 8, 8, 7, 7, 7, 7, 6, 6, 6, 6, 5, 5, 5, 5, 5, 4, 4, 4, 4, 4, 4, 3, 3, 3, 3, 3, 3,
    3, 3, 3, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 1};

uint8_t fm_ntsc = 0;
uint8_t fm_steps = 0;
uint8_t fm_keep = 1;
FM_ALIGNED static uint32_t rate_field, period_num, rate_k;

struct op {
    uint32_t rout;                  /* envelope attenuation, 8.8 */
    uint32_t acc;                   /* attack steps, 16.16 */
    uint8_t gen;
    uint8_t tl;                     /* total level at the last field */
    int8_t slope;                   /* its change since, within a note */
};

struct entry {
    uint16_t page, pages;
};

FM_ALIGNED static struct op ops[18];
static uint8_t last_keyon[FM_KEYS];
static uint8_t keyage[9];           /* fields since each channel's key-on, 255 at most */
static uint16_t hit_bumped;         /* the notes a noise hit displaced */
FM_ALIGNED static int8_t voice_ch[FM_VOICES] = {-1, -1, -1, -1};
FM_ALIGNED static int8_t *pool;
static uint16_t pool_pages;
FM_ALIGNED static uint8_t page_used[256];
static uint16_t first_free;         /* lowest free page, pool_pages if none */
static uint16_t pages_free;         /* free pages: none, no fit to look for */
static uint16_t slot_hint;          /* no free slot below it */
/* cache slots: keys and field stamps apart for short scans */
FM_ALIGNED static uint64_t cache_key[CACHE];
FM_ALIGNED static uint32_t cache_used[CACHE];   /* a free slot's 0xffffffff */
FM_ALIGNED static struct entry cache[CACHE];
static uint16_t cache_n;           /* slots holding a key */
static uint16_t hand;              /* the eviction scan's next slot */
#define EVICT_SAMPLE 16             /* evictable loops compared a miss */
#if FM_LOOP_INDEX
/* the slots by key: a bucket's first slot, each slot's next in its bucket
 * (-1 none). A key is in one slot at most: a slot takes a key only on its miss. */
#define BUCKETS 256
FM_ALIGNED static int16_t bucket[BUCKETS], chain[CACHE];
#endif
FM_ALIGNED static uint32_t stamp;
/* per voice: the last command and what it was made from */
struct memo {
    uint64_t key;                   /* the loop's, 0 none (an octave pair's: the lower's) */
    uint64_t lkey;                  /* the loop's cache key: key, or an octave pair's composite */
    uint64_t fsig;                  /* an octave pair's upper levels and ratio, 0 none */
    uint64_t base;                  /* render key without loop length */
    uint32_t x;                     /* fnum << block */
    uint16_t mq;                    /* its modulator step */
    uint8_t g;                      /* repeats() of a period loop */
    uint32_t stamp;
    const int8_t *loop;
    uint16_t bytes, period;
    int16_t slot;
};
FM_ALIGNED static struct memo memo[FM_VOICES];
/* Octave pairs: one instrument keyed on two channels an octave or two apart in one field (a
 * doubling) plays on one voice, the lower's, its loop both notes at their levels (render's
 * composite, key bit 62 over a hash of both keys); the pair holds while both sound, neither is
 * keyed alone and the ratio stays exact. Two voices for one doubled line took voices from the
 * other parts, and a voice for one note alone played half the timbre. */
#define OCT_RELQ 16                 /* the pair's level difference, 3 dB steps */
FM_ALIGNED static int8_t oct_with[9];       /* a pair's lower: its upper, else -1 */
static uint8_t oct_r[9];                    /* log2 of the pair's ratio, 1 or 2 */
static uint16_t oct_live;                   /* the channels with oct_with set */
FM_ALIGNED static uint16_t oct_att[9][2], oct_opatt_hi[9][2];  /* this field's: the lower's and upper's, the upper's operators' */
/* render's composite, set before its loop_for: the lower's and upper's keys, the upper's level
 * under the lower's (negative: the lower's under the upper's), the ratio */
FM_ALIGNED static uint64_t fold_lokey, fold_hikey;
static int16_t fold_rel;
static uint8_t fold_r;
FM_ALIGNED static int8_t fold_tmp[1u << (LOOP_LOG - 1)];   /* the upper's loop, half the lower's at most */
static uint8_t budget, step_budget;
#define STEP_BUDGET 4               /* step loops rendered a field */
/* per channel: the steps' modulator attenuation (no total-level ramp) and each operator's
 * with the ramp (0xffff: an FM channel's modulator), fm_steps */
FM_ALIGNED static uint16_t step_mod[9][FM_STEPS], step_op[9][FM_STEPS][2];
FM_ALIGNED static struct op step_from[9][2];    /* the steps' start: the attack's for a key-on, else the field's */
FM_ALIGNED uint32_t fm_renders;
#if FM_FIELD_LFO
/* The chip's LFOs at the field's middle: the chip samples since fm_init (8.8, CHIP_FIELD_* a
 * field), the tremolo's attenuation and the vibrato's step (Nuked's tremolopos and vibpos). */
#define CHIP_FIELD_PAL 254952u      /* 49,716 Hz x 71,051 / 3,546,895, 8.8 */
#define CHIP_FIELD_NTSC 212738u     /* 49,716 Hz x 59,832.5 / 3,579,545 */
FM_ALIGNED static uint32_t chip_time;
static uint8_t field_trem, field_vib;

/* The vibrato's F-number offset this field (Nuked's OPL3_PhaseGenerate, as fm_effect's), for an
 * operator with VIB (20h bit 6). */
static int16_t vib_offset(const uint8_t *opl, uint16_t fnum)
{
    int16_t range = (int16_t)((fnum >> 7) & 7);
    if (!(field_vib & 3)) {
        return 0;
    }
    if (field_vib & 1) {
        range >>= 1;
    }
    range = (int16_t)(range >> (opl[0xbd] & 0x40 ? 0 : 1));
    return field_vib & 4 ? (int16_t)-range : range;
}
#define FIELD_TREM(opl, off) ((opl)[0x20 + (off)] & 0x80 ? field_trem : 0)
#else
#define FIELD_TREM(opl, off) 0
#endif

/* Envelope steps per field (8.8) of register rate r with key scaling ks
 * (steps[], fm_init); *hi the rate's high part (12+: attack within 2 ms). */
FM_ALIGNED static uint32_t steps[64];

static uint32_t rate_step(uint8_t r, uint8_t ks, uint8_t *hi)
{
    uint8_t rate;
    if (!r) {
        *hi = 0;
        return 0;
    }
    rate = (uint8_t)((r << 2) + ks);
    if (rate > 63) {
        rate = 63;
    }
    *hi = rate >> 2;
    return steps[rate];
}

static void build_steps(void)
{
    uint8_t rate, h, lo;
    for (rate = 0; rate < 64; ++rate) {
        h = rate >> 2;
        lo = rate & 3;
        if (h >= 15) {
            lo = 0;
        }
        steps[rate] = h >= 12 ? ((4u + lo) * rate_field) << (h - 12) : ((4u + lo) * rate_field) >> (12 - h);
    }
}

/* Advance one operator by dt/256 field. */
static void eg_advance(struct op *o, const uint8_t *opl, uint8_t off, uint8_t ks, uint32_t dt)
{
    uint8_t ad = opl[0x60 + off], sr = opl[0x80 + off], hi;
    uint32_t sl = (uint32_t)(sr >> 4 == 15 ? 31 : sr >> 4) << 12, step, r;
    switch (o->gen) {
    case ATTACK:
        step = rate_step(ad >> 4, ks, &hi);
        if (hi >= 12) {
            o->rout = 0;
        } else if (step) {
            o->acc += step * dt;
            r = o->rout >> 8;
            for (; o->acc >= 0x10000 && r; o->acc -= 0x10000) {
                r -= (r + 8) >> 3;  /* Nuked: rout += ~rout >> 3 */
            }
            o->rout = r << 8;
        }
        if (o->rout) {
            return;
        }
        o->gen = DECAY;
        o->acc = 0;
        if (hi < 12) {
            return;
        }
        /* falls through - an instant attack decays in the same field */
    case DECAY:
        o->rout += rate_step(ad & 15, ks, &hi) * dt >> 8;
        if (o->rout < sl) {
            break;
        }
        o->rout = sl;
        o->gen = SUSTAIN;
        break;
    case SUSTAIN:
        if (!(opl[0x20 + off] & 0x20)) {
            o->rout += rate_step(sr & 15, ks, &hi) * dt >> 8;
        }
        break;
    default:
        o->rout += rate_step(sr & 15, ks, &hi) * dt >> 8;
        break;
    }
    if (o->rout >= 0x1f8u << 8) {
        o->rout = 0x1ffu << 8;
    }
}

/* The envelope half a field on, the state unchanged: a decay, sustain or
 * release step at its rate; an attack as it stands. */
static uint32_t eg_mid(const struct op *o, const uint8_t *opl, uint8_t off, uint8_t ks)
{
    uint8_t sr = opl[0x80 + off], hi;
    uint32_t r = o->rout, sl = (uint32_t)(sr >> 4 == 15 ? 31 : sr >> 4) << 12;
    switch (o->gen) {
    case ATTACK:
        return r;
    case DECAY:
        r += rate_step(opl[0x60 + off] & 15, ks, &hi) >> 1;
        return r < sl ? r : sl;
    case SUSTAIN:
        if (opl[0x20 + off] & 0x20) {
            return r;
        }
        /* falls through - a percussive sustain releases */
    default:
        r += rate_step(sr & 15, ks, &hi) >> 1;
        return r < 0x1f8u << 8 ? r : 0x1ffu << 8;
    }
}

/* The envelope the coming field holds, its middle's: eg_mid, an attack advanced half a field
 * too (as it stood, a slow attack's note ranked a field behind and its loop was a field dull). */
static uint32_t eg_coming(const struct op *o, const uint8_t *opl, uint8_t off, uint8_t ks)
{
    if (o->gen == ATTACK) {
        struct op q = *o;
        eg_advance(&q, opl, off, ks, 128);
        return q.rout;
    }
    return eg_mid(o, opl, off, ks);
}

/* Attenuation (0.1875 dB) of an operator: envelope, total level, key scale. */
static uint16_t op_att(const struct op *o, const uint8_t *opl, uint8_t off, uint16_t fnum, uint8_t block)
{
    int16_t ksl = (int16_t)((kslrom[fnum >> 6] << 2) - ((8 - block) << 5));
    uint8_t lv = opl[0x40 + off];
    if (ksl < 0) {
        ksl = 0;
    }
    return (uint16_t)((o->rout >> 8) + ((lv & 0x3f) << 2) + (ksl >> kslshift[lv >> 6]));
}

/* Log-sine of waveforms 0-3 over the 10-bit phase, bit 15 the sign
 * (Nuked's logsin_wf; fm_init). */
FM_ALIGNED static uint16_t wave[4][1024];
/* Exact OPL exponential results and unattenuated carrier samples.
 * These ordinary-memory tables replace work inside every rendered sample. */
FM_ALIGNED static uint16_t linear_exp[8192];
FM_ALIGNED static int16_t carrier_wave[4][1024];

static void build_wave(void)
{
    uint16_t p, c2, wf;
    for (p = 0; p < 8192; ++p) {
        linear_exp[p] = (uint16_t)(exptab[p & 255] >> (p >> 8));
    }
    for (p = 0; p < 1024; ++p) {
        c2 = (p & 0x100) ? logsin[(p & 0xff) ^ 0xff] : logsin[p & 0xff];
        wave[0][p] = (uint16_t)((p & 0x200 ? 0x8000 : 0) | c2);
        wave[1][p] = (p & 0x200) ? 0x1000 : c2;
        wave[2][p] = c2;
        wave[3][p] = (p & 0x100) ? 0x1000 : logsin[p & 0xff];
        for (wf = 0; wf < 4; ++wf) {
            uint16_t w = wave[wf][p], l = linear_exp[w & 0x7fff];
            carrier_wave[wf][p] = (int16_t)((w & 0x8000) ? ~l : l);
        }
    }
}

/* Repeats of the output per fundamental period in half cycles of the
 * channel frequency (multipliers x 2, x 2 again for waveforms 2-3, which
 * repeat each half cycle); a silent modulator does not count. */
static uint8_t repeats(uint8_t wfc, uint8_t wfm, uint8_t mc, uint8_t mm, uint8_t silent)
{
    uint8_t a = (uint8_t)(mt[mc] << (wfc >= 2)), b = (uint8_t)(mt[mm] << (wfm >= 2));
    if (silent) {
        return a;
    }
    while (b) {
        uint8_t t = a % b;
        a = b;
        b = t;
    }
    return a;
}

/* One sample of render: the operator output (Nuked's OPL3_SlotGenerate) of
 * the modulator through `lm` (linear_exp from its attenuation on: the level
 * stays below 0x1fff, 0x1000 + 511 * 8, so the clamp never applies) and of the
 * carrier at full level. */
#define RENDER_SAMPLE(fb, cnt) do { \
        if (fb) { \
            fbmod = (int16_t)((prev1 + prev2) >> (9 - (fb))); \
        } \
        w = wm[(uint16_t)((pm >> 6) + fbmod) & 0x3ff]; \
        m = (int16_t)(lm[w & 0x7fff] ^ (uint16_t)((int16_t)w >> 15)); \
        prev2 = prev1; \
        prev1 = m; \
        c = cw[(uint16_t)((pc >> 6) + ((cnt) ? 0 : m)) & 0x3ff]; \
        if (cnt) { \
            c = (int16_t)((c + m) >> 1); \
        } \
        pc += ic; \
        pm += im; \
    } while (0)

/* render's samples for feedback `fb` and connection `cnt` (constants where
 * inlined): `settle` discarded, then `bytes` stored. */
static inline __attribute__((always_inline)) void render_run(int8_t *dst, uint16_t settle, uint16_t bytes,
    const uint16_t *wm, const uint16_t *lm, const int16_t *cw, uint32_t ic, uint32_t im, uint8_t fb, uint8_t cnt)
{
    uint32_t pc = 0, pm = 0;
    int16_t prev1 = 0, prev2 = 0, fbmod = 0, m, c;
    uint16_t i, w;
    for (i = 0; i < settle; ++i) {
        RENDER_SAMPLE(fb, cnt);
    }
    for (i = 0; i < bytes; ++i) {
        RENDER_SAMPLE(fb, cnt);
        *dst++ = (int8_t)(c >> FM_LEVEL_SHIFT);
    }
}

/* An additive loop: the modulator with its feedback at its own level through
 * `lm`, output through `lo` (its level relative to the louder operator), plus
 * the unmodulated carrier through `lc`; the sum halved. */
static void render_add_run(int8_t *dst, uint16_t settle, uint16_t bytes, const uint16_t *wm,
    const uint16_t *lm, const uint16_t *lo, const uint16_t *wc, const uint16_t *lc,
    uint32_t ic, uint32_t im, uint8_t fb)
{
    uint32_t pc = 0, pm = 0;
    int16_t prev1 = 0, prev2 = 0, fbmod = 0, m, o, c;
    uint16_t i, w, sign, carrier_sign;
    for (i = 0; i < settle + bytes; ++i) {
        if (fb) {
            fbmod = (int16_t)((prev1 + prev2) >> (9 - fb));
        }
        w = wm[(uint16_t)((pm >> 6) + fbmod) & 0x3ff];
        sign = (uint16_t)((int16_t)w >> 15);
        m = (int16_t)(lm[w & 0x7fff] ^ sign);
        o = (int16_t)(lo[w & 0x7fff] ^ sign);
        prev2 = prev1;
        prev1 = m;
        w = wc[(uint16_t)(pc >> 6) & 0x3ff];
        carrier_sign = w & 0x8000 ? 0xffff : 0;
        c = (int16_t)(lc[w & 0x7fff] ^ carrier_sign);
        pc += ic;
        pm += im;
        if (i >= settle) {
            *dst++ = (int8_t)(((c + o) >> 1) >> FM_LEVEL_SHIFT);
        }
    }
}

/* A feedback loop at the chip's rate: r8 / 8 chip samples a loop sample, each loop sample the
 * mean of its chip samples' outputs; the phases step by a whole period's cycles over the loop's
 * chip samples (to half a step of the chip's phase), so the loop ends where it began. cc, cm: the
 * carrier's and modulator's cycles a loop, 16.16. Additive (cnt): the modulator's output
 * through lo and the unmodulated carrier through wc/lc, the sum halved. */
static inline __attribute__((always_inline)) void render_chip_rate(int8_t *dst, uint16_t bytes,
    const uint16_t *wm, const uint16_t *lm, const int16_t *cw, const uint16_t *lo, const uint16_t *wc,
    const uint16_t *lc, uint32_t cc, uint32_t cm, uint8_t fb, uint8_t cnt, uint16_t r8)
{
    uint32_t steps = ((uint32_t)bytes * r8 + 4) >> 3, settle = FB_SETTLE;
    /* the phases 6.26, the chip's 10-bit phase in the high word (a swap, not a shift; a noise
     * loop's cycles past 64 wrap whole cycles), and the increments' rounding moves its end at
     * most a quarter step of the chip's phase (2^-27 a sample, 2^14 samples at most); cc << 10
     * past 32 bits, so its quotient and remainder apart */
    uint32_t ic = (cc / steps << 10) + ((cc % steps << 10) + steps / 2) / steps;
    uint32_t im = (cm / steps << 10) + ((cm % steps << 10) + steps / 2) / steps;
    uint32_t pc = 0, pm = 0, k = 0, next, q, r;
    int16_t p1 = 0, p2 = 0, m, c;
    int32_t sum;
    uint16_t i, w, n;
#define CHIP_STEP do { \
        w = wm[(uint16_t)((pm >> 16) + ((p1 + p2) >> (9 - fb))) & 0x3ff]; \
        m = (int16_t)(lm[w & 0x7fff] ^ (uint16_t)((int16_t)w >> 15)); \
        if (cnt) { \
            int16_t o = (int16_t)(lo[w & 0x7fff] ^ (uint16_t)((int16_t)w >> 15)); \
            uint16_t v = wc[(uint16_t)(pc >> 16) & 0x3ff]; \
            c = (int16_t)(((int16_t)(lc[v & 0x7fff] ^ (uint16_t)((int16_t)v >> 15)) + o) >> 1); \
        } else { \
            c = cw[(uint16_t)((pc >> 16) + m) & 0x3ff]; \
        } \
        p2 = p1; \
        p1 = m; \
        pc += ic; \
        pm += im; \
    } while (0)
    for (k = 0; k < settle; ++k) {
        CHIP_STEP;
    }
    /* each loop sample the mean of its q or q + 1 chip samples, without a division a sample
     * (a 68030's divs.l is about 90 cycles): the count by the remainder carried, the mean by a
     * constant divisor */
    q = steps / bytes;
    r = steps % bytes;
    if (!r && q == 1) {         /* a chip sample a loop sample (a capped rate's): no mean */
        for (i = 0; i < bytes; ++i) {
            CHIP_STEP;
            *dst++ = (int8_t)((int32_t)c >> FM_LEVEL_SHIFT);
        }
        return;
    }
    if (!r && q == 2) {         /* two (RATE8_MAX's) */
        for (i = 0; i < bytes; ++i) {
            CHIP_STEP;
            sum = c;
            CHIP_STEP;
            sum += c;
            *dst++ = (int8_t)((sum / 2) >> FM_LEVEL_SHIFT);
        }
        return;
    }
    for (i = 0, k = 0; i < bytes; ++i) {
        n = (uint16_t)q;
        if ((k += r) >= bytes) {
            k -= bytes;
            ++n;
        }
        for (sum = 0, next = n; next; --next) {
            CHIP_STEP;
            sum += c;
        }
        switch (n) {
        case 0: sum = c; break;
        case 1: break;
        case 2: sum /= 2; break;
        case 3: sum /= 3; break;
        case 4: sum /= 4; break;
        case 5: sum /= 5; break;
        default: sum /= n; break;
        }
        *dst++ = (int8_t)(sum >> FM_LEVEL_SHIFT);
    }
#undef CHIP_STEP
}

/* Chip samples per loop sample, in eighths, of Paula period `period` (period * OPL rate / Paula
 * clock), for a loop of 2^lg samples: at most 2^LOOP_LOG chip samples a render, the longest
 * loop's (a sub-audio loop renders at its own rate). */
static uint16_t rate8(uint32_t period, uint8_t lg)
{
    uint32_t r = (period * rate_k + 0x8000) >> 16, cap = (8u << LOOP_LOG) >> lg;
    if (r > cap) r = cap;
    return (uint16_t)(r < RATE8_MIN ? RATE8_MIN : r > RATE8_MAX ? RATE8_MAX : r);
}

/* Rhythm mode's drums (BDh bit 5): the drums struck in one field are one sample, played once.
 * Each drum renders alone on first use, at its peak (its total level only sets the volume), at
 * the chip's rate / 3 (three chip samples a sample, averaged), its key a hash of its patch (bit
 * 63 set: a loop's never is), cached with the loops; drums struck together are their samples
 * mixed at their levels, cached the same way. The operators as Nuked's: the bass drum channel
 * 6's pair (connection 1: the carrier alone), the hi-hat channel 7's modulator, the snare its
 * carrier, the tom channel 8's modulator, the top cymbal its carrier; the hi-hat, snare and
 * cymbal phases from the hi-hat's and cymbal's phase bits and the noise LFSR; each output twice
 * a channel's. A Paula voice tops out at one channel's peak, so the doubling is in the sample:
 * rendered at four times its peak through a soft clip (drum_sat), the doubling and as much
 * again to make up in loudness for the peaks a voice can't play (by ear the nearest the chip),
 * then shifted right by FM_DRUM_LEVEL_SHIFT (6 dB a step, the soft clip's shape kept; drums
 * struck together then sum below the int8 limits); the volume a channel's level (the melodic
 * voices' scale untouched). */
/* 127 tanh(x / 127): a drum sample at four times its peak, its magnitude x 0-508 */
static const uint8_t drum_sat[509] = {
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15,
    16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 29, 30,
    31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 41, 42, 43, 44, 45,
    46, 47, 48, 48, 49, 50, 51, 52, 53, 53, 54, 55, 56, 57, 58, 58,
    59, 60, 61, 61, 62, 63, 64, 64, 65, 66, 67, 67, 68, 69, 69, 70,
    71, 72, 72, 73, 74, 74, 75, 76, 76, 77, 77, 78, 79, 79, 80, 81,
    81, 82, 82, 83, 83, 84, 85, 85, 86, 86, 87, 87, 88, 88, 89, 89,
    90, 90, 91, 91, 92, 92, 93, 93, 94, 94, 95, 95, 95, 96, 96, 97,
    97, 98, 98, 98, 99, 99, 100, 100, 100, 101, 101, 101, 102, 102, 102, 103,
    103, 104, 104, 104, 104, 105, 105, 105, 106, 106, 106, 107, 107, 107, 108, 108,
    108, 108, 109, 109, 109, 109, 110, 110, 110, 110, 111, 111, 111, 111, 112, 112,
    112, 112, 112, 113, 113, 113, 113, 114, 114, 114, 114, 114, 114, 115, 115, 115,
    115, 115, 116, 116, 116, 116, 116, 116, 117, 117, 117, 117, 117, 117, 117, 118,
    118, 118, 118, 118, 118, 118, 119, 119, 119, 119, 119, 119, 119, 119, 120, 120,
    120, 120, 120, 120, 120, 120, 120, 120, 121, 121, 121, 121, 121, 121, 121, 121,
    121, 121, 122, 122, 122, 122, 122, 122, 122, 122, 122, 122, 122, 122, 122, 123,
    123, 123, 123, 123, 123, 123, 123, 123, 123, 123, 123, 123, 123, 123, 123, 123,
    124, 124, 124, 124, 124, 124, 124, 124, 124, 124, 124, 124, 124, 124, 124, 124,
    124, 124, 124, 124, 124, 125, 125, 125, 125, 125, 125, 125, 125, 125, 125, 125,
    125, 125, 125, 125, 125, 125, 125, 125, 125, 125, 125, 125, 125, 125, 125, 125,
    125, 125, 125, 125, 125, 125, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126,
    126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126,
    126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126,
    126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126,
    126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 126, 127, 127, 127, 127,
    127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127,
    127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127,
    127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127,
    127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127,
    127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127,
    127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127,
    127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127, 127
};
#define DRUM_LOUD(a) ((uint16_t)((a) > 32 ? (a) - 32 : 0))   /* its level for a voice: doubled, as heard */
#define DRUM_CHUNK 32               /* samples an envelope step */
#define DRUM_MAX 8192               /* samples at most: 0.49 s */
#define DRUM_END 213                /* 40 dB under its peak: the 8-bit step's */
#define DRUM_PIN 500                /* fields a drum's sample stays after its use, within half the pool */
#define DRUM_PAD 666                /* silent samples after: two fields, its end before Paula wraps */
#define DRUM_SPF_PAL 331            /* samples a field, rounded down */
#define DRUM_SPF_NTSC 277
#define DRUM_BD 0x10
#define DRUM_DT(hz) ((uint32_t)(DRUM_CHUNK * 256.0 * 65536.0 * (hz) / (49716.0 / 3) + 0.5))
/* per drum bit (hi-hat, top cymbal, tom, snare, bass drum) its output operator, ops[] */
static const uint8_t drum_op[5] = {14, 17, 16, 15, 13};
/* per operator 12-17 the drum bit keying it */
FM_ALIGNED static const uint8_t drum_bit[6] = {4, 4, 0, 3, 2, 1};
/* what the render callback makes: a drum alone (drum_one < 5) from drum_opl, else drum_n
 * samples mixed at their gains (1.15) */
FM_ALIGNED static const uint8_t *drum_opl;
#if FM_RHYTHM
static uint8_t drum_one, drum_n;
FM_ALIGNED static const int8_t *drum_src[5];
FM_ALIGNED static uint16_t drum_srclen[5];
FM_ALIGNED static uint32_t drum_gain[5];      /* 17.15: past 1 when they sum past a voice's peak */
#endif
static uint16_t drum_period, drum_spf;
FM_ALIGNED static uint32_t drum_dt;         /* envelope per DRUM_CHUNK samples: 1/256 field, 16.16 */

/* The playing drums (source FM_DRUMS): struck in the field `hit` is set, voiced then or never. */
struct drum {
    uint8_t mask;                   /* its drums, 0 none */
    uint8_t hit;                    /* struck this field */
    uint8_t fields;                 /* fields its sample still plays, 0 none */
    uint16_t att;                   /* its peak's attenuation (two outputs a drum, summed) */
    uint16_t base;                  /* its loudest output's level at the strike (no envelope) */
    uint16_t vol;                   /* the volume's attenuation this field */
    uint16_t rel[5];                /* per drum its level under the loudest's */
    uint16_t bytes;
    const int8_t *data;             /* its sample: the kit's or a cache slot's */
    int16_t slot;                   /* its cache slot, -1 the kit's */
    struct op shadow[6];            /* operators 12-17 as if held since the strike */
};
FM_ALIGNED static struct drum drum;
#if FM_RHYTHM
FM_ALIGNED static uint16_t drum_bytes[CACHE];
#endif
/* The kit (fm_drum_kit): its sounds' keys and samples, rendered at startup and kept. */
FM_ALIGNED static uint64_t kit_key[FM_DRUM_KIT_MAX];
FM_ALIGNED static const int8_t *kit_data[FM_DRUM_KIT_MAX];
FM_ALIGNED static uint16_t kit_bytes[FM_DRUM_KIT_MAX];
FM_ALIGNED static uint8_t kit_drum[FM_DRUM_KIT_MAX];
static uint16_t kit_n;
FM_ALIGNED uint32_t fm_drum_misses;
FM_ALIGNED uint32_t fm_drum_renders;

static uint8_t op_ch(uint8_t o) { return o >> 1; }
static uint8_t op_reg(uint8_t o) { return (uint8_t)(op_off[o >> 1] + 3 * (o & 1)); }
static uint8_t op_ks(const uint8_t *opl, uint8_t o)
{
    uint8_t c = op_ch(o), b0 = opl[0xb0 + c];
    uint8_t ksv = (uint8_t)(((b0 >> 2) & 7) << 1 | ((opl[0xa0 + c] | (b0 & 3) << 8) >> 9 & 1));
    return (opl[0x20 + op_reg(o)] & 0x10) ? ksv : ksv >> 2;
}
/* An operator's attenuation from state o: envelope, total level, key scale. */
static uint16_t op_level(const struct op *o, const uint8_t *opl, uint8_t n)
{
    uint8_t c = op_ch(n), b0 = opl[0xb0 + c];
    return op_att(o, opl, op_reg(n), (uint16_t)(opl[0xa0 + c] | (b0 & 3) << 8), (b0 >> 2) & 7);
}
static uint32_t op_inc(const uint8_t *opl, uint8_t n)
{
    uint8_t c = op_ch(n), b0 = opl[0xb0 + c];
    uint32_t base = ((uint32_t)(opl[0xa0 + c] | (b0 & 3) << 8) << ((b0 >> 2) & 7)) >> 1;
    return (base * mt[opl[0x20 + op_reg(n)] & 15]) >> 1;
}
static uint8_t op_wf(const uint8_t *opl, uint8_t n)
{
    return (opl[1] & 0x20) ? opl[0xe0 + op_reg(n)] & 3 : 0;
}
static inline __attribute__((always_inline)) int16_t op_out(uint8_t wf, uint16_t phase, uint16_t a)
{
    uint16_t w = wave[wf][phase & 0x3ff];
    uint32_t level = (w & 0x7fffu) + ((uint32_t)a << 3);
    if (level > 0x1fff) {
        level = 0x1fff;     /* past the table: silent, as the chip */
    }
    return (int16_t)(linear_exp[level] ^ (uint16_t)((int16_t)w >> 15));
}

/* Drum b alone (bit b of BDh) at its peak, rendered into dst (dst 0: its length alone): `len`
 * samples at most, then silent ones to `bytes`; returns its length. The envelope as held from
 * the key-on, a step per DRUM_CHUNK samples; it ends DRUM_END under its peak, or at DRUM_MAX. */
static uint16_t drum_render(int8_t *dst, uint16_t len_max, uint16_t bytes, uint8_t b)
{
    const uint8_t *opl = drum_opl;
    struct op o, om;
    uint8_t on = drum_op[b], wf = op_wf(opl, on), wfm = op_wf(opl, 12), fb = (opl[0xc6] >> 1) & 7;
    uint8_t cnt = opl[0xc6] & 1, k, tc3 = 0, tc5 = 0, bd = b == 4, noisy = b == 0 || b == 1 || b == 3;
    uint16_t len, i, a, am = 0, lm;
    uint32_t inc = op_inc(opl, on), ihh = op_inc(opl, 14), itc = op_inc(opl, 17), im = op_inc(opl, 12);
    uint32_t ph = 0, phh = 0, ptc = 0, pm = 0, dacc = 0, noise = 1;
    int32_t scale = (int32_t)((508u << 16) / (3u * linear_exp[0]));     /* four times the peak */
    int16_t p1 = 0, p2 = 0;
    o.rout = om.rout = 0x1ffu << 8;
    o.acc = om.acc = 0;
    o.gen = om.gen = ATTACK;
    eg_advance(&o, opl, op_reg(on), op_ks(opl, on), 0);     /* an instant attack */
    eg_advance(&om, opl, 0x10, op_ks(opl, 12), 0);
    {
        struct op z = om;
        z.rout = 0;
        lm = bd ? op_level(&z, opl, 12) : 0;                /* the modulator's level without its envelope */
    }
    for (len = 0; len < DRUM_MAX && len < len_max; len = (uint16_t)(len + DRUM_CHUNK)) {
        a = (uint16_t)(o.rout >> 8);
        if (a >= DRUM_END) break;
        if (bd) {
            am = (uint16_t)(lm + (om.rout >> 8));
            if (am > 0x1ff) am = 0x1ff;
        }
        if (dst) {
            for (i = 0; i < DRUM_CHUNK; ++i) {
                int32_t sum = 0;
                for (k = 0; k < 3; ++k) {
                    if (noisy) {
                        /* Nuked's noise: 36 LFSR steps a sample, the hi-hat reading bit 13, the snare 16 */
                        uint32_t s = noise, f0 = (s ^ (s >> 14)) & 0x1ffu, f9 = ((s >> 9) ^ f0) & 0x1ffu;
                        uint32_t f18 = ((s >> 18) ^ f9) & 0x1fu, f23 = f0 ^ ((f9 >> 5) | (f18 << 4));
                        uint16_t hh = (uint16_t)(phh >> 9), tc = (uint16_t)(ptc >> 9);
                        uint8_t b2 = hh >> 2 & 1, b3 = hh >> 3 & 1, b7 = hh >> 7 & 1, b8 = hh >> 8 & 1, x;
                        noise = ((f9 >> 4) & 0x1fu) | (f18 << 5) | (f23 << 10) | (((f9 ^ f23) & 0x0fu) << 19);
                        if (b == 0) {           /* hi-hat: the cymbal's bits of the sample before */
                            x = (uint8_t)((b2 ^ b7) | (b3 ^ tc5) | (tc3 ^ tc5));
                            sum += op_out(wf, (uint16_t)(x << 9 | ((x ^ (s >> 13 & 1)) ? 0xd0 : 0x34)), a);
                        } else if (b == 3) {
                            sum += op_out(wf, (uint16_t)(b8 << 9 | (b8 ^ (s >> 16 & 1)) << 8), a);
                        }
                        tc3 = tc >> 3 & 1;
                        tc5 = tc >> 5 & 1;
                        if (b == 1) {
                            x = (uint8_t)((b2 ^ b7) | (b3 ^ tc5) | (tc3 ^ tc5));
                            sum += op_out(wf, (uint16_t)(x << 9 | 0x80), a);
                        }
                        phh += ihh;
                        ptc += itc;
                    } else if (bd) {
                        int16_t mo = op_out(wfm, (uint16_t)((pm >> 9) + (fb ? (p1 + p2) >> (9 - fb) : 0)), am);
                        p2 = p1;
                        p1 = mo;
                        sum += op_out(wf, (uint16_t)((ph >> 9) + (cnt ? 0 : mo)), a);
                        pm += im;
                        ph += inc;
                    } else {
                        sum += op_out(wf, (uint16_t)(ph >> 9), a);
                        ph += inc;
                    }
                }
                sum = (sum * scale) >> 16;
                {
                    int8_t s = (int8_t)(drum_sat[sum < 0 ? (-sum > 508 ? 508 : -sum) : (sum > 508 ? 508 : sum)] >> FM_DRUM_LEVEL_SHIFT);
                    *dst++ = sum < 0 ? (int8_t)-s : s;
                }
            }
        }
        dacc += drum_dt;
        eg_advance(&o, opl, op_reg(on), op_ks(opl, on), dacc >> 16);
        if (bd) eg_advance(&om, opl, 0x10, op_ks(opl, 12), dacc >> 16);
        dacc &= 0xffff;
    }
    if (dst) {
        for (i = len; i < bytes; ++i) *dst++ = 0;
    }
    return len;
}

#if FM_RHYTHM
/* Drum samples struck together: mixed at their gains, silent past each one's end. */
static void drum_mix(int8_t *dst, uint16_t bytes)
{
    uint16_t i;
    uint8_t k;
    for (i = 0; i < bytes; ++i) {
        int32_t sum = 1 << 14;
        for (k = 0; k < drum_n; ++k) {
            if (i < drum_srclen[k]) sum += drum_src[k][i] * (int32_t)drum_gain[k];
        }
        sum >>= 15;
        dst[i] = (int8_t)(sum > 127 ? 127 : sum < -128 ? -128 : sum);
    }
}

#endif

/* Render key fields: wf_c 0-1, wf_m 2-3, mult_c 4-7, mult_m 8-11, fb 12-14,
 * cnt 15, modulator level 16-24 (0.1875 dB units), log2 samples per period 25-28;
 * an additive loop's relative levels 32-49 (ADD_MOD, ADD_CAR).
 * The phase steps by the loop's fraction of a period. */
static __attribute__((noinline)) void render(int8_t *dst, uint64_t key, uint16_t bytes)
{
    if (!(key >> 63) && (key >> 62 & 1)) {
        /* an octave pair: the lower's loop plus the upper's repeated, the louder at half scale and
         * the other under it (the volume makes up the halving) */
        uint16_t n = (uint16_t)(bytes >> fold_r), i;
        int32_t gl = 4096, gh = 4096, s;
        uint64_t hk = fold_hikey;
        int16_t rel = fold_rel;
        render(dst, fold_lokey, bytes);
        render(fold_tmp, hk, n);
        if (rel >= 0) gh = linear_exp[(rel < 1023 ? rel : 1023) << 3];
        else gl = linear_exp[(-rel < 1023 ? -rel : 1023) << 3];
        for (i = 0; i < bytes; ++i) {
            s = ((int32_t)dst[i] * gl + (int32_t)fold_tmp[i & (n - 1)] * gh) >> 13;
            dst[i] = (int8_t)(s > 127 ? 127 : s < -128 ? -128 : s);
        }
        return;
    }
    uint8_t wfc = key & 3, wfm = (key >> 2) & 3, fb = (key >> 12) & 7, cnt = (key >> 15) & 1;
    uint8_t mc = (key >> 4) & 15, mm = (key >> 8) & 15;
    uint16_t mq = (key >> 16) & 511;
    uint8_t g = repeats(wfc, wfm, mc, mm, (cnt ? (key >> ADD_MOD) & 511 : mq) >= MOD_SILENT);
    uint16_t matt = mq, spp = (uint16_t)(1u << ((key >> 25) & 15));
    /* phase in cycles, 16.16; >> 6 the chip's 10 bits */
    uint32_t ic = ((uint32_t)mt[mc] << 16) / g / spp, im = ((uint32_t)mt[mm] << 16) / g / spp;
    const uint16_t *wm = wave[wfm], *lm = linear_exp + ((uint32_t)matt << 3);
    const int16_t *cw = carrier_wave[wfc];
    /* Keep synthesis phase across timbre changes; do not rotate each loop. */
    uint16_t r8 = (uint16_t)((key >> RATE8) & 0xff);
    ++fm_renders;
#if FM_RHYTHM
    if (key >> 63) {
        if (drum_one < 5) drum_render(dst, DRUM_MAX, bytes, drum_one);
        else drum_mix(dst, bytes);
        return;
    }
#endif
    if (fb && r8) {
        uint16_t mo = (uint16_t)((key >> ADD_MOD) & 511), co = (uint16_t)((key >> ADD_CAR) & 511);
        const uint16_t *lo = linear_exp + ((uint32_t)mo << 3), *lc = linear_exp + ((uint32_t)co << 3);
        uint8_t kp = (uint8_t)((key >> NOISE_KP) & 15);
        uint32_t cc = (((uint32_t)mt[mc] << 16) / g) << kp, cm = (((uint32_t)mt[mm] << 16) / g) << kp;
        if (cnt) {      /* each connection its own loop: the test out of the chip samples */
            render_chip_rate(dst, bytes, wm, lm, cw, lo, wave[wfc], lc, cc, cm, fb, 1, r8);
        } else {
            render_chip_rate(dst, bytes, wm, lm, cw, lo, wave[wfc], lc, cc, cm, fb, 0, r8);
        }
    } else if (cnt) {
        uint16_t mo = (uint16_t)((key >> ADD_MOD) & 511), co = (uint16_t)((key >> ADD_CAR) & 511);
        render_add_run(dst, fb ? FB_SETTLE : 0, bytes, wm, lm, linear_exp + ((uint32_t)mo << 3),
                       wave[wfc], linear_exp + ((uint32_t)co << 3), ic, im, fb);
    } else if (fb) {
        render_run(dst, FB_SETTLE, bytes, wm, lm, cw, ic, im, fb, 0);
    } else {
        render_run(dst, 0, bytes, wm, lm, cw, ic, im, 0, 0);
    }
}

void fm_init(int8_t *p, uint32_t bytes)
{
    uint16_t i;
    rate_field = fm_ntsc ? RATE_FIELD_NTSC : RATE_FIELD_PAL;
    period_num = fm_ntsc ? PERIOD_NUM_NTSC : PERIOD_NUM_PAL;
    rate_k = fm_ntsc ? RATE_K_NTSC : RATE_K_PAL;
    drum_period = (uint16_t)((3 * period_num + (1u << 20)) >> 21);
    drum_spf = fm_ntsc ? DRUM_SPF_NTSC : DRUM_SPF_PAL;
    drum_dt = fm_ntsc ? DRUM_DT(59.826) : DRUM_DT(FM_FIELD_HZ);
    build_steps();
    build_wave();
    pool = p;
    pool_pages = (uint16_t)(bytes / FM_POOL_PAGE);
    if (pool_pages > 256) {
        pool_pages = 256;
    }
    for (i = 0; i < 256; ++i) {
        page_used[i] = 0;
    }
    first_free = 0;
    pages_free = pool_pages;
    for (i = 0; i < FM_KEYS; ++i) last_keyon[i] = 0;
    for (i = 0; i < 9; ++i) keyage[i] = 0;
    hit_bumped = 0;
    for (i = 0; i < 9; ++i) oct_with[i] = -1;
    oct_live = 0;
    drum.mask = drum.fields = drum.hit = 0;
    kit_n = 0;
    fm_drum_misses = 0;
    fm_drum_renders = 0;
    fm_renders = 0;
#if FM_FIELD_LFO
    chip_time = 0;
#endif
    for (i = 0; i < 18; ++i) {
        ops[i].rout = 0x1ffu << 8;
        ops[i].acc = 0;
        ops[i].gen = RELEASE;
    }
    for (i = 0; i < FM_VOICES; ++i) {
        voice_ch[i] = -1;
        memo[i].key = 0;
    }
    for (i = 0; i < CACHE; ++i) {
        cache_key[i] = 0;
        cache_used[i] = 0xffffffffu;
    }
    cache_n = 0;
    hand = 0;
    slot_hint = 0;
#if FM_LOOP_INDEX
    for (i = 0; i < BUCKETS; ++i) {
        bucket[i] = -1;
    }
#endif
    stamp = 2;
}

#define NO_FIT 0xffffu

/* First page p in from .. to - 1 on the `pages` grid (from on it) with pages
 * p .. p + pages - 1 free and inside the pool; NO_FIT when none. */
static uint16_t fit_from(uint16_t from, uint16_t to, uint16_t pages)
{
    uint16_t p, k;
    for (p = from; p < to && p + pages <= pool_pages; p = (uint16_t)(p + pages)) {
        for (k = 0; k < pages && !page_used[p + k]; ++k) {
        }
        if (k == pages) {
            return p;
        }
    }
    return NO_FIT;
}

#if FM_LOOP_INDEX
static uint8_t bucket_of(uint64_t key)
{
    uint32_t h = (uint32_t)key ^ (uint32_t)(key >> 32);
    h ^= h >> 16;
    h ^= h >> 6;
    return (uint8_t)(h & (BUCKETS - 1));
}
#endif

/* Cache slot of `key` (`bytes` long), rendered on a miss when `render_ok`;
 * -1 when not, or when every page is held by the loops of this field or the
 * fm_keep before it. Slots stay put (a voice keeps its slot's index). The loop takes the
 * first free run on the `pages` grid; until a run and a slot are free, the
 * least recently used loop of an earlier field goes (lowest slot on a tie).
 * The first empty slot holds it, else the first evicted. */
static int16_t loop_for(uint64_t key, uint16_t bytes, int render_ok)
{
    uint16_t pages = (uint16_t)((bytes + FM_POOL_PAGE - 1) / FM_POOL_PAGE), i, p, q, k, a, n;
    uint32_t oldest;
    int16_t slot = -1;
#if FM_LOOP_INDEX
    int16_t s, *link;
    for (s = bucket[bucket_of(key)]; s >= 0; s = chain[s]) {
        if (cache_key[s] == key) {
            cache_used[s] = stamp;
            return s;
        }
    }
#else
    for (i = 0; i < CACHE; ++i) {
        if (cache_key[i] == key) {
            cache_used[i] = stamp;
            return (int16_t)i;
        }
    }
#endif
    if (!render_ok) {
        return -1;
    }
    for (i = slot_hint; cache_n < CACHE && i < CACHE; ++i) {
        if (!cache_key[i]) {
            slot = (int16_t)i;
            break;
        }
    }
    slot_hint = i;
    /* grid runs wholly below the first free page are held; a full pool (most misses once it
     * fills) has nothing to look for */
    p = pages_free >= pages ? fit_from((uint16_t)(first_free - first_free % pages), pool_pages, pages) : NO_FIT;
    while (p == NO_FIT || slot < 0) {
        /* evict a loop no voice may still play: the least recently used of the next EVICT_SAMPLE
         * such loops from the hand (all 256 scanned on every miss cost more than the hits exact
         * LRU kept; 16 renders up to 4% more than 64 and costs less in all, the scan included).
         * A free slot's use time is the latest, so one test passes it over */
        k = CACHE;
        oldest = stamp - fm_keep;
        {
            uint16_t h = hand, seen = 0;
            uint32_t limit = oldest;
            for (n = 0; n < CACHE && seen < EVICT_SAMPLE; ++n) {
                if (cache_used[h] < limit) {
                    ++seen;
                    if (cache_used[h] < oldest) {
                        oldest = cache_used[h];
                        k = h;
                    }
                }
                h = (uint16_t)((h + 1) & (CACHE - 1));
            }
            hand = h;
        }
        if (k == CACHE) {
            return -1;
        }
        a = cache[k].page;
        n = cache[k].pages;
        for (i = 0; i < n; ++i) {
            page_used[a + i] = 0;
        }
        pages_free = (uint16_t)(pages_free + n);
        if (a < first_free) {
            first_free = a;
        }
#if FM_LOOP_INDEX
        for (link = &bucket[bucket_of(cache_key[k])]; *link != (int16_t)k; link = &chain[*link]) {
        }
        *link = chain[k];
#endif
        cache_key[k] = 0;
        cache_used[k] = 0xffffffffu;
        --cache_n;
        if (k < slot_hint) {
            slot_hint = k;
        }
        if (slot < 0) {
            slot = (int16_t)k;
        }
        /* only grid runs meeting the freed pages, before the old fit, gain */
        q = fit_from((uint16_t)(a - a % pages), p < a + n ? p : (uint16_t)(a + n), pages);
        if (q != NO_FIT) {
            p = q;
        }
    }
    for (k = 0; k < pages; ++k) {
        page_used[p + k] = 1;
    }
    pages_free = (uint16_t)(pages_free - pages);
    if (!pages_free) {
        first_free = pool_pages;
    } else if (p == first_free) {
        for (first_free = (uint16_t)(p + pages); first_free < pool_pages && page_used[first_free]; ++first_free) {
        }
    }
    cache_key[slot] = key;
    ++cache_n;
#if FM_LOOP_INDEX
    chain[slot] = bucket[bucket_of(key)];
    bucket[bucket_of(key)] = (int16_t)slot;
#endif
    cache_used[slot] = stamp;
    cache[slot].page = p;
    cache[slot].pages = pages;
    render(pool + p * FM_POOL_PAGE, key, bytes);
    return slot;
}

/* Voice i's command for channel ch at attenuation att. Unchanged patch,
 * modulator level and pitch: the last field's loop and period. Past the
 * field's render budget only a restart renders; a continuing note whose loop
 * differs in modulator level alone keeps its loop a field longer. An octave pair's lower plays
 * the pair's composite loop at the louder's level. */
static uint16_t mod_quant(uint16_t raw);
static void voice_cmd(struct fm_voice *v, uint8_t i, const uint8_t *opl, int8_t ch, uint16_t att,
                      const uint16_t *opatt)
{
    uint8_t c = (uint8_t)ch, mo = op_off[c], co = (uint8_t)(mo + 3), b0 = opl[0xb0 + c], c0 = opl[0xc0 + c];
    uint16_t fnum = (uint16_t)(opl[0xa0 + c] | (b0 & 3) << 8), bytes, raw, matt; /* matt: 0.1875 dB units */
    uint8_t block = (b0 >> 2) & 7, ws = (opl[1] & 0x20) != 0, fb = (c0 >> 1) & 7, lg, g, kp;
    uint8_t wfc = ws ? opl[0xe0 + co] & 3 : 0, wfm = ws ? opl[0xe0 + mo] & 3 : 0;
    uint64_t key;
#if FM_FIELD_LFO
    /* the carrier's vibrato moves the pitch (the loop's period) */
    uint32_t d, x = (uint32_t)(fnum + (opl[0x20 + co] & 0x40 ? vib_offset(opl, fnum) : 0)) << block, period = 0,
             renders = fm_renders;
#else
    uint32_t d, x = (uint32_t)fnum << block, period = 0, renders = fm_renders;
#endif
    uint16_t ml = 0;                /* additive: the modulator's relative level */
    struct memo *m = &memo[i];
    int16_t slot, rel = 0;
    uint64_t fsig = 0, hbits = 0, lkey;
    int8_t pd = oct_with[c];
    {
        /* the modulator's level the coming field holds, its middle's, as the carrier's */
        struct op o = ops[2 * c];
        uint8_t ksv = (uint8_t)(block << 1 | ((fnum >> 9) & 1));
        o.rout = eg_coming(&o, opl, mo, (opl[0x20 + mo] & 0x10) ? ksv : ksv >> 2);
        raw = op_att(&o, opl, mo, fnum, block);
    }
    matt = raw >= MOD_SILENT ? MOD_SILENT :
           (uint16_t)(((raw + MOD_STEP / 2) / MOD_STEP) * MOD_STEP);
    /* hysteresis: a level drifting about a step boundary keeps its loop */
    if (m->key && (uint16_t)(raw - m->mq + MOD_HOLD) <= 2 * MOD_HOLD) {
        matt = m->mq;
    }
    if (matt > MOD_SILENT) {
        matt = MOD_SILENT;
    }
    if (!fnum) {
        m->key = 0;
        v->loop = 0;
        v->volume = 0;
        return;
    }
    key = (uint32_t)wfc | (uint32_t)wfm << 2 |
          (uint32_t)(opl[0x20 + co] & 15) << 4 | (uint32_t)(opl[0x20 + mo] & 15) << 8 |
          (uint32_t)fb << 12 | (uint32_t)(c0 & 1) << 15 | (uint32_t)matt << 16;
    if (c0 & 1) {
        /* additive: each operator's level relative to the louder, and the
         * volume of the louder with the halved sum's headroom */
        uint16_t lo = opatt[0] < opatt[1] ? opatt[0] : opatt[1], cl;
        ml = (uint16_t)(opatt[0] - lo);
        cl = (uint16_t)(opatt[1] - lo);
        ml = ml >= MOD_SILENT ? MOD_SILENT : (uint16_t)(((ml + MOD_STEP / 2) / MOD_STEP) * MOD_STEP);
        cl = cl >= MOD_SILENT ? MOD_SILENT : (uint16_t)(((cl + MOD_STEP / 2) / MOD_STEP) * MOD_STEP);
        key |= (uint64_t)ml << ADD_MOD | (uint64_t)cl << ADD_CAR;
        att = att > ADD_HEADROOM ? (uint16_t)(att - ADD_HEADROOM) : 0;
    }
    if (pd >= 0) {
        /* an octave pair: the upper's modulator level (additive: its operators' relative levels),
         * the pair's difference in OCT_RELQ steps and ratio its signature; the louder's level */
        uint8_t b0d = opl[0xb0 + pd], blockd = (b0d >> 2) & 7, mod = op_off[(uint8_t)pd];
        uint16_t fnumd = (uint16_t)(opl[0xa0 + pd] | (b0d & 3) << 8), louder;
        struct op o = ops[2 * pd];
        uint8_t ksv = (uint8_t)(blockd << 1 | ((fnumd >> 9) & 1));
        o.rout = eg_coming(&o, opl, mod, (opl[0x20 + mod] & 0x10) ? ksv : ksv >> 2);
        hbits = (uint64_t)mod_quant(op_att(&o, opl, mod, fnumd, blockd)) << 16;
        if (c0 & 1) {
            uint16_t lo = oct_opatt_hi[c][0] < oct_opatt_hi[c][1] ? oct_opatt_hi[c][0] : oct_opatt_hi[c][1];
            hbits |= (uint64_t)mod_quant((uint16_t)(oct_opatt_hi[c][0] - lo)) << ADD_MOD |
                     (uint64_t)mod_quant((uint16_t)(oct_opatt_hi[c][1] - lo)) << ADD_CAR;
        }
        rel = (int16_t)(oct_att[c][1] - oct_att[c][0]);
        rel = (int16_t)((rel >= 0 ? rel + OCT_RELQ / 2 : rel - OCT_RELQ / 2) / OCT_RELQ * OCT_RELQ);
        fsig = (hbits ^ ((uint64_t)(uint16_t)rel << 50) ^ ((uint64_t)oct_r[c] << 62)) | 1;
        louder = oct_att[c][0] < oct_att[c][1] ? oct_att[c][0] : oct_att[c][1];
        att = (c0 & 1) ? (louder > ADD_HEADROOM ? (uint16_t)(louder - ADD_HEADROOM) : 0) : louder;
    }
    if (m->key && m->stamp + 1 == stamp && m->base == key && m->fsig == fsig) {
        /* the same loop; a new pitch only a new period, while the loop's length stays the
         * longest that keeps it at PERIOD_MIN or above (lengthened only 8 clocks past twice
         * PERIOD_MIN: a vibrato around the boundary would render each field) */
        if (m->x != x) {
            {
                lg = (uint8_t)((m->key >> 25) & 15);
                d = x * m->g;
                /* Check before shifting: high pitches can overflow 32 bits. */
                if (d > (period_num / PERIOD_MIN >> lg)) {
                    period = 0;
                } else {
                    d <<= lg;
                    period = (period_num + d / 2) / d;
                }
                if (period < PERIOD_MIN || (period >= 2 * PERIOD_MIN + 8 && ((m->key >> 25) & 15) < LOOP_LOG)) {
                    period = 0;
                }
                /* a feedback loop's chip rate follows the period: past an eighth either side of
                 * its render's, a new render */
                if (period && CHIP_RATE(fb, lg, (m->key >> 16) & 511) && !((m->key >> NOISE_KP) & 15) &&
                    (uint16_t)(rate8(period, lg) - ((m->key >> RATE8) & 0xff) + 1) > 2) {
                    period = 0;
                }
            }
            if (period) {
                m->x = x;
                m->period = (uint16_t)(period < PERIOD_MIN ? PERIOD_MIN : period > 0xffff ? 0xffff : period);
            }
        }
        if (m->x == x) {
            if (m->slot >= 0) {
                cache_used[m->slot] = stamp;
            }
            m->stamp = stamp;
            v->loop = m->loop;
            v->bytes = m->bytes;
            v->period = m->period;
            if (m->lkey != m->key && m->lkey) att = att > ADD_HEADROOM ? (uint16_t)(att - ADD_HEADROOM) : 0;
            v->volume = voltab[att];
            return;
        }
    }
    m->base = key;
    m->fsig = fsig;
    m->x = x;
    m->stamp = stamp;
    m->mq = matt;
    g = repeats(wfc, wfm, opl[0x20 + co] & 15, opl[0x20 + mo] & 15, ((c0 & 1) ? ml : matt) >= MOD_SILENT);
    m->g = g;
    /* the longest loop at PERIOD_MIN or above; a carrier with vibrato (VIB) 3 clocks above, so
     * the vibrato's swing keeps the loop */
    for (lg = LOOP_LOG; lg >= 3; --lg) {
        d = x * g;
        if (d > (period_num / PERIOD_MIN >> lg)) continue;
        d <<= lg;
        period = (period_num + d / 2) / d;
        if (period >= ((opl[0x20 + co] & 0x40) ? PERIOD_MIN + 3 : PERIOD_MIN)) {
            break;
        }
    }
    if (lg < 3) {
        lg = 3;
        period = PERIOD_MIN;
    }
    if (period > 0xffff) {
        period = 0xffff;
    }
    key |= (uint32_t)lg << 25;
    kp = 0;
    if (CHIP_RATE(fb, lg, matt)) {
        key |= (uint64_t)rate8(period, lg) << RATE8;
        if (fb >= 6 && matt < chip_matt[6]) {
            while (lg + kp < LOOP_LOG && (period << (lg + kp)) < NOISE_SPAN) {
                ++kp;
            }
            key |= (uint64_t)kp << NOISE_KP;
            if (kp) {       /* noise: its modulator's level in 6 dB steps, a chip sample a sample */
                uint16_t q = (uint16_t)(((matt + 16) >> 5) << 5);
                key = (key & ~((uint64_t)511 << 16 | (uint64_t)0xff << RATE8)) | (uint64_t)q << 16 | (uint64_t)RATE8_MIN << RATE8;
            }
        }
    }
    bytes = (uint16_t)(1u << (lg + kp));
    lkey = key;
    if (pd >= 0 && !kp && lg >= oct_r[c] + 3) {
        /* the pair baked (not noise, the upper's loop 8 samples or more): the upper's key at its
         * loop length, the composite's a hash of both keys and the levels' difference */
        uint8_t lgh = (uint8_t)(lg - oct_r[c]), k;
        uint64_t hk = (key & ~((uint64_t)511 << 16 | ADD_LEVELS | (uint64_t)15 << 25 | (uint64_t)0xff << RATE8)) |
                      hbits | (uint64_t)lgh << 25;
        uint64_t h = 1469598103934665603ull, parts[3];
        if (CHIP_RATE(fb, lgh, (uint16_t)((hbits >> 16) & 511))) hk |= (uint64_t)rate8(period, lgh) << RATE8;
        parts[0] = key;
        parts[1] = hk;
        parts[2] = (uint64_t)(uint16_t)rel | (uint64_t)oct_r[c] << 16;
        for (k = 0; k < 24; ++k) h = (h ^ (uint8_t)(parts[k >> 3] >> (8 * (k & 7)))) * 1099511628211ull;
        lkey = (h & ~((uint64_t)3 << 62)) | (uint64_t)1 << 62;
        fold_lokey = key;
        fold_hikey = hk;
        fold_rel = rel;
        fold_r = oct_r[c];
        att = att > ADD_HEADROOM ? (uint16_t)(att - ADD_HEADROOM) : 0;   /* the composite's halving */
    }
    slot = loop_for(lkey, bytes, v->restart || budget);
    if (slot < 0 && m->key && m->lkey == m->key && lkey == key &&
        ((key ^ m->key) & ~((uint64_t)511 << 16 | ADD_LEVELS)) == 0) {
        slot = loop_for(m->key, bytes, 0);
        if (slot >= 0) {
            key = lkey = m->key;
        }
    }
    /* a pair past the field's budget keeps its loop at the old levels, as a lone note does */
    if (slot < 0 && m->key && m->lkey != m->key && lkey != key &&
        ((key ^ m->key) & ~((uint64_t)511 << 16 | ADD_LEVELS)) == 0) {
        slot = loop_for(m->lkey, bytes, 0);
        if (slot >= 0) {
            key = m->key;
            lkey = m->lkey;
        }
    }
    if (slot < 0) {
        slot = loop_for(lkey, bytes, 1);
    }
    if (fm_renders != renders && budget) {
        --budget;
    }
    m->lkey = lkey;
    m->key = slot >= 0 ? key : 0;
    m->slot = slot;
    m->loop = v->loop = slot >= 0 ? pool + cache[slot].page * FM_POOL_PAGE : 0;
    m->bytes = v->bytes = bytes;
    m->period = v->period = (uint16_t)period;
    v->volume = v->loop ? voltab[att] : 0;
}

static uint16_t mod_quant(uint16_t raw)
{
    return raw >= MOD_SILENT ? MOD_SILENT : (uint16_t)(((raw + MOD_STEP / 2) / MOD_STEP) * MOD_STEP);
}

/* Voice i's steps (fm_steps) after voice_cmd for channel c: each step's loop with its modulator
 * level (rendered within the field's step budget, else the step before's loop), its volume the
 * command's moved by the louder operator's change from `mid` (the field's middle). The period
 * holds: a step whose loop length would change keeps the command's loop. */
/* Channels c and d play one instrument: the same connection and feedback, and per operator the
 * same multiplier and waveform (their levels may differ). Different instruments on one note
 * are not unison: one loop at their summed level plays neither's timbre or level. */
static uint8_t same_patch(const uint8_t *opl, uint8_t c, uint8_t d)
{
    uint8_t k, ws = (opl[1] & 0x20) != 0;
    if ((opl[0xc0 + c] ^ opl[0xc0 + d]) & 0x0f) return 0;
    for (k = 0; k < 2; ++k) {
        uint8_t oc = (uint8_t)(op_off[c] + 3 * k), od = (uint8_t)(op_off[d] + 3 * k);
        if ((opl[0x20 + oc] ^ opl[0x20 + od]) & 0x0f) return 0;
        if (ws && ((opl[0xe0 + oc] ^ opl[0xe0 + od]) & 3)) return 0;
    }
    return 1;
}

/* Channel c's level once its attack ends: the carrier's total level and key scale (additive:
 * the louder operator's), for layers keyed together: the one loudest then leads, not the one
 * whose attack is fastest (that one is often the dull doubling layer). */
static uint16_t peak_att(const uint8_t *opl, uint8_t c)
{
    uint8_t b0 = opl[0xb0 + c], k, n = (opl[0xc0 + c] & 1) ? 2 : 1;
    uint16_t fnum = (uint16_t)(opl[0xa0 + c] | (b0 & 3) << 8), best = 0xffff;
    int16_t ksl = (int16_t)((kslrom[fnum >> 6] << 2) - ((8 - ((b0 >> 2) & 7)) << 5));
    if (ksl < 0) ksl = 0;
    for (k = 0; k < n; ++k) {
        uint8_t lv = opl[0x40 + op_off[c] + 3 - 3 * k];
        uint16_t a = (uint16_t)(((lv & 0x3f) << 2) + (ksl >> kslshift[lv >> 6]));
        if (a < best) best = a;
    }
    return best;
}

/* Channel c is noise: FM with feedback 6-7 and its modulator's total level within 12 dB. */
static inline uint8_t noisy(const uint8_t *opl, uint8_t c)
{
    uint8_t c0 = opl[0xc0 + c];
    return !(c0 & 1) && ((c0 >> 1) & 7) >= 6 && (opl[0x40 + op_off[c]] & 63) < 16;
}

/* Channel c's steps' envelopes (step_op, step_mod): each step's from the steps' start
 * (step_from), the total level's ramp carried on to its time. Only for a voiced channel. */
static void step_env(const uint8_t *opl, uint8_t c)
{
    uint8_t b0 = opl[0xb0 + c], block = (b0 >> 2) & 7, mo = op_off[c], k, s;
    uint16_t fnum = (uint16_t)(opl[0xa0 + c] | (b0 & 3) << 8);
    uint8_t ksv = (uint8_t)(block << 1 | ((fnum >> 9) & 1));
    for (k = 0; k < 2; ++k) {
        uint8_t off = (uint8_t)(mo + 3 * k), ksr = (opl[0x20 + off] & 0x10) ? ksv : ksv >> 2;
        uint8_t out = k || (opl[0xc0 + c] & 1);     /* heard: the carrier, an additive modulator */
        int32_t lv, trem = FIELD_TREM(opl, off), slope = ops[2 * c + k].slope;
        struct op o = step_from[c][k];
        lv = (int32_t)op_att(&o, opl, off, fnum, block) - (int32_t)(o.rout >> 8);  /* its level aside the envelope */
        for (s = 0; s < FM_STEPS; ++s) {
            uint32_t dt = (uint32_t)(2 * s + 1) * 128 / FM_STEPS;
            int32_t a, r = slope * (int32_t)(2 * s + 1) * 2 / FM_STEPS;
            o = step_from[c][k];
            eg_advance(&o, opl, off, ksr, dt);
            a = (int32_t)(o.rout >> 8) + lv;
            if (!k) {
                step_mod[c][s] = (uint16_t)a;
            }
            if (!out) {
                step_op[c][s][k] = 0xffff;
                continue;
            }
            a += trem + r;
            step_op[c][s][k] = (uint16_t)(a < 0 ? 0 : a);
        }
    }
}

static void voice_steps(struct fm_voice *v, uint8_t i, const uint8_t *opl, uint8_t c, uint16_t att, uint16_t mid)
{
    struct memo *m = &memo[i];
    uint8_t s, add = opl[0xc0 + c] & 1, mo = op_off[c], co = (uint8_t)(mo + 3), ws = (opl[1] & 0x20) != 0;
    uint8_t wfc = ws ? opl[0xe0 + co] & 3 : 0, wfm = ws ? opl[0xe0 + mo] & 3 : 0, moved = 0, g_on, g_off;
    uint64_t base;
    const int8_t *loop = v->loop;
    if (!m->key || !v->loop || m->lkey != m->key) {     /* an octave pair's loop holds */
        return;
    }
    if (add) {
        att = att > ADD_HEADROOM ? (uint16_t)(att - ADD_HEADROOM) : 0;
    }
    base = m->key & ~((uint64_t)511 << 16 | ADD_LEVELS);
    /* the loop's repeats with the modulator heard and silent: the steps' loop length test */
    g_on = repeats(wfc, wfm, opl[0x20 + co] & 15, opl[0x20 + mo] & 15, 0);
    g_off = repeats(wfc, wfm, opl[0x20 + co] & 15, opl[0x20 + mo] & 15, 1);
    for (s = 0; s < FM_STEPS; ++s) {
        const uint16_t *op = step_op[c][s];
        uint16_t lo = op[0] < op[1] ? op[0] : op[1], matt = mod_quant(step_mod[c][s]), ml = 0, cl;
        int32_t a = (int32_t)att + lo - mid;
        uint64_t key = base | (uint64_t)matt << 16;
        if (add) {
            ml = mod_quant((uint16_t)(op[0] - lo));
            cl = mod_quant((uint16_t)(op[1] - lo));
            key |= (uint64_t)ml << ADD_MOD | (uint64_t)cl << ADD_CAR;
        }
        if (((add ? ml : matt) >= MOD_SILENT ? g_off : g_on) != m->g) {
            key = m->key;
        }
        if (key == m->key) {
            loop = v->loop;
        } else {
            uint32_t r = fm_renders;
            int16_t slot = loop_for(key, v->bytes, step_budget != 0);
            if (fm_renders != r) {
                --step_budget;
            }
            if (slot >= 0) {
                loop = pool + cache[slot].page * FM_POOL_PAGE;
            }
        }
        v->step[s].loop = loop;
        v->step[s].bytes = v->bytes;
        v->step[s].volume = a < 0 ? voltab[0] : a >= ATT_SILENT ? 0 : voltab[a];
        if (loop != v->loop || v->step[s].volume != v->volume) {
            moved = 1;
        }
    }
    v->steps = moved ? FM_STEPS : 0;
}

static uint32_t fnv(uint32_t h, uint8_t v) { return (h ^ v) * 16777619u; }

#if FM_RHYTHM
/* Drums `m` struck now: drum.rel, drum.att and drum.base. */
static void drum_strike(const uint8_t *opl, uint8_t m)
{
    struct op z;
    uint16_t lo = 0x1ff;
    uint32_t p = 0;
    uint8_t b;
    z.rout = 0;
    z.gen = ATTACK;
    for (b = 0; b < 5; ++b) {
        if (!(m >> b & 1)) continue;
        drum.rel[b] = op_level(&z, opl, drum_op[b]);
        if (drum.rel[b] > 0x1ff) drum.rel[b] = 0x1ff;
        if (drum.rel[b] < lo) lo = drum.rel[b];
        p += linear_exp[drum.rel[b] << 3];     /* the doubling is the sample's (drum_sat) */
    }
    for (b = 0; b < 5; ++b) {
        if (m >> b & 1) drum.rel[b] = (uint16_t)(drum.rel[b] - lo);
    }
    for (drum.att = 0; p < linear_exp[(uint16_t)drum.att << 3] && drum.att < 0x1ff; ++drum.att) {
    }
    drum.base = lo;
    drum.mask = m;
}
#endif

/* The registers a drum sound is (fm_paula.h fm_drum_patch). */
static const uint8_t drum_regs[5] = {0x20, 0x40, 0x60, 0x80, 0xe0};
static const uint8_t drum_chregs[7] = {0xa6, 0xa7, 0xa8, 0xb6, 0xb7, 0xb8, 0xc6};

void fm_drum_patch_of(const uint8_t *opl, uint8_t b, struct fm_drum_patch *p)
{
    uint8_t k, r;
    p->drum = b;
    p->reg[0] = opl[1];
    for (k = 0; k < 6; ++k) {
        for (r = 0; r < 5; ++r) p->reg[1 + 5 * k + r] = opl[drum_regs[r] + op_reg((uint8_t)(12 + k))];
    }
    for (k = 0; k < 7; ++k) p->reg[31 + k] = opl[drum_chregs[k]];
}

/* Drum b's sound as a key: what its sample depends on. */
static uint64_t drum_key(const uint8_t *opl, uint8_t b)
{
    uint32_t h1 = 2166136261u, h2 = 0x6b43a9b5u;
    uint8_t ops_of[3], n = 0, k, r;
    /* its output operator; the bass drum's modulator; the phases a hi-hat, cymbal or snare
     * reads (their multipliers and channels alone) */
    ops_of[n++] = drum_op[b];
    if (b == 4) ops_of[n++] = 12;
    if (b == 0 || b == 3) ops_of[n++] = b == 0 ? 17 : 14;
    if (b == 1) ops_of[n++] = 14;
    if (b == 0) ops_of[n++] = 17;
    h1 = fnv(h1, b);
    for (k = 0; k < n; ++k) {
        uint8_t o = ops_of[k], c = op_ch(o), phase = o != drum_op[b] && o != 12;
        for (r = 0; r < 5; ++r) {
            uint8_t v = opl[drum_regs[r] + op_reg(o)];
            if (r == 1 && o == drum_op[b]) v = 0;          /* its level is the volume's */
            if (r == 4 && !(opl[1] & 0x20)) v = 0;
            if (phase) v = r ? 0 : v & 15;
            h1 = fnv(h1, v);
            h2 = fnv(h2, (uint8_t)(v ^ o));
        }
        h1 = fnv(fnv(h1, opl[0xa0 + c]), opl[0xb0 + c] & 0x1f);
        h2 = fnv(fnv(h2, opl[0xb0 + c] & 0x1f), opl[0xa0 + c]);
    }
    if (b == 4) h1 = fnv(h1, opl[0xc6] & 0x0f);
    return (uint64_t)1 << 63 | (uint64_t)(h1 & 0x7fffffffu) << 32 | h2;
}

/* A drum sound's registers in a register file (zero elsewhere). */
static void drum_patch_regs(const struct fm_drum_patch *p, uint8_t *opl)
{
    uint16_t i;
    uint8_t k, r;
    for (i = 0; i < 256; ++i) opl[i] = 0;
    opl[1] = p->reg[0];
    for (k = 0; k < 6; ++k) {
        for (r = 0; r < 5; ++r) opl[drum_regs[r] + op_reg((uint8_t)(12 + k))] = p->reg[1 + 5 * k + r];
    }
    for (k = 0; k < 7; ++k) opl[drum_chregs[k]] = p->reg[31 + k];
}

uint16_t fm_drum_bytes(const struct fm_drum_patch *p)
{
    FM_ALIGNED static uint8_t opl[256];
    drum_patch_regs(p, opl);
    drum_opl = opl;
    return (uint16_t)(drum_render(0, DRUM_MAX, 0, p->drum) + DRUM_PAD);
}

uint16_t fm_drum_kit(const struct fm_drum_patch *kit, uint16_t n, int8_t *store, uint32_t bytes)
{
    FM_ALIGNED static uint8_t opl[256];
    uint32_t used = 0;
    uint16_t i, j, size;
    uint64_t key;
    kit_n = 0;
    for (i = 0; i < n && kit_n < FM_DRUM_KIT_MAX; ++i) {
        if (kit[i].drum > 4) continue;
        drum_patch_regs(&kit[i], opl);
        key = drum_key(opl, kit[i].drum);
        for (j = 0; j < kit_n && kit_key[j] != key; ++j) {
        }
        if (j < kit_n) continue;
        drum_opl = opl;
        size = (uint16_t)(drum_render(0, DRUM_MAX, 0, kit[i].drum) + DRUM_PAD);
        if (used + size > bytes) break;
        drum_render(store + used, DRUM_MAX, size, kit[i].drum);
        kit_key[kit_n] = key;
        kit_drum[kit_n] = kit[i].drum;
        kit_data[kit_n] = store + used;
        kit_bytes[kit_n++] = size;
        used += size;
    }
    return kit_n;
}

#if FM_RHYTHM
/* Drum b's sample: the kit's, else the cache's (rendered if not cached, *slot its slot);
 * *key its key. 0 none. */
static const int8_t *drum_sample(const uint8_t *opl, uint8_t b, uint16_t *bytes, int16_t *slot, uint64_t *key)
{
    uint16_t len, j;
    int16_t s;
    *key = drum_key(opl, b);
    *slot = -1;
#ifdef FM_DRUM_RECORD
    fm_drum_record(opl, b, *key);
#endif
    for (j = 0; j < kit_n; ++j) {
        if (kit_key[j] == *key) {
            *bytes = kit_bytes[j];
            return kit_data[j];
        }
    }
    /* not in the kit: the kit's sound of the same drum, if it has one, rather than a render at
     * the strike (a slow 68020's render stalls the field task for several fields); counted */
    for (j = 0; j < kit_n; ++j) {
        if (kit_drum[j] == b) {
            ++fm_drum_misses;
            *bytes = kit_bytes[j];
            return kit_data[j];
        }
    }
    s = loop_for(*key, 0, 0);
    if (s < 0) {
        drum_opl = opl;
        len = drum_render(0, DRUM_MAX, 0, b);
        drum_one = b;
        ++fm_drum_misses;
        ++fm_drum_renders;
        s = loop_for(*key, (uint16_t)(len + DRUM_PAD), 1);
        if (s >= 0) drum_bytes[s] = (uint16_t)(len + DRUM_PAD);
    }
    if (s < 0) return 0;
    {
        /* kept while in use: a render costs far more than a mix */
        uint16_t pinned = cache[s].pages;
        for (j = 0; j < CACHE; ++j) {
            if (cache_key[j] && (int32_t)(cache_used[j] - stamp) > 0 && j != (uint16_t)s) pinned += cache[j].pages;
        }
        if (pinned <= pool_pages / 2) cache_used[s] = stamp + DRUM_PIN;
    }
    *slot = s;
    *bytes = drum_bytes[s];
    return pool + cache[s].page * FM_POOL_PAGE;
}

/* Voice i plays the drums: a strike starts their sample (the kit's or cached, else made), and
 * while it plays its volume follows a key released sooner than its render held it. */
static void drum_cmd(struct fm_voice *v, uint8_t i, const uint8_t *opl)
{
    memo[i].key = 0;
    if (drum.hit) {
        const int8_t *one = 0;
        int16_t slot = -1;
        uint16_t len[5], one_bytes = 0;
        uint8_t b, n = 0;
        uint32_t h1 = 2166136261u, h2 = 0x2545f491u, p = 0, pa = 0, boost = 256;
        uint64_t key;
        drum.hit = 0;
        for (b = 0; b < 5; ++b) {
            if (!(drum.mask >> b & 1)) continue;
            drum_src[n] = drum_sample(opl, b, &len[n], &slot, &key);
            if (!drum_src[n]) break;
            one = drum_src[n];
            one_bytes = len[n];
            drum.rel[b] = (uint16_t)((drum.rel[b] + 2) & ~3u);   /* 0.75 dB steps */
            p += linear_exp[drum.rel[b] << 3];
            {
                uint16_t ab = (uint16_t)(drum.base + drum.rel[b]);
                pa += linear_exp[(ab < 0x3ff ? ab : 0x3ff) << 3];
            }
            h1 = fnv(fnv(h1, (uint8_t)(key >> 32)), (uint8_t)drum.rel[b]);
            h2 = fnv(fnv(fnv(h2, (uint8_t)key), (uint8_t)(key >> 8)), (uint8_t)(drum.rel[b] >> 2));
            ++n;
        }
        /* struck together past a voice's peak (each sample its doubled drum's, drum_sat): the
         * mix their sum, clipped, at full volume; not their average */
        if (pa > linear_exp[0]) boost = (pa << 8) / linear_exp[0];
        h1 = fnv(h1, (uint8_t)(boost >> 4));
        drum.data = 0;
        drum.bytes = 0;
        if (b < 5) {
            slot = -1;
        } else if (n == 1) {
            drum.data = one;
            drum.bytes = one_bytes;
        } else if (n > 1) {
            key = (uint64_t)1 << 63 | (uint64_t)(h1 & 0x7fffffffu) << 32 | h2;
            slot = loop_for(key, 0, 0);
            if (slot < 0) {
                uint16_t bytes = 0;
                for (n = 0, b = 0; b < 5; ++b) {
                    if (!(drum.mask >> b & 1)) continue;
                    drum_srclen[n] = len[n];
                    drum_gain[n] = ((((uint32_t)linear_exp[drum.rel[b] << 3] << 15) / p) * boost) >> 8;
                    if (len[n] > bytes) bytes = len[n];
                    ++n;
                }
                drum_n = n;
                drum_one = 5;
                slot = loop_for(key, bytes, 1);
                if (slot >= 0) drum_bytes[slot] = bytes;
            }
            if (slot >= 0) {
                drum.data = pool + cache[slot].page * FM_POOL_PAGE;
                drum.bytes = drum_bytes[slot];
            }
        }
        drum.slot = drum.data ? slot : -1;
        drum.fields = drum.data ? (uint8_t)((drum.bytes - DRUM_PAD + drum_spf - 1) / drum_spf + 1) : 0;
    }
    if (!drum.fields || !drum.data) {
        v->loop = 0;
        v->volume = 0;
        return;
    }
    if (drum.slot >= 0 && (int32_t)(cache_used[drum.slot] - stamp) < 0) cache_used[drum.slot] = stamp;   /* a pin kept */
    v->loop = drum.data;
    v->bytes = drum.bytes;
    v->period = drum_period;
    v->volume = voltab[drum.vol < ATT_SILENT ? drum.vol : ATT_SILENT - 1];
}
#endif

/* Prefer a continuing note within 3 dB, independently of its physical voice. */
static int8_t choose_channel(int16_t *score, uint8_t first, uint8_t last)
{
    int8_t best = -1;
    int16_t best_score = 0x7fff;
    uint8_t c;
    for (c = first; c <= last; ++c) {
        if (score[c] < best_score) { best = (int8_t)c; best_score = score[c]; }
    }
    if (best >= 0) score[(uint8_t)best] = 0x7fff;
    return best;
}

/* Paula voice i left to a sample (port.h FM_RESERVE_SLOTS). */
#if FM_RESERVE_SLOTS
#define VOICE_RESERVED(i) ((i) < 3 && (mute_mask & (7u << (3 * (i)))))
#else
#define VOICE_RESERVED(i) (mute_mask & FM_RESERVE(i))
#endif
/* A key-on field's level for a fast attack (the envelope from its peak): the power mean of its
 * envelope over the field, 16 points: the decay to the sustain level, then the release
 * (percussive) or the level held. A fast decay's burst (a hit's few ms at the peak) counts
 * for its energy, neither the whole field at the peak nor its level at mid-field. */
static uint32_t key_mean(const uint8_t *opl, uint8_t off, uint8_t ks)
{
    uint8_t sr = opl[0x80 + off], hi, i;
    uint32_t d = rate_step(opl[0x60 + off] & 15, ks, &hi);
    uint32_t sl = (uint32_t)(sr >> 4 == 15 ? 31 : sr >> 4) << 12;
    uint32_t r2 = (opl[0x20 + off] & 0x20) ? 0 : rate_step(sr & 15, ks, &hi);
    uint32_t t_sl = d ? (sl * 32 + d - 1) / d : 0xffff, sum = 0, a, t, amp;
    uint16_t lo = 0, top = 1023, mid;
    for (i = 0; i < 16; ++i) {
        t = 2u * i + 1;     /* 32nds of the field */
        a = t < t_sl ? (d * t) >> 5 : sl + ((r2 * (t - t_sl)) >> 5);
        a >>= 8;
        amp = a < 1024 ? linear_exp[a << 3] : 0;
        sum += (amp * amp) >> 4;
    }
    sum >>= 4;
    while (lo < top) {          /* the least attenuation at or under the mean */
        mid = (uint16_t)((lo + top) >> 1);
        amp = linear_exp[(uint32_t)mid << 3];
        if (((amp * amp) >> 4) <= sum) top = mid;
        else lo = (uint16_t)(mid + 1);
    }
    return (uint32_t)lo << 8;
}

/* fm_field: channel c's operators' envelopes over the field (drums: its operators keyed by BDh
 * too; steps: the steps' start kept), the two constant where inlined: a drum's and the steps'
 * tests out of the melodic channels' operators when they are off */
static inline __attribute__((always_inline)) void field_env(const uint8_t *opl, uint8_t c, uint8_t b0,
    uint8_t mo, uint8_t ksv, uint8_t newk, uint8_t struck, uint8_t drums, uint8_t steps_on)
{
    struct op from[2];          /* the steps' start: the attack's for a key-on, else the field's */
    uint8_t k;
    for (k = 0; k < 2; ++k) {
        struct op *o = &ops[2 * c + k];
        uint8_t off = (uint8_t)(mo + 3 * k);
        uint8_t ks = (opl[0x20 + off] & 0x10) ? ksv : ksv >> 2;
        uint8_t tl = opl[0x40 + off] & 0x3f;
        uint8_t on = b0 & 0x20, edge = newk;
        if (drums) {    /* a drum's operator: its BDh bit keys it as well */
            uint8_t bit = drum_bit[2 * c + k - 12];
            on |= opl[0xbd] >> bit & 1;
            edge |= struck >> bit & 1;
        }
        o->slope = edge ? 0 : (int8_t)(tl - o->tl);
        o->tl = tl;
        /* a key change seen now happened, on average, mid-field; a note
         * that began and ended within it gets a third each */
        if (edge) {
            eg_advance(o, opl, off, ks, on ? 128 : 85);
            o->gen = ATTACK;
            o->acc = 0;
            if (steps_on) {
                from[k] = *o;
            }
            eg_advance(o, opl, off, ks, on ? 128 : 85);
            if (!on) {
                o->gen = RELEASE;
                eg_advance(o, opl, off, ks, 86);
            }
        } else if (!on && o->gen != RELEASE) {
            eg_advance(o, opl, off, ks, 128);
            o->gen = RELEASE;
            eg_advance(o, opl, off, ks, 128);
        } else {
            eg_advance(o, opl, off, ks, 256);
        }
        if (steps_on && (!edge || !on)) {
            from[k] = *o;
        }
    }
    if (steps_on) {             /* the steps' envelopes: for the voiced channels (step_env) */
        step_from[c][0] = from[0];
        step_from[c][1] = from[1];
    }
}

/* fm_field's channels' levels this field (att, opatt): their envelopes moved on, a silent
 * channel's 0xffff (its own function: fm_field's registers spilled in this loop) */
static __attribute__((noinline)) void channel_levels(const uint8_t *opl, const uint8_t *newkey, uint8_t struck,
    uint8_t rhythm, uint8_t steps_on, uint16_t *att, uint16_t (*opatt)[2])
{
    uint8_t c;
    for (c = 0; c < 9; ++c) {
        uint8_t b0, block, mo, k, ksv, drums = rhythm && c >= 6;
        uint16_t fnum;
        att[c] = opatt[c][0] = opatt[c][1] = 0xffff;
        if (!newkey[c] && !(drums && (struck & (c == 6 ? DRUM_BD : c == 7 ? 0x09 : 0x06))) &&
            ops[2 * c].gen == RELEASE && ops[2 * c + 1].gen == RELEASE &&
            (ops[2 * c].rout & ops[2 * c + 1].rout) == 0x1ffu << 8) {
            continue;   /* silent until its next key-on: nothing else read */
        }
        b0 = opl[0xb0 + c];
        block = (b0 >> 2) & 7;
        mo = op_off[c];
        fnum = (uint16_t)(opl[0xa0 + c] | (b0 & 3) << 8);
        ksv = (uint8_t)(block << 1 | ((fnum >> 9) & 1));
        if (drums) {
            field_env(opl, c, b0, mo, ksv, newkey[c], struck, 1, steps_on);
        } else if (steps_on) {
            field_env(opl, c, b0, mo, ksv, newkey[c], struck, 0, 1);
        } else {
            field_env(opl, c, b0, mo, ksv, newkey[c], struck, 0, 0);
        }
        if (drums) continue;   /* not a melodic channel */
        /* the level the coming field holds: its middle's, the game's own
         * total level ramps (at its driver's ticks) carried on */
        for (k = (opl[0xc0 + c] & 1) ? 0 : 1; k < 2; ++k) {
            struct op o = ops[2 * c + k];
            uint8_t off = (uint8_t)(mo + 3 * k);
            uint16_t a;
            uint8_t ksr = (opl[0x20 + off] & 0x10) ? ksv : ksv >> 2, hi;
            o.rout = eg_coming(&o, opl, off, ksr);
            /* a key-on's field at its envelope's mean from the peak (key_mean): an instant
             * attack's loudest stretch came between the key-on and this field, and a fast decay
             * has lost it by mid-field; not a note released again within the field (its release
             * is what follows) */
            if (newkey[c] && (b0 & 0x20) && (rate_step(opl[0x60 + off] >> 4, ksr, &hi), hi >= 12)) {
                o.rout = key_mean(opl, off, ksr);
            }
            a = (uint16_t)(op_att(&o, opl, off, fnum, block) + FIELD_TREM(opl, off));
            a = (uint16_t)(o.slope < 0 && a < (uint16_t)(-2 * o.slope) ? 0 : a + 2 * o.slope);
            opatt[c][k] = a;
            if (a < att[c]) {
                att[c] = a;
            }
        }
    }
}

void fm_field(const uint8_t *opl, const uint8_t *keyon, uint16_t mute_mask, struct fm_voice *voice)
{
    uint16_t att[FM_SOURCES], opatt[FM_SOURCES][2];
    int16_t score[FM_SOURCES];
    uint8_t c, i, j, newkey[FM_SOURCES], reserved = 0, rhythm = FM_RHYTHM && (opl[0xbd] & 0x20), struck = 0;
    int8_t choice[FM_VOICES], assigned[FM_VOICES];
#if FM_RESERVE_SLOTS
    uint16_t taken = mute_mask;
#else
    uint16_t taken = mute_mask & 0x1ff;
#endif
    uint16_t available = 0, held = 0;
    uint16_t newm = 0, started = 0, young = 0;  /* key-ons now, in START_FIELDS, in FRESH_FIELDS */
    uint16_t recent = 0;                        /* key-ons in HIT_FIELDS */
    int8_t hit = -1;                            /* the noise hit taking a voice first */
    uint16_t noise = 0, keyed = 0;              /* audible noise channels (noisy), audible keyed channels */
    uint32_t pitch[9];                          /* an audible channel's pitch as heard: F-number << block
                                                 * times the lower multiplier (in halves) */
    const uint8_t steps_on = fm_steps;  /* read once: a global read per operator otherwise */
    ++stamp;
    budget = RENDER_BUDGET;
    step_budget = STEP_BUDGET;
#if FM_FIELD_LFO
    {
        uint32_t mid = (chip_time + (fm_ntsc ? CHIP_FIELD_NTSC : CHIP_FIELD_PAL) / 2) >> 8, tp = (mid >> 6) % 210u;
        field_trem = (uint8_t)((tp < 105 ? tp : 210 - tp) >> (opl[0xbd] & 0x80 ? 2 : 4));
        field_vib = (uint8_t)((mid >> 10) & 7);
        chip_time += fm_ntsc ? CHIP_FIELD_NTSC : CHIP_FIELD_PAL;
    }
#endif
#if FM_RESERVE_SLOTS
    if (mute_mask & 0x1c0) taken |= 1u << FM_DRUMS;
#else
    if (taken & 0x1c0) taken |= 1u << FM_DRUMS;
#endif
    for (c = 0; c < 9; ++c) {
        uint8_t k = keyon[c] != last_keyon[c], g = keyage[c];
        newkey[c] = k;
        last_keyon[c] = keyon[c];
        if (k) g = 0;
        else if (g != 255) ++g;
        keyage[c] = g;
        if (k) newm |= (uint16_t)(1u << c);
        if (g <= START_FIELDS) started |= (uint16_t)(1u << c);
        if (g <= FRESH_FIELDS) young |= (uint16_t)(1u << c);
        if (g < HIT_FIELDS) recent |= (uint16_t)(1u << c);
    }
    for (; c < FM_SOURCES; ++c) {
        newkey[c] = keyon[c] != last_keyon[c];
        last_keyon[c] = keyon[c];
    }
#if FM_RHYTHM
    for (c = FM_DRUMS + 1; c < FM_KEYS; ++c) {
        if (keyon[c] != last_keyon[c]) {
            struck |= (uint8_t)(1u << (c - FM_DRUMS - 1));
            last_keyon[c] = keyon[c];
        }
    }
#endif
    if (rhythm) {
        /* a channel 6-8 key-on keys its drums too */
        struck |= (uint8_t)((newkey[6] ? DRUM_BD : 0) | (newkey[7] ? 0x09 : 0) | (newkey[8] ? 0x06 : 0));
    }
    channel_levels(opl, newkey, struck, rhythm, steps_on, att, opatt);
    /* the drums: a strike is eligible for a voice in its field, a sample then only on its voice */
    att[FM_DRUMS] = opatt[FM_DRUMS][0] = opatt[FM_DRUMS][1] = 0xffff;
    newkey[FM_DRUMS] = 0;
#if FM_RHYTHM
    drum.hit = 0;
    if (drum.fields && !--drum.fields) drum.mask = 0;
    if (!rhythm) {
        drum.mask = drum.fields = 0;
    } else if (struck) {
        drum_strike(opl, struck);
        for (i = 0; i < 6; ++i) drum.shadow[i] = ops[12 + i];
        drum.hit = newkey[FM_DRUMS] = 1;
        drum.vol = drum.att;
        att[FM_DRUMS] = DRUM_LOUD(drum.att);
    } else if (drum.fields) {
        uint16_t live = 0xffff, held_lv = 0xffff, a;
        uint8_t b;
        for (i = 0; i < 6; ++i) {
            uint8_t o = (uint8_t)(12 + i);
            eg_advance(&drum.shadow[i], opl, op_reg(o), op_ks(opl, o), 256);
        }
        for (b = 0; b < 5; ++b) {
            if (!(drum.mask >> b & 1)) continue;
            uint8_t o = drum_op[b];
            struct op q = ops[o];
            q.rout = eg_mid(&q, opl, op_reg(o), op_ks(opl, o));
            a = op_level(&q, opl, o);
            if (a < live) live = a;
            q = drum.shadow[o - 12];
            q.rout = eg_mid(&q, opl, op_reg(o), op_ks(opl, o));
            a = op_level(&q, opl, o);
            if (a < held_lv) held_lv = a;
        }
        drum.vol = (uint16_t)(drum.att + (live > held_lv ? live - held_lv : 0));
        a = DRUM_LOUD(drum.att + (live > drum.base ? live - drum.base : 0));
        for (i = 0; i < FM_VOICES; ++i) {
            if (voice_ch[i] == FM_DRUMS) att[FM_DRUMS] = a;
        }
    }
#endif
    {
        uint32_t x[9];
        uint8_t d, lead[9];
        uint16_t grouped = 0;   /* the leads of two or more layers: a lone note's group is itself */
        uint16_t m;
        uint16_t subg = 0;      /* the leads of groups joined as sub-bass */
        uint16_t low = 0;       /* sub-bass channels, noise aside */
        uint8_t aud[9], na = 0, a, b;   /* the audible channels, the only ones paired */
        for (c = 0; c < 9; ++c) {
            lead[c] = c;
            fm_layers[c] = (uint16_t)(1u << c);
            if (!(taken >> c & 1) && att[c] < ATT_SILENT) {
                uint8_t mo = op_off[c], mc = mt[opl[0x23 + mo] & 15], mm = mt[opl[0x20 + mo] & 15];
                uint8_t b0 = opl[0xb0 + c], blk = (b0 >> 2) & 7;
                uint16_t fn = (uint16_t)(opl[0xa0 + c] | (b0 & 3) << 8);
                x[c] = (uint32_t)fn << blk;
                pitch[c] = (uint32_t)(uint16_t)(fn * (mc < mm ? mc : mm)) << blk;   /* 10 bits by 5 */
                aud[na++] = c;
                if (b0 & 0x20) keyed |= (uint16_t)(1u << c);
                if (noisy(opl, c)) noise |= (uint16_t)(1u << c);
                else if (pitch[c] < SUB_PITCH) low |= (uint16_t)(1u << c);
            }
        }
        fm_layers[FM_DRUMS] = 1u << FM_DRUMS;
        for (a = 0; a + 1 < na; ++a) {
            uint32_t xc, lim;
            uint16_t lowc;          /* sub-bass with c: low, if c is */
            c = aud[a];
            if (lead[c] != c) continue;
            lowc = (low >> c & 1) ? low : 0;
            xc = x[c];
            lim = xc / UNISON_DIV;  /* the pitches' difference at most the lower's 1/64, so at most this */
            for (b = (uint8_t)(a + 1); b < na; ++b) {
                uint32_t xd, df;
                d = aud[b];
                xd = x[d];
                df = xc < xd ? xd - xc : xc - xd;
                uint8_t sub = lowc >> d & 1;
                if (lead[d] != d || (df > lim && !sub)) continue;
                if ((((xc < xd ? xc : xd) && df * UNISON_DIV <= (xc < xd ? xc : xd)) || sub) && same_patch(opl, c, d)) {
                    lead[d] = c;
                    grouped |= (uint16_t)(1u << c);
                    if (df > lim) subg |= (uint16_t)(1u << c);
                }
            }
        }
        for (c = 0; grouped && c < 9; ++c) {
            uint8_t best = 0xff, rank = 0, r;
            uint16_t sum = 0xffff, pk = 0xffff, best_pk = 0xffff;
            if (!(grouped >> c & 1)) continue;
            grouped &= (uint16_t)~(1u << c);
            for (d = c; d < 9; ++d) {
                if (lead[d] != c) continue;
                /* the voiced member held 3, a new key-on 2 (in sub-bass 4: the newest plays),
                 * the voiced member released 1; new key-ons by their level once attacks end */
                r = newkey[d] ? (subg >> c & 1 ? 4 : 2) : 0;
                for (i = 0; i < FM_VOICES; ++i)
                    if (voice_ch[i] == (int8_t)d) r = (opl[0xb0 + d] & 0x20) && !newkey[d] ? 3 : r > 1 ? r : 1;
                if (r == 2 || r == 4) pk = peak_att(opl, d);
                if (best == 0xff || r > rank ||
                    (r == rank && (r == 2 || r == 4 ? pk < best_pk || (pk == best_pk && att[d] < att[best])
                                                    : att[d] < att[best]))) {
                    best = d;
                    rank = r;
                    best_pk = pk;
                }
                if (sum == 0xffff) sum = att[d];
                else {
                    uint16_t a = sum < att[d] ? sum : att[d], df = (uint16_t)(sum < att[d] ? att[d] - sum : sum - att[d]);
                    sum = (uint16_t)(df < 64 && a > power_add[df] ? a - power_add[df] : df < 64 ? 0 : a);
                }
            }
            for (d = c; d < 9; ++d) {
                if (lead[d] != c) continue;
                if (d == best) att[d] = sum;
                else att[d] = ATT_SILENT;
                if (d != best) {
                    fm_layers[best] |= (uint16_t)(1u << d);
                    fm_layers[d] = 0;
                }
            }
        }
        /* octave pairs (oct_with): a pair ends when either goes silent or is taken, one is keyed
         * without the other, either joins layers, or the ratio or instrument changes */
        for (c = 0, m = oct_live; m; ++c, m >>= 1) {
            if (!(m & 1)) continue;
            d = (uint8_t)oct_with[c];
            if ((taken >> c & 1) || (taken >> d & 1) || att[c] >= ATT_SILENT || att[d] >= ATT_SILENT ||
                newkey[c] != newkey[d] || fm_layers[c] != (1u << c) || fm_layers[d] != (1u << d) ||
                x[d] != x[c] << oct_r[c] || !same_patch(opl, c, d)) {
                oct_with[c] = -1;
                oct_live &= (uint16_t)~(1u << c);
            }
        }
        {
            /* a new pair: two lone notes keyed in this field, the upper exactly 2 or 4 times the
             * lower's pitch, with the same operators but for their levels */
            uint16_t used = 0;
            uint8_t k, same;
            for (c = 0, m = oct_live; m; ++c, m >>= 1)
                if (m & 1) used |= (uint16_t)(1u << c | 1u << oct_with[c]);
            m = (uint16_t)(newm & ~used);
            for (a = 0; (m & (m - 1)) && a < na; ++a) {   /* two new notes at least */
                c = aud[a];
                if (!newkey[c] || (used >> c & 1) || fm_layers[c] != (1u << c) || att[c] >= ATT_SILENT) continue;
                for (b = 0; b < na; ++b) {
                    d = aud[b];
                    if (d == c || !newkey[d] || (used >> d & 1) || fm_layers[d] != (1u << d) || att[d] >= ATT_SILENT) continue;
                    if (x[d] != x[c] << 1 && x[d] != x[c] << 2) continue;
                    same = (opl[0xc0 + c] & 15) == (opl[0xc0 + d] & 15);
                    for (k = 0; k < 2 && same; ++k) {
                        uint8_t oc = (uint8_t)(op_off[c] + 3 * k), od = (uint8_t)(op_off[d] + 3 * k);
                        same = opl[0x20 + oc] == opl[0x20 + od] && opl[0x60 + oc] == opl[0x60 + od] &&
                               opl[0x80 + oc] == opl[0x80 + od] && (opl[0xe0 + oc] & 3) == (opl[0xe0 + od] & 3);
                    }
                    if (!same) continue;
                    oct_with[c] = (int8_t)d;
                    oct_live |= (uint16_t)(1u << c);
                    oct_r[c] = x[d] == x[c] << 1 ? 1 : 2;
                    used |= (uint16_t)(1u << c | 1u << d);
                    break;
                }
            }
        }
        for (c = 0, m = oct_live; m; ++c, m >>= 1) {
            /* a pair: the lower plays both at their summed power, the upper silent */
            uint16_t lo, df;
            if (!(m & 1)) continue;
            d = (uint8_t)oct_with[c];
            oct_att[c][0] = att[c];
            oct_att[c][1] = att[d];
            oct_opatt_hi[c][0] = opatt[d][0];
            oct_opatt_hi[c][1] = opatt[d][1];
            lo = att[c] < att[d] ? att[c] : att[d];
            df = (uint16_t)(att[c] < att[d] ? att[d] - att[c] : att[c] - att[d]);
            att[c] = (uint16_t)(df < 64 && lo > power_add[df] ? lo - power_add[df] : df < 64 ? 0 : lo);
            att[d] = ATT_SILENT;
            fm_layers[c] |= (uint16_t)(1u << d);
            fm_layers[d] = 0;
        }
    }
    for (c = 0; c < FM_SOURCES; ++c) {
        score[c] = (taken >> c & 1) || att[c] >= ATT_SILENT ? 0x7fff : (int16_t)att[c];
        if (score[c] != 0x7fff) available |= (uint16_t)(1u << c);
    }
    {
        uint16_t voiced = 0, loud = ATT_SILENT, live = available & 0x1ff, cand = live & keyed & ~noise, m;
        uint32_t tf = 0;
        int8_t top = -1;
        for (i = 0; i < FM_VOICES; ++i)
            if (voice_ch[i] >= 0) voiced |= (uint16_t)(1u << voice_ch[i]);
        for (c = 0, m = cand; m; ++c, m >>= 1)
            if ((m & 1) && att[c] < loud) loud = att[c];
        for (c = 0, m = cand; m; ++c, m >>= 1) {
            if (!(m & 1) || att[c] > loud + MELODY_WIN) continue;
            if (pitch[c] > tf) {
                tf = pitch[c];
                top = (int8_t)c;
            }
        }
        if (top >= 0 && ((voiced >> top & 1) || (fm_layers[(uint8_t)top] & started))) score[(uint8_t)top] -= MELODY;
        for (c = 0, m = live & noise & recent; m; ++c, m >>= 1)
            if ((m & 1) && (hit < 0 || att[c] < att[(uint8_t)hit])) hit = (int8_t)c;
        if (hit >= 0) score[(uint8_t)hit] = -0x4000;
        for (c = 0, m = hit >= 0 ? live & ~(1u << hit) : live; m; ++c, m >>= 1) {
            if (!(m & 1)) continue;
            if (!(voiced >> c & 1) && !(fm_layers[c] & started) && !(hit_bumped >> c & 1)) score[c] += LATE;
            else if (((voiced >> c & 1) && (fm_layers[c] & young)) || (c == top && (fm_layers[c] & started & ~newm)))
                score[c] -= FRESH;
        }
    }
    for (i = 0; i < FM_VOICES; ++i) {
        int8_t ch = voice_ch[i];
        if (VOICE_RESERVED(i)) reserved |= (uint8_t)(1u << i);
        assigned[i] = -1;
        if (ch >= 0 && score[(uint8_t)ch] != 0x7fff && !(reserved >> i & 1)) {
            assigned[i] = ch;
            held |= (uint16_t)(1u << ch);
        }
    }
    /* All audible channels already fit: selection cannot add or displace a
     * note. Still publish new key-ons, envelopes and changed loops below. */
    if (available == held) {
        goto publish_voices;
    }
    for (i = 0; i < FM_VOICES; ++i) {
        int8_t ch = voice_ch[i];
        if (ch >= 0 && score[(uint8_t)ch] != 0x7fff) score[(uint8_t)ch] -= STICKY;
    }
    /* Choose the set before assigning voices, from all nine channels: a voice per three
     * channels displaced louder notes for quieter ones when a driver spreads its notes over
     * the channels. A reserved voice is a sample's. */
    for (i = 0; i < FM_VOICES; ++i) {
        choice[i] = assigned[i] = -1;
        if (i < 3 && VOICE_RESERVED(i)) {
            reserved |= (uint8_t)(1u << i);
        }
    }
    for (i = 0; i < FM_VOICES; ++i) {
        if (choice[i] < 0 && !(reserved >> i & 1)) {
            choice[i] = choose_channel(score, 0, FM_SOURCES - 1);
        }
    }
    /* Keep a continuing selected note on its DMA voice, avoiding a restart
     * merely because it changed rank. */
    for (i = 0; i < FM_VOICES; ++i) {
        if (voice_ch[i] >= 0 && !(reserved >> i & 1)) {
            for (j = 0; j < FM_VOICES; ++j) {
                if (choice[j] == voice_ch[i]) {
                    assigned[i] = choice[j];
                    choice[j] = -1;
                    break;
                }
            }
        }
    }
    for (i = 0; i < FM_VOICES; ++i) {
        if (assigned[i] < 0 && !(reserved >> i & 1)) {
            for (j = 0; j < FM_VOICES; ++j) {
                if (choice[j] >= 0) {
                    assigned[i] = choice[j];
                    choice[j] = -1;
                    break;
                }
            }
        }
    }
publish_voices:
    {   /* the notes a hit displaced: bumped until keyed again or voiced */
        uint16_t was = 0, now = 0;
        for (i = 0; i < FM_VOICES; ++i) {
            if (voice_ch[i] >= 0 && voice_ch[i] < 9) was |= (uint16_t)(1u << voice_ch[i]);
            if (assigned[i] >= 0 && assigned[i] < 9) now |= (uint16_t)(1u << assigned[i]);
        }
        hit_bumped &= (uint16_t)~(newm | now);
        if (hit >= 0) hit_bumped |= (uint16_t)(was & ~now);
    }
    for (i = 0; i < FM_VOICES; ++i) {
        int8_t best = assigned[i], cur = voice_ch[i];
        voice[i].restart = best >= 0 && (best != cur || newkey[best]);
        voice[i].channel = best;
        voice[i].steps = 0;
        voice_ch[i] = best;
        if (best < 0) {
            voice[i].loop = 0;
            voice[i].volume = 0;
            continue;
        }
#if FM_RHYTHM
        if (best == FM_DRUMS) {
            drum_cmd(&voice[i], i, opl);
        } else
#endif
        {
            voice_cmd(&voice[i], i, opl, best, att[best], opatt[best]);
            if (steps_on) {
                step_env(opl, (uint8_t)best);
                voice_steps(&voice[i], i, opl, (uint8_t)best,
                            att[best], opatt[best][0] < opatt[best][1] ? opatt[best][0] : opatt[best][1]);
            }
        }
    }
#if FM_RHYTHM
    if (drum.hit) drum.mask = drum.fields = drum.hit = 0;   /* a strike no voice took */
#endif
}

/* Prerendered effects: a captured effect synthesised once, directly at
 * FM_EFFECT_RATE (the chip rate / 3) with continuous phase: the registers from
 * `opl`, then `w[0..n)` applied at their ticks (FX_TICK_NUM / FX_TICK_DEN
 * output samples each, the driver's FX_TICK_HZ); a key-on edge restarts both operators'
 * phase and attack, as the chip. Envelopes advance per tick (eg_advance); operators as
 * Nuked's OPL3_SlotGenerate, feedback per output sample. With FM_EFFECT_FIXES (port.h): envelopes advance to
 * the tick's middle (a whole tick ahead ran a fast release a tick early) and a slow one
 * steps at the chip's envelope-timer values; the modulator's feedback per chip sample
 * (three an output sample: a strong loop at a third of the rate turned a tone noisy);
 * tremolo and vibrato as the chip's per tick; each channel's output shifted right by
 * FX_SHIFT of the number written (an additive channel reaches 2 * 4084: up to four fit 16
 * bits unshifted, eight at 1, nine at 2). Channels written by the effect are mixed into
 * buf (16 bits: three channels fit), then scaled to
 * full 8 bits in place, *level the peak. A channel is silent below the 8-bit
 * floor of the scaled sample: ATT_SILENT under the peak so far (never above
 * the final one, 32 units per halving). Then the end (fm_paula.h): 20 ms
 * windows' mean |sample| (within 1 dB of RMS for these waveforms; summed in
 * the peak's pass) against the loudest's, FM_EFFECT_END_DB in 1 dB steps of
 * 1000/1122; the fade after the last window above it; trailing samples that
 * scale to 0 are cut. */
#define FX_TICK_NUM FM_EFFECT_TICK_NUM     /* output samples per tick, / FX_TICK_DEN */
#define FX_TICK_DEN FM_EFFECT_TICK_DEN
/* Chip samples per tick, FX_CHIP_NUM / FX_CHIP_DEN: three output samples' (the port may give
 * the fraction reduced, port.h FM_EFFECT_CHIP_NUM; an even numerator then takes the tick's
 * middle as tick * NUM + NUM / 2, the order of its port's objects). */
#ifdef FM_EFFECT_CHIP_NUM
#define FX_CHIP_NUM FM_EFFECT_CHIP_NUM
#define FX_CHIP_DEN FM_EFFECT_CHIP_DEN
#else
#define FX_CHIP_NUM (3u * FX_TICK_NUM)
#define FX_CHIP_DEN FX_TICK_DEN
#endif
#define FX_TICK_HZ FM_EFFECT_TICK_HZ       /* the driver's tick rate */
#define FX_TAIL_TICKS FM_EFFECT_TAIL_TICKS  /* release tail after the last write */
#define FX_SHIFT(channels) ((channels) <= 4 ? 0 : (channels) <= 8 ? 1 : 2)
#define FX_WINDOW (FM_EFFECT_RATE / 50)     /* the end's 20 ms windows */
#define FX_WINDOWS 512u            /* 10.2 s or more: past the capture's 8 s and the tail */
FM_ALIGNED static uint32_t fx_wins[FX_WINDOWS];

struct fx_channel {
    uint32_t pm, pc;
    int32_t prev1, prev2;
};

/* The effect synthesis' tables (built at its first call): per waveform the
 * log-sine with the sign at bit 13 (levels <= 0x1000), and the exponent of
 * level + attenuation (<= 0x1000 + 0x1ff << 3, below bit 13), negated in its
 * upper half: one lookup an operator. */
#define FX_SIGN 0x2000u
FM_ALIGNED static uint16_t fx_wave[4][1024];
FM_ALIGNED static int16_t fx_exp[2 * FX_SIGN];
static uint8_t fx_tables;

static void fx_build(void)
{
    uint16_t p, wf;
    for (wf = 0; wf < 4; ++wf) {
        for (p = 0; p < 1024; ++p) {
            uint16_t w = wave[wf][p];
            fx_wave[wf][p] = (uint16_t)((w & 0x8000 ? FX_SIGN : 0) | (w & 0x7fff));
        }
    }
    for (p = 0; p < FX_SIGN; ++p) {
        fx_exp[p] = (int16_t)linear_exp[p];
        fx_exp[FX_SIGN + p] = (int16_t)~linear_exp[p];
    }
    fx_tables = 1;
}

/* m samples of one channel added to mix (FM_EFFECT_FIXES: each shifted right by osh),
 * phases in 1/128 of the loop render's units (the index the high word); specialised per feedback
 * on and connection (and shift). */
static inline __attribute__((always_inline)) void fx_run(struct fx_channel *x, int16_t *mix, uint32_t m,
                                                         const uint16_t *wm, const uint16_t *wc,
                                                         const int16_t *em, const int16_t *ec, uint32_t im,
                                                         uint32_t ic, uint16_t sh, const int feedback,
#if !FM_EFFECT_FIXES
                                                         const int cnt)
#else
                                                         const int cnt, const int osh)
#endif
{
    uint32_t pm = x->pm, pc = x->pc;
    int32_t p1 = x->prev1, p2 = x->prev2;
    int16_t mv, cv;
    while (m--) {
        uint16_t i = (uint16_t)(pm >> 16);
        if (feedback) i = (uint16_t)(i + ((p1 + p2) >> sh));
        mv = em[wm[i & 0x3ff]];
        p2 = p1;
        p1 = mv;
        cv = ec[wc[(uint16_t)((pc >> 16) + (cnt ? 0 : mv)) & 0x3ff]];
#if !FM_EFFECT_FIXES
        *mix++ += (int16_t)(cnt ? cv + mv : cv);
#else
        *mix++ += (int16_t)((cnt ? cv + mv : cv) >> osh);
#endif
        pm += im;
#if FM_EFFECT_FIXES
        if (feedback) {             /* the loop at the chip's rate: its other two samples */
            int16_t f;
            f = em[wm[(uint16_t)((pm >> 16) + ((p1 + p2) >> sh)) & 0x3ff]];
            p2 = p1;
            p1 = f;
            pm += im;
            f = em[wm[(uint16_t)((pm >> 16) + ((p1 + p2) >> sh)) & 0x3ff]];
            p2 = p1;
            p1 = f;
            pm += im;
        }
#endif
        pc += ic;
    }
    x->pm = pm;
    x->pc = pc;
    x->prev1 = p1;
    x->prev2 = p2;
}

#ifdef FM_EFFECT_ASM
/* fm_effect_run.s (the Amiga build): the same loop, mode = feedback on * 2 + connection
 * (FM_EFFECT_FIXES: (shift * 2 + feedback on) * 2 + connection). */
void fx_run_asm(struct fx_channel *x, int16_t *mix, uint32_t m, const uint16_t *wm, const uint16_t *wc,
                const int16_t *em, const int16_t *ec, uint32_t im, uint32_t ic, uint32_t sh, uint32_t mode);
#if FM_EFFECT_FIXES
uint32_t fx_peak_asm(const int16_t *b, uint32_t n, uint32_t *peak);
#endif
#endif

static __attribute__((noinline)) void fx_channel_run(struct fx_channel *x, int16_t *mix, uint32_t m, uint8_t wfm,
                                                     uint8_t wfc, uint16_t am, uint16_t ac, uint32_t im,
#if !FM_EFFECT_FIXES
                                                     uint32_t ic, uint8_t fb, uint8_t cnt)
#else
                                                     uint32_t ic, uint8_t fb, uint8_t cnt, uint8_t osh)
#endif
{
    const uint16_t *wm = fx_wave[wfm], *wc = fx_wave[wfc];
    const int16_t *em = fx_exp + (am << 3), *ec = fx_exp + (ac << 3);
    uint16_t sh = (uint16_t)(9 - fb);
#if FM_EFFECT_FIXES
    im = fb ? im << 7 : (im * 3) << 7;  /* im a chip sample's: with feedback the loop's step */
#else
    im <<= 7;
#endif
    ic <<= 7;
#ifdef FM_EFFECT_ASM
#if !FM_EFFECT_FIXES
    fx_run_asm(x, mix, m, wm, wc, em, ec, im, ic, sh, (uint32_t)((fb != 0) * 2 + cnt));
#else
    fx_run_asm(x, mix, m, wm, wc, em, ec, im, ic, sh, (uint32_t)((osh * 2 + (fb != 0)) * 2 + cnt));
#endif
    return;
#endif
#if !FM_EFFECT_FIXES
    switch ((fb != 0) * 2 + cnt) {
    case 0: fx_run(x, mix, m, wm, wc, em, ec, im, ic, sh, 0, 0); break;
    case 1: fx_run(x, mix, m, wm, wc, em, ec, im, ic, sh, 0, 1); break;
    case 2: fx_run(x, mix, m, wm, wc, em, ec, im, ic, sh, 1, 0); break;
    default: fx_run(x, mix, m, wm, wc, em, ec, im, ic, sh, 1, 1); break;
#else
#define FX_CASE(k) case k: fx_run(x, mix, m, wm, wc, em, ec, im, ic, sh, k >> 1 & 1, k & 1, k >> 2); break;
    switch ((osh * 2 + (fb != 0)) * 2 + cnt) {
    FX_CASE(0) FX_CASE(1) FX_CASE(2) FX_CASE(3) FX_CASE(4) FX_CASE(5)
    FX_CASE(6) FX_CASE(7) FX_CASE(8) FX_CASE(9) FX_CASE(10) default: fx_run(x, mix, m, wm, wc, em, ec, im, ic, sh, 1, 1, 2); break;
#endif
    }
#if FM_EFFECT_FIXES
#undef FX_CASE
#endif
}

#if FM_EFFECT_FIXES
/* A slow envelope (rate below 12) steps where Nuked's does: at envelope-timer
 * values (one every other chip sample, from 0 at tick 0) whose low 13 bits
 * have eg_add - 1 trailing zeros, eg_add 12 - rate_hi, and 13 or 14 by the
 * low rate bits. A slow attack's first steps are 5-12 dB, so each lands at
 * its own sample (fm_effect renders up to it). Faster rates step every
 * envelope cycle and keep eg_advance's average. fx_slow: the operator's rate
 * now, 0 if not slow. */
static inline __attribute__((always_inline)) uint8_t fx_slow(const struct op *o, const uint8_t *opl, uint8_t off, uint8_t ks)
{
    uint8_t ad = opl[0x60 + off], sr = opl[0x80 + off];
    uint8_t reg = o->gen == ATTACK ? ad >> 4 : o->gen == DECAY ? ad & 15
                : o->gen == SUSTAIN && (opl[0x20 + off] & 0x20) ? 0 : sr & 15;
    uint8_t rate = (uint8_t)(reg * 4 + ks);
    return reg && rate < 48 && (o->rout >> 8 < 0x1f8 || o->gen == ATTACK) ? rate : 0;
}

/* The first envelope-timer value >= t where slow rate `rate` steps. */
static inline __attribute__((always_inline)) uint32_t fx_next(uint8_t rate, uint32_t t)
{
    uint8_t hi = rate >> 2, lo = rate & 3, n;
    uint32_t best = ~0u;
    for (n = (uint8_t)(12 - hi); n <= 14 - hi; ++n) {
        if (n > 13 || (n == 13 - hi && !(lo & 2)) || (n == 14 - hi && !(lo & 1))) continue;
        uint32_t half = 1u << (n - 1), at = t + ((half - t) & ((half << 1) - 1));
        if (at < best) best = at;
    }
    return best;
}

/* One slow step (Nuked's attack, decay, sustain and release increments). */
static void fx_step(struct op *o, const uint8_t *opl, uint8_t off)
{
    uint32_t r = o->rout >> 8, sr = opl[0x80 + off], sl = (sr >> 4 == 15 ? 31 : sr >> 4) << 4;
    if (o->gen == ATTACK) {
        r -= (r + 8) >> 3;          /* Nuked: rout += ~rout >> 3 */
        if (!r) o->gen = DECAY;
    } else if (o->gen == DECAY && r >= sl) {
        o->gen = SUSTAIN;
    } else if (r < 0x1f8) {
        ++r;
    } else {
        r = 0x1ff;
    }
    o->rout = r << 8;
    o->acc = 0;
}

static inline __attribute__((always_inline)) uint8_t fx_ks(const uint8_t *opl, uint8_t c, uint8_t off)
{
    uint8_t b0 = opl[0xb0 + c], ksv = (uint8_t)(((b0 >> 2) & 7) << 1 | ((opl[0xa0 + c] | (b0 & 3) << 8) >> 9 & 1));
    return (opl[0x20 + off] & 0x10) ? ksv : ksv >> 2;
}

/* The written channels' operators not slow, advanced dt/256 field; eks: each operator's key
 * scale (fx_ks), kept from the last writes. */
static void fx_eg(struct op *fop, const uint8_t *opl, uint16_t used, uint32_t dt, const uint8_t *eks)
{
    uint8_t c, k2;
    for (c = 0; c < 9; ++c) {
        if (!(used >> c & 1)) continue;
        for (k2 = 0; k2 < 2; ++k2) {
            uint8_t off = (uint8_t)(op_off[c] + 3 * k2), ks = eks[2 * c + k2];
#if FM_EFFECT_ATTACK_END
            struct op *o = &fop[2 * c + k2];
            if (!fx_slow(o, opl, off, ks)) {
                uint8_t was = o->gen;
                eg_advance(o, opl, off, ks, dt);
                /* An attack that ends here ends at once (rate_step's hi >= 12);
                 * a slow decay after it is the stepper's from 0, not eg_advance's
                 * fall-through as well (it decayed twice over the tick) */
                if (was == ATTACK && o->gen != ATTACK) {
                    struct op d = *o;
                    d.gen = DECAY;
                    d.rout = 0;
                    if (fx_slow(&d, opl, off, ks)) {
                        o->rout = 0;
                        o->gen = DECAY;
                        o->acc = 0;
                    }
                }
            }
#else
            if (!fx_slow(&fop[2 * c + k2], opl, off, ks)) {
                eg_advance(&fop[2 * c + k2], opl, off, ks, dt);
            }
#endif
        }
    }
}

#endif
uint32_t fm_effect(const uint8_t *opl0, const struct fm_write *w, uint32_t n, int16_t *buf, uint32_t max,
                   uint32_t *level)
{
    uint8_t opl[256];
    struct op fop[18];
    struct fx_channel ch[9];
#if !FM_EFFECT_FIXES
    uint16_t used = 0, c, silent = 0x1ff;
#else
    uint16_t used = 0, c, silent = 0x1ff, channels = 0;
    uint8_t osh, eks[18];
#endif
    uint32_t i = 0, tick, frac = 0, k = 0, len = 0, last = n ? w[n - 1].tick : 0, peak = 1, p = 1;
    /* per 20 ms window the sum of |sample| (the end's level), filled as the peak is found */
    uint32_t *wins = fx_wins, nw = 0, wsum = 0, wn = 0;
    /* the envelope's ticks in 1/256 field, 16.16 */
#if !FM_EFFECT_FIXES
    uint32_t dt = (uint32_t)((fm_ntsc ? 59.826 : FM_FIELD_HZ) * 65536.0 * 256.0 / FX_TICK_HZ), dacc = 0;
#else
    uint32_t dt = (uint32_t)((fm_ntsc ? 59.826 : FM_FIELD_HZ) * 65536.0 * 256.0 / FX_TICK_HZ), dacc = 0, carry = 0;
#endif
    int8_t *out = (int8_t *)buf;
    if (!fx_tables) {
        fx_build();
    }
    for (i = 0; i < n; ++i) {
        uint8_t r = w[i].reg;
        if (r >= 0xa0 && r <= 0xc8 && (r & 15) < 9) {
            used |= (uint16_t)(1u << (r & 15));
        }
    }
#if FM_EFFECT_FIXES
    for (c = 0; c < 9; ++c) channels = (uint16_t)(channels + (used >> c & 1));
    osh = (uint8_t)FX_SHIFT(channels);
#endif
    for (c = 0; c < 256; ++c) opl[c] = opl0[c];
    for (c = 0; c < 18; ++c) {
        fop[c].rout = 0x1ffu << 8;
        fop[c].acc = 0;
        fop[c].gen = RELEASE;
    }
    for (c = 0; c < 9; ++c) {
        ch[c].pm = ch[c].pc = 0;
        ch[c].prev1 = ch[c].prev2 = 0;
    }
    i = 0;
    for (tick = 0; tick <= last + FX_TAIL_TICKS && k < max; ++tick) {
        uint32_t m_n;
        int audible = 0;
#if FM_EFFECT_FIXES
#if FX_CHIP_NUM % 2 == 0 && defined(FM_EFFECT_CHIP_NUM)
        uint32_t s0 = tick * FX_CHIP_NUM / FX_CHIP_DEN, s1 = (tick * FX_CHIP_NUM + FX_CHIP_NUM / 2) / FX_CHIP_DEN,
                 sn = (tick + 1) * FX_CHIP_NUM / FX_CHIP_DEN;   /* chip samples */
#else
        uint32_t s0 = tick * FX_CHIP_NUM / FX_CHIP_DEN, s1 = (2 * tick + 1) * FX_CHIP_NUM / (2 * FX_CHIP_DEN),
                 sn = (tick + 1) * FX_CHIP_NUM / FX_CHIP_DEN;   /* chip samples */
#endif
        if (!tick) {
            for (c = 0; c < 9; ++c) {
                eks[2 * c] = fx_ks(opl, (uint8_t)c, op_off[c]);
                eks[2 * c + 1] = fx_ks(opl, (uint8_t)c, (uint8_t)(op_off[c] + 3));
            }
        }
        fx_eg(fop, opl, used, carry, eks);  /* the last tick's second half, before its writes */
#endif
        for (; i < n && w[i].tick == tick; ++i) {
            uint8_t r = w[i].reg, v = w[i].value;
            if (r >= 0xb0 && r <= 0xb8) {
                uint8_t cc = (uint8_t)(r - 0xb0);
                if ((v & 0x20) && !(opl[r] & 0x20)) {
                    fop[2 * cc].gen = fop[2 * cc + 1].gen = ATTACK;
                    fop[2 * cc].acc = fop[2 * cc + 1].acc = 0;
                    ch[cc].pm = ch[cc].pc = 0;
                } else if (!(v & 0x20) && (opl[r] & 0x20)) {
                    fop[2 * cc].gen = fop[2 * cc + 1].gen = RELEASE;
                }
            }
            opl[r] = v;
        }
        frac += FX_TICK_NUM;
        m_n = frac / FX_TICK_DEN;
        frac %= FX_TICK_DEN;
        if (m_n > max - k) m_n = max - k;
        dacc += dt;
#if !FM_EFFECT_FIXES
        uint32_t step = dacc >> 16;
#else
        for (c = 0; c < 9; ++c) {
            if (!(used >> c & 1)) continue;
            eks[2 * c] = fx_ks(opl, (uint8_t)c, op_off[c]);
            eks[2 * c + 1] = fx_ks(opl, (uint8_t)c, (uint8_t)(op_off[c] + 3));
        }
        /* the envelope at the tick's middle: half the tick now, the rest at the next */
        fx_eg(fop, opl, used, (dacc >> 16) >> 1, eks);
        carry = (dacc >> 16) - ((dacc >> 16) >> 1);
#endif
        dacc &= 0xffff;
        {                           /* cleared a longword at a time */
            int16_t *z = buf + k, *ze = z + m_n;
            if (((uintptr_t)z & 2) && z < ze) *z++ = 0;
            for (; z + 2 <= ze; z += 2) *(uint32_t *)z = 0;
            if (z < ze) *z = 0;
        }
#if FM_EFFECT_FIXES
        /* the chip's LFOs at the tick's middle, its timer from 0 at tick 0
         * (Nuked's: tremolo a 210-step triangle every 64 chip samples, depth
         * BD bit 7; vibrato 8 steps every 1024, depth BD bit 6) */
        uint32_t timer = s1, tp = (timer >> 6) % 210u;
        uint8_t trem = (uint8_t)((tp < 105 ? tp : 210 - tp) >> (opl[0xbd] & 0x80 ? 2 : 4));
        uint8_t vibpos = (uint8_t)((timer >> 10) & 7), vibshift = opl[0xbd] & 0x40 ? 0 : 1;
#endif
        for (c = 0; c < 9; ++c) {
            if (!(used >> c & 1)) continue;
            uint8_t b0 = opl[0xb0 + c], block = (b0 >> 2) & 7, mo = op_off[c], co = (uint8_t)(mo + 3);
            uint16_t fnum = (uint16_t)(opl[0xa0 + c] | (b0 & 3) << 8);
#if !FM_EFFECT_FIXES
            uint8_t ksv = (uint8_t)(block << 1 | ((fnum >> 9) & 1));
#endif
            uint8_t ws = (opl[1] & 0x20) != 0, c0 = opl[0xc0 + c], cnt = c0 & 1;
            uint8_t wfm = ws ? opl[0xe0 + mo] & 3 : 0, wfc = ws ? opl[0xe0 + co] & 3 : 0;
#if !FM_EFFECT_FIXES
            uint16_t am, ac;
            for (uint8_t k2 = 0; k2 < 2; ++k2) {
                uint8_t off = (uint8_t)(mo + 3 * k2);
                eg_advance(&fop[2 * c + k2], opl, off, (opl[0x20 + off] & 0x10) ? ksv : ksv >> 2, step);
#else
            uint8_t ksm = eks[2 * c], ksc = eks[2 * c + 1];
            int16_t range = (int16_t)((fnum >> 7) & 7);    /* vibrato: Nuked's f_num offset */
            if (!(vibpos & 3)) range = 0;
            else if (vibpos & 1) range >>= 1;
            range = (int16_t)(range >> vibshift);
            if (vibpos & 4) range = (int16_t)-range;
            uint32_t bm = (uint32_t)((fnum + (opl[0x20 + mo] & 0x40 ? range : 0)) << block) >> 1;
            uint32_t bc = (uint32_t)((fnum + (opl[0x20 + co] & 0x40 ? range : 0)) << block) >> 1;
            uint32_t im = bm * mt[opl[0x20 + mo] & 15] >> 1, ic = 3 * (bc * mt[opl[0x20 + co] & 15] >> 1);
            /* the tick in segments up to each slow step (output sample j is chip sample 3 (k + j)) */
            uint32_t t = s0 >> 1, te = sn >> 1, pos = 0;
            for (;;) {
                uint8_t rm = fx_slow(&fop[2 * c], opl, mo, ksm), rc = fx_slow(&fop[2 * c + 1], opl, co, ksc);
                uint32_t nm = rm ? fx_next(rm, t) : ~0u, nc = rc ? fx_next(rc, t) : ~0u, nx = nm < nc ? nm : nc;
                uint32_t upto = nx >= te ? m_n : (2 * nx + 2 > 3 * k ? (2 * nx + 2 - 3 * k) / 3 : 0);
                if (upto > m_n) upto = m_n;
                if (upto > pos) {
                    uint16_t am = (uint16_t)(op_att(&fop[2 * c], opl, mo, fnum, block) + (opl[0x20 + mo] & 0x80 ? trem : 0));
                    uint16_t ac = (uint16_t)(op_att(&fop[2 * c + 1], opl, co, fnum, block) + (opl[0x20 + co] & 0x80 ? trem : 0));
                    if (am > 0x1ff) am = 0x1ff;
                    if (ac > 0x1ff) ac = 0x1ff;
                    if (ac < silent || (cnt && am < silent)) {
                        audible = 1;
                        fx_channel_run(&ch[c], buf + k + pos, upto - pos, wfm, wfc, am, ac, im, ic, (c0 >> 1) & 7, cnt, osh);
                    }
                    pos = upto;
                }
                if (nx >= te) break;
                if (nm == nx) fx_step(&fop[2 * c], opl, mo);
                if (nc == nx) fx_step(&fop[2 * c + 1], opl, co);
                t = nx + 1;
#endif
            }
#if !FM_EFFECT_FIXES
            am = op_att(&fop[2 * c], opl, mo, fnum, block);
            ac = op_att(&fop[2 * c + 1], opl, co, fnum, block);
            if (am > 0x1ff) am = 0x1ff;
            if (ac > 0x1ff) ac = 0x1ff;
            if (ac >= silent && (!cnt || am >= silent)) continue;
            audible = 1;
            uint32_t base = (uint32_t)(fnum << block) >> 1;
            fx_channel_run(&ch[c], buf + k, m_n, wfm, wfc, am, ac,
                           3 * (base * mt[opl[0x20 + mo] & 15] >> 1), 3 * (base * mt[opl[0x20 + co] & 15] >> 1),
                           (c0 >> 1) & 7, cnt);
#endif
        }
        {                           /* the peak, and |sample| summed per window */
            const int16_t *b = buf + k;
            uint32_t left = m_n;
            while (left) {
                uint32_t run = nw < FX_WINDOWS ? FX_WINDOW - wn : left, j;
                if (run > left) run = left;
#if defined(FM_EFFECT_ASM) && FM_EFFECT_FIXES
                wsum += fx_peak_asm(b, run, &peak);
                b += run;
                (void)j;
#else
                for (j = run; j; --j) {
                    int16_t v = *b++;
                    uint16_t a = (uint16_t)(v < 0 ? -v : v);
                    if (a > peak) peak = a;
                    wsum += a;
                }
#endif
                left -= run;
                if (nw < FX_WINDOWS && (wn += run) == FX_WINDOW) {
                    wins[nw++] = wsum;
                    wsum = wn = 0;
                }
            }
        }
        k += m_n;
#if !FM_EFFECT_FIXES
        for (silent = ATT_SILENT, p = peak; p < FM_EFFECT_FULL && silent < 0x1ff; p <<= 1) silent += 32;
#else
        for (silent = ATT_SILENT, p = peak << osh; p < FM_EFFECT_FULL && silent < 0x1ff; p <<= 1) silent += 32;
#endif
        if (audible || tick <= last) {
            len = k;
        } else {
            break;
        }
    }
    {
        uint32_t top = 0, thr, cut = 0, d;
        if (wn && nw < FX_WINDOWS) wins[nw++] = wsum;
        for (d = 0; d < nw && d * FX_WINDOW < len; ++d) {
            if (wins[d] > top) top = wins[d];
        }
        for (thr = top, d = 0; d < FM_EFFECT_END_DB; ++d) thr = thr / 1122 * 1000 + (thr % 1122) * 1000 / 1122;
        for (d = 0; d < nw && d * FX_WINDOW < len; ++d) {
            if (wins[d] > thr) cut = (d + 1) * FX_WINDOW;
        }
#if !FM_EFFECT_FIXES || !FM_EFFECT_SHORT_FADE
        if (cut + FM_EFFECT_FADE < len) {
            len = cut + FM_EFFECT_FADE;
            for (k = cut; k < len; ++k) buf[k] = (int16_t)(buf[k] * (int32_t)(len - k) / FM_EFFECT_FADE);
#else
        if (cut < len) {            /* a render that fell silent sooner fades over what it has */
            uint32_t fade = len - cut < FM_EFFECT_FADE ? len - cut : FM_EFFECT_FADE;
            len = cut + fade;
            for (k = cut; k < len; ++k) buf[k] = (int16_t)(buf[k] * (int32_t)(len - k) / (int32_t)fade);
#endif
        }
        /* |sample| <= peak: the 8-bit result within +-127; a 16-bit scale (a peak of 255 or
         * more) multiplies word by word */
        int32_t scale = (int32_t)((127L << 16) / (int32_t)peak);
#if !FM_EFFECT_FIXES
#define FX_ROUND 0
#else
#define FX_ROUND 0x8000             /* rounded: a floor biased a quiet tail half a step */
#endif
        if (scale <= 0x7fff) {
            int16_t sw = (int16_t)scale;
            for (k = 0; k < len; ++k) out[k] = (int8_t)(((int32_t)buf[k] * sw + FX_ROUND) >> 16);
        } else {
            for (k = 0; k < len; ++k) out[k] = (int8_t)((buf[k] * scale + FX_ROUND) >> 16);
        }
#undef FX_ROUND
        while (len && !out[len - 1]) --len;
    }
#if !FM_EFFECT_FIXES
    *level = peak;
#else
    *level = peak << osh;
#endif
    return len;
}
