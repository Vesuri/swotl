# SWOTL — Amiga cross-build (m68k-amiga-elf-gcc), A1200 68020/AGA.
#
#   . ./env.sh && make   — build out/SWotL.exe
#   make clean           — remove obj/ and out/
#   ./run.sh             — boot in FS-UAE (A1200, Kickstart 3.1)
#   ./debug.sh [ROM] [fixture.gdb] — source-level debug via the FS-UAE GDB stub
#
# Code lives under $(REPO)/src; this directory holds only build infrastructure.

OUT      = out/SWotL
CC       = m68k-amiga-elf-gcc
AS       = m68k-amiga-elf-as
VASM     = vasmm68k_mot
OBJDUMP  = m68k-amiga-elf-objdump
PYTHON   = python3
SDKDIR   = $(abspath $(dir $(shell which $(CC)))../m68k-amiga-elf/sys-include)
SUPPORT  = $(abspath $(dir $(shell which $(CC)))../../support)
REPO      = ..
AMIGA_PYLIB ?= $(HOME)/.local/share/amiga/pylib
AMIGA_SRC = $(REPO)/src/platform/amiga
FRAMEWORK = $(AMIGA_SRC)/framework
RUNTIME   = $(REPO)/src/runtime
# AmigaXDev's shared DOS audio (src/audio/VENDOR); its port_config.h is in AMIGA_SRC
AUDIO     = $(REPO)/src/audio
GEN       = $(REPO)/build/gen

CCFLAGS  = -g -MP -MMD -m68020 -msoft-float -O2 -nostdlib \
	-fomit-frame-pointer -fno-tree-loop-distribution \
	-ffunction-sections -fdata-sections -Wall -Wextra -Werror \
	-Wno-volatile-register-var
CPPFLAGS = $(CCFLAGS) -fno-rtti -fno-exceptions -fno-use-cxa-atexit -fcheck-new \
	-std=gnu++17 -fpermissive -Wno-write-strings -Wno-pointer-arith \
	-Wno-ignored-qualifiers -Wno-sign-compare \
	-Wno-parentheses -Wno-unused-parameter \
	-include "$(FRAMEWORK)/SASCCompat.h" \
	-I"$(FRAMEWORK)" -I"$(FRAMEWORK)/compat-include" -I"$(AMIGA_SRC)" -I"$(RUNTIME)" -I"$(AUDIO)"
ASFLAGS  = -mcpu=68020 -g --register-prefix-optional -I"$(SDKDIR)"
VASMFLAGS = -m68020 -Felf -quiet -x -no-opt -nowarn=62 -I"$(SDKDIR)" -Iobj
# Generated code: vasm picks branch sizes (translator/emit.py output, never edited).
VASMGEN  = -m68020 -Felf -quiet -x -nowarn=62
# The source-annotated listing out/SWotL.s only on request (LISTING=1), as X-Wing's: nothing
# reads it, and objdump -S took 101 of 103 s of a relink (MEASURED 2026-12-14).
LISTING ?=
include $(REPO)/amiga/elf2hunk.mk
LDFLAGS  = -Wl,--emit-relocs,--gc-sections,-Ttext=0,-Map=$(OUT).map

