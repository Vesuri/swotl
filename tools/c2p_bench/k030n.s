; Copy-free 68030 kernel, mode network (reversed_kernel.py from Kalms'
; c2p1x1_8_c5_030_2.s) for the game's display: plane stride 8000.
BPLX	EQU	320
BPLY	EQU	200
BPLSIZE	EQU	8000
	include	"c2p030n.s"
	section	bss,bss
	ds.l	1
