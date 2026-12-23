"""Independent post-run check using only the saved input and outcome arrays."""
import json
import math
from pathlib import Path
import sys


def audit(path):
    raw=json.loads(Path(path).read_text())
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
