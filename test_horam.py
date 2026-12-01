"""Behavioral checks for the complete sequential hierarchy."""
import random
import unittest

from horam import HierarchicalORAM, choose_table
from peel_oblivious import recover


class HierarchyTests(unittest.TestCase):
    def test_reads_writes_and_length_changes_through_top_rebuilds(self):
        for kind in ('peeling', 'one-choice'):
            with self.subTest(kind=kind):
                initial = {k: [('initial', k)] for k in range(12)}
                oracle = {k: list(v) for k, v in initial.items()}
                h = HierarchicalORAM(initial, N=64, B=4, T=2, kind=kind, security_bits=8)
                rng = random.Random(7)
                for op in range(64):
                    key = rng.randrange(12)
                    value = [('new', op, j) for j in range(op % 4)] if op % 3 else None
                    self.assertEqual(h.access(key, value), oracle[key])
                    if value is not None:
                        oracle[key] = value
                self.assertGreaterEqual(h.summary()['top_rebuilds'], 2)
                self.assertTrue(h.summary()['distinct_query_inputs'])
                # Operation 64 is a top rebuild, so its table holds all keys.
                recovered = recover(h.levels[-1].bins)
                self.assertEqual(set(recovered), set(oracle))
                for key, expected in oracle.items():
                    self.assertEqual(recovered[key][1][1:], expected)

    def test_latest_buffer_copy_and_promotion(self):
        h = HierarchicalORAM({0: ['old'], 1: []}, N=32, B=4, T=4)
        self.assertEqual(h.access(0, ['first', 'second']), ['old'])
        self.assertEqual(h.access(0), ['first', 'second'])
        self.assertEqual(h.access(0, []), ['first', 'second'])
        self.assertEqual(h.access(0), [])
        self.assertEqual(h.access(0), [])
        # Only the first request for key 0 reaches the setup table as real.
        top_real = [x for x in h.query_audit if x['level'] == h.J and x['real']]
        self.assertEqual(len(top_real), 1)

    def test_schedule_and_counts_ignore_keys_lengths_and_hits(self):
        for kind in ('peeling', 'one-choice'):
            initial = {k: [k] for k in range(8)}
            a = HierarchicalORAM(initial, 64, 4, 2, kind, 8, 3)
            b = HierarchicalORAM(initial, 64, 4, 2, kind, 8, 3)
            for op in range(32):
                a.access(0, [('a', op)] * (op % 4))
                b.access(op % 8, [('b', op)] * ((op + 2) % 4))
            self.assertEqual(a.cost, b.cost)
            self.assertEqual([(x['level'], x['generation'], x['touches'], x['trace_sha256']) for x in a.build_history],
                             [(x['level'], x['generation'], x['touches'], x['trace_sha256']) for x in b.build_history])
            self.assertEqual([x['touches'] for x in a.access_history],
                             [x['touches'] for x in b.access_history])
            self.assertEqual([x.occupied for x in a.levels], [x.occupied for x in b.levels])
            self.assertEqual([x.generation for x in a.levels], [x.generation for x in b.levels])

    def test_top_includes_old_records_and_fresh_hash_generation(self):
        h = HierarchicalORAM({k: [k] for k in range(24)}, 64, 4, 2, security_bits=8)
        generation = h.levels[-1].generation
        for op in range(32):
            self.assertEqual(h.access(0, [op]), [0 if op == 0 else op - 1])
        self.assertGreater(h.levels[-1].generation, generation)
        self.assertEqual(set(recover(h.levels[-1].bins)), set(range(24)))
        self.assertEqual(h.access(23), [23])

    def test_small_table_scan_fallback(self):
        for kind in ('peeling', 'one-choice'):
            cfg = choose_table(kind, 16, 4, 4, 128)
            self.assertEqual(cfg['kind'], 'scan')
            self.assertEqual(cfg['storage_words'], 16)
            self.assertEqual(cfg['lookup_words'], 16)

    def test_top_holds_N_length_one_records(self):
        h = HierarchicalORAM({k: [] for k in range(64)}, 64, 4, 2, security_bits=8)
        self.assertEqual(h.levels[-1].config['nmax'], 64)
        for op in range(32):
            self.assertEqual(h.access(op % 64), [])
        self.assertEqual(set(recover(h.levels[-1].bins)), set(range(64)))

    def test_failed_build_stops_without_retry(self):
        class CollidingHierarchy(HierarchicalORAM):
            def _hash(self, level, token):
                return (0, 1) if level.config['C'] > 1 else (0, 0)

        with self.assertRaisesRegex(RuntimeError, 'generation 1'):
            CollidingHierarchy({k: [k, k, k] for k in range(128)},
                               512, 4, 4, security_bits=8, nmax=128)

    def test_peeling_backend_through_successful_top_rebuild(self):
        oracle = {k: [k] for k in range(64)}
        h = HierarchicalORAM(oracle, 256, 4, 4, security_bits=8, nmax=64)
        self.assertTrue(any(x.config['kind'] == 'peeling' for x in h.levels))
        for op in range(64):
            key = (op * 17) % 64 if op % 3 else 0
            payload = [('new', op, j) for j in range(op % 4)] if op % 2 else None
            self.assertEqual(h.access(key, payload), oracle[key])
            if payload is not None:
                oracle[key] = payload
        self.assertEqual(h.summary()['top_rebuilds'], 1)
        recovered = recover(h.levels[-1].bins)
        self.assertEqual({k: row[1][1:] for k, row in recovered.items()}, oracle)


if __name__ == '__main__':
    unittest.main()
