# Partition Pass

Partition Pass is a small Python/SQLite lab for sharing a fixed allowance between desks that need to keep working when their coordinator goes offline.

The demo starts with ten workshop places. Desk A gets six and B gets four. After the coordinator goes offline, A admits six people and refuses the seventh, even though B has unused places. B admits two and seals its grant.

When the coordinator comes back online, it can return B’s two unused places **only after it has seen every preceding spend**. The demo then drops the HTTP reply after the return commits. Retrying must not credit those same two places again.

## Run it

[Read the four-line recorded demo](evidence/service/DEMO-v0.2.0.txt), or reproduce it below.

Start in the repository root. If you don't have the source yet, download and extract the ZIP from GitHub's **Code** menu, or clone it:

```sh
git clone --depth 1 https://github.com/Santosh0607/partition-pass.git
cd partition-pass
```

Run this on Linux with Python 3.10+ and SQLite 3.37+. The lab needs permission to create temporary files, start subprocesses and bind to IPv4 loopback. The recorded reference run used Python 3.12.16 and SQLite 3.55.0. Once you have the source, there are no Python packages to install, accounts to create or external services to contact. Run without Python’s `-O` flag so the assertions stay enabled.

```sh
python3 -c 'import sys, sqlite3; print(sys.version.split()[0], sqlite3.sqlite_version)'
python3 -B process_lab.py
python3 -B -m unittest discover -v -s . -p 'test_*.py'
```

The last command runs the full repository suite, including the benchmark-audit and concurrent-desk tests. The demo uses three OS processes and three separate local databases. Its final line is:

```text
After regrant and sync: accepted/confirmed = 10, coordinator free = 0.
```

## What to look at

- [Protocol and architecture](docs/architecture.md) walks through a grant from issue to offline spend, seal and verified return. See the [local API](docs/local-api.md) to try the commands and retries yourself.
- [Safety model](docs/safety.md) explains when the experiment is appropriate and when to stop. If all writers can reach a shared database, use an ordinary conditional transaction instead.
- [Evidence](evidence/README.md) contains archived output from the 21-test v0.2.0 service run, plus a separate black-box scenario with 27 assertions. It includes the commands, raw results and coverage limits.
- [Serial benchmark](benchmarks/Partition-Pass-Ext4-Benchmark.md): when demand was balanced, all 512 places were used. When 80% of requests went to one of 32 equally funded simulated desks, only 144 places were used. The other 368 stayed safe but were unavailable where needed. The benchmark ran serially with separate SQLite files, **not** 32 networked processes. [Raw data and reproduction](benchmarks/README.md).
- [Concurrent desk experiment](docs/concurrent-desk-lab.md) runs four independent local processes through the same 32 requests with two different distributions. Look at admissions and unused seats rather than speed.
- [Inspect a grant without changing it](docs/grant-audit.md): compare local admissions with confirmed spend. A disconnected desk is unknown, not zero.
- [Book two quotas at one desk](docs/bundle-v2.md): experimental Python API, local recovery, and what an older client sees.
- [How to contribute](CONTRIBUTING.md) and [small, testable project ideas](docs/next-questions.md).

Fixed local allowances are an established escrow idea, not a new consensus algorithm. See [research and software provenance](docs/provenance.md). This is a reference experiment, not a production ticketing service or an external audit. [License](LICENSE).
