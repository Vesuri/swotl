# Queued-display audit. Filled in by display_audit.sh; @OUT@ is relative
# to amiga/. Expected pixels are captured from guest RAM at plat_present,
# never from the converted bitmap, with the presented frame (the view as
# passed, reversed, and the pointer's patch: its box, then its pixels; zeros
# for none) and the pointer state (rt_pointer) for the sprites; palette-only
# queues keep that snapshot.
# EGA (amiga_ega_planes set, ecs-plan E8): page 0 of the model's four planes
# (16,000 bytes each, plane-major as the presented frame) at plat_present_ega,
# the attribute palette with the DAC.
set pagination off
set confirm off
set $n = 0
set $last = 0
set $k = 0
set $queued = 0
set $conversions = 0
break *rt_stop
commands
  silent
  x/s *(char **)($sp+4)
  detach
  quit 1
end
break *plat_present
commands
  silent
  set $n = $n + 1
  if $n >= $last + 20
    set $g = *(unsigned char **)&rt_guest - 0xa0000
    dump binary memory @OUT@/latest.bin $g-63999 $g+1
    set $f = *(char **)($sp+4)
    dump binary memory @OUT@/latest-frame.bin $f-64000 $f
    set $pp = *(unsigned short **)($sp+16)
    if $pp
      dump binary memory @OUT@/latest-patch.bin $pp $pp+4
      set $px = *(char **)($pp+4)
      append binary memory @OUT@/latest-patch.bin $px $px+($pp[2]-$pp[0])*($pp[3]-$pp[1])
    else
      shell cp @OUT@/nopatch.bin @OUT@/latest-patch.bin
    end
    set $pt = (char *)amiga_pointer_state
    dump binary memory @OUT@/latest-pointer.bin $pt $pt+amiga_pointer_bytes
  end
  continue
end
break *plat_present_ega
commands
  silent
  set $n = $n + 1
  if $n >= $last + 20
    set $e = *(unsigned char **)amiga_ega_planes
    dump binary memory @OUT@/latest.bin $e $e+16000
    append binary memory @OUT@/latest.bin $e+0x10000 $e+0x10000+16000
    append binary memory @OUT@/latest.bin $e+0x20000 $e+0x20000+16000
    append binary memory @OUT@/latest.bin $e+0x30000 $e+0x30000+16000
    set $f = *(char **)($sp+4)
    dump binary memory @OUT@/latest-frame.bin $f $f+64000
    shell cp @OUT@/nopatch.bin @OUT@/latest-patch.bin
    set $pt = (char *)amiga_pointer_state
    dump binary memory @OUT@/latest-pointer.bin $pt $pt+amiga_pointer_bytes
  end
  continue
end
break *c2p030n
commands
  silent
  set $p0 = (unsigned char *)amiga_bitmap.Planes[0]
  if (unsigned char *)$a1 >= $p0 && (unsigned char *)$a1 < $p0 + 64000
    printf "DISPLAY_AUDIT writing shown bitmap\n"
    detach
    quit 1
  end
  set $conversions = $conversions + 1
  continue
end
break *c2p1x1_8_c5_bm
commands
  silent
  set $target = (struct BitMap *)$a1
  if $target->Planes[0] == amiga_bitmap.Planes[0]
    printf "DISPLAY_AUDIT writing shown bitmap\n"
    detach
    quit 1
  end
  set $conversions = $conversions + 1
  continue
end
break *amiga_display_queued
commands
  silent
  set $queued = *(unsigned int *)($sp+4)
  if $n >= $last + 20
    shell cp @OUT@/latest.bin @OUT@/queued.bin
    shell cp @OUT@/latest-frame.bin @OUT@/queued-frame.bin
    shell cp @OUT@/latest-patch.bin @OUT@/queued-patch.bin
    shell cp @OUT@/latest-pointer.bin @OUT@/queued-pointer.bin
    dump binary memory @OUT@/queued.dac rt_dac rt_dac+768
    if amiga_ega_planes
      set $r = (char *)amiga_ega_regs
      dump binary memory @OUT@/queued.regs $r $r+amiga_ega_regs_bytes
    end
  end
  continue
end
break *amiga_display_shown
commands
  silent
  if *(unsigned int *)($sp+4) != $queued || amiga_display_late || amiga_display_line >= 16 || amiga_sprite_late
    printf "HANDOFF serial=%u queued=%u line=%u late=%u sprite_late=%u present=%d field=%d\n", *(unsigned int *)($sp+4), $queued, amiga_display_line, amiga_display_late, amiga_sprite_late, $n, amiga_frames
    printf "DISPLAY_AUDIT bad handoff serial or beam deadline\n"
    detach
    quit 1
  end
  if $n >= $last + 20
    set $last = $n
    set $bm = &amiga_bitmap
    set $q = $bm->BytesPerRow * 200
    eval "shell cp @OUT@/queued.bin @OUT@/%02d-chunky.bin", $k
    eval "shell cp @OUT@/queued.dac @OUT@/%02d-dac.bin", $k
    eval "shell cp @OUT@/queued-frame.bin @OUT@/%02d-frame.bin", $k
    eval "shell cp @OUT@/queued-patch.bin @OUT@/%02d-patch.bin", $k
    eval "shell cp @OUT@/queued-pointer.bin @OUT@/%02d-pointer.bin", $k
    if amiga_ega_planes
      eval "shell cp @OUT@/queued.regs @OUT@/%02d-regs.bin", $k
    end
    set $s = (char *)amiga_sprites
    eval "dump binary memory @OUT@/%02d-sprites.bin %u %u", $k, $s, $s+144
    set $i = 0
    set $np = amiga_ega_planes ? 4 : 8
    while $i < $np
      set $p = (unsigned char *)$bm->Planes[$i]
      eval "dump binary memory @OUT@/%02d-plane%d.bin %u %u", $k, $i, $p, $p+$q
      set $i = $i + 1
    end
    set $c = (char *)amiga_colours
    eval "dump binary memory @OUT@/%02d-colours.bin %u %u", $k, $c, $c+sizeof(amiga_colours)
    printf "AUDIT %d present %d field %d bpr %d\n", $k, $n, amiga_frames, $bm->BytesPerRow
    printf "HANDOFF serial=%u line=%u late=%u sprite_late=%u stolen=%d\n", $queued, amiga_display_line, amiga_display_late, amiga_sprite_late, amiga_sprite_stolen
    set $k = $k + 1
    if $k == 40
      printf "TICKS posted=%u async=%u held=%u runs=%u bios=%u pending=%u running=%u\n", amiga_ticks, amiga_ticks_async, amiga_ticks_held, rt_irq0_runs, rt_irq0_bios, (unsigned char)(rt_irq_tail - irq_head), rt_irq0_running
      # Ticks held by the effect capture (sound-plan R1) are never delivered.
      # This VBI may preempt a tick between cia_tick's mask drop and
      # rt_irq0_enter: posted, rt_irq0_running set, not yet counted as run.
      set $handled = rt_irq0_runs + rt_irq0_bios + amiga_ticks_held
      if amiga_ticks < $handled || amiga_ticks > $handled + (unsigned char)(rt_irq_tail - irq_head) + rt_irq0_running || amiga_ticks_async == 0
        printf "DISPLAY_AUDIT_TICKS posted ticks not handled, or none run at once\n"
        detach
        quit 1
      end
      printf "DISPLAY_AUDIT_OK captures=%u conversions=%u\n", $k, $conversions
      detach
      quit 0
    end
  end
  continue
end
continue
