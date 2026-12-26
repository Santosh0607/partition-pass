# Partition Pass

A runnable Python/SQLite lab for spending a fixed allowance while a coordinator is offline.

Two desks share ten workshop places. A gets six; B gets four. Disconnect the coordinator. A admits six and must refuse its seventh, even if B has unused places. B admits two and seals its grant. On reconnect, the coordinator can return B’s two unused places **only after it has seen every preceding spend**. The demo deliberately loses the HTTP reply after the return commits. Retrying must not turn those two places into four.

## Run it

[Read the four-line recorded demo](evidence/service/DEMO-v0.2.0.txt), or reproduce it below.

Start in the repository root. If you don't have the source yet, download and extract the ZIP from GitHub's **Code** menu, or clone it:

```sh
git clone --depth 1 https://github.com/Santosh0607/partition-pass.git
cd partition-pass
```

Linux; Python 3.10+ with SQLite 3.37+ and permission to create temporary files, launch subprocesses and bind IPv4 loopback. The recorded reference run used Python 3.12.16 and SQLite 3.55.0. No Python packages, accounts or external network services are required. Use normal Python, not `-O`.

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

- [Protocol and architecture](docs/architecture.md): follow a grant from issue to offline spend, seal and verified return. [Local API](docs/local-api.md) explains manual use and retries.
- [Safety model](docs/safety.md): when the experiment is appropriate, and when to stop. If all writers can reach a shared database, use an ordinary conditional transaction instead.
- [Evidence](evidence/README.md): archived output from the 21-test v0.2.0 service run; a separate black-box scenario with 27 assertions; commands, raw outputs and explicit coverage limits.
- [Measured tradeoff](benchmarks/Partition-Pass-Ext4-Benchmark.md): balanced demand filled 512 places. With 80% of requests at one of 32 equally funded simulated desks, only 144 places were used. The remaining 368 were safe but unavailable where needed. These were separate SQLite files in a serial benchmark, **not** 32 networked processes. [Raw data and reproduction](benchmarks/README.md).
- [Concurrent desk experiment](docs/concurrent-desk-lab.md): four independent local processes handle the same 32 requests in two different distributions. Compare admissions and unused seats, not speed.
- [How to contribute](CONTRIBUTING.md) and [small, testable project ideas](docs/next-questions.md).

Fixed local allowances illustrate an established escrow idea. See [research and software provenance](docs/provenance.md). This is a reference experiment, not a new consensus algorithm, a production ticketing service or an external audit. [License](LICENSE).
