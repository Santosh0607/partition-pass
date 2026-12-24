# Benchmark evidence

The [primary measured report](Partition-Pass-Ext4-Benchmark.md) and [RAM-backed comparison](RAM-Backed-Comparison.md) each use 18 trials and 11,520 synthetic one-unit requests, with the same demand inputs. They are not independent samples of real customer demand. Real SQLite transactions are made by one serial driver against 2, 8 or 32 separate edge files, not separate networked workers. Read the reports for hardware and settings, denominators, refusal definitions, and why the storage medium matters.

From the repository root, verify and regenerate the primary summary:

```sh
python3 -B benchmarks/audit.py benchmarks/disk-bench-results.json benchmarks/bench-results.json
python3 -B benchmarks/summarize.py benchmarks/disk-bench-results.json
```

The audit requires one row for each declared repeat, desk count (2, 8, 32), and demand pattern (balanced or skewed). Rows may arrive in any order. It checks trial identities and lengths, not whether the seed or workload labels accurately describe how a report was generated. Test these coverage checks with `python3 -B -m unittest test_benchmark_audit`.

Raw [ext4](disk-bench-results.json) and [tmpfs](bench-results.json) results contain the demand arrays, dispositions, seeds and per-call latency. The [benchmark driver](../benchmark.py) pins the exact original core module digest. To run a fresh trial on a disk-backed directory you control:

```sh
mkdir -m 700 my-disk-bench
TMPDIR="$PWD/my-disk-bench" python3 -B benchmark.py --attempts 640 --repeats 3 --seed 4357 --output my-results.json
python3 -B benchmarks/audit.py my-results.json
```

Use the smaller `--attempts 160 --repeats 1` for a smoke run. Each output path must be unused. Do not point this at live customer data. No guarantees about throughput, physical power-loss durability, product-market demand or production scale.
