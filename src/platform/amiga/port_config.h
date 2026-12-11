/* SWOTL's audio options for AmigaXDev's shared DOS audio (src/audio/, VENDOR;
 * PORT.md "Audio (audio/)"). Only the audio's: SWOTL keeps a runtime of its own. */
#ifndef SWOTL_PORT_CONFIG_H
#define SWOTL_PORT_CONFIG_H

/* SPAZ's timer: PIT divisor 5041 (236.7 Hz); output samples a tick FM_EFFECT_RATE / that rate */
#define FM_EFFECT_TICK_NUM 5041u
#define FM_EFFECT_TICK_DEN 72u
#define FM_EFFECT_TAIL_TICKS 474u          /* release tail after the last write, 2 s at most */
#define FM_EFFECT_TICK_HZ (1193182.0 / 5041.0)
#define FM_EFFECT_FIXES 1                  /* FM_EFFECT_VERSION 3: sfx.cache rebuilds once */
#define FM_EFFECT_ATTACK_END 1
#define FM_EFFECT_SHORT_FADE 0   /* 1 cut effect 38 while Nuked still sounds (t-fm-effect: tail -34.2 dB, faded) */
#define FM_STATICS_ALIGNED 1               /* L104: long-aligned tables */
#define FM_LEVEL_SHIFT 5                   /* full scale, as SWOTL's own re-hoster */
#define FM_RESERVE_SLOTS 1                 /* SPAZ effect slot v owns OPL channels 3v..3v+2 (TFH) */
#define FM_LOOP_INDEX 1
/* file_buffer.c and sb_play.c are not built: SWOTL keeps its own read-ahead, no Sound Blaster */

#endif