# start.o first: DOS enters the first hunk at offset 0, and the link check below
# holds _start there.
OBJECTS = obj/start.o obj/main.o obj/SWotL.o obj/Input.o obj/Pointer.o obj/Audio.o obj/GCCRuntime.o \
	obj/framework_amiga_hardware.o obj/framework_bitmap.o \
	obj/framework_copper_list.o obj/framework_palette24.o \
	obj/gcc8_c_support.o obj/gcc8_a_support.o obj/memory.o obj/version.o \
	obj/amiga_platform.o obj/file_buffer.o obj/tfh_paula.o obj/fm_paula.o obj/paula_out.o obj/fm_effect_run.o obj/amiga_run.o obj/c2p1x1_8_c5_bm.o obj/c2p_view.o obj/rt_entry.o \
	$(patsubst $(RUNTIME)/%.c,obj/rt_%.o,$(wildcard $(RUNTIME)/*.c)) obj/program.o obj/compute_projection.o obj/compute_normalise.o obj/compute_scenery.o obj/compute_native.o

# Sync image (docs/irq-plan.md I8): the generated sync-point checks and the
# runtime's sync mode (no tick at the CIA interrupt, keys as IRQ1), for the bench
# (make amiga-sync) and every replay image. Production has neither.
ifneq ($(SYNC)$(REPLAY),)
CCFLAGS += -DSWOTL_SYNC
VASMGEN += -DSWOTL_SYNC=1
endif

# Release image (make amiga-release): the player's options only, no diagnostic
# arguments or tool types (amiga_platform.c).
ifneq ($(RELEASE),)
CCFLAGS += -DSWOTL_RELEASE
endif

# Diagnostic image is built in a separate working directory by the replay test.
ifneq ($(REPLAY),)
CCFLAGS += -DSWOTL_REPLAY -I"$(REPLAY)"
# A planted display fault the replay's real-video check must catch.
ifneq ($(PLANT),)
CCFLAGS += -DSWOTL_PLANT_$(PLANT)
endif
VASMFLAGS += -DSWOTL_REPLAY=1
OBJECTS += obj/replay_c.o obj/replay_s.o
ifneq ($(wildcard $(REPLAY)/joystick_data.h),)
OBJECTS += obj/joystick_replay.o
LDFLAGS += -Wl,--wrap=rt_port_in,--wrap=rt_port_out
obj/joystick_replay.o: $(REPO)/tests/joystick_replay.c $(REPLAY)/joystick_data.h | obj
	$(CC) $(CCFLAGS) -ffreestanding -I"$(RUNTIME)" -c -o $@ $<
endif
obj/replay_c.o: $(REPO)/tests/amiga_replay.c $(REPLAY)/replay_data.h | obj
	$(CC) $(CCFLAGS) -ffreestanding -I"$(RUNTIME)" -c -o $@ $<
obj/replay_s.o: $(REPO)/tests/amiga_replay.s | obj
	$(VASM) $(VASMFLAGS) -o $@ $<
endif

.DEFAULT_GOAL := all
.PHONY: all clean verify-runtime
# Never leave a truncated executable that looks up to date after elf2hunk fails.
.DELETE_ON_ERROR:

all: $(OUT).exe

obj out:
	mkdir -p $@

verify-runtime: obj/gcc8_c_support.o
	PYTHONPATH='$(AMIGA_PYLIB)' $(PYTHON) -m amigaxdev.dos.verify_amiga_runtime $(OBJDUMP) $<

obj/start.o: $(AMIGA_SRC)/start.c | obj
	$(CC) $(CCFLAGS) -ffreestanding -c -o $@ $<

obj/main.o: $(REPO)/src/main.cpp | obj
	$(CC) $(CPPFLAGS) -c -o $@ $<

obj/SWotL.o: $(AMIGA_SRC)/SWotL.cpp | obj
	$(CC) $(CPPFLAGS) -c -o $@ $<

obj/Pointer.o: $(AMIGA_SRC)/Pointer.cpp | obj
	$(CC) $(CPPFLAGS) -c -o $@ $<

obj/Audio.o: $(AMIGA_SRC)/Audio.cpp | obj
	$(CC) $(CPPFLAGS) -c -o $@ $<

obj/Input.o: $(AMIGA_SRC)/Input.cpp | obj
	$(CC) $(CPPFLAGS) -c -o $@ $<

obj/GCCRuntime.o: $(AMIGA_SRC)/GCCRuntime.cpp | obj
	$(CC) $(CPPFLAGS) -c -o $@ $<

obj/framework_amiga_hardware.o: $(FRAMEWORK)/AmigaHardware.cpp | obj
	$(CC) $(CPPFLAGS) -c -o $@ $<

obj/framework_bitmap.o: $(FRAMEWORK)/Bitmap.cpp | obj
	$(CC) $(CPPFLAGS) -c -o $@ $<

obj/framework_copper_list.o: $(FRAMEWORK)/CopperList.cpp | obj
	$(CC) $(CPPFLAGS) -c -o $@ $<

obj/framework_palette24.o: $(FRAMEWORK)/Palette24Bit.cpp | obj
	$(CC) $(CPPFLAGS) -c -o $@ $<

obj/gcc8_c_support.o: $(SUPPORT)/gcc8_c_support.c Makefile | obj
	# Runtime implementations must not be folded into calls to themselves.
	# Its _start loses main's result and the Workbench message: start.c's runs.
	$(CC) $(CCFLAGS) -fno-builtin -Dmemcpy=swotl_support_memcpy -Dmemset=swotl_support_memset \
		-D_start=swotl_unused_shared_start -c -o $@ $<

obj/gcc8_a_support.o: $(SUPPORT)/gcc8_a_support.s | obj
	$(AS) $(ASFLAGS) -o $@ $<

obj/memory.o: $(AMIGA_SRC)/memory.s | obj
	$(VASM) $(VASMFLAGS) -o $@ $<

obj/amiga_platform.o: $(AMIGA_SRC)/amiga_platform.c | obj
	$(CC) $(CCFLAGS) -ffreestanding -I"$(RUNTIME)" -I"$(AMIGA_SRC)" -c -o $@ $<

obj/file_buffer.o: $(AMIGA_SRC)/file_buffer.c $(AMIGA_SRC)/file_buffer.h | obj
	$(CC) $(CCFLAGS) -ffreestanding -c -o $@ $<

obj/tfh_paula.o: $(AMIGA_SRC)/tfh_paula.c | obj
	$(CC) $(CCFLAGS) -ffreestanding -I"$(AMIGA_SRC)" -I"$(AUDIO)" -c -o $@ $<

obj/fm_paula.o: $(AUDIO)/fm_paula.c | obj
	$(CC) $(CCFLAGS) -ffreestanding -I"$(AMIGA_SRC)" -I"$(AUDIO)" -DFM_EFFECT_ASM -c -o $@ $<

obj/paula_out.o: $(AUDIO)/paula_out.c | obj
	$(CC) $(CCFLAGS) -ffreestanding -I"$(AMIGA_SRC)" -I"$(AUDIO)" -c -o $@ $<

obj/fm_effect_run.o: $(AUDIO)/fm_effect_run.s $(AMIGA_SRC)/port_entry.i | obj
	$(VASM) $(VASMFLAGS) -I"$(AMIGA_SRC)" -o $@ $<

obj/amiga_run.o: $(AMIGA_SRC)/amiga_run.s | obj
	$(VASM) $(VASMFLAGS) -o $@ $<

obj/c2p1x1_8_c5_bm.o: $(AMIGA_SRC)/c2p1x1_8_c5_bm.s | obj
	$(VASM) $(VASMFLAGS) -o $@ $<

obj/c2p030n.s: $(REPO)/tools/c2p_reversed.py $(AMIGA_SRC)/c2p1x1_8_c5_030_2.s | obj
	$(PYTHON) $< $(AMIGA_SRC)/c2p1x1_8_c5_030_2.s $@

obj/c2p_view.o: $(AMIGA_SRC)/c2p_view.s obj/c2p030n.s | obj
	$(VASM) $(VASMFLAGS) -o $@ $<

obj/rt_%.o: $(RUNTIME)/%.c | obj
	$(CC) $(CCFLAGS) -ffreestanding -I"$(RUNTIME)" -c -o $@ $<

obj/rt_entry.o: $(RUNTIME)/rt_entry.s $(RUNTIME)/compute_transform.s | obj
	$(VASM) $(VASMFLAGS) -I"$(RUNTIME)" -o $@ $<

obj/compute_scenery.o: $(RUNTIME)/compute_scenery.s | obj
	$(VASM) $(VASMFLAGS) -I"$(RUNTIME)" -o $@ $<

obj/compute_normalise.o: $(RUNTIME)/compute_normalise.s | obj
	$(VASM) $(VASMFLAGS) -I"$(RUNTIME)" -o $@ $<

obj/compute_projection.o: $(RUNTIME)/compute_projection.s | obj
	$(VASM) $(VASMFLAGS) -I"$(RUNTIME)" -o $@ $<

obj/program.o: $(GEN)/program.s $(wildcard $(GEN)/*.s) | obj
	$(VASM) $(VASMGEN) -I"$(GEN)" -o $@ $<

obj/version.o: $(AMIGA_SRC)/version.s | obj
	$(AS) $(ASFLAGS) -o $@ $<

$(OUT).elf: $(OBJECTS) | out verify-runtime
	$(CC) $(CCFLAGS) $(LDFLAGS) $(OBJECTS) -o $@
	@test "$$($(OBJDUMP) -t $@ | awk '$$NF == "_start" && $$4 == ".text" { print $$1 }')" = 00000000 || \
		{ echo "_start is not at the hunk start" >&2; rm -f $@; exit 1; }
	@# L104: m68k GCC aligns 32-bit data to 2; a misaligned longword costs a
	@# second 68020 bus cycle and unrelated edits move neighbours. Even-sized
	@# .data/.bss objects of 4 bytes or more are declared __attribute__((aligned(4))).
	@$(OBJDUMP) -t $@ | awk '/ O \.(data|bss)/ && $$5 !~ /[13579bdf]$$/ && $$5 !~ /^0+2?$$/ && \
		$$1 ~ /[26ae]$$/ { print "audit: misaligned " $$NF " at " $$1 " (aligned(4))" > "/dev/stderr"; bad = 1 } \
		END { exit bad }' || { rm -f $@; exit 1; }
	@# A restart's DMA-off window (paula_out.c between its DMACON writes) waits in
	@# plat_paula_wait, which must poll VHPOSR (a non-volatile poll compiled to
	@# nothing: 0.91 on a 68040).
	@$(OBJDUMP) -d -C --no-show-raw-insn $@ | awk '/<plat_paula_wait>:/ { f = 1; next } \
		f && /^$$/ { exit } f && /dff006/ { w = 1 } END { exit !w }' || \
		{ echo "Audio.cpp plat_paula_wait: no VHPOSR poll" >&2; rm -f $@; exit 1; }
	$(if $(LISTING),$(OBJDUMP) --disassemble --no-show-raw-ins -S $@ > $(OUT).s 2>/dev/null || true)

$(OUT).exe: $(OUT).elf
	@$(ELF2HUNK_PIN)
	$(ELF2HUNK) $< $@

clean:
	$(RM) -r obj out

-include obj/*.d

obj/compute_native.o: $(RUNTIME)/compute_native.s $(RUNTIME)/compute_sprite.s $(RUNTIME)/compute_line.s $(RUNTIME)/compute_raster.s $(RUNTIME)/compute_edge.s $(RUNTIME)/compute_opl.s $(RUNTIME)/compute_classify.s $(RUNTIME)/compute_ground.s $(RUNTIME)/compute_terrain.s $(RUNTIME)/compute_polygons.s $(RUNTIME)/compute_ega.s $(GEN)/equates.i | obj
	$(VASM) $(VASMFLAGS) -I"$(RUNTIME)" -I"$(GEN)" -o $@ $<
