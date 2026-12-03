; The display's C2P (SWotL.cpp): c2p030n, derived at build time by
; tools/c2p_reversed.py from Mikael Kalms' Public Domain c2p1x1_8_c5_030_2
; (c2p1x1_8_c5_030_2.s, unmodified from the Kalms C2P collection, normal/),
; for the VGA display: 320x200, plane stride 8000. It reads the guest view as
; the runtime holds it, byte-reversed (platform.h plat_present).
BPLX	EQU	320
BPLY	EQU	200
BPLSIZE	EQU	8000
	include	"c2p030n.s"
