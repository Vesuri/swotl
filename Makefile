## SWOTL — repository-level targets.
## The Amiga executable is the product; the build lives in amiga/.

.PHONY: all help inspect hash check-ref prepare-reference reference-staging reference-emulator reference-run reference coverage reference-ega-explore sound-reference sound-fm sound-tfh map trace-summary ghidra gen gen-check gen-fresh affected forget lint test test-decode test-x86 test-m68k test-blocks test-sabotage test-guards gates g-sabotage g-host-all g-fsuae g-amiga g-smoke g-restore host test-host test-host-ega test-host-all test-amiga test-amiga-replay test-amiga-replay-ega test-amiga-replay-plant test-amiga-replay-ega-plant test-amiga-restore test-amiga-keyboard test-amiga-workbench amiga amiga-sync amiga-release smoke smoke-release whdload test-whdload run-whdload install-data test-install-data release release-check github-release test-release-installer test-release-workbench size clean

PYTHON ?= python3
# AmigaXDev's shared Python package (amigaxdev.dos.mz_info).
AMIGA_PYLIB ?= $(HOME)/.local/share/amiga/pylib
REFERENCE_ROOT ?= tmp/pc-root
REF_HASHES ?= tmp/ref.sha256

all: help

help:
	@echo "SWOTL — DOS x86 -> Amiga 68020 static translation port"
	@echo
	@echo "  make inspect            MZ header and .OVL summary of ref/"
	@echo "  make hash               record SHA-256 of ref/ in $(REF_HASHES)"
	@echo "  make check-ref          verify ref/ against $(REF_HASHES)"
	@echo "  make prepare-reference  copy ref/ to disposable $(REFERENCE_ROOT)"
	@echo "  make reference-staging  play the disposable copy in DOSBox Staging"
	@echo "  make reference-emulator build instrumented DOSBox-X (tools/patches/ORDER)"
	@echo "  make reference-run RUN=name [RUN_ARGS=...]  headless traced run -> tmp/pc-runs/name"
	@echo "  make reference          run all milestones (reference/milestones.csv): signals, determinism, image proof"
	@echo "  make coverage           run the coverage scripts (reference/coverage.csv)"
	@echo "  make reference-ega-explore [EGA_RUNS=...]  EGA milestones + coverage without poll points (ecs-plan D1)"
	@echo "  make sound-reference    OPL log + SPAZ probes + Nuked OPL WAVs (tmp/sound/)"
	@echo "  make sound-tfh          hybrid sample/FM WAVs (user TFH_RSC, tmp/sound/*-tfh.wav)"
	@echo "  make sound-fm           FM re-hoster Paula WAVs of the references (tmp/sound/*-paula.wav)"
	@echo "  make map                sweep + PLINK check + code-write audit + surface over tmp/pc-runs/ref-*"
	@echo "  make trace-summary RUN=name                 summarise that run's trace"
	@echo "  make ghidra             sweep + headless Ghidra project per module -> tmp/ghidra/*.txt"
	@echo "  make gen                translate the in-scope modules -> build/gen/*.ir + coverage report"
	@echo "  make gen-check          G1: headers, digests and byte-identical regeneration of build/gen"
	@echo "  make lint               G2: no guest-address names in hand-written code"
	@echo "  make test               lint, decoder, x86/68020/block differentials, guards, gen-check, host run"
	@echo "  make test-sabotage      planted IR/decoder/runtime faults must fail the differentials and host run"
	@echo "  make host               link generated program + runtime for Unicorn 68020 -> build/host/swotl.elf"
	@echo "  make test-host          run it from the MZ entry to milestones m1-m3 against the reference"
	@echo "  make test-host-all      the same to every milestone, m1-m7, and coverage c6-c10, c12, c13"
	@echo "  make test-host-ega      the EGA version to the ega- gate set (ecs-plan E7, D7: tools/ega_cover.py)"
	@echo "  make test-amiga-replay-ega  the OCS/ECS display: ega- replays on the A1200 with OCS (AMIGA_SETUP=a3000 SWOTL_ARGS= for ECS)"
	@echo "  make test-amiga         m1b-logo on the A1200 model (FS-UAE + GDB capture, amiga/milestone.gdb.in; AMIGA_CPU=68030)"
	@echo "  make test-amiga-workbench  Workbench start from the icon (tool types, drawer, result) and the Shell result"
	@echo "  make gates              the step gates: test, sabotage, host milestones, Amiga, smoke and restoration"
	@echo "  make amiga   build amiga/out/SWotL.exe"
	@echo "  make amiga-release  build and verify separate stripped amiga/out/SWotL-release.exe"
	@echo "  make smoke-release  boot the stripped executable under FS-UAE"
	@echo "  make whdload        assemble the WHDLoad slaves into build/whdload/"
	@echo "  make test-whdload   run the slaves under WHDLoad: smoke, boot, load, game FM, TFH and analog joystick, caches 030-060, campaign and pilot files"
	@echo "  make run-whdload    play under WHDLoad in FS-UAE, sound and real speed (RUN_ARGS='--setup a1200-040 --z3 32768')"
	@echo "  make install-data   build SWotLInstallData (host and Amiga) into build/install-data/"
	@echo "  make test-install-data  helper vs the DOS ACC install: sources, refusals, cleanup"
	@echo "  make release        package and audit dist/SWotL-\$$(cat VERSION).lha (clean tree only)"
	@echo "  make release-check  audit the existing archives again"
	@echo "  make github-release publish the tagged release: full archive and SWotL"
	@echo "  make test-release-installer  real Installer 43 in FS-UAE: fresh, keep, replace, TFH, refusals"
	@echo "  make size    account for code, data, symbols and relocations in the executable"
	@echo "  make smoke   boot it under FS-UAE + GDB and check the takeover runs"
	@echo "  make clean   remove Amiga build output"

