# Open work

The single list of open work. Remove items when done; history is in git.
Phase gates: [phases.md](phases.md); contract: [translator-design.md](translator-design.md);
speed work: [speed-plan.md](speed-plan.md).

## Guest map follow-ups

9b. Paused at user request. 18 indirect sites remain static-only (`annotations/indirect.csv`).
   [Coverage boundaries](indirect-coverage.md) document 13 video/default-runtime
   exclusions with fail-loud dispatch retained. 4 need VGA execution
   coverage: engine/cockpit damage (2), formatting (2). SWOTL+140DB
   (`__harderr_handler`, the INT 24h stub; the runtime raises no critical error)
   is unclassified. Do not infer unreachability from missed fixtures.
   The engine sites need a single-engine sortie with an engine hit
   (indirect-coverage.md). Isolated original-code formatting tests await approval;
   they must not be presented as gameplay execution coverage.
9c. PLINK flag bit 13 (set on DATA only): meaning unknown; no effect seen.

## Translator and validation

14b. Optional speed work: ≤ 240 ms/frame is a guide, not a target (user 2026-10-28);
    the ReadMe recommends a 68030 or better. Left: unpriced `FLIGHT+1538C`, `FLIGHT+0A8D2` and F2's `cmpsw` searches
    ([native-plan.md](native-plan.md) §F). Frames-fixture 68020 run medians on `c21d035`
    (ZI, irq-plan I11, 2026-10-27, arm64) 300, 290 and 300 ms/frame
    ([speed-plan.md](speed-plan.md) §1, §9). Same-session
    pre-irq-plan medians 330, 330, 320 ms do not overlap, a frame-rate gain. No priced translator candidate remains;
    flag-word packing is rejected (speed-plan §10). The
    [U8 extensions](native-compute.md#contract-extensions-u8) (C4) are
    implemented; since irq-plan I9 every row is
    [poll-free](native-compute.md#loops-and-the-sync-set-rc5) (U5 and exact
    polls retired, RC5).
    N4's R48 edge ordering/merging is folded into F5's whole `BFD1` row.
    U7 paused speed work; U9 (2026-10-23) resumes it under native-plan F.
    Flyby profile (speed-plan §1 F0): EMS paging takes 25% of CPU with close
    bombers (F1 kept: c12 meter −27.72%; F2 kept: REP MOVSW by longs; F3a kept: `B017` whole,
    meter −1.4854%; F3b kept: `B52D` whole, meter −1.5848%, bench +0.025% accepted by the user as noise; F4 kept:
    FM cache and render loop, flyby `fm_field` −24.4%/call, bench +0.20% accepted by the user as noise; F5 kept:
    `BFD1` scanline loop, meter −0.0167%, flyby `BFD1` −2.1%/call; F9 kept: SPAZ
    OPL delay loops, meter −1.4996%, flyby `0CEE` −36.4%/call; F10 kept: one c2p per run of equal
    partial-width rows, flyby `SWotL::present` −3.2%/call; F11 kept: copy-free 68030 C2P,
    flyby `present` −37.8%/call); ranked plan F0–F10,
    approved under U9: native-plan F.
    F5 covers the R46 priority searches and R47 expiry/advance inside the
    whole `BFD1` row.
    irq-plan I10 (user 2026-10-26) re-opened the deferred rows poll-free: `D5A6`
    prefix, `BB70`, `F290`, `FDE0`, `109D6`, `BD68`, F9 O(1), `BFD1`
    re-entries, `D69C`, `4DAE` span setup (meter −4.9158%; speed-plan §7 I10).
    Not built: `EA74` (cell-walk driver, all exits), N2 `B8A1` (no calls).
    The `4DAE` walk loop (4FD3..5032, ~10.7M of m4) joins `sprite_row` under the
    user's contract extension of 2026-10-27 (native-compute "Code writes and the
    cell walk"): meter −1.2038%, bench +0.025% (speed-plan §7 F8).
    Current meter and target costs: speed-plan §1; candidate facts and native
    source mapping: [swotl-tfh-rendering-map.md](swotl-tfh-rendering-map.md).
    Interface: [native-compute.md](native-compute.md). Native replacement needs
    per-routine authorization; the remaining-candidates authorization does not
    waive admission, pricing, exactness, validation or contract decisions.
    Bench acceptance for platform/layout work (D5) and a later palette window
    (D6) are approved. Fidelity gates and no slowdown remain mandatory except
    the specific R20/R35 tradeoffs and R36/R40/R48/F3b/F4 and irq-plan I7 (+0.117%) bench differences accepted by
    the user as noise (speed-plan §7) and D8's tiny bench regressions (speed-plan §3).
    Guest native steps after irq-plan I9 are priced without polls or write
    histories ([irq-plan](irq-plan.md) RC5).
24. Lockstep RAM compare (phase 6): undefined flags and FLAGS words pushed
    below SP (PUSHF, interrupt frames) differ from DOSBox by design. The host
    run masks dead stack (below SS:SP at a service or hardware interrupt,
    not rewritten by the guest); decide whether lockstep needs more (dead
    flag bits in pushed images under the remaining `annotations/flags.csv`
    pair).

## Amiga platform

45. OCS/ECS version (user 2026-11-03): E1–E9 done ([ecs-plan.md](ecs-plan.md)); release
    1.1 (07.11.2026, `8c257c4`), 1.2 (11.11.2026, `bcddc95`), 1.3 (01.12.2026, `dbbd122`),
    1.4 (03.12.2026, `5e04a16`), 1.5 (04.12.2026, `5598c29`), 1.6 (08.12.2026, `bd08ebc`),
    1.7 (11.12.2026, `3c6aee1`) and 1.8 (15.12.2026, `68bc9e9`) tagged and on GitHub
    ([release.md](release.md)); whdload.de (`SWotL-1.8-whdload.lha`) awaits the user.
47. Host alert under WHDLoad (`make test-whdload`, 1.2 build, 2026-11-11): one `a3000` run
    (68030, ECS, first start) showed exec alert `0100000F` (memory freed twice), task
    `00212D00` (host Initial CLI), flickering with the WHDLoad splash during OS switches; the run
    took 50 s (others 14–30 s) and WHDLoad's dump write failed (`DOS-Error #212`); the test
    passed (it judges the dump only). 18 repeats clean; 1.1 never checked for alerts. Open:
    reproduce (run time and `boot/result` errors detect it), 1.1 vs 1.2, make the test fail on it.
48. Shared FM audio cost (user 2026-12-11: reduce the gap; 2026-12-15: b01b558's voice
    selection taken at its cost): flight 265.2 vs 255.6 ms a frame with the old copy (+3.8% at
    AmigaXDev 66dbcf8, [sound-plan.md](sound-plan.md)). Numbers below are from 01dcf2b. Flyby (`ab_runs.py flyby`, 500 fields): audio 30.0k ->
    32.6k cycle units a field; `fm_field` + `channel_levels` 12.8k -> 15.7k, the paula_out
    backend (`scan` 1.4k, `po_tick` 1.4k, `po_field` 1.5k, wait 0.7k, `po_vblank` 0.3k) vs the
    old Audio.cpp's 1.6k. Further cuts come from AmigaXDev as drop-in updates: resync, remeasure.

## User report (A1200, 68060, 2026-10-29)

42. Speed and mouse: caches, per-request mouse counters with the field cap
    and flight mouse scaling to a 300 ms frame are in; the cap above 50 fps
    and the scaling are proven only by `tests/test_display_queue.py` and
    `tests/test_mouse_scale.py`. Confirm on the tester's 68060 and the
    68020; tune `MOUSE_FRAME_MS` (input.c) by feel.
