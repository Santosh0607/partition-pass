# Verification evidence

- [Service test output](service/Partition-Pass-v0.2.0-Test-Report.txt) and [ten-place demo](service/DEMO-v0.2.0.txt): 21 tests; 14 core and 7 process/HTTP cases.
- [Separately written internal review](independent/REVIEW.md), [probe source](independent/independent_service_probe.py) and [raw result](independent/probe-result.json): one black-box scenario with **27 assertions**, not 27 additional system tests. It ended at confirmed spend 2 / free capacity 1 for a three-place pool. It uses Linux /proc to observe the process listener and does not import project code. This was AI-assisted internal verification, not independent external human endorsement.
- [Benchmark evidence](../benchmarks/README.md): admissions, local timings, observed stranded rights and resume measurements. Runtime is not a durability or security certification.

From the repository root, reproduce the service probe on Linux:

```sh
python3 -B evidence/independent/independent_service_probe.py .
```

Recorded logs refer to the tested source revision. The source, logs and probe are unchanged. One word in the original reviewer narrative was corrected from “published” to “documented” because the recorded test was on an internal artifact. No recorded outcome or data was changed.
