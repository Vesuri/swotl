/* Paula backend (paula_out.h). */
#include "paula_out.h"

#define NQ (PO_DELAY_MAX + 2)       /* windows queued: the delay's, the next vertical blank's, one spare */
#define DMAF_SETCLR 0x8000u
#define AUD_ALL 0x000fu

enum { E_NONE, E_CMD, E_RESTART };

#define PO_ENTRY_USED (sizeof(struct fm_voice) + 2 * sizeof(uint32_t) + 3)
struct entry {
    struct fm_voice v;
    uint32_t window;                /* the vertical blank it takes effect at */
    uint32_t start;                 /* a restart's time */
    uint8_t state, lent, timed;
    /* to 64 bytes (128 on a host whose voice is larger): q[][] indexed by shifts, not a 68k
     * multiply by 7 for 56 */
    uint8_t pad[(PO_ENTRY_USED <= 64 ? 64 : 128) - PO_ENTRY_USED];
};
typedef char po_entry_pow2[(sizeof(struct entry) & (sizeof(struct entry) - 1)) == 0 ? 1 : -1];

/* what a channel plays: its command, the time its steps run from, the registers as written */
struct play {
    struct fm_voice v;
    uint32_t origin;
    uint8_t k;
    const int8_t *loop;
    uint16_t bytes, period;
    uint8_t vol;
};

FM_ALIGNED static volatile struct po_channel *paula;
FM_ALIGNED static const int8_t *silence;
static uint8_t delay, running;
static uint16_t lines;
FM_ALIGNED static uint32_t vfield;
static uint8_t vslot;                   /* vfield % NQ: its window's slot in q[] (no 68k divide) */
FM_ALIGNED static uint32_t base;      /* vfield * lines: this field's time */
FM_ALIGNED static uint32_t lead;      /* (delay + 1) * lines: a field's commands' time ahead */
FM_ALIGNED static uint32_t last_line;
FM_ALIGNED static uint32_t last_made;
FM_ALIGNED static uint32_t ticks;
FM_ALIGNED static uint32_t next_due;    /* no entry or step is due before this time */
static uint8_t queued;                  /* a scan due whatever the time (the start) */
FM_ALIGNED static uint32_t ring_runs[PO_RING];
FM_ALIGNED static uint32_t ring_time[PO_RING];
FM_ALIGNED static uint32_t last_t;    /* the newest tick's time (ring_time's, while ticks) */
FM_ALIGNED static uint32_t gap;       /* the lines since the last tick, at this service (po_stats.max_gap) */
static uint8_t last_keyon[FM_SOURCES];
FM_ALIGNED static uint32_t lent_until[FM_VOICES];
FM_ALIGNED static uint8_t live[FM_VOICES];    /* a channel's queued windows (bit w: q[w][c] not E_NONE) */
FM_ALIGNED static uint8_t restarts[FM_VOICES]; /* those E_RESTART */
FM_ALIGNED static struct entry q[NQ][FM_VOICES];
FM_ALIGNED static struct play pl[FM_VOICES];
FM_ALIGNED struct po_stats po_stats;

void po_init(volatile struct po_channel *regs, const int8_t *zero, uint8_t d, uint8_t steps)
{
    paula = regs;
    silence = zero;
    delay = d < PO_DELAY_MAX ? d : PO_DELAY_MAX;
    lines = fm_ntsc ? PO_LINES_NTSC : PO_LINES_PAL;
    lead = (uint32_t)(delay + 1) * lines;
    fm_steps = steps ? 1 : 0;
    fm_keep = (uint8_t)(delay + 1);
    running = 0;
}

/* The time now: fields and the line, a line below the last one's half a field back read as the
 * next field while its vertical blank has not run yet; a line just below the last one is that
 * one's time (a po_step whose line was read before a tick preempted it). */
static uint32_t now_at(uint16_t line)
{
    uint32_t l = line;
    if (l + lines / 2 < last_line) {
        l += lines;
    } else if (l < last_line) {
        l = last_line;
    }
    last_line = l;
    return base + l;
}

/* A voice command: its steps only when they play (steps off: the 12 bytes before step[]) */
static inline __attribute__((always_inline)) void copy_voice(struct fm_voice *d, const struct fm_voice *s)
{
    if (fm_steps) {
        *d = *s;
    } else {
        d->loop = s->loop;
        d->bytes = s->bytes;
        d->period = s->period;
        d->volume = s->volume;
        d->restart = s->restart;
        d->channel = s->channel;
        d->steps = 0;
    }
}

