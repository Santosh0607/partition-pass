"""Private same-desk grouped-spend prototype; no wire protocol or schema change.

Public entry: BundleEdge.spend_bundle([("grant1", 1), ("grant2", 1)], "booking-1").
The local bill is atomic. Two remote grant streams are deliberately not atomic.
"""
from uuid import uuid4
from partition_pass import Edge, ack, canon, ident, integer, one, out, save_event

class BundleEdge(Edge):
    def _child_key(self):
        return "bl."+uuid4().hex

    def _after_leg(self, number):
        """Overridden in a private process-termination test only."""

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
                c.execute("INSERT INTO command VALUES (?,?,?)",(child,canon(marker),canon(ref)))
                applied.append({"grant":grant,"units":units,"seq":seq,"command":child})
                self._after_leg(ordinal)
            return out("BUNDLE_ACCEPTED",command=command,legs=applied),True

        return self.run(command,request,apply)
