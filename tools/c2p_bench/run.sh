#!/usr/bin/env bash
# Run the C2P bench (README.md) on one machine and save its results block.
#   tools/c2p_bench/run.sh [SETUP] OUT.bin    SETUP: fsuae_common AMIGA_SETUP, default a1200-030
# Inputs: CAPTURE (default tmp/c2p/capture: pNN.vram, pNN.rect). Work dir tmp/c2p/run-SETUP-PID.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
. "$ROOT/amiga/env.sh"
. "$FSUAE_COMMON"
SETUP="${1:-a1200-030}"
OUT="$(cd "$(dirname "${2:?OUT.bin}")" && pwd)/$(basename "$2")"
CAPTURE="${CAPTURE:-$ROOT/tmp/c2p/capture}"
EXE="$ROOT/build/c2p_bench/bench.exe" ELF="$ROOT/build/c2p_bench/bench.elf"
[ -f "$EXE" ] || { echo "build first: make -C tools/c2p_bench"; exit 1; }
mkdir -p "$ROOT/tmp/c2p" && cd "$ROOT/tmp/c2p" || exit 1
export AMIGA_SETUP="$SETUP" FSUAE_RUN="run-$SETUP-$$" DEBUG=1 SOUND=0 WINDOW="${WINDOW:-back}"
# MMU models need the fixed build (tools/test_whdload.py does the same).
case "$SETUP" in a1200-0[346]0|a3000*) FSUAE="$FSUAE_MMU" ;; esac
RUN="$FSUAE_RUN"; DH0="$RUN/dh0"; DH1="$RUN/dh1"
mkdir -p "$DH0/s" "$DH1" "$RUN/state"
printf 'cd dh1:\nbench\n' > "$DH0/s/startup-sequence"
cp -f "$EXE" "$DH1/bench"
cp -f "$CAPTURE"/p*.vram "$CAPTURE"/p*.rect "$DH1/"

fsuae_claim_port || exit 1
fsuae_options || exit 1
FSUAE_LOG="$RUN/fsuae.log" fsuae_launch --hard_drive_0="$DH0" --hard_drive_1="$DH1" \
  --remote_debugger_trigger=bench --state_dir="$RUN/state"
for i in $(seq 1 60); do
  kill -0 "$FSUAE_PID" 2>/dev/null || { echo "FS-UAE exited early; see $RUN/fsuae.log"; exit 1; }
  lsof -nP -iTCP:"$DEBUG_PORT" -sTCP:LISTEN >/dev/null 2>&1 && break
  sleep 1
done
cat > "$RUN/bench.gdb" <<EOF
set pagination off
set confirm off
set remotetimeout 90
target remote 127.0.0.1:$DEBUG_PORT
$( [ -n "${DUMP:-}" ] && printf 'break bench_dump\ncontinue\ndump binary memory %s dump_planes dump_planes+64000\nquit\n' "$RUN/planes.bin")
break bench_done
continue
dump binary value $RUN/results.bin results
printf "BENCH_DONE\n"
quit
EOF
# gdb runs in tmp/c2p (its dump takes no path with spaces).
# A deadline outside gdb (headless-fsuae: a hung client never quits itself).
( sleep "${DEADLINE:-900}"; kill "$FSUAE_PID" 2>/dev/null ) &
WATCH=$!
m68k-amiga-elf-gdb -q -batch -x "$RUN/bench.gdb" "$ELF"
STATUS=$?
kill "$WATCH" 2>/dev/null
fsuae_stop
[ -n "${DUMP:-}" ] && [ -s "$RUN/planes.bin" ] && mv "$RUN/planes.bin" "$OUT" && rm -rf "$RUN" && exit 0
[ -s "$RUN/results.bin" ] && mv "$RUN/results.bin" "$OUT" && rm -rf "$RUN" && exit "$STATUS"
echo "no results; see $ROOT/tmp/c2p/$RUN" >&2
exit 1
