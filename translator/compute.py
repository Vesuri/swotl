"""Admission and emission for opt-in compute HLE rows (native compute).

This defines an interface, not any native implementation. The reachable graph,
including callees, proves admission; annotation claims are not a proof.
"""
from typing import NamedTuple

from .lower import LowerError


def forbidden(p, n, ports=False, device=False):
    """Diagnostic hooks (REP slices too), sync points other than loop heads (the
footprint proof: the row would meet the IRQ0 handler's footprint) and external effects; with
`ports`, a port write (port_write) is no effect. A `row-access` sync point is one the
proof admitted by a row's excludes (the native declines every entry that could make
it); like the loop heads, it leaves the sync set once the row is admitted. With
`device` (a device row: a frame driver's, hle.csv kind `device`), every port write
is no effect: the native reproduces the device model's state."""
    return (n in p.diagnostic_hooks or n in getattr(p, 'diagnostic_reps', {}) or
            getattr(p, 'sync', {}).get(n, 'loop') not in ('loop', 'row-access') or
            effect(p, n, device) and not (ports and port_write(p, n)))


def admitted(p, row, n):
    """hle.csv syncs: a sync access the owner admitted in this row, in its root flow only,
and nothing else forbidden there (the reference takes no interrupt inside the row once
re-recorded)."""
    return (n in getattr(p, 'compute_syncs', {}).get(row, ()) and
            getattr(p, 'sync', {}).get(n) == 'access' and not effect(p, n) and
            n not in p.diagnostic_hooks and n not in getattr(p, 'diagnostic_reps', {}))


def port_write(p, n):
    """OUT DX,AL, the one effect a row declaring `ports` (hle.csv) may hold
in its root. The native declines unless DX is a declared port and makes the
write through the generated path (rt_out8) once, with the last value: a
declared port is a register write whose effect is its device state, last
write wins, and the row is atomic to the interrupt, so nothing sees
the values between."""
    i = p.node_insn(n)
    return (i.op == 'out' and n[1] not in p.units[n[0]].manager_calls and
            [getattr(o, 'name', None) for o in i.operands] == ['dx', 'al'])


def effect(p, n, device=False):
    """Runtime, device and interrupt-control effects: outside every contract.
A REP is no effect; in a device row (`device`), neither is an OUT."""
    i = p.node_insn(n)
    return (n[1] in p.units[n[0]].manager_calls or
            (i.op == 'out' and not device) or
            i.op in {'in', 'int', 'int3', 'into', 'iret', 'hlt',
                     'cli', 'sti', 'popf'} or
            (i.op in {'mov', 'pop'} and i.operands and
             getattr(i.operands[0], 'name', None) == 'ss'))


DIVIDES = {'div', 'idiv', 'aam'}


def successors(p, n):
    """p.succ without the divide-fault edge: the native declines before it."""
    int0 = getattr(p, 'int0', None)
    if int0 is not None and p.node_insn(n).op in DIVIDES:
        return [t for t in p.succ[n] if t != int0]
    return p.succ[n]


CALLS = {'call', 'callf'}
RETURNS = {'ret', 'retf'}
UNKNOWN, SMC = 'unknown', 'smc'     # emit's indirect and cell-walk successors


def predecessors(p) -> dict:
    """node -> the nodes that continue to it: p.succ's edges (a call's to its targets) and
    each call's to its return site."""
    preds: dict = {}
    for m, ss in p.succ.items():
        for x in ss:
            if isinstance(x, tuple):
                preds.setdefault(x, set()).add(m)
    for m, site in p.call_site.items():
        preds.setdefault(site, set()).add(m)
    return preds


def callee_shared(p, n, body, preds: dict) -> set:
    """A compute row's callee nodes that code outside the row also runs: the flow within
    the body from each callee node entered from outside it (a call, jump or return site
    whose predecessor is not in the body). The root's own nodes (its flow from the hook
    and its re-entries, calls continuing at their sites) are the native's and never
    count. Their loop heads stay sync points (emit.Program)."""
    def walk(starts, into_calls: bool) -> set:
        seen, work = set(starts), list(starts)
        while work:
            m = work.pop()
            nxt = list(p.succ.get(m, ())) if into_calls or m not in p.call_site else []
            if m in p.call_site:
                nxt.append(p.call_site[m])
            for x in nxt:
                if isinstance(x, tuple) and x in body and x not in seen:
                    seen.add(x)
                    work.append(x)
        return seen
    hooks = {n, *p.compute_entries.get(n, ())} & body
    root = walk(hooks, False)
    callee = body - root
    entered = [e for e in callee if preds.get(e, set()) - body]
    return walk(entered, True) & callee


