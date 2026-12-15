# Sound (D10)

Music stays enabled through the FM re-hoster in both effect modes.

## Facts (2026-10-21)

- Audio is AdLib OPL2 FM only (SPAZ + `ADLIB.SFX`); no sampled sound. SPAZ
  runs translated; its OPL writes reach `rt_opl` (`src/runtime/ports.c`),
  read by the FM re-hoster.
- SPAZ API (far C calls, SPAZ file offsets): init `+0246`, shutdown `+02EE`,
  play(id·4) `+03D5` (id ≥ 100: delayed by game `[CFA8]`/4 effect ticks;
  record byte 6 = 80h: music), stop(id) `+05AF`, stop all `+0666`, engine
  query `+06F9`, engine stop `+06D8`, engine pitch(val, base, div) `+0713`,
  detect `+12D4`. Game side: FLIGHT wrapper `+38EC..+3F9F` (same source as
  TFH `bob:2ec0..324c`); engine query + pitch once per flight frame.
- Effects: 39 ids, all starting through SPAZ `+048C` (play and the gun
  delay tick), slot 0 (OPL ch 0–2) for engines, slots 1–2 (ch 3–5, 6–8) by
  priority. 0 single piston, 1 multi-engine, 2 wind (gliding), 3 jet, 4
  rocket (engines by aircraft class, pitch(val, base, div): F = (49000 −
  val)/div + base, val = 51840 − 64·mph); 7–18 guns, 4 kinds × own /
  other near / other far (FLIGHT `sfx_var`: near below 8000h, far below
  20000h, octagonal distance), only guns delayed (id + 100); 19 rockets
  fired, 20 bomb whistle, 21/26 flak near/far, 23 plane blows up, 24
  explosion, 25 ground impact, 28/29 player hit, 30/31 splash near/far,
  32 gear, 34 touchdown, 37 click, 38 weapon arming; 5, 6, 22, 27, 33, 36
  never played; 35's slot holds the anthem. 1–3 OPL channels per effect,
  plain 2-op FM, feedback 7 in 35 of 101 patches, no rhythm mode.
- FM levels of every id: `tools/sfx_levels.py` (the original SPAZ under
  Unicorn x86 from the c6 snapshot, Nuked render) → `tmp/sound/sfx-levels.csv`;
  e.g. light MG own/near/far −24.7/−33.6/−39.9 dB.
- Music: anthems on the title and the side choice only; it stops all
  effects and effects are ignored while it plays.
- The SPAZ timer (`+07CC`, 236.7 Hz) also advances game clocks: SPAZ keeps
  running with sound off. Alt-S all sound, Alt-E engine, Alt-P pause.
- Their Finest Hour (Amiga): 13 sampled sounds in `data/sfx.rsc` (≈ 107 KB),
  20 game ids, 4-channel priority driver on the vertical blank. `sfx.rsc`:
  long 0 = directory offset D; at D+4 a word count, then (word id, long
  offset); each resource a word length, 2 unused bytes, the payload.
  Descriptors 1001–1013 (33 bytes): +12 loop offset (0 one-shot, the loop
  runs to the sample end), +18 period, +20 priority, +22/+25 attack/decay
  rate, step, level, +28 sustain (60 Hz fields, FFFFh forever; PAL ×5/6, NTSC as is),
  +30 release. Samples 2001–2013: signed 8-bit PCM. Envelope once a field:
  acc += rate, over 255 one step. Engine period 800 → 320 with airspeed.
- Effects and music use 2-op FM only (no additive C0 write in the four
  sound references), waveforms 0-3, feedback 7 in most noise patches, BD 0
  (shallow vibrato and tremolo); SPAZ ramps carrier TL itself on its 236.7 Hz tick
  (fast decays) and slides F-numbers (engines, sweeps).
