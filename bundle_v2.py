"""Same-desk bundle API version 2. Local commit only; see docs/bundle-v2.md."""
import json
from uuid import uuid4
from partition_pass import Edge, ack, canon, ident, integer, one, out, save_event, note

class BundleEdgeV2(Edge):
    """Python-only opt-in; old v1 readers never receive bundle receipt shapes."""
    def __init__(self, path):
        super().__init__(path)
        with self.db() as c:
            # Experimental v1 was never public. Its raw receipts are not safe to
            # mix with v1 clients; refuse the whole file, never silently migrate.
            if one(c, "SELECT 1 FROM command WHERE result GLOB ? LIMIT 1",
                   ('{"code":"BUNDLE_*',)):
                raise ValueError("older private bundle layout; stop, do not migrate or retry")

    def _store(self, c, key, request, receipt):
        # v1 reads exactly result, and Owner.run compares the entire request.
        # The reservation can neither masquerade as a spend nor be overwritten.
        record = {"kind":"BUNDLE_V2_RESERVED", "api_version":2,
                  "request":request, "receipt":receipt}
        c.execute("INSERT INTO command VALUES (?,?,?)",
                  (key, canon(record), canon(out("ID_CONFLICT"))))

    def _read(self, c, key):
        row = one(c, "SELECT request,result FROM command WHERE id=?", (key,))
        if row is None:
            return None
        record, outer = json.loads(row["request"]), json.loads(row["result"])
        kind = record.get("kind")
        if kind in ("SPEND_BUNDLE", "BUNDLE_CHILD"):
            raise RuntimeError("older private bundle writer; stop")
        if kind != "BUNDLE_V2_RESERVED":
            if isinstance(kind, str) and kind.startswith("BUNDLE"):
                raise RuntimeError("unknown bundle reservation; stop")
            return record, outer
        if (set(record) != {"kind","api_version","request","receipt"} or
            type(record["api_version"]) is not int or record["api_version"] != 2 or
            outer != out("ID_CONFLICT")):
            raise RuntimeError("invalid bundle reservation; stop")
        req, receipt = record["request"], record["receipt"]
        if (not isinstance(req, dict) or not isinstance(receipt, dict) or
            req.get("lineage") != self.lineage or req.get("owner") != self.owner or
            type(req.get("version")) is not int or req["version"] != 1):
            raise RuntimeError("invalid bundle identity; stop")
        expected = {"SPEND_BUNDLE": ("BUNDLE_ACCEPTED", "BUNDLE_DENIED"), "BUNDLE_CHILD": ("BUNDLE_LEG",)}
        if receipt.get("code") not in expected.get(req.get("kind"), ()):
            raise RuntimeError("unknown bundle receipt variant; stop")
        try:
            if req["kind"] == "BUNDLE_CHILD":
                if (set(req) != {"kind","parent","lineage","owner","version"} or
                    set(receipt) != {"code","parent","grant","command","units","seq"} or
                    ident(req["parent"]) != receipt["parent"] or receipt["command"] != key or
                    req["parent"] == key):
                    raise ValueError
                ident(receipt["grant"]); integer(receipt["units"], 1); integer(receipt["seq"], 1)
            else:
                if set(req) != {"kind","legs","lineage","owner","version"}:
                    raise ValueError
                pairs = req["legs"]
                if (type(pairs) is not list or not 2 <= len(pairs) <= 8 or
                    any(type(pair) is not list or len(pair) != 2 for pair in pairs) or
                    pairs != sorted(pairs) or len({ident(g) for g, n in pairs}) != len(pairs)):
                    raise ValueError
                for g, n in pairs: integer(n, 1)
                if receipt["code"] == "BUNDLE_ACCEPTED":
                    legs = receipt["legs"]
                    if (set(receipt) != {"code","command","legs"} or receipt["command"] != key or
                        type(legs) is not list or len(legs) != len(pairs) or
                        any(set(leg) != {"grant","units","seq","command"} for leg in legs) or
                        len({ident(leg["command"]) for leg in legs} | {key}) != len(legs)+1):
                        raise ValueError
                    for leg, pair in zip(legs, pairs):
                        if [leg["grant"], integer(leg["units"], 1)] != pair:
                            raise ValueError
                        integer(leg["seq"], 1)
                elif (set(receipt) != {"code","reason","grant"} or
                      receipt["reason"] not in ("NO_LOCAL_RIGHTS","GRANT_SEALED") or
                      receipt["grant"] not in {g for g, n in pairs}):
                    raise ValueError
        except (KeyError, TypeError, ValueError):
            raise RuntimeError("invalid bundle receipt payload; stop") from None
        return req, receipt

    def _child_key(self):
        return "bl."+uuid4().hex

    def _after_leg(self, number):
        """Overridden in a private process-termination test only."""

    def lookup_bundle(self, command):
        """Resolve a parent or generated leg ID to its durable local-only receipt.

        Read-only and scoped to this same intact edge database. Does not contact
        the coordinator, spend again, or change the legacy command() API.
        """
        ident(command)
        with self.db() as c:
            found = self._read(c, command)
            if found is None:
                return out("NOT_FOUND")
            request, result = found
            parent = command
            marker = None
            identity = {"lineage": self.lineage, "owner": self.owner, "version": 1}
            if request.get("kind") == "BUNDLE_CHILD":
                if result.get("code") != "BUNDLE_LEG":
                    raise RuntimeError("inconsistent bundle leg receipt; stop")
                parent = result.get("parent")
                if (type(parent) is not str or parent == command
                    or request != {"kind": "BUNDLE_CHILD", "parent": parent, **identity}):
                    raise RuntimeError("inconsistent bundle parent reference; stop")
                marker = result
                found = self._read(c, parent)
                if found is None:
                    raise RuntimeError("missing bundle parent receipt; stop")
                request, result = found
            elif request.get("kind") != "SPEND_BUNDLE":
                return out("NOT_A_BUNDLE")

            if (request.get("kind") != "SPEND_BUNDLE"
                or any(request.get(key) != value for key, value in identity.items())):
                raise RuntimeError("inconsistent bundle parent receipt; stop")
            if result.get("code") == "BUNDLE_ACCEPTED":
                if result.get("command") != parent:
                    raise RuntimeError("inconsistent bundle parent identifier; stop")
                if marker is not None:
                    legs = result.get("legs", [])
                    matches = [leg for leg in legs if leg.get("command") == command]
                    if len(matches) != 1 or marker != out("BUNDLE_LEG", parent=parent, **matches[0]):
                        raise RuntimeError("inconsistent bundle child/parent receipts; stop")
            elif result.get("code") != "BUNDLE_DENIED" or marker is not None:
                raise RuntimeError("inconsistent bundle outcome; stop")

            return out("BUNDLE_RECEIPT", parent=parent, local_receipt=result,
                       scope="LOCAL_ONLY", coordinator="NOT_CHECKED")

    def spend_bundle(self, legs, command):
        ident(command)
        if type(legs) not in (list,tuple) or not 2 <= len(legs) <= 8:
            raise ValueError("a bundle has two to eight grant legs")
        items=[]
        for leg in legs:
            if type(leg) not in (list,tuple) or len(leg)!=2:
                raise ValueError("expected (grant ID, units)")
            items.append((ident(leg[0]),integer(leg[1],1)))
        items.sort()
        if len({g for g,_ in items}) != len(items):
            raise ValueError("grant must not appear twice")
        request={"kind":"SPEND_BUNDLE","legs":[list(t) for t in items]}

        def apply(c):
            # State inspection and every mutation share Owner.run's BEGIN IMMEDIATE.
            rows=[one(c,"SELECT * FROM grants WHERE id=?",(g,)) for g,_ in items]
            if any(row is None for row in rows):
                return out("NOT_INSTALLED"),False
            if any(row["edge"]!=self.owner for row in rows):
                raise RuntimeError("unexpected grant owner")
            if len({row["pool"] for row in rows})!=len(rows):
                raise ValueError("prototype expects distinct quotas")
            for row,(_,units) in zip(rows,items):
                integer(units,1,row["units"]) # invalid input, no receipt at all
            if any(row["halted"] for row in rows):
                return out("HALTED"),False
            for row,(_,units) in zip(rows,items):
                reason="GRANT_SEALED" if row["phase"]=="SEALED" else (
                    "NO_LOCAL_RIGHTS" if units > row["units"]-row["used"] else None)
                if reason:
                    return out("BUNDLE_DENIED",reason=reason,grant=row["id"]),True
            applied=[]
            for ordinal,(row,(grant,units)) in enumerate(zip(rows,items),1):
                # Shared single-owner namespace. Reserve the generated per-leg ID so
                # even an older client's ordinary spend cannot claim or replay it.
                for _ in range(16):
                    child=ident(self._child_key())
                    if (child!=command and not one(c,"SELECT 1 FROM command WHERE id=?",(child,))
                        and not one(c,"SELECT 1 FROM events WHERE edge=? AND command=?",(self.owner,child))):
                        break
                else:
                    raise RuntimeError("no distinct event ID; no changes committed")
                seq=row["seq"]+1
                event={"version":1,"lineage":self.lineage,"edge":self.owner,
                       "pool":row["pool"],"grant":grant,"seq":seq,"command":child,
                       "kind":"SPEND","units":units}
                result={**ack(event,"ACCEPTED"),"units":units}
                c.execute("UPDATE grants SET used=used+?,seq=? WHERE id=?",(units,seq,grant))
                save_event(c,event,result)
                marker={"kind":"BUNDLE_CHILD","parent":command,"lineage":self.lineage,
                        "owner":self.owner,"version":1}
                ref=out("BUNDLE_LEG",parent=command,grant=grant,command=child,
                        units=units,seq=seq)
                self._store(c, child, marker, ref)
                applied.append({"grant":grant,"units":units,"seq":seq,"command":child})
                self._after_leg(ordinal)
            return out("BUNDLE_ACCEPTED",command=command,legs=applied),True

        request.update(lineage=self.lineage, owner=self.owner, version=1)
        with self.db(True) as c:
            previous = self._read(c, command)
            if previous is not None:
                stored, receipt = previous
                return receipt if stored == request else out("ID_CONFLICT")
            receipt, sticky = apply(c)
            if sticky:
                self._store(c, command, request, receipt)
                note(c,"SPEND_BUNDLE",{"command":command, "result":receipt})
            return receipt
