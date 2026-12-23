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
| 2 | balanced | 988 | 0.672 | 2.676 | 4.870 | 578.6 | 324.7 |
| 2 | skew80 | 773 | 0.919 | 3.064 | 6.113 | 661.8 | 252.4 |
| 8 | balanced | 860 | 0.878 | 2.761 | 4.606 | 463.2 | 226.3 |
| 8 | skew80 | 1417 | 0.587 | 1.291 | 2.730 | 224.3 | 135.1 |
| 32 | balanced | 779 | 0.836 | 2.703 | 5.042 | 852.1 | 445.0 |
| 32 | skew80 | 703 | 0.644 | 4.338 | 9.001 | 288.1 | 188.0 |

Recovery timing interrupted an ordered, round-robin upload halfway through its unique outbox events. The client then constructed new owner handles on the same files, read the durable confirmed prefix, replayed that edge’s last confirmed event (if any) and submitted its remaining backlog. Each run verified identical acknowledgements for retransmitted events, and persisted settled totals. Resume time includes reopen, progress reads, outbox loads and submissions; active drain adds the pre-interruption phase. It excludes idle time, intermediate invariant inspection and final reporting, and is not a power-loss, network or disk-repair latency.

## Measurement context

- OS and runtime: Linux 6.18.64, x86_64; Python 3.12.16, SQLite 3.55.0.
- CPU reported to guest: AMD EPYC 7763 64-Core Processor; 9 visible logical CPUs, affinity 9; reported cgroup CPU quota: not available. No dedicated-hardware or fixed-frequency claim.
- Storage: temporary local files on tmpfs; reported cgroup memory cap: not available. Underlying device type and cache policy unknown. SQLite WAL / synchronous FULL (2) / foreign keys ON verified. One owner call opens and closes its own connection. A single Python driver schedules all edges serially.
- Base seed 4357; 3 repetitions/configuration; execution order rotates across repetitions. Total benchmark wall time excluding warm-up 26.24s.
- Unit costs in raw JSON are nanoseconds; p50/p95/p99 use nearest rank, no interpolation. No confidence intervals or extrapolation. Host contention can change timings; different demand and a different allocation policy change refusal rates.

## Interpretation

A connected central gate with perfect pooling would admit the first K requests; a strictly online-only gate during a complete outage would admit none. The raw file also includes the arithmetic outcome for a naive model letting each disconnected desk spend the entire initial K. These are behavior-only counterfactuals, not DB performance comparisons.

Storage medium matters: tmpfs figures are RAM-backed and cannot measure durable-device flush latency; ext4 figures are through a virtual block device with unknown physical backing and cache policy. No crash/power-loss durability tests are inferred from either.

The v0.2.0 three-process loopback demo separately demonstrates real process restarts and a dropped HTTP acknowledgement. Here 2/8/32 means **distinct persistent edge databases** in one serial process, not 2/8/32 live processes, machines or customers. Additional throughput with parallel clients, production demand, rollback recovery and real-world adoption were not measured.