inspect:
	PYTHONPATH='$(AMIGA_PYLIB)' $(PYTHON) -m amigaxdev.dos.mz_info ref/SWOTL.EXE
	$(PYTHON) tools/ovl_info.py ref/*.OVL

hash:
	@mkdir -p $(dir $(REF_HASHES))
	cd ref && find . -type f ! -name .DS_Store -print0 | LC_ALL=C sort -z | \
		xargs -0 shasum -a 256 > "$(abspath $(REF_HASHES))"

check-ref:
	cd ref && shasum -a 256 -c --quiet "$(abspath $(REF_HASHES))"

prepare-reference: check-ref
	@mkdir -p $(REFERENCE_ROOT)
	rsync -a --delete --exclude '*.pdf' ref/ $(REFERENCE_ROOT)/

reference-staging: prepare-reference
	dosbox-staging --noprimaryconf --nolocalconf -conf reference/dosbox-staging.conf
	$(MAKE) check-ref

reference-emulator:
	tools/build_dosbox_x.sh

RUN ?= unattended
RUN_ARGS ?= --time-limit 60

reference-run: check-ref
	$(PYTHON) tools/pc_run.py $(RUN) $(RUN_ARGS)

reference: check-ref gen
	$(PYTHON) tools/reference.py

coverage: check-ref
	$(PYTHON) tools/reference.py --table reference/coverage.csv

# EGA exploration pass (docs/ecs-plan.md D1): every row, or the names in EGA_RUNS
reference-ega-explore: check-ref
	$(PYTHON) tools/reference.py --explore --table reference/milestones-ega.csv $(EGA_RUNS)
	$(PYTHON) tools/reference.py --explore --table reference/coverage-ega.csv $(EGA_RUNS)

build/tools/opl_render: tools/opl_render.cpp
	mkdir -p build/tools
	c++ -O2 -std=c++17 -Itools/vendor/dosbox-x/src/hardware -o $@ $< \
		tools/vendor/dosbox-x/src/hardware/nukedopl.cpp

# AmigaXDev's shared DOS audio (src/audio/VENDOR), SWOTL's port_config.h in src/platform/amiga.
AUDIO_FM = src/audio/fm_paula.c src/audio/fm_paula.h src/platform/amiga/port_config.h
AUDIO_INC = -Isrc/platform/amiga -Isrc/audio
# The shared checker (AmigaXDev tools/fm-check): each voice against the channels it plays.
AMIGA_DOSRT ?= $(HOME)/.local/share/amiga/dos-runtime
FM_CHECK = bash $(AMIGA_DOSRT)/tools/fm-check -c src/platform/amiga -a src/audio -k tools/vendor/dosbox-x/src/hardware

build/tools/fm_effect_check: tools/fm_effect_check.cpp $(AUDIO_FM)
	mkdir -p build/tools
	cc -O2 -std=c99 -Wall -Wextra -Werror $(AUDIO_INC) -c -o build/tools/fm_effect_paula.o src/audio/fm_paula.c
	c++ -O2 -std=c++17 -Wall $(AUDIO_INC) -Itools/vendor/dosbox-x/src/hardware -o $@ $< \
		build/tools/fm_effect_paula.o tools/vendor/dosbox-x/src/hardware/nukedopl.cpp

sound-reference: check-ref build/tools/opl_render
	$(PYTHON) tools/sound_reference.py

# FM re-hoster (docs/sound-plan.md) on the sound references: Paula WAVs
# beside the Nuked ones; t-fm gates the effect runs, the title (music) is
# rendered for listening.
FM_RUNS = c6-flight-keys c12-b17-bombing c13-me262-gunnery
FM_OPL = tmp/pc-runs/sound-$(1)/trace/opl.csv
sound-fm:
	mkdir -p tmp/sound
	-for r in title $(FM_RUNS); do $(FM_CHECK) $(call FM_OPL,$$r) tmp/sound/$$r-paula.wav; done
t-fm:
	$(call RUN,fm-paula,mkdir -p tmp/sound && for r in $(FM_RUNS); do \
		$(FM_CHECK) $(call FM_OPL,$$r) tmp/sound/$$r-paula.wav || exit 1; done)
# Isolated audio changes: original-derived sound checks and their plants. The re-hoster's
# own unit tests (render, phase, envelope, allocation, cache, quality) are AmigaXDev's
# (scripts/test_fm_oracles.py) since the shared audio (src/audio/VENDOR).
.PHONY: gates-audio
gates-audio:
	@$(MAKE) -s -k -j$(JOBS) t-fm t-tfh t-audio t-sfx-capture t-fm-effect t-fm-effect-asm t-sfx-play t-sab-fm t-sab-tfh t-sab-audio t-sab-sfx-capture t-sab-fm-effect t-sab-fm-effect-asm t-sab-sfx-play

# Prerendered effects (sound-plan R2) on t-sfx-capture's capture; WAVs in tmp/sfx-wav.
t-fm-effect: build/tools/fm_effect_check t-sfx-capture
	$(call RUN,fm-effect,mkdir -p tmp/sfx-wav && build/tools/fm_effect_check tmp/sfx-capture.csv tmp/sfx-wav)
t-sab-fm-effect: build/tools/fm_effect_check t-sfx-capture
	$(call RUN,sabotage-fm-effect,mkdir -p tmp/test/sfx-wav && for s in pitch level end fade; do \
		! build/tools/fm_effect_check tmp/sfx-capture.csv tmp/test/sfx-wav --sabotage $$s || exit 1; done)
# The prerender's assembly loop (fm_effect_run.s) on the 68020 core vs the C loop.
t-fm-effect-asm: t-sfx-capture
	$(call RUN,fm-effect-asm,. amiga/env.sh && $(PYTHON) tests/test_fm_effect_asm.py)
t-sab-fm-effect-asm: t-sfx-capture
	$(call RUN,sabotage-fm-effect-asm,. amiga/env.sh && $(PYTHON) tests/test_fm_effect_asm.py --sabotage)
t-sab-fm:
	$(call RUN,sabotage-fm-paula,for s in pitch level; do \
		! $(FM_CHECK) $(call FM_OPL,c6-flight-keys) tmp/test/fm-sabotage.wav --sabotage $$s || exit 1; done)

TFH_RSC ?= tmp/tfh/TheirFinestHour&Missions/data/sfx.rsc
build/tools/tfh_render: tools/tfh_render.cpp src/platform/amiga/tfh_paula.c src/platform/amiga/tfh_paula.h $(AUDIO_FM)
	mkdir -p build/tools
	cc -O2 -std=c99 -Wall -Wextra -Werror $(AUDIO_INC) -c -o build/tools/tfh_render_fm.o src/audio/fm_paula.c
	cc -O2 -std=c99 -Wall -Wextra -Werror $(AUDIO_INC) -c -o build/tools/tfh_paula.o src/platform/amiga/tfh_paula.c
	c++ -O2 -std=c++17 -Wall -Wextra -Werror $(AUDIO_INC) -o $@ $< build/tools/tfh_render_fm.o build/tools/tfh_paula.o
sound-tfh: host build/tools/tfh_render
	mkdir -p tmp/sound
	for r in $(FM_RUNS); do $(PYTHON) tests/host_run.py --table reference/coverage.csv --milestone $$r --timeout 2400 --sound-log tmp/sound/$$r-tfh.csv && build/tools/tfh_render tmp/sound/$$r-tfh.csv "$(TFH_RSC)" tmp/sound/$$r-tfh.wav || exit 1; done
t-tfh:
	$(call RUN,tfh,$(PYTHON) tests/test_tfh.py)
t-sfx-capture:
	$(call RUN,sfx-capture,$(PYTHON) tests/test_sfx_capture.py)
t-sab-sfx-capture:
	$(call RUN,sabotage-sfx-capture,$(PYTHON) tests/test_sfx_capture.py --sabotage)
t-sfx-play:
	$(call RUN,sfx-play,$(PYTHON) tests/test_sfx_play.py)
t-sab-sfx-play:
	$(call RUN,sabotage-sfx-play,$(PYTHON) tests/test_sfx_play.py --sabotage)
t-sab-tfh:
	$(call RUN,sabotage-tfh,$(PYTHON) tests/test_tfh.py --sabotage)

map:
	$(PYTHON) tools/sweep.py --annotations
	$(PYTHON) tools/plink_check.py
	$(PYTHON) tools/code_writes.py
	$(PYTHON) tools/surface.py > tmp/sweep/surface.md

trace-summary:
	$(PYTHON) tools/trace_summary.py tmp/pc-runs/$(RUN)/trace

ghidra:
	$(PYTHON) tools/ghidra_import.py

gen:
	$(PYTHON) -m translator.gen

# translator/ and src/audio/ are AmigaXDev's shared trees (VENDOR): a local edit fails here.
gen-check:
	PYTHONPATH='$(AMIGA_PYLIB)' $(PYTHON) -m amigaxdev.x86tr verify .
	PYTHONPATH='$(AMIGA_PYLIB)' $(PYTHON) -m amigaxdev.dosaudio verify .
	$(PYTHON) -m translator.check gen --regen
# The image builds need only fresh, unedited build/gen (G1 headers and digests) and unedited
# shared trees; the byte-identical regeneration is gen-check's, run once by make test.
gen-fresh:
	@PYTHONPATH='$(AMIGA_PYLIB)' $(PYTHON) -m amigaxdev.x86tr verify . >/dev/null
	@PYTHONPATH='$(AMIGA_PYLIB)' $(PYTHON) -m amigaxdev.dosaudio verify . >/dev/null
	@$(PYTHON) -m translator.check gen

lint:
	$(PYTHON) -m translator.check lint

test-decode:
	$(PYTHON) tests/test_decode.py

test-x86:
	$(PYTHON) tests/x86_diff.py

# t-sab-x86 and t-sab-m68k run their own worker pools ($AMIGA_JOBS): each alone, after the rest.
test-sabotage: host
	@s=0; $(MAKE) -s -k -j$(JOBS) t-sab-ems t-sab-rasterize t-sab-edge-submit t-sab-terrain-select t-sab-terrain-polygons t-sab-ground-vertices t-sab-opl-delay t-sab-ega-convert t-sab-ega-model t-sab-irq-footprint t-sab-priority-search t-sab-line-pixels t-sab-sprite-packet t-sab-replay-run-isolation t-sab-amiga-file-sharing t-sab-compute-reentry t-sab-scenery t-sab-compute-multi-endpoint t-sab-compute-code-writes t-sab-point-projection t-sab-point-normalise t-sab-polygon-classify t-sab-compute-endpoint t-sab-point-transform t-sab-compute-contract t-sab-compute-loops t-sab-compute-u8 t-sab-far-return-protocol t-sab-jump-fusion t-sab-block-boundary t-sab-host t-sab-irq-stress t-sab-carry-entries t-sab-align t-sab-next-branch t-sab-amiga-input t-sab-display-queue t-sab-display-palette t-sab-file-dates t-sab-cell-cache t-sab-replay-hooks t-sab-replay-events t-sab-host-replay-visits t-sab-rep-replay t-sab-rep-lowering t-sab-profile-tools t-sab-cost-tools t-sab-align-convergence t-sab-fm t-sab-tfh t-sab-sound-hooks t-sab-pointer-static t-sab-pointer-model t-sab-file-buffer t-sab-mouse-scale t-sab-audio t-sab-load-image t-sab-host-launch t-sab-keyboard-prefix t-sab-interrupt-frame-mask t-sab-dosbox-retf t-sab-dos-search t-sab-dos-sda t-sab-machine-vectors t-sab-oracle-boundary t-sab-oracle-exception-writes t-sab-helper-branches t-sab-block-assembly t-sab-key-release t-sab-key-chords t-sab-replay-chords t-sab-fixture-inputs t-sab-joystick || s=1; \
	$(MAKE) -s -k t-sab-x86 || s=1; $(MAKE) -s -k t-sab-m68k || s=1; exit $$s

test-m68k:
	$(PYTHON) tests/m68k_diff.py

test-blocks:
	$(PYTHON) tests/m68k_blocks.py

test-guards: gen
	$(PYTHON) tests/test_guards.py

# Checks run in parallel after the one writer of build/gen (gen-check) and the
# host image; each logs to tmp/test/<name>.log and prints one status line.
# At most half the cores: other projects share the machine (AGENTS.md).
include amiga/elf2hunk.mk
JOBS ?= $(shell n=$$(sysctl -n hw.ncpu 2>/dev/null || nproc); echo $$(( n > 1 ? n / 2 : 1 )))
# Every check runs through AmigaXDev's result ledger and bounded runner (amigaxdev.ledger;
# AGENTS.md "Validation scope"): a check whose declared inputs are unchanged since its last
# pass prints that pass instead of running; a run is stopped at twice its last pass's CPU time.
# Results: tmp/results/NAME.ok; logs: tmp/test/NAME.log. `make affected` lists the checks whose
# inputs changed; `make forget NAME=x` drops one record.
LEDGER = PYTHONPATH='$(AMIGA_PYLIB)' nice -n 10 $(PYTHON) -m amigaxdev.ledger
AFFECTED = PYTHONPATH='$(AMIGA_PYLIB)' $(PYTHON) -m amigaxdev.x86tr affected
# Side tables in build/gen that no generated code or SWOTL check reads (AmigaXDev 221bb5d):
# compute-dropped.csv is for a lockstep that holds interrupts at dropped loop heads; SWOTL's
# tracer reads poll-points.csv only.
AFFECTED_IGNORE = --ignore compute-dropped.csv
UNICORN_LIB ?= $(or $(AMIGA_UNICORN),$(HOME)/.local/share/amiga/unicorn)/lib/libunicorn.2.dylib
LEDGER_TOOLS = --tool '$(PYTHON) -c "import sys, capstone; print(sys.version, capstone.__version__)"' \
	--tool 'shasum -a 256 "$(UNICORN_LIB)" "$${VASM:-$$HOME/.local/vasmm68k_mot}"' \
	--tool 'cc --version' --tool '$(HOME)/.local/opt/bin/m68k-amiga-elf-gcc --version'
# What every check may read besides the generator's output: the port's facts, the runtime and
# platform, the harness, the reference tables, the original files and the reference traces.
# (amiga/: its tracked files; tmp/pc-runs: the reference traces and the native-routine entry
# snapshots the compute tests read. A run's root/ (the files the game wrote, read by
# tools/load_image.py; 103,024 files) changes only when the run is recorded again, which
# rewrites its trace too: the trace stands for it.)
LEDGER_BASE = --input annotations --input port --input src --input tests --input tools \
	$(addprefix --input ,$(shell git ls-files amiga) $(wildcard tmp/pc-runs/ref-*/trace) \
	$(wildcard tmp/pc-runs/native-*/trace)) \
	--input reference --input ref --input tmp/pc-root --input tmp/sfx-capture.csv $(LEDGER_TOOLS)