class Region(NamedTuple):
    body: frozenset     # nodes the callback covers, callees included
    returns: tuple      # root returns or continuation endpoints, ascending
    loops: tuple = ()   # root loop heads, ascending: resumes after the returns
    walks: tuple = ()   # root calls of the cell walk, ascending
    outs: tuple = ()    # root port writes (port_write), ascending


def validate(p, first, resume, end=None, endpoint=False, exits=(), entries=(), ports=False, start=None,
             through=(), device=False, stops=()):
    """Prove a compute region: resolved flow, no effects, transitively.

Nothing observes a row's intermediate state, so loops are allowed; their heads
leave the sync set (emit.Program). Unknown transfers and exceptional edges
cannot silently disappear, except the divide-fault edge (the native
declines first). Every root return in the range [first, end) is a resume (
end defaults to resume: compiled C may place loop bodies after the return);
with endpoint, `resume` and `exits` are non-return continuation endpoints
instead. Recursion and diagnostic hooks are rejected. A root loop head is a
resume too: a native may continue there in generated code. Interior entries
still execute generated code normally; `entries` are re-entry hooks of
this row, walked as roots like `first`.

Code writes and the cell walk: a root near call whose only
targets are a cell walk (and the unresolved rest of an indirect call) is
admitted; the native calls the generated walk itself and must continue in
generated code before the call for any target outside the cells (a resume).
The walk is no callee here: its cells are not guest IR (smc.py).

With `ports`, OUT DX,AL in the root is admitted (port_write); in
a callee, or any other effect, still rejects. `start` (hex, inclusive; default
`first`) widens the root range below the entry, for a routine whose return and
loop bodies lie before it (its RET and its span routines below the entry);
`first` stays the one hook. An exit in `through` is one the native may also run
past (it stops there only when it declines what follows): the walk goes on past it,
so the body holds the code the native runs beyond it. A `stops` node (callees
included) is one the native never runs: wherever the guest would reach it, the native
has stopped at a run-through exit before (its oracle's check); the walk ends there, so
its code stays generated and outside the body. `device` (a device row): OUT is
admitted anywhere in the body (forbidden).
    """
    tail = p.node_insn(resume)
    if first == resume or tail is None or (not endpoint and tail.op not in RETURNS):
        raise LowerError('compute: resume must be the original RET/RETF')
    if endpoint and tail.op in RETURNS:
        raise LowerError('compute: continuation needs a non-return endpoint')
    exits = tuple(exits)
    if exits and not endpoint:
        raise LowerError('compute: extra exits require continuation endpoints')
    endpoints = {resume, *exits}
    if len(endpoints) != 1 + len(exits):
        raise LowerError('compute: duplicate continuation endpoint')
    through = set(through)
    if through - set(exits):
        raise LowerError('compute: a run-through exit is no exit')
    stops = set(stops)
    if stops and not through:
        raise LowerError('compute: stops need a run-through exit')
    if stops & ({first, resume, *exits, *entries}):
        raise LowerError('compute: a stop is the row\'s entry, endpoint or re-entry')
    stopped = set()
    for target in exits:
        insn = p.node_insn(target)
        if target == first or target[0] != first[0] or insn is None or insn.op in RETURNS:
            raise LowerError(f'compute: invalid continuation endpoint {target}')
    limit = resume[1] if end is None else end
    if limit < resume[1]:
        raise LowerError('compute: range end before the resume')
    low = first[1] if start is None else start
    if low > first[1]:
        raise LowerError('compute: range start after the entry')
    callees: dict = {}
    rets = endpoints.copy()
    reached = set()
    walks = set()
    outs = set()

    def function(entry, root, stack):
        nodes, work = set(), [entry]
        while work:
            n = work.pop()
            if root and n in endpoints:
                reached.add(n)
                if n not in through:
                    continue
            if endpoint and not root and n in endpoints:
                raise LowerError(f'compute: continuation endpoint in callee {n}')
            if n in stops:
                stopped.add(n)
                continue
            if n in nodes:
                continue
            if not isinstance(n, tuple) or n not in p.succ or p.node_insn(n) is None:
                raise LowerError(f'compute: unresolved flow {n}')
            if root and (n[0] != first[0] or not low <= n[1] < limit):
                raise LowerError(f'compute: flow outside the declared range at {n}')
            if forbidden(p, n, root and ports, device) and not (root and admitted(p, first, n)) \
                    or n in p.hle and n != first or n in getattr(p, 'entry_of', {}) \
                    and p.entry_of[n][0] != first:
                raise LowerError(f'compute: sync point, hook or external effect at {n}')
            nodes.add(n)
            i = p.node_insn(n)
            if i.op == 'out':
                outs.add(n)
            if i.op in RETURNS:
                if root:    # another resume, outside the body like the declared one
                    if endpoint:
                        raise LowerError('compute: return before continuation endpoint')
                    nodes.discard(n)
                    rets.add(n)
                continue
            succ = successors(p, n)
            if not succ:
                raise LowerError(f'compute: no proved continuation at {n}')
            if i.op in CALLS and SMC in succ:
                if not root or i.op != 'call' or set(succ) - {UNKNOWN, SMC}:
                    raise LowerError(f'compute: cell walk call outside the root or with other targets at {n}')
                walks.add(n)
                work.append(p.call_site.get(n))
            elif i.op in CALLS:
                for t in succ:
                    if t in stack:
                        raise LowerError(f'compute: recursion at {t}')
                    if t not in callees:
                        callees[t] = None   # reserved: a shared callee is walked once
                        callees[t] = function(t, False, stack | {t})
                work.append(p.call_site.get(n))
            else:
                work.extend(succ)
        return nodes

    root = function(first, True, frozenset())
    for entry in entries:
        if entry in endpoints:
            raise LowerError(f'compute: entry {entry} is an endpoint')
        root |= function(entry, True, frozenset())
    if endpoint and reached != endpoints:
        raise LowerError('compute: continuation endpoint is unreachable')
    if stopped != stops:
        raise LowerError(f'compute: stop is unreachable: {sorted(stops - stopped)}')
    body = frozenset(root.union(*(c for c in callees.values() if c)))
    return Region(body, tuple(sorted(rets)), tuple(sorted(root & set(getattr(p, 'loops', ())))),
                  tuple(sorted(walks)), tuple(sorted(outs)))