static void show(uint8_t c, const int8_t *loop, uint16_t bytes)
{
    struct play *p = &pl[c];
    if (loop != p->loop || bytes != p->bytes) {
        paula[c].lc = loop;     /* latched at the running loop's end */
        paula[c].len = (uint16_t)(bytes / 2);
        p->loop = loop;
        p->bytes = bytes;
    }
}

static void volume(uint8_t c, uint8_t vol)
{
    if (vol != pl[c].vol) {
        paula[c].vol = vol;
        pl[c].vol = vol;
    }
}

void po_start(void)
{
    uint8_t c, w;
    vfield = base = last_line = last_made = ticks = 0;
    vslot = 0;
    for (c = 0; c < FM_VOICES; ++c) {
        paula[c].vol = 0;
        paula[c].lc = silence;
        paula[c].len = PO_SILENCE_BYTES / 2;
        paula[c].per = PO_PERIOD_FLOOR;
        pl[c].v.loop = 0;
        pl[c].v.steps = 0;
        pl[c].loop = silence;
        pl[c].bytes = PO_SILENCE_BYTES;
        pl[c].period = PO_PERIOD_FLOOR;
        pl[c].vol = 0;
        pl[c].k = 0;
        live[c] = 0;
        restarts[c] = 0;
        lent_until[c] = 0;
        for (w = 0; w < NQ; ++w) {
            q[w][c].state = E_NONE;
        }
    }
    for (c = 0; c < FM_SOURCES; ++c) {
        last_keyon[c] = 0;
    }
    queued = 1;
    plat_paula_dma((uint16_t)(DMAF_SETCLR | AUD_ALL));
    running = 1;
}

void po_stop(void)
{
    uint8_t c;
    running = 0;
    for (c = 0; c < FM_VOICES; ++c) {
        paula[c].vol = 0;
        pl[c].vol = 0;
    }
    plat_paula_dma(AUD_ALL);
}

/* The time of the tick a key-on stamped `runs` ran in: the newest kept one entered with fewer
 * deliveries. */
static int key_time(uint32_t runs, uint32_t *t)
{
    uint32_t k;
    for (k = 1; k < PO_RING && k <= ticks; ++k) {
        uint32_t i = (ticks - k) % PO_RING;
        if ((int32_t)(runs - ring_runs[i]) > 0) {
            *t = ring_time[i];
            return 1;
        }
    }
    return 0;
}

