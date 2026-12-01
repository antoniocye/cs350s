"""Table builders and finite failure bounds for the hierarchy experiment.

The bound functions and one-choice builder were extracted without functional
changes from the existing reference artifact; see provenance.json.
"""
from decimal import Decimal, localcontext
import math

import peel_records as pr
from peel_oblivious import Header, Mem, osort, pow2

EPS = 0.25

def peel_log2_bound(M, B, C, beta):
    """The paper's weighted-density union bound; omit impossible set sizes."""
    rho = beta / (2 * (1 + EPS))
    logs = []
    for s in range(2, C + 1):
        target = rho * s
        if target >= M:  # W(S)<=M deterministically; event is W(S)>target.
            break
        mean = M * s * (s - 1) / (C * (C - 1))
        a = mean / target
        if a >= 1:
            return 0.0
        logs.append(math.lgamma(C + 1) - math.lgamma(s + 1)
                    - math.lgamma(C - s + 1)
                    - target / B * (a - 1 - math.log(a)))
    if not logs:
        return -math.inf
    top = max(logs)
    return min(0.0, (top + math.log(sum(math.exp(x - top) for x in logs))) / math.log(2))


def one_log2_bound(M, B, C, beta):
    if beta >= M:
        return -math.inf
    a = M / (C * beta)
    return min(0.0, (math.log(C) - beta / B * (a - 1 - math.log(a))) / math.log(2))


def decimal_bound(kind, M, B, C, beta):
    """80-decimal-digit cross-check; not interval arithmetic certification."""
    with localcontext() as ctx:
        ctx.prec = 80
        D = Decimal
        if kind == 'one-choice':
            if beta >= M:
                return '-Infinity'
            a = D(M) / D(C * beta)
            return str((D(C).ln() - D(beta) / D(B) * (a - 1 - a.ln())) / D(2).ln())
        rho = D(beta) / D('2.5')
        total = D(0)
        choose = 1
        for s in range(1, C + 1):
            choose = choose * (C - s + 1) // s
            if s < 2:
                continue
            if rho * s >= M:
                break
            mean = D(M * s * (s - 1)) / D(C * (C - 1))
            a = mean / (rho * s)
            total += D(choose) * (-(rho * s / B) * (a - 1 - a.ln())).exp()
        return str(total.ln() / D(2).ln()) if total else '-Infinity'


def one_choice_build(sources, n_in, nmax, M, C, beta, h, mem):
    """Simpler whole-record baseline, reusing v1's parsing/payload machinery."""
    S = sum(map(len, sources))
    ages = [a for a, src in enumerate(sources) for _ in src]
    mem.arrays['X'] = [dict(real=x is not None, data=x) for src in sources for x in src]
    abort, left = False, 0
    for p in range(S):
        x = mem.read('X', p)['data']; d = pr.dummy()
        if left == 0 and isinstance(x, Header):
            d = pr.cell(key=x.key, age=(ages[p], -p), w=x.length, pos=p)
            left = x.length
        left -= left > 0
        mem.write('D', p, d)
    abort |= pr.compact(mem, 'D', S) > n_in
    size = pow2(n_in)
    pr.pad(mem, 'D', min(S, n_in), size)
    osort(mem, 'D', size, lambda d: (d['key'], d['age']))
    prev = None
    for i in range(size):
        d = mem.read('D', i)
        if d['real'] and d['key'] == prev:
            d = pr.dummy()
        elif d['real']:
            prev = d['key']; d['bin'] = h(d['key'])[0]
        mem.write('D', i, d)
    abort |= pr.compact(mem, 'D', size) > nmax
    dn = pow2(nmax)
    pr.pad(mem, 'D', min(size, nmax), dn)
    osort(mem, 'D', dn, lambda d: (d['bin'], d['pos']))
    off, prev = 0, None
    for i in range(dn):
        d = mem.read('D', i)
        if d['real']:
            off = off if d['bin'] == prev else 0
            prev = d['bin']
            if off + d['w'] > beta:
                abort = True; d = pr.dummy()
            else:
                d['addr'] = d['bin'] * beta + off; off += d['w']
        mem.write('D', i, d)
    osort(mem, 'D', dn, lambda d: d['pos'])
    take = min(dn, nmax, S)
    for i in range(S):
        g = mem.read('D', i) if i < take else pr.dummy()
        mem.write('G', i, g)
    pr.expand(mem, 'G', S, lambda g: g['pos'])
    addr = left = w = 0
    for p in range(S):
        g, x = mem.read('G', p), mem.read('X', p)
        if g['real']:
            addr, left, w = g['addr'], g['w'], g['w']
        out = pr.dummy()
        if left > 0:
            out = pr.cell(data=x['data'], addr=addr + w - left); left -= 1
        mem.write('P', p, out)
    abort |= pr.compact(mem, 'P', S) > M
    pn = pow2(M)
    pr.pad(mem, 'P', S, pn)
    osort(mem, 'P', pn, lambda c: c['addr'])
    T = C * beta
    for i in range(T):
        c = mem.read('P', i) if i < min(M, pn) else pr.dummy()
        mem.write('H', i, c)
    pr.expand(mem, 'H', T, lambda c: c['addr'])
    for i in range(T):
        c = mem.read('H', i)
        mem.write('out', i, dict(data=c['data'] if c['real'] else None))
    raw = [c['data'] for c in mem.arrays['out']]
    return abort, [raw[c * beta:(c + 1) * beta] for c in range(C)]
