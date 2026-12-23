# Safety model and limits

Use this project as a local experiment with synthetic IDs. It assumes one trusted coordinator lineage, one non-cloned writable state per desk, honest participants and intact durable SQLite commits. Every writer transaction checks and updates the ledger, receipt and event atomically. It is not safe against a forked or rolled-back writer.

**On a lost reply** retry the same canonical command with the same ID, at its original owner. Application command IDs span all pools on one authority, or all grants at one edge. A different payload under the same committed key conflicts. Different desks do not jointly deduplicate a logical walk-in. An ID is not a proof of performance of a real-world action.

**On storage loss or an uncertain copy of state, stop.** Reopen the same intact DB only. Do not clone a live desk, initialize a fresh coordinator for the same real capacity, automatically reclaim idle rights or reassign a missing grant. An outage can strand unused rights indefinitely. There is no timeout, lease, automatic disaster recovery or guarantee that a physical admission or payment happens exactly once.

**Transport:** the service binds to IPv4 loopback. The submit route's desk label is not authentication. Any local process able to reach it can make requests. Do not expose this local lab via a port map, tunnel, reverse proxy or shared untrusted machine. There is no TLS, Internet-facing deployment, authentication or tenant isolation.

**Evidence scope:** the interruption tests kill local child processes and simulate ambiguity around commit. They do not certify disk hardware, OS power loss, cloned storage, distributed consensus or cross-host failover. All examples are fictional; no customers, real transactions, usage statistics or independent human audit are implied.
