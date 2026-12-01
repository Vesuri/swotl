; Kalms c2p1x1_8_c5_030_2, unmodified ($AMIGA_SHARE/kalms-c2p, pinned in
; AmigaXDev manifest/kalms-c2p.sha256), for the game's display: plane stride
; 8000 (320x200), whole view at most.
BPLX	EQU	320
BPLY	EQU	200
BPLSIZE	EQU	8000
	include	"c2p1x1_8_c5_030_2.s"
	section	bss,bss
	ds.l	1			; the final prefetch stays inside BSS (KalmsC2PRect.s)
