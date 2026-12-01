; Copy-free 68030 kernel, mode network (c2p_reversed.py from Kalms'
; c2p1x1_8_c5_030_2.s) for the game's display: plane stride 8000.
BPLX	EQU	320
BPLY	EQU	200
BPLSIZE	EQU	8000
	include	"c2p030n.s"
	section	bss,bss	; the final prefetch past the pass-1 buffer is the caller's (bench.cpp)
	ds.l	1
