"""Instrumented table build on public-length descriptor and payload arrays.

The fixture constructor runs before the server trace starts. Every array read
and write in build() goes through Mem. Python branches model private computation;
this is an abstract-memory reference implementation, not constant-time Python.
Final bins contain raw record words: a header followed by its ordered payload.
"""
import hashlib
import random
from dataclasses import dataclass

INF = float('inf')

@dataclass(frozen=True)
class Header:
    key: int
    length: int

class Mem:
    def __init__(self):
        self.h = hashlib.sha256()
        self.touches = 0
        self.arrays = {}

    def read(self, name, i):
        self._touch('R', name, i)
        return self.arrays[name][i].copy()

    def write(self, name, i, value):
        self._touch('W', name, i)
        a = self.arrays.setdefault(name, [])
        if i == len(a):
            a.append(value.copy())
        else:
            a[i] = value.copy()

    def _touch(self, op, name, i):
        self.h.update(f'{op}:{name}:{i};'.encode())
        self.touches += 1


def pow2(x):
    return 1 << max(0, (max(1, x)-1).bit_length())


def osort(mem, name, n, key):
    """Bitonic network; each comparator reads and writes both positions."""
    assert n > 0 and n & (n-1) == 0
    k = 2
    while k <= n:
        j = k // 2
        while j:
            for i in range(n):
                other = i ^ j
                if other > i:
                    a, b = mem.read(name, i), mem.read(name, other)
                    if (key(a) > key(b)) == ((i & k) == 0):
                        a, b = b, a
                    mem.write(name, i, a)
                    mem.write(name, other, b)
            j //= 2
        k *= 2


def schedule(n_slots, C, beta, eps):
    rho = beta / (2 * (1+eps))
    out, c = [], float(C)
    while int(c) >= 1:
        out.append(min(n_slots, int(rho * int(c))))
        c /= 1+eps
    return out


def dummy():
    return dict(real=False, id=INF, w=0, b1=0, b2=0, dest=INF,
                kind=2, j=0, data=None, filler=1)


def prepare(items, n_slots, n_words, values=None):
    """Client-side fixture for the public input representation, outside build."""
    assert len(items) <= n_slots and sum(w for _,w,_,_ in items) <= n_words
    assert len({i for i,_,_,_ in items}) == len(items)
    descriptors, payload = [], []
    for i,w,a,b in items:
        assert w >= 1 and a != b
        descriptors.append(dict(real=True, id=i, w=w, b1=a, b2=b))
        words = [Header(i,w)] + [(i,j) for j in range(1,w)] if values is None else values[i]
        assert len(words) == w and words[0] == Header(i,w)
        for j,data in enumerate(words):
            payload.append(dict(real=True, id=i, j=j, data=data))
    descriptors += [dummy() for _ in range(n_slots-len(descriptors))]
    payload += [dummy() for _ in range(n_words-len(payload))]
    return descriptors, payload


