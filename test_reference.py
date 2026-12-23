import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

from partition_pass import Authority, Edge, MAX, connect

HERE=Path(__file__).resolve().parent

class Lab(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir=Path(tmp.name)
        self.h=Authority.create(self.dir/"authority",{"P":3,"Z":0,"Q":1})
        self.a=self.h.enroll_edge(self.dir/"a","A");self.b=self.h.enroll_edge(self.dir/"b","B")

    def issue(self,edge=None,qty=3,key="i",pool="P"):
        e=edge or self.a
        g=self.h.issue(pool,e.owner,qty,key)["grant"]
        self.assertEqual(e.install(g)["code"],"INSTALLED")
        return g

    def test_scope_command_receipts_and_sticky_denial(self):
        g=self.issue(qty=2); k=g["grant"]; g2=self.issue(qty=1,key="i2")["grant"]
        for pool,ed,u in [("Q","A",2),("P","B",2),("P","A",1)]:
            self.assertEqual(self.h.issue(pool,ed,u,"i")["code"],"ID_CONFLICT")
        first=self.a.spend(k,1,"local"); self.assertEqual(self.a.command("local"),first)
        for bad in [self.a.spend(k,2,"local"),self.a.spend(g2,1,"local"),self.a.seal(k,"local")]:
            self.assertEqual(bad["code"],"ID_CONFLICT")
        self.assertEqual(self.a.spend(k,1,"local"),first)
        self.assertEqual(self.h.command("i")["grant"],g)
        denied=self.h.issue("P","B",1,"wait")
        self.assertEqual(denied["code"],"NO_FREE_RIGHTS")
        self.a.seal(k,"close")
        for e in self.a.events(k): self.h.submit("A",e)
        self.assertEqual(self.h.pool("P")["free"],1)
        self.assertEqual(self.h.issue("P","B",1,"wait"),denied)
        bgrant=self.issue(self.b,1,"fresh")["grant"]
        self.assertEqual(self.b.spend(bgrant,1,"local")["code"],"ACCEPTED") # no global dedupe
        self.assertEqual(self.h.pool("P")["free"],0)

    def test_missing_install_no_sticky_result_and_ownership(self):
        g=self.h.issue("P","A",3,"i")["grant"]; k=g["grant"]
        self.assertEqual(self.a.spend(k,1,"x")["code"],"NOT_INSTALLED")
        self.assertEqual(self.a.command("x")["code"],"NOT_FOUND")
        self.assertEqual(self.b.install(g)["code"],"WRONG_OWNER")
        self.a.install(g);self.a.spend(k,1,"x"); e=self.a.events(k)[0]
        self.assertEqual(self.h.submit("B",e)["code"],"WRONG_OWNER")
        self.assertEqual(self.h.submit("A",{**e,"pool":"Q"})["code"],"WRONG_OWNER")
        self.assertEqual(self.h.submit("A",{**e,"lineage":"foreign"})["code"],"WRONG_OWNER")
        self.assertEqual(self.h.progress(k)["seq"],0)
        self.assertEqual(self.h.submit("A",e)["code"],"APPLIED")

    def test_gap_completeness_replay_and_conflicts(self):
        g=self.issue(); k=g["grant"]
        self.a.spend(k,1,"x"); self.a.spend(k,1,"y")
        z=self.a.seal(k,"z"); self.assertEqual(self.a.seal(k,"z"),z)
        self.assertEqual(self.a.seal(k,"z2"),{"code":"ALREADY_SEALED","close_command":"z"})
        ev=self.a.events(k);p,q,t=ev
        self.assertEqual(self.h.submit("A",t),{"code":"GAP","expected":1})
        self.assertEqual(self.h.pool("P")["free"],0)
        ack=self.h.submit("A",p)
        self.assertEqual(self.h.submit("A",p),ack)
        self.assertEqual(self.h.submit("A",{**p,"units":2})["code"],"SEQ_CONFLICT")
        self.assertEqual(self.h.submit("A",{**q,"command":"x"})["code"],"ORIGIN_CONFLICT")
        self.assertEqual(self.h.progress(k)["seq"],1)
        self.h.submit("A",q)
        self.assertEqual(self.h.submit("A",{**t,"spent":1,"returned":2})["code"],"INVALID_EVENT")
        self.assertEqual(self.h.pool("P")["free"],0)
        closed=self.h.submit("A",t);self.assertEqual(self.h.pool("P")["free"],1)
        self.assertEqual(self.h.submit("A",t),closed);self.assertEqual(self.h.submit("A",p),ack)
        self.assertEqual(self.h.submit("A",{**t,"seq":4,"command":"bad"})["code"],"GRANT_SETTLED")
        self.assertEqual(self.h.progress(k)["next"],None)
        self.a.install(g);self.assertEqual(self.a.spend(k,1,"late")["code"],"GRANT_SEALED")

    def test_conflicting_install_halts_without_reset(self):
        g=self.issue(); k=g["grant"]; r=self.a.spend(k,1,"x")
        self.assertEqual(self.a.install({**g,"units":2})["code"],"INSTALL_CONFLICT")
        self.assertEqual(self.a.install(g)["code"],"HALTED")
        self.assertEqual(self.a.spend(k,1,"y")["code"],"HALTED")
        self.assertEqual(self.a.spend(k,1,"x"),r)
        self.assertEqual(self.a.state(k)["used"],1)

    def test_no_rollback_rebootstrap(self):
        with self.assertRaises(ValueError): self.h.enroll_edge(self.dir/"other","A")
        with self.assertRaises(sqlite3.OperationalError): Edge(self.dir/"missing")
        with self.assertRaises(FileExistsError): Authority.create(self.h.path,{"P":99})
        with self.assertRaises(ValueError): Edge(self.h.path)

    def test_above_immutable_grant_limit_is_not_sticky(self):
        g=self.issue(qty=1); k=g["grant"]
        with self.assertRaises(ValueError): self.a.spend(k,2,"x")
        self.assertEqual(self.a.command("x"),{"code":"NOT_FOUND"})
        self.assertEqual(self.a.events(k),[]);self.assertEqual(self.a.state(k)["used"],0)
        valid=self.a.spend(k,1,"x");self.assertEqual(valid["code"],"ACCEPTED")
        self.assertEqual(self.a.spend(k,1,"x"),valid)
        # Existing idempotency receipts are consulted before evaluating a new payload.
        self.assertEqual(self.a.spend(k,2,"x"),{"code":"ID_CONFLICT"})
        self.assertEqual(self.a.command("x"),valid)
        denied=self.a.spend(k,1,"fresh")
        self.assertEqual(denied,{"code":"NO_LOCAL_RIGHTS"});self.assertEqual(self.a.command("fresh"),denied)
        self.a.seal(k,"z")
        with self.assertRaises(ValueError): self.a.spend(k,2,"oversize-sealed")
        self.assertEqual(self.a.command("oversize-sealed"),{"code":"NOT_FOUND"})
        self.assertEqual(self.a.spend(k,1,"oversize-sealed"),{"code":"GRANT_SEALED"})
        self.assertEqual(len(self.a.events(k)),2)

    def test_numeric_boundary_and_sql_subtype_guards(self):
        g=self.issue();k=g["grant"]
        for n in [None,0,-1,True,False,1.1,"1",MAX+1]:
            with self.assertRaises(ValueError): self.a.spend(k,n,"malformed")
            with self.assertRaises(ValueError): self.h.issue("P","A",n,"malformed")
        self.assertEqual(self.a.command("malformed")["code"],"NOT_FOUND")
        self.assertEqual(self.h.command("malformed")["code"],"NOT_FOUND")
        e={"version":1,"kind":"SPEND","grant":k,"edge":"A","lineage":self.h.lineage,"pool":"P","seq":1,"units":1,"command":"s"}
        for bad in [{**e,"seq":True},{**e,"units":None},{**e,"returned":0},{**e,"version":"1"},{**e,"seq":MAX+1},
                    {**e,"kind":"CLOSE"},{**e,"kind":"other"}]:
            with self.assertRaises(ValueError): self.h.submit("A",bad)
        self.assertEqual(self.h.submit("A",{**e,"seq":4})["code"],"INVALID_EVENT")
        for n in [-1,True,1.0,"1",MAX+1]:
            with self.assertRaises(ValueError): Authority.create(self.dir/"bad",{"P":n})
        with closing(connect(self.h.path)) as c:
            self.assertEqual(c.execute("PRAGMA foreign_keys").fetchone()[0],1)
            self.assertEqual(c.execute("PRAGMA synchronous").fetchone()[0],2)
            self.assertEqual(c.execute("PRAGMA journal_mode").fetchone()[0],"wal")
            for (kind,u,s,r) in [("SPEND",None,None,None),("SPEND",1,1,None),("CLOSE",None,0,None),("CLOSE",0,0,0),("BAD",None,0,0)]:
                with self.assertRaises(sqlite3.IntegrityError):
                    c.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?)",(k,1,"A","bad",kind,u,s,r,"{}","{}"))
        self.assertEqual(self.h.progress(k)["seq"],0)

    def test_sequence_width_seeded_valid_numeric_prefix_only(self):
        # Arithmetic boundary fixture, NOT a genuine complete historical prefix.
        h=Authority.create(self.dir/"large",{"P":MAX});a=h.enroll_edge(self.dir/"large-A","A")
        g=h.issue("P","A",MAX,"issue")["grant"];k=g["grant"];a.install(g)
        for db in [h,a]:
            with db.db(True) as c:c.execute("UPDATE grants SET used=?,seq=? WHERE id=?",(MAX-1,MAX-1,k))
        self.assertEqual(a.spend(k,1,"last")["seq"],MAX)
        self.assertEqual(a.seal(k,"close")["seq"],MAX+1)
        for e in a.events(k):self.assertIn(h.submit("A",e)["code"],("APPLIED","SETTLED"))
        self.assertEqual(h.progress(k)["seq"],MAX+1);self.assertIsNone(h.progress(k)["next"])
        self.assertEqual(h.pool("P")["free"],0)

    def test_small_grant_all_units_and_close(self):
        k=self.issue()["grant"]
        for i in range(3):self.assertEqual(self.a.spend(k,1,"s"+str(i))["code"],"ACCEPTED")
        n=self.a.spend(k,1,"n");self.assertEqual(n["code"],"NO_LOCAL_RIGHTS")
        z=self.a.seal(k,"c");self.assertEqual((z["seq"],z["returned"]),(4,0))
        self.assertEqual(self.a.spend(k,1,"n"),n)
        for e in self.a.events(k):self.h.submit("A",e)
        self.assertEqual(self.h.pool("P")["free"],0)

    def race(self,functions):
        barrier=Barrier(len(functions))
        def go(fn):
            barrier.wait(timeout=5)
            return fn()
        with ThreadPoolExecutor(len(functions)) as ex:return list(ex.map(go,functions))

    def test_two_coordinator_connections_one_right_lost_reply_and_regrant(self):
        args=[("Q","A",1,"a"),("Q","B",1,"b")]
        self.race([lambda arg=arg:Authority(self.h.path).issue(*arg) for arg in args]) # discard both ACKs
        results=[self.h.issue(*arg) for arg in args]
        self.assertEqual(sorted(r["code"] for r in results),["ISSUED","NO_FREE_RIGHTS"])
        w=next(i for i,r in enumerate(results) if r["code"]=="ISSUED");g=results[w]["grant"];e=[self.a,self.b][w]
        e.install(g);e.install(g);e.seal(g["grant"],"z")
        ev=e.events(g["grant"])[0];self.h.submit(e.owner,ev);self.h.submit(e.owner,ev)
        self.assertEqual(self.h.pool("Q")["free"],1)
        self.assertEqual(self.h.issue(*args[1-w])["code"],"NO_FREE_RIGHTS")
        target=args[1-w][1];self.h.issue("Q",target,1,"intentional-new") # lost response post-commit
        self.assertEqual(self.h.pool("Q")["free"],0)
        x=self.h.command("intentional-new");self.assertEqual(self.h.issue("Q",target,1,"intentional-new"),x)

    def test_two_edge_connections_last_unit_spend_and_seal(self):
        g=self.issue(qty=1);k=g["grant"]
        outcomes=self.race([lambda:Edge(self.a.path).spend(k,1,"x"),lambda:Edge(self.a.path).seal(k,"z")])
        codes=[o["code"] for o in outcomes]
        self.assertIn(codes,[["ACCEPTED","SEALED"],["GRANT_SEALED","SEALED"]])
        events=self.a.events(k);self.assertEqual(events[-1]["kind"],"CLOSE")
        self.assertEqual(events[-1]["returned"],1-int(codes[0]=="ACCEPTED"))
        for ev in events:self.h.submit("A",ev)
        self.assertEqual(self.h.progress(k)["used"],int(codes[0]=="ACCEPTED"))
        g2=self.issue(qty=1,key="i2");k2=g2["grant"]
        out=self.race([lambda:Edge(self.a.path).spend(k2,1,"s1"),lambda:Edge(self.a.path).spend(k2,1,"s2")])
        self.assertEqual(sorted(o["code"] for o in out),["ACCEPTED","NO_LOCAL_RIGHTS"])

    def test_process_interruptions_six_mutations_before_and_after(self):
        for method in ("issue","install","spend","seal","submit_spend","submit_close"):
            for phase in ("before","after"):
                with self.subTest(method=method,phase=phase),tempfile.TemporaryDirectory() as d:
                    p=Path(d);h=Authority.create(p/"h",{"P":2});a=h.enroll_edge(p/"a","A")
                    owner=h;op=method
                    if method=="issue": args=["P","A",2,"i"]
                    else:
                        g=h.issue("P","A",2,"i")["grant"];k=g["grant"];owner=a
                        if method=="install":args=[g]
                        else:
                            a.install(g)
                            if method=="spend":args=[k,1,"s"]
                            elif method=="seal":args=[k,"z"]
                            else:
                                a.spend(k,1,"s");owner=h;op="submit"
                                if method=="submit_close":
                                    h.submit("A",a.events(k)[0]);a.seal(k,"z")
                                args=["A",a.events(k)[-1]]
                    child=subprocess.run([sys.executable,"-B",str(HERE/"crash_worker.py"),phase,owner.role,
                                          str(owner.path),op,json.dumps(args)],capture_output=True,timeout=10)
                    self.assertEqual(child.returncode,73 if phase=="before" else 74,child.stderr.decode())
                    # Reopen the EXACT same DB and inspect BEFORE retry.
                    owner=type(owner)(owner.path); after=phase=="after"
                    if method=="issue": self.assertEqual(owner.pool("P")["free"],0 if after else 2)
                    elif method=="install": self.assertEqual("used" in owner.state(k),after)
                    elif method=="spend": self.assertEqual(owner.state(k)["used"],int(after))
                    elif method=="seal": self.assertEqual(owner.state(k)["phase"],"SEALED" if after else "OPEN")
                    elif method=="submit_spend": self.assertEqual(owner.progress(k)["seq"],int(after))
                    else:self.assertEqual(owner.pool("P")["free"],int(after))
                    first=getattr(owner,op)(*args)
                    self.assertEqual(getattr(owner,op)(*args),first)
                    self.assertIn(first["code"],["ISSUED","INSTALLED","ACCEPTED","SEALED","APPLIED","SETTLED"])

if __name__=="__main__":unittest.main(verbosity=2)