# RUN name, command[, extra ledger arguments]: a check of the translator or of the generated
# program as a whole (the translator, build/gen and the host image are its inputs).
RUN = @mkdir -p tmp/test; $(LEDGER) run $(1) $(LEDGER_BASE) --input translator --input build/gen \
	--input build/host $(3) -- sh -c '$(2)'
# RUN_TRACE name, command, trace: a whole-game run against one DOSBox reference trace. It reads
# the translator's generated code only through build/gen: amigaxdev.x86tr affected reruns it
# only when its trace executed a changed instruction (or the generated program's contract
# changed), and records the code it passed on. Its other inputs are the ledger's.
RUN_TRACE = @mkdir -p tmp/test; if $(AFFECTED) plan $(1)=$(3) $(AFFECTED_IGNORE) | grep -q '^run '; then \
	$(LEDGER) forget $(1) >/dev/null 2>&1; fi; \
	$(LEDGER) run $(1) $(LEDGER_BASE) -- sh -c '$(2)' && $(AFFECTED) record $(1) >/dev/null
# The program block test in parts (tests/m68k_blocks.py --shard), as WC2's.
BLOCK_SHARDS ?= 8
BLOCK_TESTS = $(foreach k,$(shell seq 0 $$(($(BLOCK_SHARDS)-1))),t-blocks.$(k)-of-$(BLOCK_SHARDS))
SHARDS = forms.0/4 forms.1/4 forms.2/4 forms.3/4 space.0/1 boundary.0/1 blocks.0/1
TESTS = t-ems t-rasterize t-edge-submit t-terrain-select t-terrain-polygons t-ground-vertices t-opl-delay t-ega-convert t-ega-model t-irq-footprint t-priority-search t-line-pixels t-sprite-packet t-replay-run-isolation t-amiga-file-sharing t-compute-reentry t-scenery t-compute-multi-endpoint t-polygon-classify t-compute-endpoint t-point-normalise t-compute-code-writes t-point-projection t-point-transform t-compute-contract t-compute-loops t-compute-u8 t-far-return-protocol t-jump-fusion t-gate-runner t-block-boundary t-joystick t-rep-replay t-rep-lowering t-host-replay-visits t-fixture-inputs t-key-chords t-replay-chords t-key-release t-oracle-boundary t-oracle-exception-writes t-helper-branches t-block-assembly t-dos-sda t-dos-search t-machine-vectors t-interrupt-frame-mask t-keyboard-prefix t-host-launch t-load-image t-align-convergence t-replay-hooks t-replay-events t-file-dates t-mouse-irq t-mouse-scale t-irq-in-service t-display-queue t-display-palette t-amiga-input t-smc-flow t-cell-cache t-align t-next-branch t-dosbox-retf t-reglive t-compact t-byteorder-entries t-carry-entries t-hunk-size t-profile-tools t-cost-tools t-lint t-decode $(subst /,-of-,$(SHARDS:%=t-x86-%)) $(subst /,-of-,$(SHARDS:%=t-m68k-%)) \
	$(BLOCK_TESTS) t-guards t-fm t-tfh t-sound-hooks t-pointer-static t-pointer-model t-file-buffer t-audio $(HOST_MILESTONES:%=t-host-%)

affected:
	@$(LEDGER) affected
forget:
	@$(LEDGER) forget $(NAME)

test: gen-check
	@$(MAKE) -s host
	@$(MAKE) -s -k -j$(JOBS) $(TESTS)

t-compute-code-writes:
	$(call RUN,compute-code-writes,$(PYTHON) tests/test_compute_code_writes.py)
t-sab-compute-code-writes:
	$(call RUN,sabotage-compute-code-writes,$(PYTHON) tests/test_compute_code_writes.py --sabotage)

t-point-projection:
	$(call RUN,point-projection,$(PYTHON) tests/test_point_projection.py)
t-sab-point-projection:
	$(call RUN,sabotage-point-projection,$(PYTHON) tests/test_point_projection.py --sabotage)
t-point-transform:
	$(call RUN,point-transform,$(PYTHON) tests/test_point_transform.py)
t-sab-point-transform:
	$(call RUN,sabotage-point-transform,$(PYTHON) tests/test_point_transform.py --sabotage)

t-compute-contract:
	$(call RUN,compute-contract,$(PYTHON) tests/test_compute_contract.py)
t-sab-compute-contract:
	$(call RUN,sabotage-compute-contract,$(PYTHON) tests/test_compute_contract.py --sabotage)

t-compute-reentry:
	$(call RUN,compute-reentry,$(PYTHON) tests/test_compute_reentry.py)
t-sab-compute-reentry:
	$(call RUN,sabotage-compute-reentry,$(PYTHON) tests/test_compute_reentry.py --sabotage)
t-scenery:
	$(call RUN,scenery,$(PYTHON) tests/test_scenery.py --predecessors)
t-sab-scenery:
	$(call RUN,sabotage-scenery,$(PYTHON) tests/test_scenery.py --native-clear --sabotage)

t-compute-multi-endpoint:
	$(call RUN,compute-multi-endpoint,$(PYTHON) tests/test_compute_multi_endpoint.py)
t-sab-compute-multi-endpoint:
	$(call RUN,sabotage-compute-multi-endpoint,$(PYTHON) tests/test_compute_multi_endpoint.py --sabotage)
t-compute-endpoint:
	$(call RUN,compute-endpoint,$(PYTHON) tests/test_compute_endpoint.py)
