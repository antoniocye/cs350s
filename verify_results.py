"""Check supplied hierarchy results, deterministic fixtures, and file hashes."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path

from benchmark_horam import describe_workload, workload
from horam import choose_table


def main():
    root = Path(__file__).resolve().parent
    provenance = json.loads((root / 'provenance.json').read_text())
    for name, entry in provenance.items():
        digest = hashlib.sha256((root / name).read_bytes()).hexdigest()
        assert digest == entry['sha256'], name
    report = json.loads((root / 'horam-results.json').read_text())
    groups = defaultdict(list)
    for run in report['runs']:
        N, B, T, nmax, q = (run[x] for x in ('N', 'B', 'T', 'nmax', 'accesses'))
        J = len(run['levels']) - 1
        for j, cfg in enumerate(run['levels']):
            M = min((1 << j) * T * B, N)
            count = nmax if j == J else min((1 << j) * T, nmax)
            expected = dict(level=j, **choose_table(run['kind'], M, B, count, run['security_bits']))
            assert cfg == expected
        initial, operations = workload(N, B, q, run['family'], run['seed'], nmax)
        assert run['workload'] == describe_workload(initial, operations)
        assert run['workload']['maximum_live_words'] <= N
        assert 1 <= run['workload']['minimum_record_words'] <= run['workload']['maximum_record_words'] <= B
        assert run['correct'] and run['distinct_query_inputs']
        assert run['flushes'] == q // T
        expected_levels = [J] + [min((f & -f).bit_length() - 1, J) for f in range(1, q // T + 1)]
        assert [x['level'] for x in run['build_history']] == expected_levels
        assert [x['access'] for x in run['build_history']] == [0] + list(range(T, q + 1, T))
        assert run['top_rebuilds'] == expected_levels[1:].count(J)
        assert run['top_rebuilds'] >= 1
        for build in run['build_history']:
            assert not build['abort']
            assert build['touches'] == sum(build['by_array'].values())
            assert len(build['trace_sha256']) == 64
        cost = run['cost']
        assert cost['lookup'] == q * (T * B + sum(x['lookup_words'] for x in run['levels']))
        assert cost['buffer_append'] == q * B
        assert cost['setup'] == run['build_history'][0]['touches']
        assert cost['rebuild'] == sum(x['touches'] for x in run['build_history'][1:])
        assert run['amortized_online_cells'] == (cost['lookup'] + cost['buffer_append'] + cost['rebuild']) / q
        assert run['storage_words'] == T * B + sum(x['storage_words'] for x in run['levels'])
        groups[(N, B, T, nmax, q, run['kind'], run['security_bits'])].append(run)
    for runs in groups.values():
        first = runs[0]
        for run in runs[1:]:
            assert run['cost'] == first['cost']
            assert run['build_history'] == first['build_history']
    requests = sum(r['accesses'] for r in report['runs'])
    print(f"PASS: hashes, fixtures, parameter bounds, schedules, and counts for {len(report['runs'])} runs / {requests} accesses.")
    print('Recorded outputs verified; execute benchmark_horam.py to rerun the accesses.')


if __name__ == '__main__':
    main()
