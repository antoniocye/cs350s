"""Sequential binary hierarchy with interchangeable weighted table builders."""
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
import hashlib
import math

import peel_records as pr
from peel_oblivious import Header, Mem
from table_backend import EPS, decimal_bound, one_choice_build, one_log2_bound, peel_log2_bound


def choose_table(kind, M, B, nmax, security_bits):
    """Largest power-of-two bin count in 4M words meeting a finite bound.

    Small tables use an M-word scan if the grid has no admissible point.
    An extra bit provides numerical margin; Decimal checks use 80 digits.
    """
    bound = one_log2_bound if kind == 'one-choice' else peel_log2_bound
    best = None
    exponent = 1 if kind == 'one-choice' else 3
    while True:
        C = 1 << exponent
        beta = 4 * M // C
        if beta < B:
            break
        logp = bound(M, B, C, beta)
        if logp <= -(security_bits + 1):
            exact = decimal_bound(kind, M, B, C, beta)
            probes = 1 if kind == 'one-choice' else 2
            if Decimal(exact) <= -(security_bits + 1) and probes * beta < M:
                best = dict(kind=kind, M=M, B=B, nmax=nmax, C=C, beta=beta,
                            storage_words=C * beta,
                            lookup_words=beta * (1 if kind == 'one-choice' else 2),
                            log2_bound_decimal80=exact)
        exponent += 1
    return best or dict(kind='scan', M=M, B=B, nmax=nmax, C=1, beta=M,
                        storage_words=M, lookup_words=M,
                        log2_bound_decimal80='-Infinity')


class CountedMemory(Mem):
    def __init__(self):
        super().__init__()
        self.by_array = Counter()
        self.by_operation = Counter()

    def _touch(self, op, name, i):
        super()._touch(op, name, i)
        self.by_array[name] += 1
        self.by_operation[op] += 1


@dataclass
class Level:
    index: int
    generation: int
    config: dict
    bins: list
    occupied: bool = False