t-sab-compute-endpoint:
	$(call RUN,sabotage-compute-endpoint,$(PYTHON) tests/test_compute_endpoint.py --sabotage)
t-polygon-classify:
	$(call RUN,polygon-classify,$(PYTHON) tests/test_polygon_classify.py --predecessors)
t-sab-polygon-classify:
	$(call RUN,sabotage-polygon-classify,$(PYTHON) tests/test_polygon_classify.py --sabotage)

t-point-normalise:
	$(call RUN,point-normalise,$(PYTHON) tests/test_point_normalise.py --predecessors)
t-sab-point-normalise:
	$(call RUN,sabotage-point-normalise,$(PYTHON) tests/test_point_normalise.py --sabotage)

t-compute-loops:
	$(call RUN,compute-loops,$(PYTHON) tests/test_compute_loops.py)
t-sab-compute-loops:
	$(call RUN,sabotage-compute-loops,$(PYTHON) tests/test_compute_loops.py --sabotage)

t-compute-u8:
	$(call RUN,compute-u8,$(PYTHON) tests/test_compute_u8.py)
t-sab-compute-u8:
	$(call RUN,sabotage-compute-u8,$(PYTHON) tests/test_compute_u8.py --sabotage)

t-jump-fusion:
	$(call RUN,jump-fusion,$(PYTHON) tests/test_jump_fusion.py)
t-sab-jump-fusion:
	$(call RUN,sabotage-jump-fusion,$(PYTHON) tests/test_jump_fusion.py --sabotage)

t-far-return-protocol:
	$(call RUN,far-return-protocol,$(PYTHON) tests/test_far_return_protocol.py)
t-sab-far-return-protocol:
	$(call RUN,sabotage-far-return-protocol,$(PYTHON) tests/test_far_return_protocol.py --sabotage)

t-gate-runner:
	$(call RUN,gate-runner,$(PYTHON) tests/test_gate_runner.py)

t-display-palette:
	$(call RUN,display-palette,$(PYTHON) tests/test_display_palette.py)
t-sab-display-palette:
	$(call RUN,sabotage-display-palette,$(PYTHON) tests/test_display_palette.py --sabotage)

t-display-queue:
	$(call RUN,display-queue,$(PYTHON) tests/test_display_queue.py)
t-sab-display-queue:
	$(call RUN,sabotage-display-queue,$(PYTHON) tests/test_display_queue.py --sabotage)

t-interrupt-frame-mask:
	$(call RUN,interrupt-frame-mask,$(PYTHON) tests/test_interrupt_frame_mask.py)
t-sab-interrupt-frame-mask:
	$(call RUN,sabotage-interrupt-frame-mask,$(PYTHON) tests/test_interrupt_frame_mask.py --sabotage)
t-keyboard-prefix:
	$(call RUN,keyboard-prefix,$(PYTHON) tests/test_keyboard_prefix.py)
t-sab-keyboard-prefix:
	$(call RUN,sabotage-keyboard-prefix,$(PYTHON) tests/test_keyboard_prefix.py --sabotage)

t-amiga-input:
	$(call RUN,amiga-input,$(PYTHON) tests/test_amiga_input.py)
t-sab-amiga-input:
	$(call RUN,sabotage-amiga-input,$(PYTHON) tests/test_amiga_input.py --sabotage)

t-sab-carry-entries:
	$(call RUN,sabotage-carry-entries,$(PYTHON) tests/test_carry_entries.py --sabotage)

t-align:
	$(call RUN,align,$(PYTHON) tests/test_align.py)
t-sab-align:
	$(call RUN,sabotage-align,$(PYTHON) tests/test_align.py --sabotage)
t-block-boundary:
	$(call RUN,block-boundary,$(PYTHON) tests/test_block_boundary.py)
t-sab-block-boundary:
	$(call RUN,sabotage-block-boundary,$(PYTHON) tests/test_block_boundary.py --sabotage)

t-next-branch:
	$(call RUN,next-branch,$(PYTHON) tests/test_next_branch.py)
t-sab-next-branch:
	$(call RUN,sabotage-next-branch,$(PYTHON) tests/test_next_branch.py --sabotage)

t-key-chords:
	$(call RUN,key-chords,$(PYTHON) tests/test_key_chords.py)
t-sab-key-chords:
	$(call RUN,sabotage-key-chords,$(PYTHON) tests/test_key_chords.py --sabotage)
t-replay-chords:
	$(call RUN,replay-chords,$(PYTHON) tests/test_replay_chords.py)
t-sab-replay-chords:
	$(call RUN,sabotage-replay-chords,$(PYTHON) tests/test_replay_chords.py --sabotage)

t-key-release:
	$(call RUN,key-release,$(PYTHON) tests/test_key_release.py)
t-sab-key-release:
	$(call RUN,sabotage-key-release,$(PYTHON) tests/test_key_release.py --sabotage)

t-helper-branches:
	$(call RUN,helper-branches,$(PYTHON) tests/test_helper_branches.py)
t-sab-helper-branches:
	$(call RUN,sabotage-helper-branches,$(PYTHON) tests/test_helper_branches.py --sabotage)
t-block-assembly:
	$(call RUN,block-assembly,$(PYTHON) tests/test_m68k_assembly.py)
t-sab-block-assembly:
	$(call RUN,sabotage-block-assembly,$(PYTHON) tests/test_m68k_assembly.py --sabotage)
t-oracle-exception-writes:
	$(call RUN,oracle-exception-writes,$(PYTHON) tests/test_oracle_exception_writes.py)
t-sab-oracle-exception-writes:
	$(call RUN,sabotage-oracle-exception-writes,$(PYTHON) tests/test_oracle_exception_writes.py --sabotage)
t-oracle-boundary:
	$(call RUN,oracle-boundary,$(PYTHON) tests/test_oracle_boundary.py)
t-sab-oracle-boundary:
	$(call RUN,sabotage-oracle-boundary,$(PYTHON) tests/test_oracle_boundary.py --sabotage)

t-dosbox-retf:
	$(call RUN,dosbox-retf,$(PYTHON) tests/test_dosbox_retf.py)
t-sab-dosbox-retf:
	$(call RUN,sabotage-dosbox-retf,$(PYTHON) tests/test_dosbox_retf.py --sabotage)

t-compact:
	$(call RUN,compact,$(PYTHON) tests/test_compact.py)

t-byteorder-entries:
	$(call RUN,byteorder-entries,$(PYTHON) tests/test_byteorder_entries.py)

t-carry-entries:
	$(call RUN,carry-entries,$(PYTHON) tests/test_carry_entries.py)

t-hunk-size:
	$(call RUN,hunk-size,$(PYTHON) tests/test_hunk_size.py)
t-ems:
	$(call RUN,ems,$(PYTHON) tests/test_ems.py)
t-sab-ems:
	$(call RUN,sabotage-ems,$(PYTHON) tests/test_ems.py --sabotage)
t-profile-tools:
	$(call RUN,profile-tools,$(PYTHON) tests/test_profile_tools.py)
t-replay-hooks:
	$(call RUN,replay-hooks,$(PYTHON) tests/test_replay_hooks.py)
t-sab-replay-hooks:
	$(call RUN,sabotage-replay-hooks,$(PYTHON) tests/test_replay_hooks.py --sabotage)
t-replay-events:
	$(call RUN,replay-events,$(PYTHON) tests/test_replay_events.py)
t-sab-replay-events:
	$(call RUN,sabotage-replay-events,$(PYTHON) tests/test_replay_events.py --sabotage)
t-dos-sda:
	$(call RUN,dos-sda,$(PYTHON) tests/test_dos_sda.py)
t-sab-dos-sda:
	$(call RUN,sabotage-dos-sda,$(PYTHON) tests/test_dos_sda.py --sabotage)
t-dos-search:
	$(call RUN,dos-search,$(PYTHON) tests/test_dos_search.py)
t-sab-dos-search:
	$(call RUN,sabotage-dos-search,$(PYTHON) tests/test_dos_search.py --sabotage)
t-machine-vectors:
	$(call RUN,machine-vectors,$(PYTHON) tests/test_machine_vectors.py)
t-sab-machine-vectors:
	$(call RUN,sabotage-machine-vectors,$(PYTHON) tests/test_machine_vectors.py --sabotage)
t-replay-run-isolation:
	$(call RUN,replay-run-isolation,$(PYTHON) tests/test_replay_run_isolation.py)
t-sab-replay-run-isolation:
	$(call RUN,sabotage-replay-run-isolation,$(PYTHON) tests/test_replay_run_isolation.py --sabotage)
t-amiga-file-sharing:
	$(call RUN,amiga-file-sharing,$(PYTHON) tests/test_amiga_file_sharing.py)