void po_field(const struct fm_voice *v, uint8_t lent, const uint8_t *keyon, const uint32_t *keyon_at)
{
    uint32_t w = vfield + 1 + delay, known = base + last_line;
    uint8_t c;
    if (po_stats.fields && vfield != last_made + 1) {
        ++po_stats.stale;       /* a field task missed its field, or two came in one */
    }
    last_made = vfield;
    for (c = 0; c < FM_VOICES; ++c) {
        struct entry *e = &q[w % NQ][c];
        if (lent >> c & 1) {
            struct entry *n = &q[(vfield + 1) % NQ][c];
            uint8_t k;
            /* the FM commands queued before it never play on the voice a sample's */
            for (k = 0; k < NQ; ++k) {
                if (!q[k][c].lent) {
                    q[k][c].state = E_NONE;
                    live[c] &= (uint8_t)~(1u << k);
                    restarts[c] &= (uint8_t)~(1u << k);
                }
            }
            if (delay) {
                e->state = E_NONE;
                live[c] &= (uint8_t)~(1u << (w % NQ));
                restarts[c] &= (uint8_t)~(1u << (w % NQ));
            }
            copy_voice(&n->v, &v[c]);
            n->window = vfield + 1;
            n->start = base + lines;
            n->lent = 1;
            n->timed = 0;
            n->state = v[c].restart && v[c].loop ? E_RESTART : E_CMD;
            live[c] |= (uint8_t)(1u << ((vfield + 1) % NQ));
            lent_until[c] = vfield + 1;
            if (n->state == E_RESTART) {
                restarts[c] |= (uint8_t)(1u << ((vfield + 1) % NQ));
                if ((int32_t)(n->start - next_due) < 0) {
                    next_due = n->start;
                }
            } else {
                restarts[c] &= (uint8_t)~(1u << ((vfield + 1) % NQ));
            }
            continue;
        }
        if ((int32_t)(vfield - lent_until[c]) < 0) {
            e->state = E_NONE;  /* a second field task in the field it was lent in */
            live[c] &= (uint8_t)~(1u << (w % NQ));
            restarts[c] &= (uint8_t)~(1u << (w % NQ));
            continue;
        }
        copy_voice(&e->v, &v[c]);
        e->window = w;
        e->start = base + lead;
        e->lent = 0;
        e->timed = 0;
        e->state = E_CMD;
        live[c] |= (uint8_t)(1u << (w % NQ));
        restarts[c] &= (uint8_t)~(1u << (w % NQ));
        if (v[c].restart && v[c].loop) {
            int8_t ch = v[c].channel;
            uint32_t t;
            e->state = E_RESTART;
            restarts[c] |= (uint8_t)(1u << (w % NQ));
            if (ch >= 0 && ch < FM_SOURCES && keyon[(uint8_t)ch] != last_keyon[(uint8_t)ch]) {
                if (key_time(keyon_at[(uint8_t)ch], &t)) {
                    e->start = t + lead + lines / 2;
                    e->timed = 1;
                    if ((int32_t)(e->start - known) <= 0) {
                        ++po_stats.late;
                        e->timed = 0;
                    }
                } else {
                    ++po_stats.untimed;
                }
            }
            if ((int32_t)(e->start - next_due) < 0) {
                next_due = e->start;    /* a restart's time: a command's vertical blank scans anyway */
            }
        }
    }
    for (c = 0; c < FM_SOURCES; ++c) {
        last_keyon[c] = keyon[c];
    }
}

/* At time t: each channel's newest due entry (a command whose vertical blank has come, a
 * restart whose time has; a command newer than a restart still waiting waits for it, and the
 * restart starts with the newest), its restarts in one DMA-off wait, then the steps due. */
/* the lowest set bit of a channel's windows (live[]), the order the windows are looked at */
typedef char po_nq_fits_first_window[NQ <= 5 ? 1 : -1];
typedef char po_four_voices[FM_VOICES == 4 ? 1 : -1];   /* po_vblank's live[] test */
FM_ALIGNED static const uint8_t first_window[32] = {
    0, 0, 1, 0, 2, 0, 1, 0, 3, 0, 1, 0, 2, 0, 1, 0, 4, 0, 1, 0, 2, 0, 1, 0, 3, 0, 1, 0, 2, 0, 1, 0
};