def build(descriptors, payload, C, beta, eps, mem):
    """Lengths of both input arrays, C, beta and eps are public.

    Inputs contain unique valid keys with weights equal to their payload sizes.
    Returns (abort, bins). Reading the return value is outside the build trace.
    """
    n_slots, n_words = len(descriptors), len(payload)
    mem.arrays['input-D'] = descriptors
    mem.arrays['input-P'] = payload
    size = pow2(n_slots)
    for i in range(size):
        d = mem.read('input-D',i) if i < n_slots else dummy()
        mem.write('D',i,d)
    placed_size, abort = 0, False
    for r,L in enumerate(schedule(n_slots,C,beta,eps)):
        osort(mem,'D',size,lambda d:(not d['real'],d['id']))
        count = 0
        for i in range(size):
            count += mem.read('D',i)['real']
        abort |= count > L
        en = pow2(2*L)
        for i in range(en):
            if i < 2*L:
                d = mem.read('D',i//2)
                e = dict(real=d['real'], id=d['id'], slot=i//2, endpoint=i%2,
                         bin=d['b1'] if i%2==0 else d['b2'], w=d['w'], peel=False)
                if not e['real']: e['bin']=INF
            else:
                e=dict(real=False,id=INF,slot=INF,endpoint=0,bin=INF,w=0,peel=False)
            mem.write('E',i,e)
        osort(mem,'E',en,lambda e:(e['bin'],e['slot'],e['endpoint']))
        run, prev = 0,None
        for i in range(en):
            e=mem.read('E',i)
            run=e['w']+(run if prev==e['bin'] else 0)
            prev=e['bin'];e['acc']=run;mem.write('E',i,e)
        total,nxt=0,None
        for i in range(en-1,-1,-1):
            e=mem.read('E',i)
            total=total if nxt==e['bin'] else e['acc'];nxt=e['bin']
            e['peel']=e['real'] and total<=beta;mem.write('E',i,e)
        osort(mem,'E',en,lambda e:(e['slot'],e['endpoint']))
        for i in range(L):
            d=mem.read('D',i);a=mem.read('E',2*i);b=mem.read('E',2*i+1)
            emitted=dummy()
            if d['real'] and (a['peel'] or b['peel']):
                emitted.update(real=True,id=d['id'],dest=d['b1'] if a['peel'] else d['b2'],kind=0)
                d=dummy()
            mem.write('placed',placed_size,emitted);placed_size+=1
            mem.write('D',i,d)
        size=pow2(L)
        for i in range(L,size):mem.write('D',i,dummy())
    for i in range(size):abort |= mem.read('D',i)['real']

    # Fixed-length sort/scan join of destinations onto the existing payload.
    jn=pow2(placed_size+n_words)
    for i in range(jn):
        if i < placed_size:e=mem.read('placed',i)
        elif i < placed_size+n_words:
            e=mem.read('input-P',i-placed_size);e.update(kind=1,dest=INF)
        else:e=dummy()
        mem.write('join',i,e)
    osort(mem,'join',jn,lambda e:(e['id'],e['kind'],e.get('j',0)))
    key,dest=None,INF
    for i in range(jn):
        e=mem.read('join',i)
        if e['id'] != key:key,dest=e['id'],INF
        if e['real'] and e['kind']==0:dest=e['dest']
        if e['kind']==1:
            abort |= e['real'] and dest==INF
            e['dest']=dest;e['real'] &= dest!=INF
        mem.write('join',i,e)
    osort(mem,'join',jn,lambda e:(e['kind']!=1,e['id'],e.get('j',0)))

    cn=pow2(n_words+C*beta)
    for i in range(cn):
        e=dummy()
        if i < n_words:
            cell=mem.read('join',i)
            if cell['real']:
                e.update(cell);e.update(bin=cell['dest'],filler=0)
        elif i < n_words+C*beta:e['dest']=(i-n_words)//beta
        e['bin']=e['dest']
        mem.write('cells',i,e)
    order=lambda e:(e['bin'],e['filler'],e['id'],e.get('j',0))
    osort(mem,'cells',cn,order)
    pos,prev=0,None
    for i in range(cn):
        e=mem.read('cells',i);pos=pos+1 if e['bin']==prev else 1;prev=e['bin']
        if pos>beta:
            abort |= e['real'];e=dummy();e['bin']=INF
        mem.write('cells',i,e)
    osort(mem,'cells',cn,order)
    for i in range(C*beta):
        e=mem.read('cells',i);mem.write('output',i,dict(data=e['data'] if e['real'] else None))
    # Public output snapshot for the test harness, after the trace ends.
    raw=[e['data'] for e in mem.arrays['output']]
    return abort,[raw[c*beta:(c+1)*beta] for c in range(C)]


def recover(bins):
    """Parse the delivered header-plus-payload format without hidden tags."""
    result={}
    for c,words in enumerate(bins):
        i=0
        while i<len(words):
            if words[i] is None:
                assert all(x is None for x in words[i:]);break
            h=words[i];assert isinstance(h,Header) and h.key not in result
            assert i+h.length<=len(words)
            result[h.key]=(c,words[i:i+h.length]);i+=h.length
    return result


def run(ws,n_slots,n_words,C,beta,eps,seed):
    rng=random.Random(seed);items=[]
    for i,w in enumerate(ws):
        a=rng.randrange(C);b=(a+1+rng.randrange(C-1))%C;items.append((i,w,a,b))
    d,p=prepare(items,n_slots,n_words);mem=Mem();abort,bins=build(d,p,C,beta,eps,mem)
    ok=True
    if not abort:
        got=recover(bins)
        ok=set(got)=={i for i,_,_,_ in items}
        for i,w,a,b in items:
            ok &= got[i][0] in (a,b) and got[i][1]==[Header(i,w)]+[(i,j) for j in range(1,w)]
    return abort,ok,mem.h.hexdigest()[:16],mem.touches


def merge_records(sources, budget, mem):
    """Merge padded sources ordered newest first; one copy per key per source.

    Buffer slots can be separate sources. Returns an abort flag and a padded
    record stream. Source lengths and budget are public.
    """
    total=sum(map(len,sources));size=pow2(total);out=0
    for age,words in enumerate(sources):
        name=f'merge-input-{age}'
        mem.arrays[name]=[dict(data=x) for x in words]
        key,offset,left=INF,0,0
        for i in range(len(words)):
            data=mem.read(name,i)['data']
            if left==0 and data is not None:
                assert isinstance(data,Header)
                key,offset,left=data.key,0,data.length
            real=left>0
            mem.write('merge',out,dict(real=real,id=key if real else INF,
                      age=age,j=offset,data=data));out+=1
            if real:offset+=1;left-=1
        assert left==0
    for i in range(total,size):mem.write('merge',i,dict(real=False,id=INF,age=INF,j=0,data=None))
    osort(mem,'merge',size,lambda e:(e['id'],e['age'],e['j']))
    key,age=None,None;count=0
    for i in range(size):
        e=mem.read('merge',i)
        if e['id']!=key:key,age=e['id'],e['age']
        e['real'] &= e['age']==age;count+=e['real'];mem.write('merge',i,e)
    osort(mem,'merge',size,lambda e:(not e['real'],e['id'],e['j']))
    for i in range(budget):
        e=mem.read('merge',i) if i<size else dict(real=False,data=None)
        mem.write('merge-output',i,dict(data=e['data'] if e['real'] else None))
    return count>budget,[x['data'] for x in mem.arrays['merge-output']]


if __name__=='__main__':
    N,B,C,eps=512,16,16,1.0;beta=192
    fams={'all-B':[B]*(N//B),'all-1':[1]*N,'half/half':[B]*(N//(2*B))+[1]*(N//2),
          'B and B/2+1':[B,B//2+1]*(N//(B+B//2+1)),'nearly empty':[3,7,16],
          'geometric':sum(([1<<i]*(N//(5*(1<<i))) for i in range(5)),[])}
    traces=set()
    print(f'public: n_slots={N} n_words={N} C={C} beta={beta} eps={eps}')
    for name,ws in fams.items():
        for seed in range(5):
            abort,ok,h,touches=run(ws,N,N,C,beta,eps,seed);traces.add(h)
            assert not abort and ok
            print(f'{name:14s} seed={seed} items={len(ws):4d} weight={sum(ws):4d} abort={abort} valid={ok} trace={h} touches={touches}')
    assert len(traces)==1
    print('distinct traces:',len(traces))

