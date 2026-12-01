# Hierarchical ORAM implementation

This directory executes the binary hierarchy described in *Oblivious Hashing
for Records of Secret Lengths*. A common access and rebuild procedure uses
either weighted peeling or weighted one-choice tables. Python 3.10 or newer
and the standard library are sufficient; this directory can run independently.

From this directory:

```sh
python3 -m unittest -v test_peeling test_horam
python3 verify_results.py
```

The regression suite checks whole-record recovery and newest-copy selection,
including writes that change length, promotion after reads, and accesses across
top-level rebuilds. It also checks fixed rebuild traces across different key
and length sequences, distinct query inputs within each table generation,
capacity failures, and exhaustive small weighted graphs. The verifier checks
the supplied measurements and file hashes without rerunning the access sequences.

## Accesses and rebuilds

`horam.HierarchicalORAM(records, N, B, T=4, kind='peeling', security_bits=20,
seed=0, nmax=None)` builds the hierarchy from a dictionary of integer keys to
payload lists. A record occupies one header word plus its payload. Public
parameters bound total live words (`N`), words per record (`B`), and record
count (`nmax`, which defaults to `N`). `T` is the number of buffer slots.

`access(key)` returns the current payload. `access(key, new_payload)` returns
the previous payload and replaces it. Each access scans the buffer, probes
every level, and appends the current version to a `B`-word buffer slot.
Subsequent levels receive fresh dummy inputs after a hit. Empty levels also
receive dummy inputs. Buffer slots outside the public valid prefix are read
and ignored, so clearing the buffer requires no server writes.

After every `T` accesses, the flush counter selects a target level by its
number of trailing zero bits, capped at the top level. The rebuild merges the
buffer with occupied lower levels and, for a top-level rebuild, the old top.
Later buffer copies and then lower levels take precedence. Each rebuilt table
uses a fresh generation in its hash domain. A failed build stops execution;
there is no retry. Records must be present at setup, and writes must keep the
live-word total within `N`.

`peel_records.py` supplies the weighted table rebuild. `peel_oblivious.py`
supplies instrumented memory, bitonic sorting, and record helpers.
`table_backend.py` supplies the one-choice builder and finite failure bounds.
`density_bound.py` supplies the exhaustive subset calculation used by tests.
The simulator represents server arrays in Python and counts their accesses;
lookup parsing retains at most a record payload. The hash seed and observer
logs make runs reproducible.

## Parameters and measurements

For each level, the experiment searches power-of-two bin counts within `4M`
words, where `M` is that level's public live-word budget. A candidate must meet
the per-build failure bound `2 ** -(security_bits + 1)`; its bound is also evaluated
with 80-digit decimal arithmetic. The selected candidate has the largest bin
count. A level uses an `M`-word scan if no admissible candidate improves on a
full scan's lookup cost. Both backends use the same public buffer size `T=4`.
This experimental choice of `T` is separate from the paper's asymptotic sizing
rule.

`horam-results.json` contains 14 executed runs totaling 8,192 accesses. Every
returned payload was checked against a dictionary model. The first two
configurations below each have uniform reads, uniform reads mixed with writes,
and repeated accesses to eight hot keys mixed with writes. Each completes two
top-level rebuilds. The third configuration uses uniform accesses mixed with
writes and completes one top-level rebuild. Writes occur on alternate accesses
and choose a new length uniformly within the remaining public budget.

| N | B | nmax | Security bits | Accesses per run | Backends |
|---:|---:|---:|---:|---:|---|
| 1,024 | 4 | 256 | 20 | 512 | Peeling and one-choice |
| 4,096 | 16 | 512 | 20 | 512 | Peeling and one-choice |
| 4,096 | 4 | 1,024 | 64 | 1,024 | Peeling and one-choice |

A cell access is one instrumented array read or write. Results separate setup,
lookup, buffer append, and rebuild costs. Lookup includes the full buffer scan.
The reported online average includes lookup, append, and rebuilds, and excludes
setup. Descriptor and payload cells each count as one access. The implementation
uses plaintext fixtures and bitonic sorting; these are abstract-memory counts,
not encrypted-system bandwidth or elapsed-time performance claims.

For the third configuration, peeling reads 1,536 cells per lookup, compared
with 2,560 for one-choice. Its rebuilds cost more: total online averages are
39,224.09375 and 14,640 cells per access, respectively. Both backends have the
same lookup count in each of the first two configurations. The results do not
include a maximum-size-padded backend. In the second configuration, the public
live-word budget is 4,096 while maximum-size framing would reserve
`nmax * B = 8,192` words before table overhead.

To rerun the recorded configurations into separate files:

```sh
python3 benchmark_horam.py --N 1024 --B 4 --nmax 256 --output rerun-1024.json
python3 benchmark_horam.py --N 4096 --B 16 --nmax 512 --output rerun-4096-16.json
python3 benchmark_horam.py --N 4096 --B 4 --nmax 1024 --security-bits 64 --accesses 1024 --families uniform-writes --output rerun-4096-4-64.json
```

The supplied runs use seed 0. Counts and address digests are deterministic;
recorded wall-clock fields depend on the machine and concurrent work.
`verify_results.py` validates the supplied snapshot. Its hashes will no longer
match if those files are changed.

`provenance.json` records the source paths and SHA-256 hashes of the table
modules, hierarchy implementation, benchmark driver, tests, and results.