class HierarchicalORAM:
    """Abstract-memory execution of promotion and binary scheduled rebuilds.

    Keys are nonnegative integers present at setup. A payload's length plus
    its header is between 1 and B. The total live length is at most N.
    Histories and audit sets are observer instrumentation, not client state.
    """

    def __init__(self, records, N, B, T=4, kind='peeling', security_bits=20, seed=0, nmax=None):
        if kind not in {'peeling', 'one-choice'}:
            raise ValueError(kind)
        if not records or min(N, B, T) < 1 or T * B > N:
            raise ValueError('Require records and 1 <= T*B <= N')
        if any(not isinstance(k, int) or k < 0 for k in records):
            raise ValueError('Keys must be nonnegative integers')
        if any(not 1 <= len(v) + 1 <= B for v in records.values()):
            raise ValueError('Record exceeds maximum length')
        self.live_words = sum(len(v) + 1 for v in records.values())
        if self.live_words > N:
            raise ValueError('Live-word budget exceeded')
        self.N, self.B, self.T = N, B, T
        self.kind, self.security_bits, self.seed = kind, security_bits, seed
        self.nmax = N if nmax is None else nmax
        if self.nmax < len(records):
            raise ValueError('Public record-count budget exceeded')
        self.J = max(0, math.ceil(math.log2(N / (T * B))))
        self.accesses = self.flushes = 0
        self.buffer = [None] * (T * B)
        self.levels = []
        self.cost = Counter()
        self.build_history = []
        self.access_history = []
        self.query_audit = []
        self._seen_queries = set()
        for j in range(self.J + 1):
            M = min((1 << j) * T * B, N)
            level_nmax = self.nmax if j == self.J else min((1 << j) * T, self.nmax)
            config = choose_table(kind, M, B, level_nmax, security_bits)
            self.levels.append(Level(j, 0, config,
                                     [[None] * config['beta'] for _ in range(config['C'])]))
        words = [x for k, payload in sorted(records.items())
                 for x in [Header(k, len(payload) + 1), *payload]]
        self._build(self.J, [words + [None] * (N - len(words))], self.nmax, setup=True)

    def _hash(self, level, token):
        """Reproducible keyed hash, domain separated by level and generation."""
        C = level.config['C']
        if C == 1:
            return 0, 0
        prefix = repr((self.seed, level.index, level.generation, token)).encode()
        # Powers of two have no reduction bias. The second endpoint uses
        # rejection sampling in C-1 so that it differs from the first.
        first = int.from_bytes(hashlib.sha256(prefix + b':0').digest(), 'big') % C
        limit = (1 << 256) - ((1 << 256) % (C - 1))
        counter = 1
        while True:
            value = int.from_bytes(hashlib.sha256(prefix + b':' + str(counter).encode()).digest(), 'big')
            if value < limit:
                return first, (first + 1 + value % (C - 1)) % C
            counter += 1

    def _build(self, j, sources, n_in, setup=False):
        level = self.levels[j]
        level.generation += 1
        cfg = level.config
        mem = CountedMemory()
        h = lambda key: self._hash(level, ('real', key))
        if cfg['kind'] == 'peeling':
            abort, bins = pr.build(sources, n_in, cfg['nmax'], cfg['M'],
                                   cfg['C'], cfg['beta'], EPS, h, mem)
        else:
            abort, bins = one_choice_build(sources, n_in, cfg['nmax'], cfg['M'],
                                           cfg['C'], cfg['beta'], h, mem)
        self.build_history.append(dict(level=j, generation=level.generation,
                                       access=self.accesses, setup=setup,
                                       input_words=sum(map(len, sources)), n_in=n_in,
                                       touches=mem.touches, by_array=dict(mem.by_array),
                                       trace_sha256=mem.h.hexdigest(), abort=bool(abort)))
        self.cost['setup' if setup else 'rebuild'] += mem.touches
        if abort:
            raise RuntimeError(f'Table build failed at level {j}, generation {level.generation}')
        level.bins = bins
        level.occupied = True

    @staticmethod
    def _scan(mem, name, start, length, key, valid_words=None):
        """Read the full public range while retaining one matching payload."""
        result = None
        remaining = 0
        capture = False
        for i in range(length):
            value = mem.read(name, start + i)['data']
            if valid_words is not None and i >= valid_words:
                continue
            if remaining:
                if capture:
                    result.append(value)
                remaining -= 1
            elif isinstance(value, Header):
                remaining = value.length - 1
                capture = value.key == key
                if capture:
                    result = []
            else:
                capture = False
        return result

    def access(self, key, new_payload=None):
        """Return the previous payload; optionally replace it and promote it."""
        if new_payload is not None and not 1 <= len(new_payload) + 1 <= self.B:
            raise ValueError('Record exceeds maximum length')
        mem = CountedMemory()
        mem.arrays['buffer'] = [dict(data=x) for x in self.buffer]
        found = self._scan(mem, 'buffer', 0, self.T * self.B, key,
                           valid_words=(self.accesses % self.T) * self.B)
        for level in self.levels:
            real = found is None and level.occupied
            token = ('real', key) if real else ('dummy', self.accesses, level.index)
            audit_id = (level.index, level.generation, token)
            if audit_id in self._seen_queries:
                raise AssertionError('Repeated input within one table generation')
            self._seen_queries.add(audit_id)
            pair = self._hash(level, token)
            targets = pair if level.config['kind'] == 'peeling' else pair[:1]
            self.query_audit.append(dict(access=self.accesses, level=level.index,
                                         generation=level.generation, real=real,
                                         token=list(token), bins=list(targets)))
            for bin_index in targets:
                name = f'level-{level.index}'
                beta = level.config['beta']
                mem.arrays[name] = [dict(data=x) for row in level.bins for x in row]
                payload = self._scan(mem, name, bin_index * beta, beta, key if real else -1)
                if real and payload is not None:
                    found = payload
        if found is None:
            raise KeyError(key)
        current = list(found if new_payload is None else new_payload)
        new_total = self.live_words + len(current) - len(found)
        if new_total > self.N:
            raise ValueError('Live-word budget exceeded')
        self.live_words = new_total
        frame = [Header(key, len(current) + 1), *current]
        frame += [None] * (self.B - len(frame))
        start = (self.accesses % self.T) * self.B
        for i, word in enumerate(frame):
            mem.write('buffer', start + i, dict(data=word))
        self.buffer = [x['data'] for x in mem.arrays['buffer']]
        self.cost['lookup'] += mem.touches - self.B
        self.cost['buffer_append'] += self.B
        self.accesses += 1
        self.access_history.append(dict(access=self.accesses, touches=mem.touches,
                                        trace_sha256=mem.h.hexdigest()))
        if self.accesses % self.T == 0:
            self._flush()
        return found

    def _flush(self):
        self.flushes += 1
        trailing_zeros = (self.flushes & -self.flushes).bit_length() - 1
        j = min(trailing_zeros, self.J)
        sources = [self.buffer]
        n_in = self.T
        for level in self.levels[:j + 1]:
            if level.occupied:
                sources.append([x for row in level.bins for x in row])
                n_in += level.config['nmax']
        self._build(j, sources, n_in)
        # Occupancy and buffer position are public. Reset flags without
        # erasing server words; every slot is overwritten before next flush.
        for level in self.levels[:j]:
            level.occupied = False

    def summary(self):
        q = self.accesses
        return dict(kind=self.kind, N=self.N, B=self.B, T=self.T,
                    nmax=self.nmax, security_bits=self.security_bits, seed=self.seed,
                    accesses=q, flushes=self.flushes,
                    storage_words=self.T * self.B + sum(x.config['storage_words'] for x in self.levels),
                    levels=[dict(level=x.index, **x.config) for x in self.levels],
                    cost=dict(self.cost),
                    amortized_online_cells=(self.cost['lookup'] + self.cost['buffer_append'] + self.cost['rebuild']) / q if q else 0,
                    top_rebuilds=sum(h['level'] == self.J and not h['setup'] for h in self.build_history),
                    build_history=self.build_history,
                    access_trace_sha256=hashlib.sha256(''.join(h['trace_sha256'] for h in self.access_history).encode()).hexdigest(),
                    distinct_query_inputs=len(self._seen_queries) == len(self.query_audit))
