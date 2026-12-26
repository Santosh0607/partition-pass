"""Independent post-run check using only the saved input and outcome arrays."""
import json
import math
from pathlib import Path
import sys


def check_coverage(raw):
    """Require exactly the trials promised by the benchmark's v1 arguments."""
    if raw.get("format") != "partition-pass-bench/v1":
        raise ValueError("unsupported benchmark format")
    repeats = raw["arguments"]["repeats"]
    attempts = raw["arguments"]["attempts"]
    if type(repeats) is not int or not 1 <= repeats <= 5:
        raise ValueError("invalid declared repeat count")
    if type(attempts) is not int or attempts not in range(160, 5121, 160):
        raise ValueError("invalid declared attempt count")
    remaining = {(i, n, mode) for i in range(1, repeats + 1)
                 for n in (2, 8, 32) for mode in ("balanced", "skew80")}
    for run in raw["runs"]:
        trial = (run["repeat"], run["edges"], run["demand"])
        if (type(trial[0]) is not int or type(trial[1]) is not int
                or type(trial[2]) is not str or trial not in remaining):
            raise ValueError("unexpected or repeated benchmark trial")
        if type(run["attempts"]) is not int or run["attempts"] != attempts:
            raise ValueError("trial length differs from declared attempts")
        remaining.remove(trial)
    if remaining:
        raise ValueError(f"missing {len(remaining)} declared benchmark trial(s)")


def audit(path):
    raw=json.loads(Path(path).read_text())
    check_coverage(raw)
    for r in raw["runs"]:
        v=r["raw"]; stock=[r["equal_per_edge"]]*r["edges"]; n=r["attempts"]
        assert r["capacity"]==sum(stock)
        assert all(len(v[k])==n for k in ["requested_edge_by_attempt","spend_call_latency_ns","admitted_0_or_1","stranded_denial_0_or_1"])
        for j,ok,bad in zip(v["requested_edge_by_attempt"],v["admitted_0_or_1"],v["stranded_denial_0_or_1"]):
            assert 0<=j<len(stock)
            assert ok==int(stock[j]>0)
            assert bad==int(not ok and sum(stock)>0)
            stock[j]-=ok
        assert sum(stock)==r["unused_on_settlement"]
        assert sum(v["stranded_denial_0_or_1"])==r["stranded_denials"]
        assert n-r["admitted"]==r["denied"] and r["admitted"]+sum(stock)==r["capacity"]
        lat=sorted(v["spend_call_latency_ns"]);assert min(lat)>0
        for p in (50,95,99):
            assert r["spend_latency"][f"p{p}_ms"]==round(lat[math.ceil(n*p/100)-1]/1e6,6)
        q=r["sync"];assert r["admitted"]+r["edges"]==q["unique_events"]
        assert len(v["submit_call_latency_ns"])==q["unique_events"]+q["duplicate_submissions_after_restart"]
    print(f"{Path(path).name}: independently reconstructed every admission/stranded outcome, capacity and primary percentiles across {len(raw['runs'])} runs.")


if __name__=="__main__":
    if not __debug__:raise RuntimeError("use Python without -O")
    for arg in sys.argv[1:]:audit(arg)
