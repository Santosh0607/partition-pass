# Partition Pass · SQLite recovery benchmark

Measured the unmodified v0.2.0 core across 18 runs and 11,520 distinct one-unit requests. All conservation and replay checks passed in these runs. One separate 160-request warm-up was excluded.

## Admissions: what happens when most customers choose one desk?

Each run had 640 attempted admissions and 512 places. All capacity was allocated evenly before disconnection. “Balanced” means equal total requests per desk in shuffled order, not perfect round-robin timing. “Skewed” means 80% of requests went to desk 0; the remainder was spread approximately equally among the others.

| Simulated desks | Demand | Admitted / denied per run | Stranded refusals / all attempts (across repeats) | Unused places at end per run |
|---:|:---|---:|---:|---:|
| 2 | balanced | 512 / 128 | 16/1920 (0.8%) | 0 |
| 2 | skew80 | 384 / 256 | 768/1920 (40.0%) | 128 |
| 8 | balanced | 512 / 128 | 80/1920 (4.2%) | 0 |
| 8 | skew80 | 192 / 448 | 1344/1920 (70.0%) | 320 |
| 32 | balanced | 512 / 128 | 217/1920 (11.3%) | 0 |
| 32 | skew80 | 144 / 496 | 1488/1920 (77.5%) | 368 |

A stranded refusal means this particular request was rejected while enough *globally unspent* rights existed at another desk at that instant. This still denies that customer, even if another desk later consumes a place. Balanced demand can have transient stranded refusals even when every place is eventually used. There was one grant per desk, so no same-desk/other-grant stranded refusals in this workload.

## Measured timings

Each displayed timing is the **median of per-run values**, not a pooled percentile. Local latency measures one spend call through commit and includes durable denials; throughput counts all attempts in the serial driver loop. No HTTP transport or concurrent load is timed here.

| Desks | Demand | Attempts/s | Local p50 ms | Local p95 ms | Local p99 ms | Active full drain ms | Resume→convergence ms |
|---:|:---|---:|---:|---:|---:|---:|---:|
| 2 | balanced | 47 | 17.232 | 46.301 | 84.591 | 9863.0 | 4430.0 |
| 2 | skew80 | 59 | 14.093 | 35.181 | 53.149 | 6933.9 | 3189.7 |
| 8 | balanced | 61 | 13.890 | 33.006 | 54.238 | 10590.4 | 4744.8 |
| 8 | skew80 | 54 | 15.498 | 42.806 | 68.760 | 4582.6 | 1965.8 |
| 32 | balanced | 55 | 14.870 | 37.908 | 63.649 | 11088.0 | 4931.7 |
| 32 | skew80 | 54 | 16.873 | 34.944 | 67.904 | 2989.1 | 1620.4 |

Recovery timing interrupted an ordered, round-robin upload halfway through its unique outbox events. The client then constructed new owner handles on the same files, read the durable confirmed prefix, replayed that edge’s last confirmed event (if any) and submitted its remaining backlog. Each run verified identical acknowledgements for retransmitted events, and persisted settled totals. Resume time includes reopen, progress reads, outbox loads and submissions; active drain adds the pre-interruption phase. It excludes idle time, intermediate invariant inspection and final reporting, and is not a power-loss, network or disk-repair latency.

## Measurement context

- OS and runtime: Linux 6.18.64, x86_64; Python 3.12.16, SQLite 3.55.0.
- CPU reported to guest: AMD EPYC 7763 64-Core Processor; 9 visible logical CPUs, affinity 9; reported cgroup CPU quota: not available. No dedicated-hardware or fixed-frequency claim.
- Storage: temporary local files on ext4; reported cgroup memory cap: not available. Underlying device type and cache policy unknown. SQLite WAL / synchronous FULL (2) / foreign keys ON verified. One owner call opens and closes its own connection. A single Python driver schedules all edges serially.
- Base seed 4357; 3 repetitions/configuration; execution order rotates across repetitions. Total benchmark wall time excluding warm-up 383.66s.
- Unit costs in raw JSON are nanoseconds; p50/p95/p99 use nearest rank, no interpolation. No confidence intervals or extrapolation. Host contention can change timings; different demand and a different allocation policy change refusal rates.

## Interpretation

A connected central gate with perfect pooling would admit the first K requests; a strictly online-only gate during a complete outage would admit none. The raw file also includes the arithmetic outcome for a naive model letting each disconnected desk spend the entire initial K. These are behavior-only counterfactuals, not DB performance comparisons.

Storage medium matters: tmpfs figures are RAM-backed and cannot measure durable-device flush latency; ext4 figures are through a virtual block device with unknown physical backing and cache policy. No crash/power-loss durability tests are inferred from either.

The v0.2.0 three-process loopback demo separately demonstrates real process restarts and a dropped HTTP acknowledgement. Here 2/8/32 means **distinct persistent edge databases** in one serial process, not 2/8/32 live processes, machines or customers. Additional throughput with parallel clients, production demand, rollback recovery and real-world adoption were not measured.
