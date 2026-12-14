# elf2hunk: AmigaXDev's patched converter (make setup; port-toolchain.md "Deterministic stripped
# HUNK padding"): the bundled one leaves a trailing padding word uninitialised, so two runs on
# one ELF differed (8 bytes of SWotL.exe, 2026-12-14). Pinned by its hash; ELF2HUNK overridable.
AMIGA_SHARE ?= $(HOME)/.local/share/amiga
ELF2HUNK ?= $(AMIGA_SHARE)/elf2hunk-fixed
ELF2HUNK_SHA256 ?= 763f1b1f5b30a682a713551881b2abe7f90a136b53c458421ae93733be4065f2
# a recipe line's prefix: fails unless ELF2HUNK is the pinned build
ELF2HUNK_PIN = echo '$(ELF2HUNK_SHA256)  $(ELF2HUNK)' | shasum -a 256 -c --status || \
	{ echo '$(ELF2HUNK): not the pinned elf2hunk-fixed (AmigaXDev make setup)' >&2; exit 1; }