static __attribute__((noinline)) void scan(uint32_t t, uint32_t early)
{
    uint16_t restart = 0, outgoing = 0, n;
    uint8_t c, w, mm;
    uint32_t due;
    queued = 0;
    ++po_stats.scans;
    /* the next time anything is due, from the entries left queued and the steps: a restart at
     * its time (a tick's `early` reaches it sooner), a step at its quarter. A command is due at
     * its vertical blank, whose scan po_vblank runs whatever next_due says (a tick stamped past
     * the field's end before that vertical blank ran scanned for nothing) */
    due = t + 0x40000000u;
    for (c = 0; c < FM_VOICES; ++c) {
        struct entry *best = 0, *wait = 0;
        uint8_t again = 0, m = live[c], left = 0;
        if (!m) {
            continue;           /* nothing queued: no window looked at */
        }
        for (mm = (uint8_t)(m & restarts[c]); mm; mm &= (uint8_t)(mm - 1)) {
            struct entry *e = &q[first_window[mm]][c];
            if ((int32_t)(e->start - t) > (int32_t)early &&
                (!wait || (int32_t)(e->window - wait->window) < 0)) {
                wait = e;
            }
        }
        for (mm = m; mm; mm &= (uint8_t)(mm - 1)) {
            struct entry *e;
            w = first_window[mm];
            e = &q[w][c];
            if (wait && (int32_t)(e->window - wait->window) > 0) {
                left |= (uint8_t)(1u << w);
                continue;           /* newer than a restart still waiting: due with it, whose time counts */
            }
            if (e->state == E_RESTART ? (int32_t)(e->start - t) > (int32_t)early :
                                        (int32_t)(e->window - vfield) > 0) {
                if (e->state == E_RESTART && (int32_t)(e->start - due) < 0) {
                    due = e->start;     /* a command waits for its vertical blank's scan */
                }
                left |= (uint8_t)(1u << w);
                continue;
            }
            if (!best || (int32_t)(e->window - best->window) > 0) {
                if (best) {
                    again |= best->state == E_RESTART;
                    best->state = E_NONE;
                }
                best = e;
            } else {
                again |= e->state == E_RESTART;
                e->state = E_NONE;
            }
        }
        live[c] = left;         /* the due ones are taken or dropped below */
        restarts[c] &= left;
        if (!best) {
            continue;
        }
        copy_voice(&pl[c].v, &best->v);
        pl[c].k = 0;
        if (best->state == E_RESTART || again) {
            pl[c].origin = t;
            if (best->timed && best->state == E_RESTART) {
                int32_t late = (int32_t)(t - best->start);
                ++po_stats.timed;
                if (late > (int32_t)po_stats.lines_max) {
                    po_stats.lines_max = late;
                    po_stats.max_field = vfield;
                    po_stats.max_line = t - base;
                    po_stats.max_gap = gap;
                }
            }
            if (best->v.loop) {
                restart |= (uint16_t)(1u << c);
                if (pl[c].period > outgoing) {
                    outgoing = pl[c].period;
                }
            }
            volume(c, 0);
        } else {
            if (fm_steps) {
                pl[c].origin = best->window * lines;    /* the steps' time only */
            }
            if (!best->v.loop) {
                volume(c, 0);   /* silence: the loop plays on, unheard */
            } else {
                const struct fm_voice *v = &best->v;
                show(c, v->steps ? v->step[0].loop : v->loop, v->steps ? v->step[0].bytes : v->bytes);
                if (v->period != pl[c].period) {
                    paula[c].per = v->period;
                    pl[c].period = v->period;
                }
                volume(c, v->steps ? v->step[0].volume : v->volume);
            }
        }
        best->state = E_NONE;
    }
    if (restart) {
        plat_paula_dma(restart);
        n = (uint16_t)((2u * outgoing + 226) / 227 + 2);
        plat_paula_wait(n < PO_RESTART_LINES_MAX ? n : PO_RESTART_LINES_MAX);
        for (c = 0; c < FM_VOICES; ++c) {
            const struct fm_voice *v = &pl[c].v;
            if (!(restart >> c & 1)) {
                continue;
            }
            pl[c].loop = 0;     /* written below, whatever was latched */
            show(c, v->steps ? v->step[0].loop : v->loop, v->steps ? v->step[0].bytes : v->bytes);
            paula[c].per = v->period;
            pl[c].period = v->period;
            volume(c, v->steps ? v->step[0].volume : v->volume);
            ++po_stats.restarts;
        }
        plat_paula_dma((uint16_t)(DMAF_SETCLR | restart));
    }
    for (c = 0; fm_steps && c < FM_VOICES; ++c) {
        const struct fm_voice *v = &pl[c].v;
        uint32_t k;
        if (!v->steps || !v->loop) {
            continue;
        }
        k = (uint32_t)(t - pl[c].origin) * FM_STEPS / lines;
        if (k > FM_STEPS - 1) {
            k = FM_STEPS - 1;
        }
        if (k > pl[c].k) {
            pl[c].k = (uint8_t)k;
            show(c, v->step[k].loop, v->step[k].bytes);
            volume(c, v->step[k].volume);
            ++po_stats.steps;
        }
        if (pl[c].k < FM_STEPS - 1) {
            uint32_t at = pl[c].origin + ((uint32_t)(pl[c].k + 1) * lines + FM_STEPS - 1) / FM_STEPS;
            if ((int32_t)(at - due) < 0) {
                due = at;
            }
        }
    }
    next_due = due;
}

/* A vertical blank with no restart queued and steps off: each channel's command of this field
 * taken as scan takes it (its window is vfield's; the later windows', the delay's, are ahead),
 * a channel with anything else due left to scan */
