# Headless FS-UAE and GDB

The shared launcher, which FS-UAE to use, booting from directory drives, the gdb stub and its
quirks, the diag-run pattern, screenshots, determinism and the pitfalls are maintained in
AmigaXDev `docs/reference/headless-fsuae.md`. This page holds what is specific to SWOTL.

## Scripts

| Script | Role |
|---|---|
| `amiga/run.sh` | audible interactive boot through the shared `fsuae_options`/`fsuae_exec`; `DEBUG=1` adds the gdb stub |
| `amiga/debug.sh [ROM] [fixture.gdb] [exe]` | boot under the gdb stub (startup line `Swotl MUSIC`); with a fixture, run it and exit with gdb's status (`make test-amiga` fills `amiga/milestone.gdb.in`) |

Boot volume: `dh0/s/startup-sequence` runs `C:SetPatch QUIET`, `cd dh1:` and the program; the
user's own `SetPatch` comes from `SETPATCH` and is never committed. Kickstart: the shared
`$KICKSTART` (3.1); `$KICKSTART_A1200` is beside it. Emulator: `amiga/env.sh` sets
`FSUAE` to the shared arm64 `$FSUAE_ARM` (override by setting `FSUAE`); it carries the
68040/060 MMU and cache fix, so a 68040/060 check runs on it too (`AMIGA_SETUP=a1200-040
amiga/run.sh`).

`make test-amiga` captures guest state at the original milestone label, then
waits for that exact queued frame's handoff before capturing visible pixels,
and compares both with the DOSBox-X reference (`tests/host_run.py --amiga`).
A replacement publication or missing success marker fails.
Scope: its interrupts arrive in real time, the reference's at poll points, so
a label counted in hits of a polling loop (`+44E2 #600`) lands elsewhere once
interrupt timing steers the game: `m2-choose-side` reaches another program point
(registers, RAM and frame differ; the queued frame is also withdrawn before its
handoff). Such rows are `test-amiga-replay`'s (`AMIGA_REPLAY_MILESTONES`).

`make test-amiga-restore` exits through the game menu (E), then checks
ActiView, the VERTB and SOFTINT vector triples, DMACONR and INTENAR against their saved
values, that the LED filter was off at the hand-back (32) and CIA-A PRA's LED bit is
restored (64). `amiga_restore_status == 127` means all checks passed. The fixture
requires its success marker; a debugger disconnect is a failure.

`tests/test_amiga_input.py` runs production `Input.cpp` against modeled CIA
and mouse registers. It covers serial decoding, mouse wraparound, all button
combinations and CIA vector restoration; it does not prove emulator routing
or physical input. Both normal and planted-fault checks are in `make gates`.

`FSUAE_INPUT=/path/to/fs-uae bash amiga/hardware_input.sh` drives emulator
keyboard and mouse events through CIA-A SDR, JOY0DAT and button registers.
It checks Return make/break scan codes, both mouse-counter wrap directions,
accumulated motion and all three buttons. `KEYS=` supplies only a timeout.
The fixture requires a Lua-enabled Barto build: use AmigaXDev's
`scripts/build-fsuae.sh fs-uae-input /absolute/path/to/tools/fsuae-input-lua.patch`,
then set `FSUAE_INPUT=~/.local/share/amiga/fs-uae-input/fs-uae`.
The patch enables the core Lua event hook, repairs its dormant build, and
deduplicates Lua settings parsed twice by the frontend, and prevents remote
debugger resumes from discarding the next key release (the local debugger
hotkey rule). It does not modify guest state or the normal validation emulator. The probe observes CPU
registers immediately after hardware loads; the debugger cannot read CIA
registers directly. Load sites are derived from the current executable.
This proves emulated register routing, not physical A1200 input.

`make test-amiga-workbench` (`amiga/workbench_check.sh`) boots Workbench 2.04's `LoadWB`
(`SWOTL_WORKBENCH=1` in `amiga/debug.sh`), which starts the game from `SYS:WBStartup`
with a tool icon (`tools/tool_icon.py`, tool types from `SWOTL_TOOLTYPES`). Tool types
`MUSIC` and the menu exit as `KEYS`: restore status 127, `rt_music_skip` 0, then result 0 at
`amiga_start_return` with the message held. `BENCH` from the icon and from the Shell
(refused by the production image): result 20, a message only from the icon. Shell
arguments through `ReadArgs`, stopped at `rt_start`: `tfh keys=1:shot` in lower case opens
`sfx.rsc` and sets the key script; `?` then `tfh` at the prompt (`SWOTL_INPUT`,
the Shell start's redirected input); `foo` stops at `PrintFault` with IoErr 118, then result 20. The release image
(`SWOTL_RELEASE=1`, its own `SWOTL_ELF`, no `MUSIC`): `tfh analogjoystick` taken,
`KEYS=1:shot`, `MUSIC` and `BENCH` refused with IoErr 118. A runtime stop fails every case.

`make test-amiga-keyboard` (`amiga/keyboard_check.sh`) presses Left Shift through
`monitor key`: toggled at the I/O windows' VERTB server until that server has read a
make and a break, then held 60 fields with the machine taken over (5–9 makes, then
the break). It fails on `rt_stop` or by field 500 without the window edges.

`bash amiga/pointer_measure.sh` (pointer plan P1) moves the mouse one step per field in
the main menu (`MOVE` fields), then rests (`REST` mouse reads), and counts hide-show pairs,
frames shown and presents between a hide and its show. It stops only on cold paths and
counts state changes: a stop with an interrupt pending is reported again after it.

`bash amiga/display_audit.sh` captures 40 actual handoffs over the attract
sequence. It compares pixels with guest RAM captured at publication, checks
palette values and conversion targets, and rejects late copper switches.
`AMIGA_CPU=68040` exercises the faster CPU as well. Logs and captures use a
private `tmp/display-audit.*` directory.

`amiga/frame_pace.gdb` (`AMIGA_SETUP=a1200-060 bash amiga/debug.sh "" frame_pace.gdb`)
counts, over 300 frames of the attract demo flight, the frame-end polls returning in the
previous one's field (0 under the frame cap), the fields spanned and the CIA ticks run at
once.

## Machine settings

| Setting | Use |
|---|---|
| A1200, 2048 KiB Chip, 8192 KiB Fast (`FAST_KB`/`FAST_MEMORY`) | the scripts' default |
| `AMIGA_CPU=68030` (the Makefile's default for `make test-amiga`) | development model, about 3× the 68020; `A1200/1230` needs the Blizzard 1230-IV ROM, which is absent, and there is no A4000 ROM |
| 68020 (`AMIGA_CPU` unset), 8 MiB Fast | the speed-plan measurement model ([speed-plan.md](speed-plan.md) §4) |

Fast RAM is required (D15, [translator-design.md](translator-design.md)); the release's
Chip/Fast budget is the slave's ([whdload.md](whdload.md), Memory): 768 KiB Chip and 4 MiB Fast
plus the Kickstart, on an A1200 (2 MiB Chip) with 8 MiB Fast.
Never time with diagnostic Fast RAM as if it were the target.
