# C2P bench (README.md). Needs the game's Amiga objects: make -C amiga first.
#   . amiga/env.sh && make -C tools/c2p_bench
REPO     = ../..
AMIGA    = $(REPO)/amiga
SRC      = $(REPO)/src/platform/amiga
FW       = $(SRC)/framework
SHARE   ?= $(HOME)/.local/share/amiga
CC       = m68k-amiga-elf-gcc
VASM     = vasmm68k_mot
SDKDIR   = $(abspath $(dir $(shell which $(CC)))../m68k-amiga-elf/sys-include)
OUT      = $(REPO)/build/c2p_bench
CPPFLAGS = -g -m68020 -msoft-float -O2 -nostdlib -fomit-frame-pointer -fno-tree-loop-distribution -ffunction-sections -fdata-sections \
	-Wall -Wextra -Werror -Wno-volatile-register-var -fno-rtti -fno-exceptions -fno-use-cxa-atexit \
	-std=gnu++17 -fpermissive -Wno-write-strings -Wno-unused-parameter -Wno-sign-compare \
	-include "$(FW)/SASCCompat.h" -I"$(FW)" -I"$(FW)/compat-include" -I"$(SRC)"
VASMFLAGS = -m68020 -Felf -quiet -x -no-opt -nowarn=62 -I"$(SDKDIR)" -I"$(SHARE)/kalms-c2p"
GAME_OBJ = $(addprefix $(AMIGA)/obj/,start.o gcc8_c_support.o gcc8_a_support.o GCCRuntime.o \
	framework_amiga_hardware.o framework_bitmap.o framework_copper_list.o c2p1x1_8_c5_bm.o memory.o)

all: $(OUT)/bench.exe

$(OUT):
	mkdir -p $@
$(OUT)/bench.o: bench.cpp $(OUT)/dump-$(DUMP_AT) | $(OUT)
	$(CC) $(CPPFLAGS) $(if $(DUMP_AT),-DDUMP_AT="$(DUMP_AT)") -c -o $@ $<
$(OUT)/dump-$(DUMP_AT): | $(OUT)
	rm -f $(OUT)/dump-*; touch $@
$(OUT)/k030.o: k030.s $(SHARE)/kalms-c2p/c2p1x1_8_c5_030_2.s | $(OUT)
	$(VASM) $(VASMFLAGS) -o $@ $<
$(OUT)/c2p030s.s $(OUT)/c2p030n.s: $(OUT)/c2p030%.s: ../c2p_reversed.py $(SHARE)/kalms-c2p/c2p1x1_8_c5_030_2.s | $(OUT)
	python3 ../c2p_reversed.py $(SHARE)/kalms-c2p/c2p1x1_8_c5_030_2.s $@ --mode $(if $(filter s,$*),swap,network)
$(OUT)/k030%.o: k030%.s $(OUT)/c2p030%.s | $(OUT)
	$(VASM) $(VASMFLAGS) -I$(OUT) -o $@ $<
$(OUT)/bench.elf: $(GAME_OBJ) $(OUT)/bench.o $(OUT)/k030.o $(OUT)/k030s.o $(OUT)/k030n.o
	$(CC) $(CPPFLAGS) -Wl,--emit-relocs,--gc-sections,-Ttext=0 $^ -o $@
$(OUT)/bench.exe: $(OUT)/bench.elf
	elf2hunk $< $@ -s >/dev/null || { rm -f $@; exit 1; }
.PHONY: all
