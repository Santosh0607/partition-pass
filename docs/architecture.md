# The ledger in one page

```text
              trusted local host
              authority.sqlite
                     ↑
        coordinator • 127.0.0.1 HTTP
                 ↗       ↖
          sync from A   sync from B
             A.sqlite   B.sqlite
              desk A     desk B    ← local JSON lines on stdin
```

Each edge database contains its own immutable events/outbox; there is no separate message broker. In the process demo, shutting down the coordinator leaves each desk running on its own file.

| Step | Owner | Durable effect |
|---|---|---|
| Issue | Coordinator | Take G units from free capacity and bind them to one pool and desk. Losing the reply does not undo that debit. |
| Install | Edge | Persist the trusted envelope once. Reinstallation cannot replenish or reopen it. |
| Spend | Edge | Accept only a positive integer within the grant and remaining allowance. One accepted spend produces one ordered event. |
| Seal | Edge | Permanently close the grant and append its terminal totals. It is no longer spendable, even while the server is offline. |
| Submit | Coordinator | Apply the next event once; for a gap return the expected sequence without moving capacity. Validate terminal spent and remainder against the confirmed prefix before crediting a return. |
| Regrant | Coordinator | An independent new issue may allocate free units. A repeated close is not permission to issue anything. |

For example, A’s seventh request is denied, not invisibly queued. B’s local close does not free anything at the coordinator. A delayed spend, then an exact replay of B’s close, still credits the return only once. Coordinator-confirmed spend can be behind actual offline spending.

For capacity K at a consistent cut: free + accepted spend + unspent rights in unsettled grants = K. A forwarded copy of a spend is not a second spend. An undelivered issued grant already holds rights. Comparing stale snapshots from different owners does not establish this invariant.

File roles: [core and SQLite transactions](../partition_pass.py), [loopback and edge adapters](../service.py), [deterministic demonstration](../process_lab.py). [Limits and recovery assumptions](safety.md).