static __attribute__((noinline)) void vblank_commands(void)
{
    uint8_t c, cur = (uint8_t)(1u << vslot), d, w;
    for (c = 0; c < FM_VOICES; ++c) {
        uint8_t m = live[c];
        if (m & cur) {
            if (q[vslot][c].window != vfield) {
                scan(base, 0);
                return;
            }
            m &= (uint8_t)~cur;
        }
        for (d = 1, w = vslot; m && d <= delay; ++d) {
            w = (uint8_t)(w + 1 < NQ ? w + 1 : 0);
            if (m >> w & 1) {
                if ((int32_t)(q[w][c].window - vfield) <= 0) {
                    scan(base, 0);
                    return;
                }
                m &= (uint8_t)~(1u << w);
            }
        }
        if (m) {
            scan(base, 0);      /* an older window as well: scan's order */
            return;
        }
    }
    queued = 0;
    ++po_stats.scans;
    for (c = 0; c < FM_VOICES; ++c) {
        struct entry *e;
        const struct fm_voice *v;
        if (!(live[c] & cur)) {
            continue;
        }
        e = &q[vslot][c];
        live[c] &= (uint8_t)~cur;
        copy_voice(&pl[c].v, &e->v);
        pl[c].k = 0;
        v = &pl[c].v;
        if (!v->loop) {
            volume(c, 0);   /* silence: the loop plays on, unheard */
        } else {
            show(c, v->loop, v->bytes);
            if (v->period != pl[c].period) {
                paula[c].per = v->period;
                pl[c].period = v->period;
            }
            volume(c, v->volume);
        }
        e->state = E_NONE;
    }
    next_due = base + 0x40000000u;
}

/* At time t, with a tick's `early`: nothing due a compare (most ticks, steps and vertical
 * blanks), before the scan's registers are saved */
static inline __attribute__((always_inline)) void service(uint32_t t, uint32_t early)
{
    if (queued || (int32_t)(t + early - next_due) >= 0) {
        scan(t, early);
    }
}

/* A restart due less than half a tick after this tick starts at it: the tick nearest its time,
 * so starts keep the timer's rhythm when the latency is not a whole number of ticks (a slow
 * timer's next interrupt can be most of a tick away). Half the last tick interval, at most a
 * quarter field. */
void po_tick(uint32_t irq0_runs, uint16_t line)
{
    uint32_t t = base + line, early = 0;
    if (ticks && t <= last_t) {
        /* two ticks never share a line of one field: this one is in the next field, before its
         * vertical blank (a timer slower than two ticks a field, or one at the field's rate) */
        t += lines;
        if (t <= last_t) {
            t = last_t + 1;
        }
    } else {
        t = now_at(line);
    }
    if (t - base > last_line) {
        last_line = t - base;
    }
    if (ticks) {
        early = gap = t - last_t;
        early = (early < lines / 2u ? early : lines / 2u) / 2u;
    }
    ring_runs[ticks % PO_RING] = irq0_runs;
    ring_time[ticks % PO_RING] = t;
    last_t = t;
    ++ticks;
    if (running) {
        service(t, early);
    }
}

void po_step(uint16_t line)
{
    uint32_t t = now_at(line);
    gap = t - last_t;
    if (running) {
        service(t, 0);
    }
}

void po_vblank(void)
{
    uint32_t i, ahead;
    ++vfield;
    vslot = (uint8_t)(vslot + 1 < NQ ? vslot + 1 : 0);
    base += lines;
    last_line = 0;
    /* a tick more than half a field into this field before its vertical blank is a field ahead
     * (its line read before a vertical blank that ran first, or a tick after it pushed): a field
     * back, else every tick after it is pushed too, each a scan. Only the newest can be: from
     * the last tick back while they are */
    ahead = base + lines / 2;
    if (ticks && (int32_t)(last_t - ahead) > 0) {
        for (i = ticks; i && ticks - i < PO_RING && (int32_t)(ring_time[(i - 1) % PO_RING] - ahead) > 0; --i) {
            ring_time[(i - 1) % PO_RING] -= lines;
        }
        last_t = ring_time[(ticks - 1) % PO_RING];
    }
    if (running) {
        ++po_stats.fields;
        gap = base - last_t;
        if (!(live[0] | live[1] | live[2] | live[3])) {
            service(base, 0);
        } else if (!fm_steps && !(restarts[0] | restarts[1] | restarts[2] | restarts[3])) {
            vblank_commands();  /* the commands of this vertical blank: not in next_due */
        } else {
            scan(base, 0);
        }
    }
}
