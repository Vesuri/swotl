; Prerendered effects' inner loop (fm_paula.c fx_run): m samples of one
; channel added to mix, the C loop's arithmetic exactly (a test: fm_effect
; with it on the 68020 core equals the C build). With FM_EFFECT_FIXES (port.h) each
; sample is shifted right by the mix's shift and the modulator's feedback runs at the
; chip's rate (two more modulator samples an output sample). Registers: d0/d1
; modulator/carrier phase (the 10-bit index in the high word), d2/a5 the modulator's last
; two outputs (FM_EFFECT_FIXES: a5/a6, sign-extended as loaded, their roles swapped by each
; sample, d2 the mix's end), d4/d5 the increments (with FM_EFFECT_FIXES the modulator's a chip
; sample's with feedback), d6 the feedback shift, a1/a2 the waves (sign at bit 13), a3/a4 the
; exponent tables at each operator's attenuation, a0/a6 mix and its end. fx_peak_asm: the
; mix's peak and |sample| sum (FM_EFFECT_FIXES).

	include	"port_entry.i"

	xdef	fx_run_asm
	ifmacrod FM_EFFECT_FIXES
	xdef	fx_peak_asm
	endif

	ifmacrod FM_EFFECT_FIXES
; One modulator sample, its output sign-extended into \2 (the older output, so the newer from
; then on): \1 the newer before it. With feedback (\3 1) (\1 + \2) >> sh on the phase.
	macro	FXMOD
	ifne	\3
	move.l	\1,d7			; (prev1 + prev2) >> sh
	add.l	\2,d7
	asr.l	d6,d7
	move.l	d0,d3
	swap	d3
	add.w	d3,d7
	else
	move.l	d0,d7
	swap	d7
	endif
	and.w	#$3ff,d7
	move.w	(a1,d7.w*2),d7		; modulator
	movea.w	(a3,d7.w*2),\2
	add.l	d4,d0
	endm

; One output sample: \1 feedback on, \2 connection (1: the operators added, 0: FM), \3 the shift,
; \4/\5 the newer and older modulator outputs at its start (the newer at its end \5 with
; feedback, three modulator samples, else \5 too: one).
	macro	FXSAMPLE
	FXMOD	\4,\5,\1
	move.l	d1,d3
	swap	d3
	ifeq	\2
	add.w	\5,d3			; FM: the modulator's output on the carrier's phase
	endif
	and.w	#$3ff,d3
	move.w	(a2,d3.w*2),d3		; carrier
	move.w	(a4,d3.w*2),d3
	ifne	\2
	add.w	\5,d3
	endif
	ifne	\3
	asr.w	#\3,d3			; the mix's shift
	endif
	add.w	d3,(a0)+
	ifne	\1
	FXMOD	\5,\4,1			; the loop at the chip's rate: its other two samples
	FXMOD	\4,\5,1
	endif
	add.l	d5,d1
	endm

; \1 feedback on, \2 connection, \3 the shift: two samples a pass (a5/a6 the modulator's
; outputs, their roles swapped by each sample), d2 the mix's end.
	macro	FXLOOP
.l\@:
	FXSAMPLE \1,\2,\3,a5,a6
	cmpa.l	d2,a0
	beq	.odd
	FXSAMPLE \1,\2,\3,a6,a5
	cmpa.l	d2,a0
	bne	.l\@
	bra	.even
	endm

	else
; \1 feedback on, \2 connection (1: the operators added, 0: FM)
	macro	FXLOOP
.l\@:
	ifne	\1
	move.l	a5,d7			; (prev1 + prev2) >> sh
	add.l	d2,d7
	asr.l	d6,d7
	move.l	d0,d3
	swap	d3
	add.w	d3,d7
	else
	move.l	d0,d7
	swap	d7
	endif
	and.w	#$3ff,d7
	move.w	(a1,d7.w*2),d7		; modulator
	movea.l	d2,a5
	move.w	(a3,d7.w*2),d2
	ext.l	d2
	move.l	d1,d3
	swap	d3
	ifeq	\2
	add.w	d2,d3			; FM: the modulator's output on the carrier's phase
	endif
	and.w	#$3ff,d3
	move.w	(a2,d3.w*2),d3		; carrier
	move.w	(a4,d3.w*2),d3
	ifne	\2
	add.w	d2,d3
	endif
	add.w	d3,(a0)+
	add.l	d4,d0
	add.l	d5,d1
	cmpa.l	a6,a0
	bne.s	.l\@
	bra	.done
	endm

	endif

	section	.text,code

; void fx_run_asm(struct fx_channel *x, int16_t *mix, uint32_t m,
;                 const uint16_t *wm, const uint16_t *wc, const int16_t *em,
;                 const int16_t *ec, uint32_t im, uint32_t ic, uint32_t sh,
;                 uint32_t mode)    mode: (shift * 2 + feedback on) * 2 + connection
;                                   (FM_EFFECT_FIXES), else feedback on * 2 + connection
ARGS	equ	4+11*4
fx_run_asm:
	movem.l	d2-d7/a2-a6,-(a7)
	move.l	ARGS+8(a7),d7
	beq	.none
	ifmacrod FM_EFFECT_FIXES
	movea.l	ARGS+0(a7),a6
	movem.l	(a6),d0-d1/a5-a6	; pm, pc, prev1 (the newer), prev2
	movea.l	ARGS+4(a7),a0
	movem.l	ARGS+12(a7),a1-a4	; wm, wc, em, ec
	movem.l	ARGS+28(a7),d4-d6	; im, ic, sh
	lea	(a0,d7.l*2),a3
	move.l	a3,d2			; the mix's end
	movea.l	ARGS+20(a7),a3
	move.l	ARGS+40(a7),d7
	jmp	.mode(pc,d7.l*4)
.mode:	bra.w	.m0
	bra.w	.m1
	bra.w	.m2
	bra.w	.m3
	bra.w	.m4
	bra.w	.m5
	bra.w	.m6
	bra.w	.m7
	bra.w	.m8
	bra.w	.m9
	bra.w	.m10
	bra.w	.m11
.m0:	FXLOOP	0,0,0
.m1:	FXLOOP	0,1,0
.m2:	FXLOOP	1,0,0
.m3:	FXLOOP	1,1,0
.m4:	FXLOOP	0,0,1
.m5:	FXLOOP	0,1,1
.m6:	FXLOOP	1,0,1
.m7:	FXLOOP	1,1,1
.m8:	FXLOOP	0,0,2
.m9:	FXLOOP	0,1,2
.m10:	FXLOOP	1,0,2
.m11:	FXLOOP	1,1,2
.odd:	exg	a5,a6			; an odd count: the roles swapped
.even:	movea.l	ARGS+0(a7),a1
	movem.l	d0-d1/a5-a6,(a1)
	movem.l	(a7)+,d2-d7/a2-a6
	rts
	else
	movea.l	ARGS+0(a7),a6
	movem.l	(a6),d0-d2/a5		; pm, pc, prev1, prev2
	movea.l	ARGS+4(a7),a0
	movem.l	ARGS+12(a7),a1-a4	; wm, wc, em, ec
	movem.l	ARGS+28(a7),d4-d6	; im, ic, sh
	lea	(a0,d7.l*2),a6
	move.l	ARGS+40(a7),d7
	beq	.fm
	subq.l	#1,d7
	beq	.add
	subq.l	#1,d7
	beq	.fbfm
	FXLOOP	1,1
.fbfm:	FXLOOP	1,0
.add:	FXLOOP	0,1
.fm:	FXLOOP	0,0
	endif
.done:
	movea.l	ARGS+0(a7),a6
	movem.l	d0-d2/a5,(a6)
.none:
	movem.l	(a7)+,d2-d7/a2-a6
	rts

	ifmacrod FM_EFFECT_FIXES
; uint32_t fx_peak_asm(const int16_t *b, uint32_t n, uint32_t *peak): the sum of |b[0..n)|
; (n 1-65536), *peak raised to the largest (fm_paula.c fm_effect's loop exactly).
fx_peak_asm:
	movem.l	d2-d3,-(a7)
	movea.l	12(a7),a0
	move.l	16(a7),d1
	movea.l	20(a7),a1
	move.l	(a1),d2			; the peak
	moveq	#0,d0			; the sum
	moveq	#0,d3
	subq.l	#1,d1
.p:	move.w	(a0)+,d3		; the high word stays 0
	bpl.s	.a
	neg.w	d3
.a:	cmp.l	d2,d3
	bls.s	.s
	move.l	d3,d2
.s:	add.l	d3,d0
	dbra	d1,.p
	move.l	d2,(a1)
	movem.l	(a7)+,d2-d3
	rts
	endif
