"""Record-level table build with instrumented memory.

The build merges padded sources (newest first), keeps the newest copy of each
key, places records by threshold peeling, and writes the table. Decisions are
made on one descriptor per record; payload words pass through one compaction,
one sort and one expansion.

Every server read and write goes through Mem, so the address trace can be
compared across inputs. Python branches model private client computation;
this is a reference for the abstract memory model, not constant-time code.
"""
import random

from peel_oblivious import INF, Header, Mem, osort, pow2, recover, schedule

DUMMY = dict(real=False)


def dummy():
    return dict(real=False, key=INF, age=(INF, 0), pos=INF, w=0, bin=INF, addr=INF, data=None)


def cell(**kw):
    c = dummy(); c.update(real=True); c.update(kw); return c


def pad(mem, name, start, end):
    for i in range(start, end):
        mem.write(name, i, dummy())


def compact(mem, name, n):
    """Order-preserving compaction of cells 0..n-1. Returns the real count.

    A scan stores each real cell's distance to its final position. Pass j then
    moves a cell left by 2^j if that bit of its distance is set.
    """
    count = 0
    for i in range(n):
        e = mem.read(name, i)
        e['_shift'] = i - count if e['real'] else 0
        count += e['real']
        mem.write(name, i, e)
    j = 1
    while j < n:
        for i in range(n - j):
            a, b = mem.read(name, i), mem.read(name, i + j)
            if b['real'] and b['_shift'] & j:
                assert not a['real'], 'compaction collision'
                b['_shift'] -= j
                a, b = b, dummy()
            mem.write(name, i, a); mem.write(name, i + j, b)
        j *= 2
    return count


def expand(mem, name, n, target):
    """Send the real cells, which form a prefix sorted by distinct targets,
    to positions target(cell) in cells 0..n-1. The reverse of compact."""
    for i in range(n):
        e = mem.read(name, i)
        e['_shift'] = target(e) - i if e['real'] else 0
        assert e['_shift'] >= 0
        mem.write(name, i, e)
    j = pow2(n) // 2
    while j >= 1:
        for i in range(n - j - 1, -1, -1):
            a, b = mem.read(name, i), mem.read(name, i + j)
            if a['real'] and a['_shift'] & j:
                assert not b['real'], 'expansion collision'
                a['_shift'] -= j
                a, b = dummy(), a
            mem.write(name, i, a); mem.write(name, i + j, b)
        j //= 2