t-sab-amiga-file-sharing:
	$(call RUN,sabotage-amiga-file-sharing,$(PYTHON) tests/test_amiga_file_sharing.py --sabotage)
t-file-dates:
	$(call RUN,file-dates,$(PYTHON) tests/test_file_dates.py)
t-sab-file-dates:
	$(call RUN,sabotage-file-dates,$(PYTHON) tests/test_file_dates.py --sabotage)
t-mouse-irq:
	$(call RUN,mouse-irq,$(PYTHON) tests/test_mouse_irq.py)
t-mouse-scale:
	$(call RUN,mouse-scale,$(PYTHON) tests/test_mouse_scale.py)
t-sab-mouse-scale:
	$(call RUN,sabotage-mouse-scale,$(PYTHON) tests/test_mouse_scale.py --sabotage)
t-irq-in-service:
	$(call RUN,irq-in-service,$(PYTHON) tests/test_irq_in_service.py)
t-reglive:
	$(call RUN,reglive,$(PYTHON) tests/test_reglive.py)
t-smc-flow:
	$(call RUN,smc-flow,$(PYTHON) tests/test_smc_flow.py)
t-cell-cache:
	$(call RUN,cell-cache,$(PYTHON) tests/test_cell_cache.py)
t-sab-cell-cache:
	$(call RUN,sabotage-cell-cache,$(PYTHON) tests/test_cell_cache.py --sabotage)

t-cost-tools:
	$(call RUN,cost-tools,$(PYTHON) tests/test_cost_meter.py)
t-lint:
	$(call RUN,lint,$(PYTHON) -m translator.check lint)
t-decode:
	$(call RUN,decode,$(PYTHON) tests/test_decode.py)
# t-x86-<corpus>.<k>-of-<n>: one shard of a differential corpus
CORPUS = $(word 1,$(subst ., ,$*))
SHARD = $(subst -of-,/,$(word 2,$(subst ., ,$*)))
t-x86-%:
	$(call RUN,x86-$*,$(PYTHON) tests/x86_diff.py --only $(CORPUS) --shard $(SHARD))
t-m68k-%:
	$(call RUN,m68k-$*,$(PYTHON) tests/m68k_diff.py --only $(CORPUS) --shard $(SHARD))
# its x86 side is reused by the sabotage plants (tests/m68k_sabotage.py)
t-m68k-boundary.0-of-1:
	$(call RUN,m68k-boundary.0-of-1,$(PYTHON) tests/m68k_diff.py --only boundary --shard 0/1 \
		--record tmp/test/x86-side-boundary.pkl)
t-blocks: $(BLOCK_TESTS) ;
t-blocks.%:
	$(call RUN,blocks.$*,$(PYTHON) tests/m68k_blocks.py --shard $(subst -of-,/,$*))
t-guards:
	$(call RUN,guards,$(PYTHON) tests/test_guards.py)
t-host-%:
	$(call RUN_TRACE,host-$*,$(PYTHON) tests/host_run.py --milestone $*,tmp/pc-runs/ref-$*/trace)
t-hle-music-skip:
	$(call RUN_TRACE,hle-music-skip,$(PYTHON) tests/host_run.py --milestone m2-choose-side --music-skip --timeout 2400,tmp/pc-runs/ref-m2-choose-side/trace)
t-cov-%:
	$(call RUN_TRACE,host-$*,$(PYTHON) tests/host_run.py --table reference/coverage.csv --milestone $* --timeout $(if $(filter $*,$(HOST_LONG)),4800,2400),tmp/pc-runs/ref-$*/trace)
t-sab-x86:
	$(call RUN,sabotage-x86,$(PYTHON) tests/x86_sabotage.py)
# after the boundary run that records the x86 sides its plants replay (stale: all live, +8 min)
t-sab-m68k: t-m68k-boundary.0-of-1
	$(call RUN,sabotage-m68k,$(PYTHON) tests/m68k_sabotage.py)
t-sab-host:
	$(call RUN,sabotage-host,$(PYTHON) tests/host_run.py --sabotage --milestone m1b-logo)
# I6 stress mode (tests/irq_stress.py): recorded ticks injected asynchronously, seeds 1 and 2
IRQ_STRESS = m2-choose-side m4-demo-frames c13-me262-gunnery c27-campaign-flight
t-irq-stress-%:
	$(call RUN,irq-stress-$*,for s in 1 2; do $(PYTHON) tests/host_run.py $(if $(filter c%,$*),--table reference/coverage.csv) --milestone $* --stress $$s --timeout 4800 || exit 1; done)
t-sab-irq-stress:
	$(call RUN,sabotage-irq-stress,$(PYTHON) tests/host_run.py --sabotage --stress 1 --milestone m3-demo-flight)
test-irq-stress: host
	@$(MAKE) -s -k -j$(JOBS) $(IRQ_STRESS:%=t-irq-stress-%) t-sab-irq-stress

# Host image: the generated program and the runtime for tests/host_run.py.
# The shared toolchain (amiga/env.sh sets both; these are its defaults).
AMIGA_TOOLCHAIN ?= $(HOME)/.local/opt
VASM     ?= $(HOME)/.local/vasmm68k_mot
CROSS    = $(AMIGA_TOOLCHAIN)/bin/m68k-amiga-elf-
VASMELF  = $(VASM) -quiet -m68020 -Felf -x -nowarn=62
RT_CFLAGS = -m68020 -O2 -ffreestanding -nostdlib -fomit-frame-pointer \
	-fno-tree-loop-distribute-patterns -Wall -Wextra -Werror -Isrc/runtime -DSWOTL_SYNC
