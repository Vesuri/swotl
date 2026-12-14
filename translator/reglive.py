"""Conservative DX liveness within one basic block.

Unknown instructions/runtime boundaries read DX. The 186+ three-operand imul
writes only its destination. All block entries/exits keep
the ordinary register contract. No profile observations participate in proof.
"""
from .decode import Imm, Mem, Reg

EXPLICIT_READERS = frozenset({'push', 'xchg', 'add', 'adc', 'sub', 'sbb', 'and',
    'or', 'xor', 'cmp', 'test', 'inc', 'dec', 'neg', 'not', 'rol', 'ror', 'rcl',
    'rcr', 'shl', 'shr', 'sar', 'nop'})


def touches_dx(operand):
    return (isinstance(operand, Reg) and operand.name in ('dx', 'dh', 'dl') or
            isinstance(operand, Mem) and 'dx' in (operand.base, operand.index))


def transfer_dx(i, live, context):
    if context.vram:
        return True
    if i.op == 'cwd':
        return False
    if i.op == 'imul' and len(i.operands) == 3:  # 186+ imul r16,r/m16,imm: no DX:AX
        dest = i.operands[0]
        full = dest.name == 'dx'
        return touches_dx(i.operands[1]) or live and not full
    if i.op in ('mul', 'imul'):
        return any(touches_dx(o) for o in i.operands) or (live if i.width == 8 else False)
    if i.op in ('mov', 'lea', 'pop'):
        dest = i.operands[0]
        read = any(touches_dx(o) for o in i.operands[1:])
        full = isinstance(dest, Reg) and dest.name == 'dx' and i.width == 16
        return read or live and not full
    if i.op in EXPLICIT_READERS:
        return live or any(touches_dx(o) for o in i.operands)
    # In particular, division can trap: its handler observes the input DX.
    return True


def dead_dx(insns, leaders, contexts):
    result, live = [False] * len(insns), True
    for k in reversed(range(len(insns))):
        if k + 1 in leaders:
            live = True
        result[k] = not live
        live = transfer_dx(insns[k], live, contexts[k])
    return result


# Instructions that leave BP unchanged unless BP is their destination (region.writes_bp)
# and whose fall-through is the next instruction: no unconditional transfer, trap or
# runtime call (a conditional jump's taken edge enters a block leader, which resets).
BP_KEEP = frozenset({'jcc', 'jcxz', 'loop', 'loope', 'loopne', 'mov', 'add', 'adc', 'sub', 'sbb', 'and', 'or', 'xor', 'cmp',
    'test', 'inc', 'dec', 'neg', 'not', 'rol', 'ror', 'rcl', 'rcr', 'shl', 'shr', 'sar',
    'push', 'lea', 'cbw', 'cwd', 'xchg', 'les', 'lds', 'movs', 'stos', 'lods', 'cmps',
    'scas', 'clc', 'stc', 'cmc', 'cld', 'std', 'nop', 'mul', 'imul', 'pop'})


def bp_consts(insns, resets, contexts):
    """BP's value at entry to each instruction where a `mov bp,imm16` earlier in
    the block set it and nothing since may have changed it (None elsewhere). A
    video-memory store's row marking (Ctx.vram) keeps the guest registers.
    `resets`: indices other code reaches or has code placed before them."""
    from .region import writes_bp
    result, known = [None] * len(insns), None
    for k, i in enumerate(insns):
        if k in resets:
            known = None
        result[k] = known
        c = contexts[k]
        if i.op == 'mov' and isinstance(i.operands[0], Reg) and i.operands[0].name == 'bp' \
                and isinstance(i.operands[1], Imm) and not c.reloc:
            known = i.operands[1].value & 0xFFFF
        elif writes_bp(i) or i.op not in BP_KEEP or i.rep or c.rep_hook:
            known = None
    return result
