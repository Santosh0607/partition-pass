"""Build Markdown summary strictly from saved raw JSON; no DB or network access."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median


def make(src):
    d=json.loads(Path(src).read_text());runs=d["runs"];by=defaultdict(list)
    for x in runs:
        n=x["attempts"];r=x["raw"]
        if not (n==len(r["admitted_0_or_1"])==len(r["spend_call_latency_ns"]) and
                sum(r["admitted_0_or_1"])==x["admitted"] and
                sum(r["stranded_denial_0_or_1"])==x["stranded_denials"] and
                x["admitted"]+x["denied"]==n and x["capacity"]-x["admitted"]==x["unused_on_settlement"] and
                x["sync"]["unique_events"]==x["admitted"]+x["edges"] and x["invariant_checks"]=="passed"):
            raise RuntimeError("raw-data parity validation failed")
        by[(x["edges"],x["demand"])].append(x)
    env=d["environment"];a=d["arguments"]
    out=["# Partition Pass · SQLite recovery benchmark", "",
         f"Measured the unmodified v0.2.0 core across {len(runs)} runs and {sum(x['attempts'] for x in runs):,} distinct one-unit requests. All conservation and replay checks passed in these runs. One separate 160-request warm-up was excluded.", "",
         "## Admissions: what happens when most customers choose one desk?", "",
         f"Each run had {a['attempts']} attempted admissions and {runs[0]['capacity']} places. All capacity was allocated evenly before disconnection. “Balanced” means equal total requests per desk in shuffled order, not perfect round-robin timing. “Skewed” means 80% of requests went to desk 0; the remainder was spread approximately equally among the others.", "",
         "| Simulated desks | Demand | Admitted / denied per run | Stranded refusals / all attempts (across repeats) | Unused places at end per run |",
         "|---:|:---|---:|---:|---:|"]
    for (n,m),xs in sorted(by.items()):
        q=xs[0];st=sum(x["stranded_denials"] for x in xs);all_req=sum(x["attempts"] for x in xs)
        out.append(f"| {n} | {m} | {q['admitted']} / {q['denied']} | {st}/{all_req} ({100*st/all_req:.1f}%) | {q['unused_on_settlement']} |")
    out+=["","A stranded refusal means this particular request was rejected while enough *globally unspent* rights existed at another desk at that instant. This still denies that customer, even if another desk later consumes a place. Balanced demand can have transient stranded refusals even when every place is eventually used. There was one grant per desk, so no same-desk/other-grant stranded refusals in this workload.","",
          "## Measured timings","",
          "Each displayed timing is the **median of per-run values**, not a pooled percentile. Local latency measures one spend call through commit and includes durable denials; throughput counts all attempts in the serial driver loop. No HTTP transport or concurrent load is timed here.","",
          "| Desks | Demand | Attempts/s | Local p50 ms | Local p95 ms | Local p99 ms | Active full drain ms | Resume→convergence ms |",
          "|---:|:---|---:|---:|---:|---:|---:|---:|"]
    for (n,m),xs in sorted(by.items()):
        val=lambda name:median(x["spend_latency"][name] for x in xs)
        out.append(f"| {n} | {m} | {median(x['attempts_per_sec'] for x in xs):.0f} | {val('p50_ms'):.3f} | {val('p95_ms'):.3f} | {val('p99_ms'):.3f} | {median(x['sync']['active_drain_ms'] for x in xs):.1f} | {median(x['sync']['resume_to_convergence_ms'] for x in xs):.1f} |")
    out+=["","Recovery timing interrupted an ordered, round-robin upload halfway through its unique outbox events. The client then constructed new owner handles on the same files, read the durable confirmed prefix, replayed that edge’s last confirmed event (if any) and submitted its remaining backlog. Each run verified identical acknowledgements for retransmitted events, and persisted settled totals. Resume time includes reopen, progress reads, outbox loads and submissions; active drain adds the pre-interruption phase. It excludes idle time, intermediate invariant inspection and final reporting, and is not a power-loss, network or disk-repair latency.","",
          "## Measurement context","",
          f"- OS and runtime: {env['os']} {env['kernel']}, {env['machine']}; Python {env['python']}, SQLite {env['sqlite']}.",
          f"- CPU reported to guest: {env['cpu_model']}; {env['visible_logical_cpus']} visible logical CPUs, affinity {env['affinity_cpus']}; reported cgroup CPU quota: {env['cgroup_cpu_max'] or 'not available'}. No dedicated-hardware or fixed-frequency claim.",
          f"- Storage: temporary local files on {env['filesystem_type']}; reported cgroup memory cap: {env['cgroup_memory_max_bytes'] or 'not available'}. Underlying device type and cache policy unknown. SQLite WAL / synchronous FULL (2) / foreign keys ON verified. One owner call opens and closes its own connection. A single Python driver schedules all edges serially.",
          f"- Base seed {a['seed']}; {a['repeats']} repetitions/configuration; execution order rotates across repetitions. Total benchmark wall time excluding warm-up {d['total_wall_s_excluding_warmup']:.2f}s.",
          "- Unit costs in raw JSON are nanoseconds; p50/p95/p99 use nearest rank, no interpolation. No confidence intervals or extrapolation. Host contention can change timings; different demand and a different allocation policy change refusal rates.","",
          "## Interpretation","",
          "A connected central gate with perfect pooling would admit the first K requests; a strictly online-only gate during a complete outage would admit none. The raw file also includes the arithmetic outcome for a naive model letting each disconnected desk spend the entire initial K. These are behavior-only counterfactuals, not DB performance comparisons.",
          "","Storage medium matters: tmpfs figures are RAM-backed and cannot measure durable-device flush latency; ext4 figures are through a virtual block device with unknown physical backing and cache policy. No crash/power-loss durability tests are inferred from either.\n\nThe v0.2.0 three-process loopback demo separately demonstrates real process restarts and a dropped HTTP acknowledgement. Here 2/8/32 means **distinct persistent edge databases** in one serial process, not 2/8/32 live processes, machines or customers. Additional throughput with parallel clients, production demand, rollback recovery and real-world adoption were not measured.",""]
    return "\n".join(out)


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("results");p.add_argument("--output")
    a=p.parse_args();s=make(a.results)
    if a.output:
        with Path(a.output).open("x") as f:f.write(s)
    else:print(s)
