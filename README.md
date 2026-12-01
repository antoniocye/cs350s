# Weighted hierarchical ORAM

Implementation for *Oblivious Hashing for Records of Secret Lengths*. The binary
hierarchy supports reads and length-changing writes using either weighted peeling
or weighted one-choice tables.

Requires Python 3.10 or newer. No third-party packages.

## Tests

```sh
python3 -m unittest -v test_peeling test_horam
python3 verify_results.py
```

The tests cover record recovery, updates, rebuilds, failure handling, and access
traces. The verifier checks the recorded results and file hashes.

## Benchmarks

Run from the repository root:

```sh
python3 benchmark_horam.py --N 1024 --B 4 --nmax 256 --output rerun-1024.json
python3 benchmark_horam.py --N 4096 --B 16 --nmax 512 --output rerun-4096-16.json
python3 benchmark_horam.py --N 4096 --B 4 --nmax 1024 --security-bits 64 --accesses 1024 --families uniform-writes --output rerun-4096-4-64.json
```

`N` bounds total live words, `B` bounds words per record including its header,
and `nmax` bounds the record count. These runs use seed 0 and four buffer slots.

[horam-results.json](horam-results.json) contains 14 runs totaling 8,192 accesses.
The code uses plaintext memory and bitonic sorting; costs count reads and writes
of payload and metadata cells. Online costs include lookup, buffer append, and
rebuilding, with setup counted separately.

In the third configuration, peeling reduces lookup traffic by 40% at the same
storage capacity, but rebuilds make total online work 2.68 times the one-choice
cost. One-choice also uses fewer total cell accesses in the other configurations.

## Code

- [horam.py](horam.py): hierarchy, accesses, and rebuild schedule.
- [peel_records.py](peel_records.py): weighted peeling table construction.
- [table_backend.py](table_backend.py): one-choice table and failure bounds.

`HierarchicalORAM.access(key)` returns the current payload;
`access(key, new_payload)` returns the old payload and replaces it. Keys must be
present at setup, and writes must stay within the public length bounds.
