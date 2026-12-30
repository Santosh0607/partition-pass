"""Observe one Partition Pass grant. Never sync, repair, debit or release rights."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from partition_pass import ident


def empty(role, status, **identity):
    values = ({"confirmed_spent": None, "confirmed_returned": None}
              if role == "authority" else
              {"accepted_spent": None, "sealed_unspent": None, "halted": None})
    return dict(status=status, lineage=None, owner=None, pool=None, edge=None,
                units=None, phase=None, seq=None, **values) | identity


def observe(path, role, grant, prefix=None):
    if path is None:
        return empty(role, "not_provided"), None
    try:
        # Normal locking/WAL semantics: immutable=1 could hide an active WAL.
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1.0)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            meta = db.execute("SELECT version,role,lineage,owner FROM metadata WHERE singleton=1").fetchone()
            if meta is None or (meta["version"], meta["role"]) != (1, role):
                return empty(role, "wrong_store"), None
            ident(meta["lineage"])
            ident(meta["owner"])
            identity = {"lineage": meta["lineage"], "owner": meta["owner"]}
            extra = "returned" if role == "authority" else "halted"
            row = db.execute("SELECT pool,edge,units,used,phase,seq," + extra +
                             " FROM grants WHERE id=?", (grant,)).fetchone()
            if row is None:
                return empty(role, "not_found", **identity), None
            units, used, phase, seq = (row[k] for k in ("units", "used", "phase", "seq"))
            terminal = "SETTLED" if role == "authority" else "SEALED"
            spends = seq - int(phase == terminal)
            if (phase not in ("OPEN", terminal) or not 0 <= spends <= used <= units
                    or units < 1 or (spends == 0) != (used == 0)):
                return empty(role, "invalid_summary", **identity), None
            if role == "authority":
                returned = row["returned"]
                if returned != (units - used if phase == terminal else 0):
                    return empty(role, "invalid_summary", **identity), None
                values = {"confirmed_spent": used, "confirmed_returned": returned}
                boundary = seq
            else:
                if row["edge"] != meta["owner"] or row["halted"] not in (0, 1):
                    return empty(role, "invalid_summary", **identity), None
                values = {"accepted_spent": used, "halted": bool(row["halted"]),
                          "sealed_unspent": units - used if phase == terminal else None}
                boundary = prefix
            wire = None
            if boundary and boundary <= seq:
                event = db.execute("SELECT wire FROM events WHERE grant_id=? AND seq=?",
                                   (grant, boundary)).fetchone()
                wire = event["wire"] if event else None
            return (dict(status="observed", pool=row["pool"], edge=row["edge"],
                         units=units, phase=phase, seq=seq, **identity, **values), wire)
    except (OSError, sqlite3.Error, ValueError, TypeError, RuntimeError):
        # Don't turn an inaccessible path into a new database or a zero.
        return empty(role, "unavailable"), None


def diagnosis(a, d, authority_wire, desk_wire):
    if a["status"] in ("observed", "not_found") and d["lineage"] is not None:
        wrong_lineage = a["lineage"] != d["lineage"]
        wrong_desk = a["status"] == "observed" and a["edge"] != d["owner"]
        if wrong_lineage or wrong_desk:
            return "unrelated_sources"
    if a["status"] != "observed" or d["status"] != "observed":
        return "incomplete_observations"
    if any(a[k] != d[k] for k in ("pool", "edge", "units")):
        return "incompatible_grant"
    if d["halted"]:
        return "desk_halted"
    if a["seq"] > d["seq"] or (a["phase"] == "SETTLED" and d["phase"] != "SEALED"):
        return "incompatible_observations"
    if a["seq"] and (authority_wire is None or authority_wire != desk_wire):
        return "confirmed_boundary_unverified"
    remote_spends = a["seq"] - int(a["phase"] == "SETTLED")
    local_spends = d["seq"] - int(d["phase"] == "SEALED")
    count_delta = local_spends - remote_spends
    amount_delta = d["accepted_spent"] - a["confirmed_spent"]
    if (count_delta < 0 or amount_delta < count_delta or
            (count_delta == 0 and amount_delta != 0)):
        return "incompatible_observations"
    if a["phase"] == "SETTLED":
        return ("settled_totals_match" if a["seq"] == d["seq"]
                and a["confirmed_returned"] == d["sealed_unspent"]
                else "incompatible_observations")
    if d["phase"] == "SEALED":
        return "close_not_confirmed"
    return "local_spends_not_confirmed" if count_delta else "open_totals_match"


def report(grant, authority=None, desk=None):
    ident(grant)
    a, aw = observe(authority, "authority", grant)
    d, dw = observe(desk, "edge", grant, a["seq"])
    result = diagnosis(a, d, aw, dw)
    if result in ("unrelated_sources", "incompatible_grant"):
        # The supplied file cannot supply *this authority's* desk numbers.
        d = empty("edge", "mismatched_source", owner=d["owner"], lineage=d["lineage"])
    return {"version": 1, "grant": grant, "scope": "separate_local_observations",
            "diagnosis": result, "authority": a, "desk": d}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("grant", help="ID from the issue response")
    p.add_argument("--authority", metavar="DB", help="existing coordinator database")
    p.add_argument("--desk", metavar="DB", help="expected desk database; omit if offline")
    args = p.parse_args()
    if not (args.authority or args.desk):
        p.error("provide at least one store")
    try:
        result = report(args.grant, args.authority, args.desk)
    except ValueError as exc:
        p.error(str(exc))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["diagnosis"] in {
        "open_totals_match", "settled_totals_match", "local_spends_not_confirmed",
        "close_not_confirmed"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