def build(sources, n_in, n_max, M, C, beta, eps, h, mem):
    """Public: source lengths, n_in, n_max, M, C, beta, eps. Secret: contents, h.

    sources are padded word lists, newest first; within a source a later
    copy of a key is newer. n_in bounds the record copies in the sources,
    n_max the distinct keys, M their total length. Returns (abort, bins).
    """
    S = sum(len(s) for s in sources)
    age_of = [a for a, s in enumerate(sources) for _ in s]
    mem.arrays['X'] = [dict(real=x is not None, data=x) for s in sources for x in s]
    abort = False

    # 1. One descriptor per input word: real at headers.
    left = 0
    for p in range(S):
        x = mem.read('X', p)['data']
        d = dummy()
        if left == 0 and isinstance(x, Header):
            d = cell(key=x.key, age=(age_of[p], -p), w=x.length, pos=p)
            left = x.length
        left -= left > 0
        mem.write('D', p, d)

    # 2. Compact to one descriptor per record copy.
    abort |= compact(mem, 'D', S) > n_in
    size = pow2(n_in)
    pad(mem, 'D', min(S, n_in), size)

    # 3. Keep the newest copy of each key and attach its candidate bins.
    osort(mem, 'D', size, lambda d: (d['key'], d['age']))
    prev = None
    for i in range(size):
        d = mem.read('D', i)
        if d['real'] and d['key'] == prev:
            d = dummy()
        elif d['real']:
            prev = d['key']
            d['b1'], d['b2'] = h(d['key'])
        mem.write('D', i, d)
    abort |= compact(mem, 'D', size) > n_max

    # 4. Peeling rounds on the descriptors.
    zs = 0
    for L in schedule(n_max, C, beta, eps):
        abort |= compact(mem, 'D', size) > L
        pad(mem, 'D', size, L)
        en = pow2(2 * L)
        for i in range(en):
            e = dummy()
            if i < 2 * L:
                d = mem.read('D', i // 2)
                if d['real']:
                    e = cell(slot=i // 2, end=i % 2, w=d['w'],
                             bin=d['b1'] if i % 2 == 0 else d['b2'])
            e.setdefault('slot', INF); e.setdefault('end', 0)
            mem.write('E', i, e)
        osort(mem, 'E', en, lambda e: (e['bin'], e['slot'], e['end']))
        run, prev = 0, None
        for i in range(en):
            e = mem.read('E', i)
            run = e['w'] + (run if prev == e['bin'] else 0)
            prev = e['bin']; e['acc'] = run; mem.write('E', i, e)
        total, nxt = 0, None
        for i in range(en - 1, -1, -1):
            e = mem.read('E', i)
            total = total if nxt == e['bin'] else e['acc']; nxt = e['bin']
            e['peel'] = e['real'] and total <= beta; mem.write('E', i, e)
        osort(mem, 'E', en, lambda e: (e['slot'], e['end']))
        for i in range(L):
            d, a, b = mem.read('D', i), mem.read('E', 2 * i), mem.read('E', 2 * i + 1)
            z = dummy()
            if d['real'] and (a['peel'] or b['peel']):
                z = cell(pos=d['pos'], w=d['w'], bin=d['b1'] if a['peel'] else d['b2'])
                d = dummy()
            mem.write('Z', zs, z); zs += 1
            mem.write('D', i, d)
        size = L
    for i in range(size):
        abort |= mem.read('D', i)['real']

    # 5. Table address of every placed record: bin * beta + offset in bin.
    zn = pow2(zs)
    pad(mem, 'Z', zs, zn)
    osort(mem, 'Z', zn, lambda z: (z['bin'], z['pos']))
    off, prev = 0, None
    for i in range(zn):
        z = mem.read('Z', i)
        if z['real']:
            off = off if z['bin'] == prev else 0
            prev = z['bin']
            if off + z['w'] > beta:
                abort = True; z = dummy()
            else:
                z['addr'] = z['bin'] * beta + off; off += z['w']
        mem.write('Z', i, z)

    # 6. Return each address to the position of its record's header.
    osort(mem, 'Z', zn, lambda z: z['pos'])
    m = min(zn, n_max, S)
    for i in range(S):
        g = mem.read('Z', i) if i < m else dummy()
        mem.write('G', i, g)
    expand(mem, 'G', S, lambda g: g['pos'])

    # 7. Give every word of a placed record its own address.
    addr = left = w = 0
    for p in range(S):
        g, x = mem.read('G', p), mem.read('X', p)
        if g['real']:
            addr, left, w = g['addr'], g['w'], g['w']
        out = dummy()
        if left > 0:
            out = cell(data=x['data'], addr=addr + w - left); left -= 1
        mem.write('P', p, out)

    # 8. Payload: one compaction, one sort, one expansion.
    abort |= compact(mem, 'P', S) > M
    pn = pow2(M)
    pad(mem, 'P', S, pn)
    for i in range(M, min(S, pn)):
        mem.write('P', i, dummy())
    osort(mem, 'P', pn, lambda c: c['addr'])
    T = C * beta
    for i in range(T):
        c = mem.read('P', i) if i < min(M, pn) else dummy()
        mem.write('H', i, c)
    expand(mem, 'H', T, lambda c: c['addr'])
    for i in range(T):
        c = mem.read('H', i)
        mem.write('out', i, dict(data=c['data'] if c['real'] else None))
    raw = [c['data'] for c in mem.arrays['out']]
    return abort, [raw[c * beta:(c + 1) * beta] for c in range(C)]


def record(key, w):
    return [Header(key, w)] + [(key, j) for j in range(1, w)]


def source(items, length):
    words = [x for key, w in items for x in record(key, w)]
    assert len(words) <= length
    return words + [None] * (length - len(words))


def hashes(keys, C, seed):
    rng = random.Random(seed); table = {}
    for k in sorted(keys):
        a = rng.randrange(C); table[k] = (a, (a + 1 + rng.randrange(C - 1)) % C)
    return table


def check(bins, expected, table):
    got = recover(bins)
    ok = set(got) == set(expected)
    for k, w in expected.items():
        ok = ok and got[k][0] in table[k] and got[k][1] == record(k, w)
    return ok


if __name__ == '__main__':
    N, B, C, eps, beta = 512, 16, 16, 1.0, 192
    fams = {'all-B': [B] * (N // B), 'all-1': [1] * N,
            'half/half': [B] * (N // (2 * B)) + [1] * (N // 2),
            'B and B/2+1': [B, B // 2 + 1] * (N // (B + B // 2 + 1)),
            'nearly empty': [3, 7, 16],
            'geometric': sum(([1 << i] * (N // (5 * (1 << i))) for i in range(5)), [])}
    traces = set()
    print(f'public: one source of {N} words, n_in=n_max={N}, M={N}, C={C}, beta={beta}, eps={eps}')
    for name, ws in fams.items():
        for seed in range(5):
            items = list(enumerate(ws)); table = hashes(range(len(ws)), C, seed)
            mem = Mem()
            abort, bins = build([source(items, N)], N, N, N, C, beta, eps, table.get, mem)
            assert not abort and check(bins, dict(items), table)
            traces.add(mem.h.hexdigest())
            print(f'{name:14s} seed={seed} records={len(ws):4d} length={sum(ws):4d} '
                  f'trace={mem.h.hexdigest()[:16]} touches={mem.touches}')
    assert len(traces) == 1
    print('distinct traces:', len(traces))
