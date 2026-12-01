# C2P bench inputs (tools/c2p_bench/README.md), from amiga/:
#   ./debug.sh "" ../tools/c2p_bench/capture.gdb
# The attract demo's flyby (perf_flyby.gdb's start, drawn frame 12), then 40 presents: at each plat_present entry the guest view
# (reversed guest bytes, as perf_flyby.gdb) and the rectangle list.
set pagination off
set confirm off
break RPL_031E6
continue
delete breakpoints
break R_044E2
set $n = 0
while $n < 12
  continue
  set $n = $n + 1
end
delete breakpoints
break plat_present
set $k = 0
while $k < 40
  continue
  set $r = *(unsigned int *)($sp + 8)
  set $c = *(int *)($sp + 12)
  set $g = *(unsigned char **)&rt_guest - 0xa0000
  eval "dump binary memory ../tmp/c2p/capture/p%02d.vram %u %u", $k, $g-63999, $g+1
  eval "dump binary memory ../tmp/c2p/capture/p%02d.rect %u %u", $k, $r, $r + 8 * $c
  eval "dump binary memory ../tmp/c2p/capture/p%02d.frame %u %u", $k, *(unsigned int *)($sp + 4), *(unsigned int *)($sp + 4) + 64000
  printf "PRESENT %d rects %d field %d\n", $k, $c, amiga_frames
  set $k = $k + 1
end
detach
quit
