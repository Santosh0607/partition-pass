# Book two quotas at one desk

A workshop attendee may need both a hall place and a workshop place. This experimental Python API either spends both local allowances or spends neither. Both grants must belong to distinct pools on the **same original, intact desk**. This is not a coordinator transaction.

```python
from bundle_v2 import BundleEdgeV2

desk = BundleEdgeV2(existing_desk_path)
legs = [(hall_grant_id, 1), (workshop_grant_id, 1)]
key = "workshop-order-42"
# Persist this desk identity, key and pairs before attempting the booking.
receipt = desk.spend_bundle(legs, key)
# After a lost reply, reopen that SAME intact desk.
recovered = BundleEdgeV2(existing_desk_path).lookup_bundle(key)
```

**Booking.** Supply 2–8 distinct installed grants, a positive integer quantity for each, and a unique booking ID. Order of the pairs does not matter. After local commit, the tagged dictionary is either `BUNDLE_ACCEPTED` (command and one leg with grant, units, sequence number and generated command per grant) or `BUNDLE_DENIED` (reason and first failing grant, in canonical grant order). Neither can be changed by retrying that ID. Replaying different pairs under the same ID returns `ID_CONFLICT`. Invalid arguments raise; `NOT_INSTALLED` and `HALTED` are not sticky. No booking was committed in those cases. Exceptions or uncertain storage/reply status are not denials.

**Local recovery.** `lookup_bundle(parent_or_leg_id)` returns `BUNDLE_RECEIPT` with `parent`, `local_receipt`, `scope="LOCAL_ONLY"` and `coordinator="NOT_CHECKED"`. Check the nested receipt's code, not just the outer envelope. `NOT_FOUND` is a snapshot, not proof no writer can commit after the read. `NOT_A_BUNDLE` means an ordinary command owns the ID. From the original intact desk, retry only the original parent ID and original pairs. Unexpected receipt versions, tags or invalid relationship: stop; never interpret them as admission or retry under a new ID.

**What an unchanged v1 client sees.** Ordinary spend, seal, replay and lookup retain their original receipts. Bundle parent IDs (including denials) and child IDs are reserved in that same command namespace. Query, spend or seal one of those IDs through v1 Python or stdin and the result is exactly `{"code":"ID_CONFLICT"}`. Treat it as “this key isn't an ordinary command you can use,” not a booking rejection or a refund. Only the opt-in v2 API can read the booking result. Never create another booking ID to get around a conflict. The v1 coordinator and stdin have no bundle operation. This guarantees a known non-success shape for reserved IDs, not identical lookup results on newly allocated IDs versus a database where they never existed.

The v2 reservation puts the versioned local receipt in the private request payload; the old result column holds only the conflict. Parent receipt, reservations, normal v1 SPEND events and quota updates share one SQLite transaction. It adds no tables, changes no SQL schema version and changes no v1 service or authority code. Opening the v2 adapter scans command results once to refuse databases written by the earlier **never-shipped private** writer; no migration is performed. An old prototype writer is not a supported concurrent client. Do not use it alongside v2 or with v1 consumers. The historical source in tests/fixtures is for the refusal regression only.

**What the coordinator knows.** Sync and confirm each grant independently. A reply can be lost after a coordinator commit. An intact local receipt stays the same whether neither, one, or both streams have arrived. Applying a SPEND event is not closing or settling the grant. No all-or-none remote booking or global booking IDs: another desk can accept a different booking with the same key. No recovery is promised for lost identity, cloned or rolled-back storage, a power cut or disk corruption. Stop rather than re-enrolling the writer.

Run `python3 -B -m unittest discover -v` from the repository root to exercise real SQLite files, loopback and subprocess restarts on synthetic allowances.
