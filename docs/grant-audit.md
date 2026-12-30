# Where did the two places go?

One desk can record a spend before the coordinator sees it. Read both ledgers
without replaying an event or making a grant. An unreachable desk is **unknown**,
not a desk that accepted zero places.

From an existing synthetic lab, substitute the grant ID from the issue response:

```sh
python3 -B audit_grant.py GRANT-ID --authority my-lab/authority.sqlite --desk my-lab/B.sqlite
# If B is disconnected, do not substitute another desk or an old copy:
python3 -B audit_grant.py GRANT-ID --authority my-lab/authority.sqlite
```

This is a **local file observer**, not a network health check: a readable database
does not mean its process is running. Omit a store when you cannot observe it.
A desk alone also works. No path is created for a missing database. With a
missing or unconfirmed view, the command still prints the JSON; exit 1 tells
scripts to look at it rather than treating it as a clean comparison. Exit 0
means the two observations are compatible, not that a grant settled. Exit 2
means the arguments were wrong.

### Reading the observations

- `desk.accepted_spent` is what this desk recorded against its allowance.
  `authority.confirmed_spent` is only what reached the coordinator.
- Once a desk seals, `desk.sealed_unspent` is the unspent amount in its close
  event, **not** free capacity. Only `authority.confirmed_returned` reports a
  return credited to the coordinator. This historical credit is not its current
  free pool balance; it may have been reissued.
- On a four-place grant, B may have spent 2 and sealed, while the authority
  still shows spent 0, returned 0. Seeing the close before the missing spend
  does not credit anything. After the spend arrives, the authority shows
  spent 2, returned 0. Only accepting the complete close changes returned to
  2. Replaying that close does not change the report. If B disappears after
  settlement, local spend is unknown but the authority's confirmed return is
  still 2.
- `null` is not zero. An omitted, unreadable, uninstalled, or wrong desk
  cannot establish local spend. A verified installed grant without spends
  *can* report 0. `mismatched_source` suppresses the unrelated desk's numbers.
  Even if the coordinator does not recognize the grant, a different lineage rules
  out the desk. An older same-lineage snapshot leaves the comparison incomplete
  but preserves the local numbers.

### Interpreting `diagnosis`

| Label | Meaning |
| --- | --- |
| `local_spends_not_confirmed`, `close_not_confirmed` | The desk snapshot is ahead of the confirmed prefix, or the close is not confirmed. No repair runs. |
| `open_totals_match`, `settled_totals_match` | Grant identity, phase, sequence and totals compare consistently. For nonempty confirmed prefixes the **last confirmed event** also matches. |
| `incomplete_observations` | One file was omitted, inaccessible, of the wrong role/version, internally invalid, or contained no matching grant. Check that side's status. |
| `unrelated_sources`, `incompatible_grant` | Wrong desk/lineage, pool or grant size. Check the paths and grant ID rather than combining those numbers. |
| `desk_halted`, `incompatible_observations`, `confirmed_boundary_unverified` | Do not treat the pair as reconciled. Verify the intact source files and event records; the report never authorizes replacement or reallocation. |

Each owner is read in a single SQLite transaction (authority first, desk second).
They are **not** a simultaneous snapshot. A disagreement is not proof of
corruption. This compares summary rows and the wire of one shared boundary
event, not every event, authentication, physical admissions, or all grants in
the pool. Use only trusted synthetic Partition Pass databases. Do not use
untrusted database files, assume copied writers can be resumed, or make an
admission decision from an observation.

The command uses SQLite `mode=ro` and `query_only`, keeping ordinary WAL
locking so a newly committed spend is visible. It never writes application
tables or issues network requests. SQLite itself can use or create WAL/shared
memory sidecars in writable directories; this is not a byte-for-byte forensic
reader. Do **not** make a live copy by copying a .sqlite file without its WAL.
For a repeatable snapshot, use SQLite's backup facility, and keep its provenance
and observation time.

Run the CLI regression cases with `python3 -B -m unittest -v test_audit_grant`.

For a [same-desk booking](bundle-v2.md), inspect each grant separately. A booking can commit both local spends even though only one of the two streams has reached the coordinator. Matching one grant does not confirm a whole booking, and matching both separate snapshots is not an atomic remote receipt.
