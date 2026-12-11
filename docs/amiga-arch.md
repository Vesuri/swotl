# Amiga platform architecture

How the target side of this port is structured. Each rule is derived from what shipped
in Slicks (SL), Vette (VT) and Revs (RV); the numbered lessons cited as `L<n>` are in
[amiga-lessons.md](amiga-lessons.md). Translation design: [translation-lessons.md](translation-lessons.md);
build: [toolchain.md](toolchain.md); emulator harness: [headless-fsuae.md](headless-fsuae.md);
slave: [whdload.md](whdload.md).

## Target contract

| Item | Value |
| --- | --- |
| Machine | PAL or NTSC A1200, 68020, AGA (`GFXF_AA_LISA` after `SetPatch`, L8) for VGA; OCS/ECS with a 68020 or better for the EGA version ([ecs-plan.md](ecs-plan.md)) |
| Memory | Chip for DMA data: 768 KiB under WHDLoad (1 MB machines); on 512 KB Chip the FM effects do not fit and TFH samples or silence replace them (ecs-plan D6, slave `SWotL512K`); Fast RAM required (D15, [translator-design.md](translator-design.md); EGA adds its model's 256 KiB of planes); default 4 KiB Shell stack, L52 |
| Launch | Shell, Workbench (L84: the icon's tool types and drawer; the installed `SWotL.info` is a project icon, default tool `data/SWotL`: the drawer is the tool file's, the tool types the project icon's) and a WHDLoad slave (kickemu, INITAGA, no `ReqAGA`; Custom1–3 = `TFH`, `ANALOGJOYSTICK`, `OCS`; [whdload.md](whdload.md)), the same executable; the release image takes the player options only |
| Display | 320×200, 8 non-interleaved planes, 256 colours from the 18-bit VGA palette, L31 |
| Timebase | vblank (50 Hz PAL, 60 Hz NTSC: graphics' `DisplayFlags`, `amiga_ntsc`) for display, input and audio; PIT channel 0 on a CIA-B timer (D8) |

## Layers

| Layer | Contents | Rule |
| --- | --- | --- |
| Framework | `src/platform/amiga/framework/`: `AmigaHardware`, `Bitmap`, `CopperList`, `Palette24Bit` (+ `Palette`, `Sprite`, `Util` headers) from SL's DanceDiverse3 set | C++ bodies only; every local change recorded in `framework/README.md` (L90, L95) |
| Platform | takeover, VBI, display views, C2P, Paula, keyboard/mouse, PIT timer, I/O windows, allocation | single owner per hardware register group; no game logic |
| Runtime | `src/runtime/`: the reference machine as the guest sees it (DOS, BIOS/EMS, INT 33h, IVT; PIC/PIT/AdLib/joystick ports in `ports.c`; the EGA version's planes and registers in `ega.c`, [ecs-plan.md](ecs-plan.md)); RTSVGA, RTSEGA and SPAZ run translated | behind `platform.h`, one implementation for host and A1200; any other port stops ([architecture.md](architecture.md)) |
| Translated game | generated 68020 code | calls the runtime through explicit register contracts ([translator-design.md](translator-design.md)) |

Not used: the framework's `Production`/`Part`/`Script` timeline and module player
(RV, VT `framework/UPSTREAM.md`). `SWotL` follows `ProductionRunner`'s takeover through
`AmigaHardware` but owns Exec's VERTB vector, not the level-3 autovector (L10, L13). The
template (dA JoRMaS `Template/C++`) has no AGA 256-colour palette; the vendored
DanceDiverse3 set (`Palette24Bit`, `setPalette24Bit`) is kept for it.

## Lifecycle

1. **Entry.** `start.c`'s `_start` replaces the shared one (L86; the link holds it at the
   hunk start): without `pr_CLI` it takes the WBStartup message before the constructors
   (L84). Open dos/graphics outside `Forbid`; AGA (L8) selects VGA, OCS/ECS or the `OCS`
   switch the EGA version (ecs-plan D3), decided before the display is built; parse the arguments with
   `ReadArgs` (`TFH/S,ANALOGJOYSTICK/S,OCS/S,MUSIC/S,BENCH/S,KEYS/K` from `Input()`'s buffer,
   where the Shell and the slave's `RunCommand` put the line; `?` prompts; a bad line:
   `PrintFault`, 20), or from Workbench `CurrentDir` to the icon's drawer and read its
   tool types (same keywords; `KEYS` copied). The release image (`SWOTL_RELEASE`,
   [release.md](release.md)) takes `TFH`, `ANALOGJOYSTICK` and `OCS` only.
2. **Reserve.** Every game-owned block, all-or-nothing, largest first; Chip only for DMA
   data (L53, L54); only find-first's name list and records are allocated later, inside
   their I/O window (`plat_alloc`): one directory pass (`plat_dir_names`), then one
   `Lock`/`Examine` per matching name (`plat_file_info`). Failure frees everything before
   takeover; `main` returns 20 (0 after a run), which `_start` returns (L86).
3. **Load.** The optional TFH `sfx.rsc` (argument `TFH`) before takeover (L82); the
   guest's own files later, through I/O windows.
4. **Build.** Bitmaps, copper lists and palettes completely, then publish them to the ISR
   (L15).
5. **Take over** in SL's order (L2, L3), VERTB vector (L10), keyboard SP off in CIA-A's
   ICR mask (L72, irq-plan I7), `Forbid` (L6).
6. **Run.** The translated program runs on its own stack (`amiga_guest_run`); SPAZ's
   tick runs in the CIA-B interrupt, keys reach the guest at its services (D8); the field
   task presents (D9). Disk access only
   inside I/O windows (L7). SWOTL: every DOS call of `amiga_platform.c` is one window
   (`SWotL::beginIO`/`endIO`): Exec's VERTB and SOFTINT vectors, saved INTENA and DISK|BLITTER DMA
   back, `Permit`; the copper display stays, a VERTB server reads the keyboard and runs
   `Audio::verticalBlank`, then causes a software interrupt for `Audio::service` (sound
   plays on through a window, no mute; `endIO` unqueues one not yet dispatched); fields the
   OS serves are added from `GfxBase->VBCounter`. Reads and seeks go through a 32 KiB
   read-ahead per handle (`file_buffer.c`, from X-Wing): the guest reads 512 bytes at a time
   and `dos.c` passes larger reads on in 4 KiB (MEASURED to m3-demo-flight, host model:
   650 of 878 reads are 512 bytes; replayed through the read-ahead, 892 read and seek
   windows become 90, 135 without the end-of-file mark, 146 at 8 KiB; method in the commit
   message). A read or seek inside the buffered span has no window, nor a read at the end
   a short raw Read marked; seeks outside the span, writes, creations, deletions and
   truncations drop the buffers, so DOS's results stay those of the unbuffered calls.
   Buffers come from the top of memory (`MEMF_REVERSE`) and `plat_sfx_captured` frees them
   before the effects' large allocations: with EGA under WHDLoad (Fast low water 9,160
   bytes), bottom-up buffers fragmented Fast and the effect cache's 465,226-byte image
   found no block (`test-whdload`, Custom3). Checks: `make t-file-buffer`, 18 plants in
   `t-sab-file-buffer`.
7. **Return** in SL/VT's order (L4), then pending saves, frees, `releaseBlitterQueue`
   (L50), the previous current directory and library closes; after the finalizers `_start` replies
   the WBStartup message under `Forbid` (L84). A readable-state restore check runs in
   the harness (L5).

## Interrupts

| Source | Owner | Content |
| --- | --- | --- |
| Level 3 VERTB | taken-over Exec vector | clear INTREQ (L11) → display publication (L17, L25–27) → field counter → keyboard byte if `ciaa.resource` flags SP ([irq-plan](irq-plan.md) I7) → mouse and typematic repeat (L77, L79–80) → Paula staging (L62–63) → request SOFTINT |
| Level 1 SOFTINT | taken-over Exec vector | field task ([irq-plan](irq-plan.md) I5): clear INTREQ → key script, `fm_field` on an OPL snapshot taken under `Disable` → the due present (D9) unless a driver call or the main thread's present or video BIOS call runs (`video.c` busy) |
| Level 2 PORTS | Exec chain | `ciaa.resource` for the OS's CIA-A sources (L13); keyboard SP disabled (I7) |
| Level 6 EXTER | Exec chain | PIT via a `ciab.resource` timer (`amiga_platform.c`): SPAZ's handler at once through `rt_irq_interrupt` when `rt_irq0_ready` ([irq-plan](irq-plan.md) I6), EXTER acknowledged and the mask lowered to 2 so the vertical blank preempts it; else posts vector 08h (always under `BENCH`) |
| Level 3 BLIT | masked | unless the framework blitter queue is adopted (L14) |
| Others | Exec | untouched; restored masks on exit |

The original's keyboard (INT 09h) handler does not run in Amiga interrupt context
(L18). SPAZ's timer handler runs in the CIA-B interrupt (RC1, L18 exception, irq-plan I6);
the keyboard is read at the vertical blank (RC4, irq-plan I7). A tick the
interrupt cannot run goes to `rt_irq_ring` and is taken by the next CIA tick
(`rt_irq0_take`) or at the guest's next IF 0→1; keyboard events go to `rt_key_ring`,
drained at service entry with guest IF set (`rt_keyboard_drain`). Generated code has no
poll checks ([translator-design.md](translator-design.md) D8). Shared rings are guarded
by `Disable`/`Enable` (L20).

## Display

- **Mode.** 320×200, eight non-interleaved planes, 40-byte rows; the framework
  programs AGA wide fetches and DIW `$38..$ff`. Plane allocations are 8-byte aligned.
- **Surfaces.** Translated drawing writes guest VGA memory. At a present the runtime
  passes the view itself (byte-reversed guest memory, no copy) and the masked pointer's
  box as a guest-order patch (`platform.h` `plat_present`); the platform alone converts
  to bitplanes. The view runs on after the call: a palette change copies a bitmap's
  dirty rows from the other bitmap, which holds the last published frame.
- **Conversion.** `c2p030n` (`c2p_view.s`, `tools/c2p_reversed.py` at build time from
  Kalms' `c2p1x1_8_c5_030_2`, the byte reversal folded into its merges): full-width
  bands in one call, narrower rows one by one; its 32,004-byte pass-1 buffer is allocated
  in VGA only. The patch goes over the converted rows by `c2p1x1_8_c5_bm`. Dirty bounds
  originate in guest painter stores, never framebuffer comparisons.
- **Buffering.** Two Chip bitmaps and two complete copper lists. Each bitmap retains
  dirty rows until its own conversion, including updates superseded before a VBI.
  Main withdraws the pending list before writing its bitmap; VERTB publishes only
  completed lists.
- **Palette.** DAC changes invalidate both physical lists. A publication
  rebuilds its inactive list only if stale, and carries forward its dirty
  pixels, including palette-only updates. Validity is main-thread state. The list and bitmap are handed
  off together; live copper words are never patched.
- **Publication timing.** Queued handoffs are beam-stamped and deferred if VERTB
  arrives too late. `amiga/display_audit.sh` requires zero late switches, also on
  `AMIGA_CPU=68040` (L26, L29).
- **Copper lists.** Fully written up to the terminator (no NOP prefill in this lineage,
  L22); one owner per write-only register (L30).
- **Pointer.** The guest's software pointer is masked out of the presented frame (runtime
  `pointer.c`) and shown by sprites 4 and 6 (`Pointer.cpp`, BPLCON4 `$00FF`: `FE` exact,
  the other colour through entry `F9`, unused on pointer screens). Sprite data per buffer,
  rewritten only on a shape change; all eight `SPRxPT` before the palette; the VBI writes
  position (guest position + lead + hotspot) and visibility (a state held for a field).
  Fetch window `DDFSTRT $38`/`DDFSTOP $B0` (the framework's AGA `$20` takes the slots of
  sprites 3–7).
  Facts and checks: [pointer-plan.md](pointer-plan.md).
- **OCS/ECS (EGA version, [ecs-plan.md](ecs-plan.md)).** No AGA or the `OCS` switch:
  640×200 hires, four non-interleaved planes of 80-byte rows, `FMODE 0`, DIW `$81`, fetch
  `DDFSTRT $3C`/`DDFSTOP $D4` (clear of the sprite slots). The runtime presents RTSEGA's
  page 0 planes (`plat_present_ega`, rects in bytes); the platform copies the marked spans
  per plane, no C2P. Palette: 16 registers of 12 bits (each 6-bit gun's top 4 bits, exact
  for the EGA levels); the pointer sprites show registers 25 (the other colour's low
  nibble) and 30 (`0E`), BPLCON4 `$0011` on AGA; no entry is taken. Buffering, palette
  validity and publication timing as above.

## Timing

Game time is the original's own PIT channel 0 at the rate the guest programs
(`plat_timer_rate`: CIA latch = PIT divisor scaled to the PAL or NTSC E-clock), one posted INT 08h
per period (L44). Publication never feeds back into simulation; missed slots are not queued
(L43). `BENCH` replaces the timer by ticks from guest progress for deterministic benchmarks
([speed-plan.md](speed-plan.md) §4).

## Audio

- No digital path: SPAZ plays music and effects (`ADLIB.SFX`) on the OPL only
  (ports `388h/389h`; no SB DSP access traced).
- **Music and effects**: SPAZ runs translated into the runtime's OPL register shadow; a
  Paula-only re-hoster (`src/audio/fm_paula.c`, `paula_out.c`, `Audio.cpp`) never decides what sounds (L71);
  effects prerendered at SPAZ init into Chip samples (`sfx.c`, `fm_effect` with
  its loop in `fm_effect_run.s`, `tfh_paula.c`), kept in `sfx.cache`; optional TFH samples. Facts and decisions: [sound-plan.md](sound-plan.md).
- **Shared rules.** Channel ownership between music and effects is an explicit policy
  (L59); stereo placement deliberate (L68); the LED filter is off from the takeover and restored as found at the hand-back (L69).

## Input

The vertical blank's keyboard read (L72; in I/O windows a VERTB server) maps each raw key
edge through one table to a PC set 1 make/break code and posts it to `rt_key_ring` with
vector 09h; unmapped codes are counted (`amiga_unmapped_keys`, L76). Presses stay pending until the original reads them (L75);
typematic repeat runs in the VBI (L77). The mouse (port 0) is sampled per VBI
(L79–80) and at each INT 33h request (`Input::sample`), so a frame's motion runs up to
its poll; its deltas feed the runtime's INT 33h driver (`plat_mouse`; in flight scaled to
a fixed frame time, `rt_mouse_scale`; vertical counts 1:1, `rt_mickeys_y`;
[translator-design](translator-design.md) D9), and the counts
not yet taken feed the pointer sprite's lead (`rt_pointer_lead`, the guest's own motion
rule). Port 2 (`Input.cpp`): by default a digital joystick whose directions are
cursor-key edges (typematic as keys) and whose fire and pin-9 buttons are mouse
buttons 1 and 2, pin 9 driven high (POTGO OUTRY|DATRY, `Input::begin`; undriven, an
empty port reads it pressed on a real A1200: owner 2026-12-03, Ultima Underworld and
Wing Commander 2 the same; FS-UAE reads it released either way); port `201h` answers as
the reference's absent one. With
`ANALOGJOYSTICK` (`rt_joystick`) the launch's joystick argument is `Y` and port 2 is a
proportional stick: POTGO START per field, each field's POT1DAT (X the high byte, pin 9, Y the
low, pin 5: the HRM's names swapped the axes on a real stick, user report 0.91; unaveraged:
HRM 8-1-4-4's jitter is the stick's pots, the PC original reads raw) + 16 is the reads before each axis one-shot times out
(`src/runtime/ports.c`; the game's probe wants 16–1000, its calibration scales);
buttons on pins 3/4 reach the gameport only (the calibration screen waits for a
gameport button; the game ors gameport and swapped mouse buttons, root `+037B6`,
so a mouse copy made each stick button both, user report 0.92). POTINP's mouse buttons are
read before the START (its discharge pulls the pins low). Oracle:
`tests/test_gameport.py` runs the game's probe, calibration and read on Unicorn.

## Files

Each guest DOS file call (open, create, read, write, seek, delete, directory) is one
dos.library call in its own I/O window, relative to the current directory (L7). Saves are
the guest's own create/write calls; L83 and L88 are not applied. Any code loaded or patched
at runtime is followed by `CacheClearU()` (L87). The effect cache `sfx.cache` is read
per effect straight into Chip and written by one `Write` from a Fast image (sound-plan R4).

## Build rules

`-m68020 -msoft-float -nostdlib -fcheck-new`, framework headers via `SASCCompat.h`,
`AmigaHardware.h` included last, vasm `-no-opt` for hand-written asm, replaced
`memset`/`memcpy`, `elf2hunk -s` for release (L94, L96–103, L105); L104: every even-sized
`.data`/`.bss` object of 4 bytes or more is declared `__attribute__((aligned(4)))` (never below
the natural alignment, so host tests of the same sources still compile on 64-bit), and
the link fails on one at an address not divisible by 4 (`amiga/Makefile`). Exact flags:
[toolchain.md](toolchain.md).

## Standing target checks

| Check | Proves | Source |
| --- | --- | --- |
| Restore status | OS view, vector, DMA and INTENA restored; LED filter off during the run and restored | `make test-amiga-restore` |
| Beam watch | zero late display handoffs; no conversion into the shown bitmap | `amiga/display_audit.sh` |
| Workbench start | icon start: tool types read, data from the icon's drawer, menu exit (EMS release, mode 3, console text) without a runtime stop restores, result 0 with the message held; `BENCH` from the icon and the Shell: 20; Shell arguments in lower case, after `?` and a bad one (IoErr 118, 20); a runtime stop (key script `stop`) hands back and returns 20; the release image: `tfh analogjoystick` taken, `KEYS`, `MUSIC`, `BENCH` refused (IoErr 118, 20) | `make test-amiga-workbench` |
| Keyboard | `monitor key` edges read by the I/O windows' VERTB server and the takeover VBI, typematic 1 + 7 in 61 fields | `make test-amiga-keyboard` |
| Audio VBI spills | Paula work stays in blanking | none here; Slicks `g_slicks_audio_vbi_spills` |
| C2P store verifier | converters write only final, correct plane words | none here; Slicks `tools/verify_planar_writes.sh` |
| Allocation audit | zero outstanding blocks, repeat launch, low-Chip failure | none here; Slicks `tools/memory_audit.py` |
| Stack watermark | fits the 4 KiB default stack | none here; Slicks `STACKCHECK=1` |