def hook(service, resume, cs, slot=''):
    # All guest registers/state are the generated-code ABI. d7 is a result,
    # not a guest register: zero declines without changing any guest state.
    # A row with several resumes branches to resume_dispatch on d7. In overlay
    # code CS is the run-time one, the overlay stub's word 10h (slot).
    load = ['\tmoveq #0,d6', f'\tmove.w {slot},d6'] if slot else [f'\tmove.l #{cs},d6']
    return load + [f'\tjsr {service}', '\ttst.l d7', f'\tbne {resume}']


def resume_dispatch(dispatch, resumes, ip):
    """Out of line: d7 = 1 + k resumes at resumes[k] (returns or endpoints, then
    root loop heads); any other value stops loudly."""
    if len(resumes) >= 5:
        # PC-relative long offsets: constant time for any resume id.
        # bhi.s reaches past the table while it is under 30 entries (4 bytes each)
        bhi = 'bhi.s' if len(resumes) < 30 else 'bhi'
        out = [f'{dispatch}:', '\tsubq.l #1,d7', f'\tcmp.l #{len(resumes)-1},d7',
               f'\t{bhi} {dispatch}u', f'\tmove.l ({dispatch}t,pc,d7.w*4),d7',
               f'\tjmp ({dispatch}t,pc,d7.l)',
               f'{dispatch}t:'] + [f'\tdc.l {t}-{dispatch}t' for t in resumes] + [f'{dispatch}u:']
        return out + [f'\tmove.l #{ip},d7', '\tjmp rt_stop_unknown']
    out = [f'{dispatch}:']
    for k, target in enumerate(resumes):
        out += ['\tsubq.l #1,d7', f'\tbne.s {dispatch}{k}', f'\tjmp {target}', f'{dispatch}{k}:']
    return out + [f'\tmove.l #{ip},d7', '\tjmp rt_stop_unknown']