RUNTIME_C = $(wildcard src/runtime/*.c)
HOST_OBJ = build/host/host_s.o build/host/host.o build/host/rt_entry.o \
	$(patsubst src/runtime/%.c,build/host/%.o,$(RUNTIME_C)) build/host/program.o build/host/compute_projection.o build/host/compute_normalise.o build/host/compute_scenery.o build/host/compute_native.o

build/host/compute_scenery.o: src/runtime/compute_scenery.s
	@mkdir -p $(dir $@)
	$(VASMELF) -Isrc/runtime -o $@ $<

build/host/compute_normalise.o: src/runtime/compute_normalise.s
	@mkdir -p $(dir $@)
	$(VASMELF) -Isrc/runtime -o $@ $<

build/host/compute_projection.o: src/runtime/compute_projection.s
	@mkdir -p $(dir $@)
	$(VASMELF) -Isrc/runtime -o $@ $<

build/host/program.o: build/gen/program.s $(wildcard build/gen/*.s)
	@mkdir -p $(dir $@)
	cd build/gen && $(VASMELF) -DSWOTL_SYNC=1 -o ../host/program.o program.s

build/host/rt_entry.o: src/runtime/rt_entry.s src/runtime/compute_transform.s
	@mkdir -p $(dir $@)
	$(VASMELF) -Isrc/runtime -o $@ $<

build/host/host_s.o: src/platform/host/host.s
	@mkdir -p $(dir $@)
	$(VASMELF) -o $@ $<

build/host/host.o: src/platform/host/host.c src/runtime/runtime.h src/runtime/platform.h
	@mkdir -p $(dir $@)
	$(CROSS)gcc $(RT_CFLAGS) -c -o $@ $<

build/host/%.o: src/runtime/%.c src/runtime/runtime.h src/runtime/platform.h
	@mkdir -p $(dir $@)
	$(CROSS)gcc $(RT_CFLAGS) -c -o $@ $<

build/host/swotl.elf: $(HOST_OBJ)
	$(CROSS)ld -Ttext=0x10000 -e _start -o $@ $(HOST_OBJ)

host: gen-fresh build/host/swotl.elf

HOST_MILESTONES = m1-mode13h m1b-logo m2-choose-side m3-demo-flight
HOST_MILESTONES_ALL = $(HOST_MILESTONES) m4-demo-frames m5-player-flight m6-film-room m7-campaign
HOST_COVERAGE = c1-historical c2-german-school c3-custom c4-tour c5-records \
	c6-flight-keys c7-demo-dispatch c8-steep-bank c9-mouse-menu c10-campaign-weeks \
	c12-b17-bombing c13-me262-gunnery c15-p51-gunnery c16-p51d-gunnery \
	c17-p38-gunnery c18-p80-gunnery c19-fw190-gunnery c21-go229-gunnery \
	c24-custom-create c26-exit-usage c27-campaign-flight c28-me163-map-return \
	c29-he162-map-return c30-do335-map-return c31-map-briefing-return c32-historical-high-view \
	c33-b17-stations c34-custom-reload c35-custom-options c36-custom-flight c37-custom-roster c38-pilot-fighter c39-weapons-scroll \
	c40-map-aircraft c41-briefing-scroll c42-flight-aircraft c43-german-campaign c44-german-map c45-german-records c46-pilot-record c47-pilot-delete \
	c48-pilot-awards c49-german-awards \
	c50-campaign-abort c51-film-delete c53-tour-mission-end c54-film-views c55-tour-summary c57-film-reload c58-tour-end-map c59-tour-end-map-detail c60-tour-fate-dismiss c61-tour-end-status c52-campaign-loss c56-german-mission-end c62-tour-completed-record-view c63-tour-record-scroll c64-roster-scroll c65-pilot-long-list c66-flight-calibration c67-map-scale c68-map-aircraft-close c69-map-target-close c70-custom-friendly-end c71-custom-friendly-bailout c72-historical-end-v1 c73-p38-ground-end-v2 c74-flight-v1-close c75-campaign-setup-cancel c76-b17-gunner-auto c77-me262-flight3 c78-other-pilot-crash c79-inflight-change-orders c80-tour-briefing c81-pilot-damage c82-gunner-damage c83-program-disk-prompt c84-pilot-wing-damage c85-joystick-calibration c11-tour-mission c14-film-save c25-film-load
AMIGA_REPLAY_MILESTONES = m2-choose-side m5-player-flight c9-mouse-menu c66-flight-calibration c85-joystick-calibration
AMIGA_MILESTONE ?= m1b-logo
AMIGA_CPU ?= 68030
# EGA rows (docs/ecs-plan.md E5): the OCS switch on the AGA model; on an ECS
# setup (AMIGA_SETUP=a3000) the chipset selects it, the switch is harmless.
AMIGA_ARGS ?= $(if $(filter ega-%,$(AMIGA_MILESTONE)),OCS,)
AMIGA_CAPTURE = tmp/amiga-$(AMIGA_MILESTONE)
GATE_LAUNCH = $(if $(GATE_ISOLATED),$(PYTHON) "$(CURDIR)/tools/gate_launch.py",)

test-host: host
	@$(MAKE) -s -k -j$(JOBS) $(HOST_MILESTONES:%=t-host-%)

# EGA host lockstep (docs/ecs-plan.md E4, E7): the gate set (D7) is tools/ega_cover.py's
# greedy cover of EGA-only executed code over the final references; t-ega-cover checks it.
# HOST_EGA_EXCLUDED: known lockstep divergences (E8: c82 reads a stale stack slot, user 2026-11-05)
HOST_EGA_EXCLUDED = ega-c82-gunner-damage
HOST_EGA = ega-m1-mode0eh ega-m1b-logo ega-m2-choose-side ega-m4-demo-frames ega-m5-player-flight \
	ega-c78-other-pilot-crash ega-c11-tour-mission ega-c85-joystick-calibration ega-c31-map-briefing-return \
	ega-c81-pilot-damage ega-c67-map-scale ega-c12-b17-bombing ega-c33-b17-stations \
	ega-c8-steep-bank ega-c73-p38-ground-end-v2 ega-c24-custom-create ega-c52-campaign-loss \
	ega-c13-me262-gunnery ega-c32-historical-high-view
t-ega-cover:
	$(call RUN,ega-cover,$(PYTHON) tools/ega_cover.py --check "$(HOST_EGA)" --exclude "$(HOST_EGA_EXCLUDED)")
t-ega-%:
	$(call RUN_TRACE,host-ega-$*,$(PYTHON) tests/host_run.py --table reference/$(if $(filter m%,$*),milestones,coverage)-ega.csv --milestone ega-$* --timeout $(if $(filter m%,$*),2400,4800),tmp/pc-runs/ref-ega-$*/trace)
test-host-ega: host
	@$(MAKE) -s -k -j$(JOBS) t-ega-cover $(HOST_EGA:ega-%=t-ega-%)

# Long scenarios first: the tail of the R31 host-all run, c52 longest.
# More wall time accommodates contention; every endpoint/comparison is unchanged.
HOST_LONG = c52-campaign-loss c25-film-load c14-film-save c82-gunner-damage c78-other-pilot-crash
HOST_ORDERED = $(filter $(HOST_COVERAGE),$(HOST_LONG)) $(filter-out $(HOST_LONG),$(HOST_COVERAGE))
test-host-all: host
	@$(MAKE) -s -k -j$(JOBS) $(HOST_ORDERED:%=t-cov-%) $(HOST_MILESTONES_ALL:%=t-host-%) t-hle-music-skip

test-amiga: amiga host
	@mkdir -p $(AMIGA_CAPTURE)
	sed -e "s|@LABEL@|$$($(PYTHON) tests/host_run.py --label --milestone $(AMIGA_MILESTONE))|" \
		-e "s|@OUT@|../$(AMIGA_CAPTURE)|" amiga/milestone.gdb.in > $(AMIGA_CAPTURE)/fixture.gdb
	. amiga/env.sh && cd amiga && AMIGA_CPU=$(AMIGA_CPU) SWOTL_ARGS="$(AMIGA_ARGS)" $(GATE_LAUNCH) ./debug.sh "" "../$(AMIGA_CAPTURE)/fixture.gdb" 2>&1 | \
		tee ../$(AMIGA_CAPTURE)/gdb.log | sed -n 's/^SWOTL_REGS //p' > ../$(AMIGA_CAPTURE)/regs.txt
	grep -q '^SWOTL_MILESTONE_OK$$' $(AMIGA_CAPTURE)/gdb.log
	$(PYTHON) tests/host_run.py --milestone $(AMIGA_MILESTONE) --amiga $(AMIGA_CAPTURE)

# Each replay owns its image, capture directory and strictly claimed GDB port.
test-amiga-replay: host
	@$(MAKE) -s -k -j3 $(AMIGA_REPLAY_MILESTONES:%=t-amiga-replay-%)
# The OCS/ECS display (docs/ecs-plan.md E5) on EGA references.
AMIGA_REPLAY_EGA = ega-m1b-logo ega-m2-choose-side ega-m4-demo-frames ega-m5-player-flight ega-c9-mouse-menu
test-amiga-replay-ega: host
	@$(MAKE) -s -k -j3 $(AMIGA_REPLAY_EGA:%=t-amiga-replay-%)
t-amiga-replay-%:
	$(call RUN,amiga-replay-$*,. amiga/env.sh && $(PYTHON) tests/amiga_replay.py --milestone $*)
# The real-video check's plant: the old fetch window built in, on a pointer screen.
test-amiga-replay-plant: host
	$(call RUN,amiga-replay-plant,. amiga/env.sh && $(PYTHON) tests/amiga_replay.py --milestone c9-mouse-menu --plant fetch-window)
# The EGA pointer's plant (ecs-plan E8): sprite colour 30 black in the copper list only.
test-amiga-replay-ega-plant: host
	$(call RUN,amiga-replay-ega-plant,. amiga/env.sh && $(PYTHON) tests/amiga_replay.py --milestone ega-c9-mouse-menu --plant sprite-colour)

test-amiga-restore: amiga
	$(GATE_LAUNCH) bash amiga/restore_check.sh
test-amiga-keyboard: amiga
	$(GATE_LAUNCH) bash amiga/keyboard_check.sh
test-amiga-workbench: amiga amiga-release
	$(GATE_LAUNCH) bash amiga/workbench_check.sh

amiga: gen-fresh
	. amiga/env.sh && $(MAKE) -C amiga

# The bench's sync image (docs/irq-plan.md I8), in its own build directory:
# build/amiga-sync/out/SWotL.{elf,exe}.
amiga-sync: gen-fresh
	mkdir -p build/amiga-sync && ln -sf ../../amiga/Makefile build/amiga-sync/Makefile
	. amiga/env.sh && $(MAKE) -C build/amiga-sync REPO=../.. SYNC=1

# Release image: built in build/amiga-release with RELEASE=1 (the player's
# options only, amiga_platform.c), stripped to amiga/out/SWotL-release.exe.
# The WHDLoad test slaves' KEYS scripts run the diagnostic image, stripped
# too (WHDLoad's LoadSeg of the symbol hunks never returns): SWotL-diag.exe.
amiga-release: amiga
	mkdir -p build/amiga-release && ln -sf ../../amiga/Makefile build/amiga-release/Makefile
	. amiga/env.sh && $(MAKE) -C build/amiga-release REPO=../.. RELEASE=1
	@$(ELF2HUNK_PIN)
	$(ELF2HUNK) build/amiga-release/out/SWotL.elf amiga/out/SWotL-release.exe -s
	$(PYTHON) tools/hunk_size.py --release-of build/amiga-release/out/SWotL.exe amiga/out/SWotL-release.exe
	$(ELF2HUNK) amiga/out/SWotL.elf amiga/out/SWotL-diag.exe -s
	$(PYTHON) tools/hunk_size.py --release-of amiga/out/SWotL.exe amiga/out/SWotL-diag.exe >/dev/null

