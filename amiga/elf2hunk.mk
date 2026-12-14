# elf2hunk: AmigaXDev's patched converter (make setup; port-toolchain.md "Deterministic stripped
# HUNK padding"): the bundled one leaves a trailing padding word uninitialised, so two runs on
# one ELF differed (8 bytes of SWotL.exe, 2026-12-14). Pinned by its hash; ELF2HUNK overridable.
AMIGA_SHARE ?= $(HOME)/.local/share/amiga
ELF2HUNK ?= $(AMIGA_SHARE)/elf2hunk-fixed
ELF2HUNK_SHA256 ?= dec2eb973ef7c6e7e70340b33753bd351b3a80772c94d0a5597aaaff94724ec6
# a recipe line's prefix: fails unless ELF2HUNK is the pinned build
ELF2HUNK_PIN = echo '$(ELF2HUNK_SHA256)  $(ELF2HUNK)' | shasum -a 256 -c --status || \
	{ echo '$(ELF2HUNK): not the pinned elf2hunk-fixed (AmigaXDev make setup)' >&2; exit 1; }
