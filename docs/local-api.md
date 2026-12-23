# Local command reference

Create a *new synthetic* lab in a nonexistent directory. From the repository root:

```sh
python3 -B service.py init my-lab --capacity 10
python3 -B service.py serve my-lab/authority.sqlite --port 8765
```

Start each edge in a different terminal:

```sh
python3 -B service.py edge my-lab/A.sqlite --port 8765
python3 -B service.py edge my-lab/B.sqlite --port 8765
```

The server prints its readiness record. Port 0 chooses an unused port; pass the result to both edges. Reopen existing files to restart; never rerun init to recover lost state. The automatic example in [process_lab.py](../process_lab.py) handles setup and teardown.

The coordinator supports POST JSON only: `/v1/issue` (pool, edge, units, command), `/v1/authority-command` (command), `/v1/progress` (grant), `/v1/pool` (pool), and `/v1/submit/A`, `/v1/submit/B` (event). Use exactly the expected fields and a single content length. The limit is 4,096 bytes. The named submit routes bind a desk label; they do not authenticate a caller.

Each edge reads one JSON object per line on stdin. Supported operations are install(grant envelope), spend(grant ID, units, command), seal(grant ID, command), state(grant ID), command(command ID), export-event(grant ID, seq) and sync(grant ID, budget). For example, after successfully installing a real grant envelope from this synthetic run, replace GRANT-ID with its grant ID:

```json
{"op":"spend","grant":"GRANT-ID","units":1,"command":"walkin-01"}
```

Spends and seals work with the coordinator offline. Explicit sync sends retained events and verifies stable acknowledgements. Its budget is 1–256 **new** events plus at most one inclusive replay. MORE means run another batch. SYNCED is relative to the observed local high-water mark. SYNC_UNCERTAIN means a reply was not confirmed, not a refund. HOLD means investigate; do not reallocate from a guess. Exact operation details are in [service.py](../service.py) and [partition_pass.py](../partition_pass.py).
