"""Partition Pass local SQLite bench. Synthetic only, one driver, no sockets."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import random
import sqlite3
import statistics
import tempfile
from time import perf_counter_ns as clock
from partition_pass import Authority, Edge, connect

CORE_SHA = "845da8eaf3d214105ab95571b030126fd613823bfa48f0821ef91fc3d7d81184"
ZIP_SHA = "1feca70489c9fc7b56d3b4f65c45aa655dadbc94fdbf5cc53ec043248f0ed1c0"


def check(condition, what):
    if not condition:raise RuntimeError("benchmark check failed: "+what)


def percentiles(times):
    ordered=sorted(times)
    return {f"p{p}_ms":round(ordered[math.ceil(len(ordered)*p/100)-1]/1e6,6) for p in (50,95,99)}


def hardware(tmp):
    def first(path):
        try:return Path(path).read_text().strip()
        except OSError:return None
    lines=(first("/proc/cpuinfo") or "").splitlines()
    models=[x.partition(":")[2].strip() for x in lines if x.startswith("model name")]
    mounts=(first("/proc/self/mountinfo") or "").splitlines()
    applicable=[]
    for m in mounts:
        pre,_,post=m.partition(" - ")
        if post and len(pre.split())>4:
            mp=Path(pre.split()[4])
            if Path(tmp).resolve().is_relative_to(mp):applicable.append((len(str(mp)),post.split()[0]))
    return {"os":platform.system(),"kernel":platform.release(),"machine":platform.machine(),
            "cpu_model":models[0] if models else platform.processor() or "unreported",
            "visible_logical_cpus":os.cpu_count(),
            "affinity_cpus":len(os.sched_getaffinity(0)) if hasattr(os,"sched_getaffinity") else None,
            "cgroup_cpu_max":first("/sys/fs/cgroup/cpu.max"),
            "cgroup_memory_max_bytes":first("/sys/fs/cgroup/memory.max"),
            "filesystem_type":max(applicable)[1] if applicable else "unreported",
            "python":platform.python_version(),"sqlite":sqlite3.sqlite_version}


def workload(n,total,mode,seed):
    rng=random.Random(seed)
    if mode=="balanced":
        rows=[j for j in range(n) for _ in range(total//n)]
    else:
        hot=4*total//5
        rows=[0]*hot+[1+i%(n-1) for i in range(total-hot)]
    rng.shuffle(rows);return rows


def single(root,n,total,mode,seed,repeat):
    K=4*total//5;allocation=K//n
    schedule=workload(n,total,mode,seed)
    hpath=root/"c.sqlite"; h=Authority.create(hpath,{"P":K})
    edges=[];gids=[]; remaining=[]; consumed=set()
    for j in range(n):
        e=h.enroll_edge(root/f"E{j}.sqlite",f"E{j}")
        issue=h.issue("P",e.owner,allocation,"initial-"+str(j))
        check(issue["code"]=="ISSUED","initial issue")
        grant=issue["grant"];check(e.install(grant)["code"]=="INSTALLED","install")
        edges.append(e);gids.append(grant["grant"])
        # Only the oracle knows serial token labels; they never enter the protocol.
        remaining.append(list(range(j*allocation,(j+1)*allocation)))
    check(h.pool("P")["free"]==0,"after initial allocation")
    with closing(connect(hpath)) as db:
        settings={"journal_mode":db.execute("PRAGMA journal_mode").fetchone()[0],
                  "synchronous":db.execute("PRAGMA synchronous").fetchone()[0],
                  "foreign_keys":db.execute("PRAGMA foreign_keys").fetchone()[0]}
    check(settings=={"journal_mode":"wal","synchronous":2,"foreign_keys":1},"durability settings")
    latency=[];results=[];stranded=[];all_unused=K
    begin=clock()
    for i,j in enumerate(schedule):
        expected=bool(remaining[j]);had_global=all_unused>0
        t=clock();receipt=edges[j].spend(gids[j],1,"u"+str(i));latency.append(clock()-t)
        accepted=receipt["code"]=="ACCEPTED"
        check(accepted==expected and receipt["code"] in ("ACCEPTED","NO_LOCAL_RIGHTS"),"oracle vs edge")
        results.append(int(accepted));stranded.append(int(not accepted and had_global))
        if accepted:
            token=remaining[j].pop();check(token not in consumed,"unique token")
            consumed.add(token);all_unused-=1
        check(len(consumed)+all_unused==K and all_unused>=0,"each spend decision")
    spend_elapsed=clock()-begin
    used=len(consumed)
    check(sum(map(len,remaining))==all_unused,"oracle distribution")
    for j,e in enumerate(edges):
        check(e.state(gids[j])["used"]==allocation-len(remaining[j]),"local spent")
        check(h.progress(gids[j])["used"]==0,"unreported offline spend not visible")
        sealed=e.seal(gids[j],"seal")
        check(sealed["returned"]==len(remaining[j]),"oracle return calculation")
    # Whole local outboxes exist, no Acks or sockets. Include initial loading in phase time.
    start=clock();lists=[e.events(g) for e,g in zip(edges,gids)]
    interleaved=[(j,arr[s]) for s in range(max(map(len,lists))) for j,arr in enumerate(lists) if s<len(arr)]
    cut=len(interleaved)//2
    expected_free=0;confirmed_spent=0; acknowledged={};outstanding=set(range(n));submit_times=[]
    def submit(j,ev):
        nonlocal expected_free,confirmed_spent
        t=clock();r=h.submit("E"+str(j),ev);submit_times.append(clock()-t)
        key=(j,ev["seq"])
        check(r["grant"]==gids[j] and r["seq"]==ev["seq"],"ACK identity")
        if key in acknowledged:
            check(r==acknowledged[key],"stable duplicate ACK")
        else:
            check(r["code"]==("SETTLED" if ev["kind"]=="CLOSE" else "APPLIED"),"ordered replay")
            acknowledged[key]=r
            if ev["kind"]=="CLOSE":
                check(j in outstanding and r["returned"]==len(remaining[j]),"single oracle return")
                outstanding.remove(j);expected_free+=r["returned"]
            else:
                confirmed_spent+=ev["units"]
    for j,ev in interleaved[:cut]:submit(j,ev)
    pre_ns=clock()-start
    # Harness observed last committed effect for verification only; the resumer is not given any ACK list.
    check(h.pool("P")["free"]==expected_free,"persisted pre-interruption free")
    check(K==expected_free+used+sum(len(remaining[j]) for j in outstanding),"consistent interrupted cut")
    before_ack_count=len(acknowledged);t=clock()
    h=Authority(hpath);edges=[Edge(root/f"E{j}.sqlite") for j in range(n)]
    # Inclusive replay simulates a missing final reply; reopen original files, never replicas.
    for j in range(n):
        prefix=h.progress(gids[j])["seq"]
        for ev in edges[j].events(gids[j]):
            if ev["seq"]>=max(1,prefix):submit(j,ev)
    resume_ns=clock()-t
    check(not outstanding and expected_free+used==K and confirmed_spent==used,"final conservation")
    free=h.pool("P")["free"]
    check(free==expected_free and len(acknowledged)==used+n,"durable complete history")
    for j,g in enumerate(gids):
        v=h.progress(g);st=edges[j].state(g)
        check(v["phase"]=="SETTLED" and st["phase"]=="SEALED" and v["used"]==st["used"] and
              v["returned"]==len(remaining[j]) and v["seq"]==st["seq"] and v["next"] is None,"settled journal")
    counts=Counter(schedule)
    # Behavior-only alternatives using the same generated arrival sequence, not measured DB runs.
    online=min(K,len(schedule))
    stale=sum(min(K,counts[j]) for j in range(n))
    return {"repeat":repeat,"seed":seed,"edges":n,"demand":mode,"capacity":K,"equal_per_edge":allocation,
            "attempts":len(schedule),"admitted":used,"denied":len(schedule)-used,
            "stranded_denials":sum(stranded),"global_exhaustion_denials":len(schedule)-used-sum(stranded),
            "stranded_share_attempts":sum(stranded)/len(schedule),
            "stranded_rights_other_grant_same_edge":0,"stranded_rights_other_edges":sum(stranded),
            "unused_on_settlement":free,"max_observed_capacity_excess":max(0,used-K),
            "spend_loop_elapsed_ms":spend_elapsed/1e6,"attempts_per_sec":len(schedule)*1e9/spend_elapsed,
            "spend_latency":percentiles(latency),
            "spend_success_latency":percentiles([l for l,a in zip(latency,results) if a]),
            "spend_denial_latency":percentiles([l for l,a in zip(latency,results) if not a]),
            "sync":{"unique_events":len(interleaved),"cut_after_committed_events":before_ack_count,
                    "new_events_after_restart":len(interleaved)-before_ack_count,
                    "duplicate_submissions_after_restart":len(submit_times)-len(acknowledged),
                    "pre_interruption_ms":pre_ns/1e6,"resume_to_convergence_ms":resume_ns/1e6,
                    "active_drain_ms":(pre_ns+resume_ns)/1e6,"submit_latency":percentiles(submit_times)},
            "invariant_checks":"passed","settings":settings,
            "counterfactual_counts_only":{"online_connected_admitted":online,"online_disconnected_admitted":0,
                "naive_independent_full_capacity_admitted":stale,"naive_excess":max(0,stale-K)},
            "raw":{"requested_edge_by_attempt":schedule,"admitted_0_or_1":results,
                   "stranded_denial_0_or_1":stranded,"spend_call_latency_ns":latency,
                   "submit_call_latency_ns":submit_times}}


def main():
    p=argparse.ArgumentParser();p.add_argument("--attempts",type=int,default=640)
    p.add_argument("--repeats",type=int,default=3);p.add_argument("--seed",type=int,default=4357)
    p.add_argument("--output",default="bench-results.json")
    o=p.parse_args()
    if o.attempts not in range(160,5121,160) or not 1<=o.repeats<=5:p.error("attempts: multiple of 160, 160..5120; repeats: 1..5")
    dest=Path(o.output)
    if dest.exists():p.error("output file exists; use a new name")
    sha=hashlib.sha256(Path(__file__).with_name("partition_pass.py").read_bytes()).hexdigest()
    check(sha==CORE_SHA,"exact v0.2.0 core digest")
    scenarios=[(n,m) for n in (2,8,32) for m in ("balanced","skew80")]
    with tempfile.TemporaryDirectory(prefix="partition-pass-bench-") as base:
        env=hardware(base);base=Path(base)
        with tempfile.TemporaryDirectory(dir=base) as d:single(Path(d),2,160,"balanced",o.seed-1,0)
        out=[];whole=clock()
        for repeat in range(1,o.repeats+1):
            shift=(2*(repeat-1))%len(scenarios)
            for n,mode in scenarios[shift:]+scenarios[:shift]:
                seed=o.seed+repeat*10000+n*10+(mode=="skew80")
                with tempfile.TemporaryDirectory(dir=base) as d:
                    row=single(Path(d),n,o.attempts,mode,seed,repeat)
                out.append(row);print(f"{repeat} {n} {mode}: {row['admitted']}/{o.attempts}, {row['stranded_denials']} stranded",flush=True)
        outdoc={"format":"partition-pass-bench/v1","release_zip_sha256":ZIP_SHA,"core_sha256":sha,
                "environment":env,"arguments":vars(o),"warmup":"1 x 160 attempts, 2 desks, balanced; excluded",
                "total_wall_s_excluding_warmup":(clock()-whole)/1e9,"runs":out}
        with dest.open("x") as f:json.dump(outdoc,f,separators=(",",":"));f.write("\n")

if __name__=="__main__":main()