smoke-release: amiga-release
	. amiga/env.sh && SWOTL_RELEASE=1 SWOTL_ELF="$(CURDIR)/build/amiga-release/out/SWotL.elf" amiga/debug.sh "" "$(CURDIR)/amiga/diag_smoke.gdb" "$(CURDIR)/amiga/out/SWotL-release.exe" | grep -q '^SWOTL_SMOKE_OK'

whdload:
	$(MAKE) -C whdload all test smoke boot-test load-test memfree memfree-512k campaign tour

# tools/run_whdload.py: the persistent drawer tmp/whdload-run/<setup>; RUN_ARGS as its options.
# Builds only what is out of date: G1's header check without --regen (stale build/gen
# fails: run make gen), the release image when its ELF changed, the slave when its
# source changed. make amiga-release and make whdload keep their full checks.
run-whdload:
	@$(PYTHON) -m translator.check gen
	@. amiga/env.sh && $(MAKE) -s -C amiga && mkdir -p build/amiga-release \
		&& ln -sf ../../amiga/Makefile build/amiga-release/Makefile && $(MAKE) -s -C build/amiga-release REPO=../.. RELEASE=1
	@if [ ! amiga/out/SWotL-release.exe -nt build/amiga-release/out/SWotL.elf ]; then $(ELF2HUNK_PIN); \
		$(ELF2HUNK) build/amiga-release/out/SWotL.elf amiga/out/SWotL-release.exe -s \
		&& $(PYTHON) tools/hunk_size.py --release-of build/amiga-release/out/SWotL.exe amiga/out/SWotL-release.exe; fi
	@if [ ! build/whdload/SWotL.slave -nt whdload/SWotLSlave.s ] || [ ! build/whdload/SWotL.slave -nt whdload/Makefile ]; then \
		$(MAKE) -C whdload all; fi
	@. amiga/env.sh && $(PYTHON) tools/run_whdload.py $(RUN_ARGS)

# tools/test_whdload.py: Kickstart 3.1 A1200 and A600 + RTB, WHDLoad, ref/ and TFH_RSC; OCS/ECS
# setups as ecs-plan E9 (SWotL512K on 512 KB Chip).
test-whdload: whdload amiga-release
	. amiga/env.sh && for m in smoke boot load; do $(PYTHON) tools/test_whdload.py --mode $$m || exit 1; done
	. amiga/env.sh && $(PYTHON) tools/test_whdload.py --mode run
	. amiga/env.sh && $(PYTHON) tools/test_whdload.py --mode run --tfh
	. amiga/env.sh && $(PYTHON) tools/test_whdload.py --mode run --analog
	. amiga/env.sh && $(PYTHON) tools/test_whdload.py --mode run --ocs
	. amiga/env.sh && for s in a3000 a500+-020 "a500+-020 --tfh"; do \
		$(PYTHON) tools/test_whdload.py --mode run --setup $$s || exit 1; done
	. amiga/env.sh && for o in "" --tfh --no-sfx; do \
		$(PYTHON) tools/test_whdload.py --mode run --setup a500-020 --slave build/whdload/SWotL512K.slave $$o || exit 1; done
	. amiga/env.sh && for s in "a1200-030" "a1200-030 --whdload-mmu" "a1200-040" "a1200-060"; do \
		$(PYTHON) tools/test_whdload.py --mode run --setup $$s || exit 1; done
	. amiga/env.sh && for t in Campaign Tour; do for s in a1200 a1200-060; do \
		$(PYTHON) tools/test_whdload.py --mode run --slave build/whdload/$${t}Test.slave --exe amiga/out/SWotL-diag.exe \
		--ticks 15000 --setup $$s || exit 1; done; done

install-data:
	. amiga/env.sh && $(MAKE) -C tools/install-data all amiga

# tools/install-data/test_install.py: ACC images, the DOS ACC install, TFH_RSC.
test-install-data:
	. amiga/env.sh && $(MAKE) -C tools/install-data test

# Release from committed sources only; never a diagnostic build. Writes the full
# archive, the whdload.de one (no SWotL executable) and dist/SWotL.
RELEASE_VERSION = $$(cat VERSION)
release:
	@git diff --quiet HEAD && test -z "$$(git status --porcelain --untracked-files=no)" || \
		{ echo "release needs a clean tree: commit or stash first"; exit 1; }
	$(MAKE) amiga-release whdload install-data
	$(PYTHON) tools/originals.py --check
	$(PYTHON) tools/package_release.py amiga/out/SWotL-release.exe dist
	$(PYTHON) tools/check_release.py dist

release-check:
	$(PYTHON) tools/check_release.py dist

# GitHub: the full archive and the executable, from the tagged HEAD.
github-release: release-check
	@git rev-parse -q --verify "refs/tags/$(RELEASE_VERSION)" >/dev/null || \
		{ echo "tag the release commit first"; exit 1; }
	@[ "$$(git rev-parse "$(RELEASE_VERSION)^{commit}")" = "$$(git rev-parse HEAD)" ] || \
		{ echo "HEAD is not the commit tagged $(RELEASE_VERSION)"; exit 1; }
	@mkdir -p build
	$(PYTHON) tools/check_release.py --notes > build/release-notes.md
	gh release create $(RELEASE_VERSION) dist/SWotL-$(RELEASE_VERSION).lha dist/SWotL \
		--title $(RELEASE_VERSION) --notes-file build/release-notes.md --verify-tag

test-release-installer: whdload amiga-release install-data
	. amiga/env.sh && $(PYTHON) tools/test_release_installer.py

# The installed SWotL.info started by Workbench (Wing Commander 2 c520443): the installer
# from the current build into $(RELEASE_INSTALLED) (game data: local only; --keep replaces
# the drawer), then the release image from its data/ on the 68030 with 8 MiB Fast until
# m1b-logo's label (amiga/workbench.gdb.in).
RELEASE_INSTALLED = tmp/release-workbench
test-release-workbench: amiga-release whdload install-data
	mkdir -p $(RELEASE_INSTALLED)
	. amiga/env.sh && $(PYTHON) tools/test_release_installer.py fresh --keep $(RELEASE_INSTALLED)/SWotL
	sed -e "s|@LABEL@|$$($(PYTHON) tests/host_run.py --label --milestone m1b-logo)|" \
		amiga/workbench.gdb.in > $(RELEASE_INSTALLED)/workbench.gdb
	. amiga/env.sh && cd amiga && FSUAE_RUN=../$(RELEASE_INSTALLED)/run AMIGA_CPU=68030 FAST_KB=8192 \
		SWOTL_WORKBENCH_DRAWER=../$(RELEASE_INSTALLED)/SWotL SWOTL_ELF=../build/amiga-release/out/SWotL.elf \
		nice -n 10 ./debug.sh "" ../$(RELEASE_INSTALLED)/workbench.gdb 2>&1 | tee ../$(RELEASE_INSTALLED)/gdb.log
	grep -q '^SWOTL_WORKBENCH_OK$$' $(RELEASE_INSTALLED)/gdb.log

size: amiga
	$(PYTHON) tools/hunk_size.py amiga/out/SWotL.exe

smoke: amiga
	. amiga/env.sh && $(GATE_LAUNCH) amiga/debug.sh "" "$(CURDIR)/amiga/diag_smoke.gdb" | grep -q '^SWOTL_SMOKE_OK'

# Step gates (docs/speed-plan.md §2): test first (it writes build/gen and the
# host image), then the others at once. Build the Amiga image before its
# three independent checks; replays follow them. Each
# logs to tmp/gates/<gate>.log and prints its result and seconds. They run
# at nice GATES_NICE so the machine stays responsive (0: normal priority).
GATES_NICE ?= 10
GATE = @mkdir -p tmp/gates; s=$$(date +%s); \
	if nice -n $(GATES_NICE) $(MAKE) -s $(2) $(1) > tmp/gates/$(1).log 2>&1; \
	then r=ok; else r=FAIL; fi; echo "$(1) $$r $$(( $$(date +%s) - s ))s"; [ $$r = ok ]

gates:
	$(call GATE,test)
	@$(MAKE) -s -k -j3 g-sabotage g-host-all g-fsuae

g-sabotage:
	$(call GATE,test-sabotage)
g-host-all:
	$(call GATE,test-host-all)
g-fsuae:
	@nice -n $(GATES_NICE) $(MAKE) -s amiga
	@$(MAKE) -s -k -j3 g-amiga g-smoke g-restore
	$(call GATE,test-amiga-replay)
	$(call GATE,test-amiga-replay-plant)
g-amiga:
	$(call GATE,test-amiga,-o amiga -o host GATE_ISOLATED=1)
g-smoke:
	$(call GATE,smoke,-o amiga GATE_ISOLATED=1)