- FM re-hoster and Paula backend: AmigaXDev's shared DOS audio, vendored at `src/audio/`
  (`VENDOR`; `make gen-check` runs `amigaxdev.dosaudio verify .`, so never edit it here;
  fixes go into AmigaXDev, then `dosaudio sync`). SWOTL's options: `src/platform/amiga/
  port_config.h` and `port_entry.i` (SPAZ's tick 5041/72 samples, effect fixes:
  `FM_EFFECT_VERSION` 3, `FM_RESERVE_SLOTS` 1 for the TFH slots, `FM_EFFECT_ATTACK_END` 1,
  `FM_EFFECT_SHORT_FADE` 0: 1 cut effect 38 while Nuked still sounds, `t-fm-effect` tail -34.2 dB). `fm_paula.c` (contract:
  AmigaXDev `share/dos-runtime/PORT.md` "Audio"): unison groups as one voice, voices from all
  nine channels, chip-rate feedback; its unit tests (render, phase, envelope, allocation,
  cache, quality) are AmigaXDev's `scripts/test_fm_oracles.py` (user 2026-12-11). SPAZ never
  enters rhythm mode (no BDh bit 5 in the four references): no drum kit.
- Check `make t-fm` (AmigaXDev `tools/fm-check`: each voice against all the channels it plays
  vs Nuked; level within 3 dB on >= 95% of fields, pitch within 10 cents on >= 99%): c6
  96.7%, c12 95.2%, c13 96.8%, pitch 100%. Title, not gated: 88.1% (93.8% with the old
  copy): chip-rate feedback averages a feedback-7 noise patch's energy above Paula's band,
  4-5 dB lower broadband RMS (AmigaXDev e432295, approved by ear).
- Paula backend: `src/audio/paula_out.c` driven by `src/platform/amiga/Audio.cpp`:
  `po_field` from the field task (`plat_service`, after `fm_field` and `tfh_field`; the TFH
  and prerendered-effect slots as lent voices, at the next vertical blank), `po_vblank` at the
  vertical blank, `po_tick` at each CIA tick's entry before its IRQ0 delivery (amiga_platform.c
  `cia_tick`), the tick held off around the other two. Every command plays `PO_DELAY` + 1
  fields after its field, a key-on from its tick + delay + 1.5 fields, so starts, envelopes
  and key-offs keep one latency (SPAZ's 236.7 Hz beat off the 50 Hz field). Delay 1: title
  music on the 68020 A1200 model, 297-299 of 300 key-on restarts on time (delay 0: 276).
  Steps 0: the smoother attacks are not worth their flight cost (user 2026-12-11). In I/O
  windows the same calls from Exec's VERTB chain and a software interrupt. Voices 0, 3 left,
  1, 2 right. Alt-S, Alt-E and pause are SPAZ's own key-offs. Cost (`tools/ab_runs.py
  flight`, 68020, frames 10-60): 255.6 ms a frame with the old copy, 265.2 with the shared
  audio at 66dbcf8 (+3.8%; 22053db 264.8; voice selection of b01b558, user-accepted 2026-12-15; 51bce7a 264.4; 01dcf2b and 2e92835 261.6, b01b558 266.4-266.8; bf41cd6 262.0, 2615173 262.4, b3ab791 263.6-264.0, 55d5c0f 264.0, 5b2afe8 265.2, 090fb2b and 0cd405e 266.8, 2ce8ff8 and f0ccbae 268.0, b7e3412 267.6; steps 1 at 0b67007: +14.8%). `t-audio` checks Audio.cpp on the
  linked paula_out.c (lent voice, snapshot, effects and their cache; 13 plants).
- Key-on edges: `rt_opl_keyon` (`FM_KEYS` 15, channels 0-8 used) and their IRQ0 delivery `rt_opl_keyon_at` (`FM_SOURCES` 10) (`rt_out8`). Oracle in every host run
  (`check_opl`): AdLib writes per port and value = the reference's
  `ports.csv`; `rt_opl`, `rt_opl_keyon` = a recount of the host's writes;
  sabotage `keyon`.

- TFH mode: argument `TFH` loads `sfx.rsc` from the game directory; missing,
  invalid or unallocatable samples log a fallback to FM. Sample ownership
  masks all three OPL channels of a slot, including the fourth FM voice;
  song starts clear ownership. `make t-tfh` checks routing, segments,
  envelopes, restarts, engine pitch and all 512 FM masks; sabotage covers
  masking, routing, restarts and volume. Music-hook flags/registers and
  sound-log ticks have separate tests and a reset sabotage. `t-audio` checks
  the production backend's sample merge, zero-volume attack/repeat commands
  and Chip release; its sabotage restores the dropped silent restart.
- TFH A1200/68020, 8 MiB Fast soak (2026-10-15): 1,500 fields, 199 audio
  restarts, 86 FM renders; 107,298 sample Chip bytes, 1,722,072 free Chip
  (largest block 1,721,968). `amiga/milestone.gdb.in` reports free Chip.

References: `make sound-reference` ([pc-reference-loop.md](pc-reference-loop.md)):
`opl.csv`, `probe.csv`, Nuked OPL WAVs in `tmp/sound/`; `make sound-fm`: the
re-hoster's Paula WAVs beside them (`NAME-paula.wav`). `make sound-tfh` runs
c6/c12/c13 with `--sound-log` and renders `tmp/sound/NAME-tfh.wav` using
`TFH_RSC` (default `tmp/tfh/TheirFinestHour&Missions/data/sfx.rsc`). The log
records posted IRQ0 counts: `tick,o,reg,value`, `tick,s,slot,id`,
`tick,m,0,0`.

## Decisions

- Music: enabled by default through the FM re-hoster (user 2026-10-15).
  `rt_music_skip` stays 0; `MUSIC` also selects music enabled.
- Quality budget: the user accepts the longer-loop audio at about +3.5 CPU
  percentage points in the sampled window and +48 KB Chip (2026-10-15).
- R34 quality tradeoff (user 2026-10-21): accepted canonical phase and
  0.75 dB steps, +0.0453% opening-bench median and +24 KiB ordinary RAM;
  no additional Chip.
- Effects, two modes behind one toggle, one Paula backend:
  - **FM**: OPL register re-hoster (default; user's SWOTL files only).
  - **TFH** (hybrid, user 2026-10-15): TFH samples where SWOTL's effect has
    a counterpart, FM for the rest (jet 3, rocket 4, rockets fired 19,
    unplayed 5, 6, 22, 27, 33, 36). One observe-only HLE hook at SPAZ's
    effect start (+0516: slot, id; the guest code always runs) routes each
    slot's Paula voice to the sample or the re-hoster; engine period from
    the slot's F-number. Near/far volumes from the variants' FM levels.
    The user's TFH `sfx.rsc`, copied by the installer, parsed at startup;
    never committed. Replaces the 2026-10-14 plan to replace SPAZ's entries.
- Rejected: real-time software OPL (15–35% CPU). Whole-effect pre-renders,
  first rejected for Chip, are now the plan below (user 2026-10-29).

## Prerendered effects (plan, user 2026-10-29)

Why: the live re-hoster renders a 4 KB loop per 0.75 dB modulator step; id 13
(own heavy gun) renders 192,512 bytes per 0.88 s shot (id 7: 768), about
19 M cycles: ~40% of a 50 MHz 68030, more than a 68020 (`tmp/fmcost`,
fm_check with a byte counter). Every play of an effect id is the same SPAZ
script, so each is rendered once at startup and played as a sample.

Decisions (user 2026-10-29): render at startup from the user's own files,
silently, before the title; every non-engine effect (ids 5–38; engines 0–4
and music stay live FM); in TFH mode only the ids TFH lacks; SPAZ's own
code runs out of the game's flow for it (approved); 0.91 waits for it.

- **R1 capture** (done: `src/runtime/sfx.c`, `t-sfx-capture`; SPAZ steps
  effects on every second tick, countdown `[176]`, 3 at init; 27 ids, 7,901
  writes).
  Observe-only HLE row at SPAZ init's return (`+02ED`,
  `retf`): the runtime holds the tick (game time pauses), saves the state
  SPAZ, its timer and the BIOS chain touch (SPAZ data, game counters, BDA,
  OPL shadow, PIC/PIT), then per id: stop all (`+0666`), play(id·4)
  (`+03D5`), SPAZ's INT 08h handler (`+07CC`) per tick through a guest far
  call/interrupt with a sentinel return (as `deliver_guest`), OPL writes to
  a capture buffer, not `rt_opl`; until SPAZ ends it (count DS:6564+id back
  to 0) or 8 s. Then restore. Oracle:
  the capture equals `tools/sfx_levels.py` (original SPAZ under Unicorn)
  write for write and tick for tick; host milestones still match the
  reference with the prerender on (restore complete).
- **R2 render** (done: `fm_effect` in `fm_paula.c`, now `src/audio/`, `t-fm-effect`; 27 ids,
  28.1 s, 464,974 bytes at 16,572 Hz with the end below). Per id, the captured stream through
  the re-hoster's operator model, updated per tick, synthesised directly at
  the output rate in one pass (phase continuous; a same-tick key-off/on
  retriggers, as on the bus; one signed table lookup an operator), the
  effect's channels mixed in 16 bits, then one signed 8-bit sample
  normalised to its peak; `*level` the peak in OPL units (a full-scale voice
  is one channel at 0 dB, 4095). A channel is silent 42 dB under the peak so
  far (the scaled sample's 8-bit floor). The end: SPAZ fades many effects
  slowly before its key-off (cannon 13: 1.43 s; TFH's cannon 0.54 s), so an
  effect ends `FM_EFFECT_FADE` (0.2 s) after its last 20 ms window within
  `FM_EFFECT_END_DB` (30) of its loudest, faded out linearly (fm_paula.h,
  tunable; bump `FM_EFFECT_VERSION`); 36.2 s uncut. Trailing zeros are cut. Oracle
  `tools/fm_effect_check.cpp` vs Nuked sampled every third chip sample (the
  same waveform): AC level per 20 ms within 3 dB on >= 90% and 6 dB on all,
  pitch within 10 cents where the reference is tonal (ids 20, 32, 38;
  feedback noise and sub-audio rumble have none); the fade not compared.
  The end: the reference (to the last write and its release) has no window
  within 27 dB of its loudest after ours ends; where it still sounds within
  40 dB there, ours ends faded (last window 36 dB under; 7 ids). Plants:
  pitch, level, end (cut at half), fade (undone). `t-sab-sfx-capture`'s
  plants write their own captures (tmp/sfx-capture.csv stays the real one).
  Known: direct synthesis aliases partials above 8.3 kHz (mult 15
  modulators, feedback 7): ids 19, 30, 31 are up to 5 dB louder than the
  chip output band-limited by a 3-sample average.
- **R3 play** (done: `tfh_paula.c`, `Audio.cpp`, `t-sfx-play`, `t-audio`).
  Production (`rt_sfx_prerender_on`, not the sync image) renders the ids
  `tfh_effect_wanted` names (without TFH the 27, with TFH id 19) into one
  Chip block each at SPAZ init. A slot whose id has a sample (TFH's first)
  plays it once on the slot's voice, slot channels muted, period 214 PAL /
  216 NTSC, volume from the peak (64 at most: twelve ids peak above one
  channel, up to +9.4 dB, id 13; the live re-hoster gives a slot one
  voice); a new start restarts. Samples over one Paula loop (id 20, 72 KB)
  play in equal chunks, each latched a field after the one before starts.
  First start (no `sfx.cache`), 68020 A1200 model (`amiga_audio_effect_fields`): 1,137 fields
  with the shared audio at 2e92835 (old copy 655; 01dcf2b 1,361): chip-rate feedback and
  exact envelope steps (`FM_EFFECT_FIXES`); accepted by the user 2026-12-12, the WHDLoad run
  test's default `--ticks` 6000 since (EGA overran 3000).
- **R4 Amiga** (done: `fm_effect_run.s`, `t-fm-effect-asm`; the cache in
  `Audio.cpp`, `t-audio`, `test-whdload`). Each capture ends when SPAZ ends
  the effect (R1). The render's channel loop is hand-written 68020
  (`FM_EFFECT_ASM`, four variants: feedback x connection); oracle: fm_effect
  with it on the Unicorn 68020 core equals the C build on the 27 captured
  ids and one synthetic effect per variant, byte for byte. Plants: index
  mask, feedback, modulator history. The samples go to `sfx.cache` (game
  drawer), keyed on `FM_EFFECT_VERSION`, PAL/NTSC, the start registers and
  each wanted id's writes; written in one `Write` (under WHDLoad each write
  is a save and a write delay), refused whole if anything differs or is cut,
  then rendered and rewritten. Measured (`SWOTL_EFFECTS`, m2-choose-side;
  the end of R2 included), A1200 model 68020: capture 140 fields, render 654
  and cache write 7 at the first start (16 s), from the cache 6 (3 s with the
  capture); 68030: capture 40, render 285, write 1 (6.5 s), cached 4 (0.9 s);
  464,994 Chip bytes, file 465,226 (TFH: id 19 alone, 39,368). The end saves
  Chip, not render time: the effect is synthesised whole before its cut.
