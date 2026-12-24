"""Bounded local conservation experiment; run: python concurrent_lab.py"""
import json
import multiprocessing as mp
from multiprocessing.connection import wait
import os
from pathlib import Path
import tempfile
import time

from benchmark import hardware
from partition_pass import Authority, Edge


GRANT = 8
CASES = {"balanced": (8, 8, 8, 8), "skewed": (14, 8, 6, 4)}
TIMEOUT = 30  # failure bound, never a performance target


def check(ok, label):
    if not ok:
        raise RuntimeError(label)


def worker(path, gid, attempts, fence, report):
    # No coordinator address, handle, or work from another desk.
    try:
        edge = Edge(path)
        codes = []
        for i in range(attempts):
            if i == 1:
                second_start = time.monotonic_ns()
            codes.append(edge.spend(gid, 1, f"buy-{i}")["code"])
            if i == 0:
                first_done = time.monotonic_ns()
                fence.wait(TIMEOUT)  # every first call returned before any second
        check(edge.seal(gid, "close")["code"] == "SEALED", "seal")
        report.send((os.getpid(), first_done, second_start, codes))
    finally:
        report.close()


def run_workers(jobs):
    ctx = mp.get_context("spawn")
    fence = ctx.Barrier(len(jobs))
    processes, channels, results = [], {}, [None] * len(jobs)
    deadline = time.monotonic() + TIMEOUT
    try:
        for i, (path, gid, count) in enumerate(jobs):
            rx, tx = ctx.Pipe(duplex=False)
            channels[rx] = i
            p = ctx.Process(target=worker, args=(path, gid, count, fence, tx))
            try:
                p.start()
                processes.append(p)
            finally:
                tx.close()
        pending = set(channels)
        while pending:
            ready = wait(pending, timeout=max(0, deadline - time.monotonic()))
            check(ready, "worker deadline")
            for rx in ready:
                results[channels[rx]] = rx.recv()
                pending.remove(rx)
        for p in processes:
            p.join(max(0, deadline - time.monotonic()))
            check(p.exitcode == 0, "worker did not exit cleanly")
        check([r[0] for r in results] == [p.pid for p in processes], "worker identity")
        check(len({r[0] for r in results}) == len(jobs), "distinct processes")
        # Same-host monotonic clock; allow equal readings on coarse clocks.
        check(max(r[1] for r in results) <= min(r[2] for r in results), "first-spend fence")
        return results
    finally:
        for rx in channels:
            rx.close()
        for p in processes:
            if p.is_alive():
                p.terminate()
        for p in processes:
            p.join(1)
            if p.is_alive():
                p.kill()
                p.join(1)
            p.close()


def check_desk(count, codes, events):
    # Calculated only from the fixed input budget and demand, never from DB totals.
    used = min(GRANT, count)
    back = GRANT - used
    check(codes == ["ACCEPTED"] * used + ["NO_LOCAL_RIGHTS"] * (count - used),
          "per-desk receipt oracle")
    expected = [("SPEND", i + 1, f"buy-{i}", 1, None, None) for i in range(used)]
    expected.append(("CLOSE", used + 1, "close", None, used, back))
    actual = [(e["kind"], e["seq"], e["command"], e.get("units"), e.get("spent"),
               e.get("returned")) for e in events]
    check(actual == expected, "per-desk persisted event oracle")
    return used, back


def run_case(folder, demand):
    capacity = len(demand) * GRANT
    hub_path = folder / "authority.sqlite"
    hub = Authority.create(hub_path, {"room": capacity})
    jobs = []
    for i, count in enumerate(demand):
        path = folder / f"desk-{i}.sqlite"
        edge = hub.enroll_edge(path, f"D{i}")
        grant = hub.issue("room", edge.owner, GRANT, f"issue-{i}")["grant"]
        check(edge.install(grant)["code"] == "INSTALLED", "install")
        jobs.append((path, grant["grant"], count))
    del hub
    responses = run_workers(jobs)
    # All workers have exited. Only now reopen the authority and synchronize.
    hub = Authority(hub_path)
    check(hub.pool("room")["free"] == 0, "offline capacity still allocated")
    streams, desks = [], []
    for i, ((path, gid, count), (pid, _, _, codes)) in enumerate(zip(jobs, responses)):
        edge = Edge(path)
        events = edge.events(gid)
        used, back = check_desk(count, codes, events)
        state = edge.state(gid)
        check((state["phase"], state["used"], state["seq"]) == ("SEALED", used, used + 1),
              "sealed local state")
        before = hub.progress(gid)
        check((before["phase"], before["used"], before["seq"], before["returned"])
              == ("OPEN", 0, 0, 0), "authority unexpectedly knew offline work")
        streams.append(events)
        desks.append(dict(desk=f"D{i}", pid=pid, attempts=count, accepted=used,
                          denied=count - used, returned=back))

    # Ordered within a grant; interleave the four grants, then retry each CLOSE.
    receipts = {}
    for pos in range(max(map(len, streams))):
        for i, events in enumerate(streams):
            if pos < len(events):
                event = events[pos]
                receipt = hub.submit(desks[i]["desk"], event)
                if pos + 1 == len(events):
                    check((receipt["code"], receipt["returned"])
                          == ("SETTLED", desks[i]["returned"]), "close receipt")
                    receipts[i] = receipt
                else:
                    check(receipt["code"] == "APPLIED", "spend receipt")
    for i, (_, gid, _) in enumerate(jobs):
        d = desks[i]
        settled = hub.progress(gid)
        check((settled["phase"], settled["used"], settled["returned"], settled["seq"])
              == ("SETTLED", d["accepted"], d["returned"], d["accepted"] + 1),
              "settled grant mismatch")
        check(hub.submit(d["desk"], streams[i][-1]) == receipts[i], "replayed CLOSE")
    free = hub.pool("room")["free"]
    accepted = sum(d["accepted"] for d in desks)
    check(free == sum(d["returned"] for d in desks) == capacity - accepted, "conservation")
    return dict(capacity=capacity, attempts=sum(demand), accepted=accepted,
                denied=sum(d["denied"] for d in desks), final_free=free, desks=desks)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        result = {"environment": hardware(root), "start_method": "spawn", "cases": {}}
        for name, counts in CASES.items():
            folder = root / name
            folder.mkdir()
            result["cases"][name] = run_case(folder, counts)
        print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