g-restore:
	$(call GATE,test-amiga-restore,-o amiga GATE_ISOLATED=1)

clean:
	$(MAKE) -C amiga clean

t-sab-profile-tools:
	$(call RUN,sabotage-profile-tools,$(PYTHON) tests/test_profile_tools.py --sabotage)

t-align-convergence:
	$(call RUN,align-convergence,$(PYTHON) tests/test_align_convergence.py)
t-sab-align-convergence:
	$(call RUN,sabotage-align-convergence,$(PYTHON) tests/test_align_convergence.py --sabotage)

t-sab-cost-tools:
	$(call RUN,sabotage-cost-tools,$(PYTHON) tests/cost_tools_sabotage.py)

t-sound-hooks:
	$(call RUN,sound-hooks,$(PYTHON) tests/test_sound_hooks.py)
t-pointer-static:
	$(call RUN,pointer-static,$(PYTHON) tools/pointer_static.py)
t-sab-pointer-static:
	$(call RUN,sabotage-pointer-static,$(PYTHON) tests/test_pointer_static.py)
t-pointer-model:
	$(call RUN,pointer-model,$(PYTHON) tests/test_pointer_model.py)
t-sab-pointer-model:
	$(call RUN,sabotage-pointer-model,$(PYTHON) tests/test_pointer_model.py --sabotage)
# The read-ahead for the game's files (src/platform/amiga/file_buffer.c) against a
# memory file with dos.library's semantics.
t-file-buffer:
	$(call RUN,file-buffer,$(PYTHON) tests/test_file_buffer.py)
t-sab-file-buffer:
	$(call RUN,sabotage-file-buffer,$(PYTHON) tests/test_file_buffer.py --sabotage)
t-sab-sound-hooks:
	$(call RUN,sabotage-sound-hooks,$(PYTHON) tests/test_sound_hooks.py --sabotage)

t-audio:
	$(call RUN,audio,$(PYTHON) tests/test_audio.py)
t-sab-audio:
	$(call RUN,sabotage-audio,$(PYTHON) tests/test_audio.py --sabotage)

t-load-image:
	$(call RUN,load-image,$(PYTHON) tests/test_load_image.py)
t-sab-load-image:
	$(call RUN,sabotage-load-image,$(PYTHON) tests/test_load_image.py --sabotage)

t-host-launch:
	$(call RUN,host-launch,$(PYTHON) tests/test_host_launch.py)
t-sab-host-launch:
	$(call RUN,sabotage-host-launch,$(PYTHON) tests/test_host_launch.py --sabotage)

t-fixture-inputs:
	$(call RUN,fixture-inputs,$(PYTHON) tests/test_fixture_inputs.py)
t-sab-fixture-inputs:
	$(call RUN,sabotage-fixture-inputs,$(PYTHON) tests/test_fixture_inputs.py --sabotage)

t-host-replay-visits:
	$(call RUN,host-replay-visits,$(PYTHON) tests/test_host_replay_visits.py)
t-sab-host-replay-visits:
	$(call RUN,sabotage-host-replay-visits,$(PYTHON) tests/test_host_replay_visits.py --sabotage)

t-rep-replay:
	$(call RUN,rep-replay,$(PYTHON) tests/test_rep_replay.py)
t-sab-rep-replay:
	$(call RUN,sabotage-rep-replay,$(PYTHON) tests/test_rep_replay.py --sabotage)
t-rep-lowering:
	$(call RUN,rep-lowering,$(PYTHON) tests/test_rep_lowering.py)
t-sab-rep-lowering:
	$(call RUN,sabotage-rep-lowering,$(PYTHON) tests/test_rep_lowering.py --sabotage)

# Exact original gameport recording and diagnostic-only replay.
t-joystick:
	$(call RUN,joystick-cli,$(PYTHON) tests/test_joystick_cli.py)
	$(call RUN,joystick-link,$(PYTHON) tests/test_joystick_link.py)
	$(call RUN,joystick-replay,$(PYTHON) tests/test_joystick_replay.py)
	$(call RUN,joystick-events,$(PYTHON) tests/test_joystick_events.py)
	$(call RUN,gameport,$(PYTHON) tests/test_gameport.py)
	$(call RUN,joystick-recorder,$(PYTHON) tests/test_joystick_recorder.py)
t-sab-joystick:
	$(call RUN,sabotage-joystick-cli,$(PYTHON) tests/test_joystick_cli.py --sabotage)
	$(call RUN,sabotage-joystick-link,$(PYTHON) tests/test_joystick_link.py --sabotage)
	$(call RUN,sabotage-joystick-replay,$(PYTHON) tests/test_joystick_replay.py --sabotage)
	$(call RUN,sabotage-joystick-events,$(PYTHON) tests/test_joystick_events.py --sabotage)
	$(call RUN,sabotage-gameport,$(PYTHON) tests/test_gameport.py --sabotage)
	$(call RUN,sabotage-joystick-recorder,$(PYTHON) tests/test_joystick_recorder.py --sabotage)

build/host/compute_native.o: src/runtime/compute_native.s src/runtime/compute_sprite.s src/runtime/compute_line.s src/runtime/compute_raster.s src/runtime/compute_edge.s src/runtime/compute_opl.s src/runtime/compute_classify.s src/runtime/compute_ground.s src/runtime/compute_terrain.s src/runtime/compute_polygons.s src/runtime/compute_ega.s build/gen/equates.i
	@mkdir -p $(dir $@)
	$(VASMELF) -Isrc/runtime -Ibuild/gen -o $@ $<

t-sprite-packet:
	$(call RUN,sprite-packet,$(PYTHON) tests/test_sprite_packet.py --generated --predecessors)
t-sab-sprite-packet:
	$(call RUN,sabotage-sprite-packet,$(PYTHON) tests/test_sprite_packet.py --sabotage)

t-line-pixels:
	$(call RUN,line-pixels,$(PYTHON) tests/test_line_pixels.py --generated --predecessors)
t-sab-line-pixels:
	$(call RUN,sabotage-line-pixels,$(PYTHON) tests/test_line_pixels.py --sabotage)

t-priority-search:
	$(call RUN,priority-search,$(PYTHON) tests/test_priority_search.py --generated)
t-sab-priority-search:
	$(call RUN,sabotage-priority-search,$(PYTHON) tests/test_priority_search.py --sabotage)

t-rasterize:
	$(call RUN,rasterize,$(PYTHON) tests/test_rasterize.py --generated --native --predecessors)
t-sab-rasterize:
	$(call RUN,sabotage-rasterize,$(PYTHON) tests/test_rasterize.py --sabotage)
t-edge-submit:
	$(call RUN,edge-submit,$(PYTHON) tests/test_edge_submit.py --generated --native)
t-sab-edge-submit:
	$(call RUN,sabotage-edge-submit,$(PYTHON) tests/test_edge_submit.py --sabotage)
t-terrain-select:
	$(call RUN,terrain-select,$(PYTHON) tests/test_terrain_select.py --generated --native)
t-sab-terrain-select:
	$(call RUN,sabotage-terrain-select,$(PYTHON) tests/test_terrain_select.py --sabotage)
t-terrain-polygons:
	$(call RUN,terrain-polygons,$(PYTHON) tests/test_terrain_polygons.py --generated --native)
t-sab-terrain-polygons:
	$(call RUN,sabotage-terrain-polygons,$(PYTHON) tests/test_terrain_polygons.py --sabotage)
t-ground-vertices:
	$(call RUN,ground-vertices,$(PYTHON) tests/test_ground_vertices.py --generated --native)
t-sab-ground-vertices:
	$(call RUN,sabotage-ground-vertices,$(PYTHON) tests/test_ground_vertices.py --sabotage)

t-ega-convert:
	$(call RUN,ega-convert,$(PYTHON) tests/test_ega_convert.py)
t-sab-ega-convert:
	$(call RUN,sabotage-ega-convert,$(PYTHON) tests/test_ega_convert.py --sabotage)
t-ega-model:
	$(call RUN,ega-model,$(PYTHON) tests/test_ega_model.py)
t-sab-ega-model:
	$(call RUN,sabotage-ega-model,$(PYTHON) tests/test_ega_model.py --sabotage)
t-opl-delay:
	$(call RUN,opl-delay,$(PYTHON) tests/test_opl_delay.py)
t-sab-opl-delay:
	$(call RUN,sabotage-opl-delay,$(PYTHON) tests/test_opl_delay.py --sabotage)

t-irq-footprint:
	$(call RUN,irq-footprint,$(PYTHON) tests/test_irq_footprint.py)
t-sab-irq-footprint:
	$(call RUN,sabotage-irq-footprint,$(PYTHON) tests/test_irq_footprint.py --sabotage)
