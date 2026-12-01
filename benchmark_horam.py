"""Execute complete hierarchy accesses and save measured cell-access counts."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import random
import time

from horam import HierarchicalORAM


def workload(N, B, q, family, seed, nmax):
    nkeys = nmax
    initial_length = max(1, N // (2 * nkeys))
    if nkeys > N or initial_length > B:
        raise ValueError('Require nmax <= N and initial record length <= B')
    initial = {k: [('initial', k, j) for j in range(initial_length - 1)] for k in range(nkeys)}
    lengths = {k: initial_length for k in initial}
    live_words = nkeys * initial_length
    rng = random.Random(seed)
    operations = []
    for op in range(q):
        key = rng.randrange(nkeys) if family != 'hot-writes' else rng.randrange(min(8, nkeys))
        write = family != 'uniform-reads' and op % 2 == 0
        payload = None
        if write:
            max_length = min(B, N - live_words + lengths[key])
            new_length = rng.randint(1, max_length)
            payload = [('write', op, j) for j in range(new_length - 1)]
            live_words += new_length - lengths[key]
            lengths[key] = new_length
        operations.append((key, payload))
    return initial, operations


def describe_workload(initial, operations):
    lengths = {k: len(v) + 1 for k, v in initial.items()}
    live = sum(lengths.values())
    initial_live = minimum_live = maximum_live = live
    minimum_record = min(lengths.values())
    maximum_record = max(lengths.values())
    writes = 0
    for key, payload in operations:
        if payload is not None:
            writes += 1
            size = len(payload) + 1
            live += size - lengths[key]
            lengths[key] = size
            minimum_record = min(minimum_record, size)
            maximum_record = max(maximum_record, size)
        minimum_live = min(minimum_live, live)
        maximum_live = max(maximum_live, live)
    encoded = json.dumps(dict(initial=initial, operations=operations), sort_keys=True).encode()
    return dict(reads=len(operations) - writes, writes=writes,
                initial_live_words=initial_live, minimum_live_words=minimum_live,
                maximum_live_words=maximum_live, final_live_words=live,
                minimum_record_words=minimum_record, maximum_record_words=maximum_record,
                sha256=hashlib.sha256(encoded).hexdigest())


def run(N, B, T, q, family, seed, kind, security_bits, nmax):
    initial, operations = workload(N, B, q, family, seed, nmax)
    oracle = {k: list(v) for k, v in initial.items()}
    start = time.perf_counter()
    h = HierarchicalORAM(initial, N, B, T, kind, security_bits, seed, nmax=nmax)
    setup_seconds = time.perf_counter() - start
    online_start = time.perf_counter()
    for key, payload in operations:
        previous = h.access(key, payload)
        assert previous == oracle[key]
        if payload is not None:
            oracle[key] = payload
    summary = h.summary()
    summary.update(family=family, correct=True, setup_seconds=setup_seconds,
                   online_seconds=time.perf_counter() - online_start,
                   workload=describe_workload(initial, operations))
    assert summary['top_rebuilds'] >= 1
    assert summary['distinct_query_inputs']
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--N', type=int, default=1024)
    parser.add_argument('--B', type=int, default=4)
    parser.add_argument('--T', type=int, default=4)
    parser.add_argument('--nmax', type=int)
    parser.add_argument('--accesses', type=int)
    parser.add_argument('--security-bits', type=int, default=20)
    parser.add_argument('--seeds', type=int, nargs='+', default=[0])
    parser.add_argument('--families', nargs='+', choices=['uniform-reads', 'uniform-writes', 'hot-writes'],
                        default=['uniform-reads', 'uniform-writes', 'hot-writes'])
    parser.add_argument('--kinds', nargs='+', choices=['peeling', 'one-choice'], default=['peeling', 'one-choice'])
    parser.add_argument('--output', type=Path, default=Path(__file__).with_name('horam-results.json'))
    args = parser.parse_args()
    nmax = args.nmax or args.N // args.B
    q = args.accesses or 2 * (1 << max(0, ((args.N - 1) // (args.T * args.B)).bit_length())) * args.T
    report = dict(description='Executed sequential hierarchical ORAM with weighted table backends',
                  python=platform.python_version(), platform=platform.platform(),
                  metric='One abstract array-cell read or write; setup reported separately', runs=[])
    for seed in args.seeds:
        for family in args.families:
            for kind in args.kinds:
                result = run(args.N, args.B, args.T, q, family, seed, kind, args.security_bits, nmax)
                report['runs'].append(result)
                args.output.write_text(json.dumps(report, indent=2) + '\n')
                print(f"{kind} {family} N={args.N} B={args.B} q={q}: "
                      f"lookup={result['cost']['lookup'] / q:.0f}, "
                      f"online={result['amortized_online_cells']:.0f} cells/access, "
                      f"time={result['online_seconds']:.2f}s, top rebuilds={result['top_rebuilds']}", flush=True)
    print(args.output)


if __name__ == '__main__':
    main()
