import multiprocessing as mp
import os
from pathlib import Path
import signal
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import unittest
from unittest import mock

from bundle_v2 import BundleEdgeV2 as BundleEdge
from partition_pass import Authority, Edge

def hard_exit(path, legs, mode):
    class TestEdge(BundleEdge):
        def _after_leg(self, number):
            if mode==str(number): os.kill(os.getpid(),signal.SIGKILL)
    TestEdge(path).spend_bundle(legs,"crash-booking")
    if mode=="after-commit": os.kill(os.getpid(),signal.SIGKILL)

class BundleTest(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        db=Path(self.tmp.name)
        self.h=Authority.create(db/"h",{"hall":4,"class":4,"coat":2})
        self.p=db/"a"
        self.h.enroll_edge(self.p,"A")
        self.e=BundleEdge(self.p)
        self.ids=[self.new_grant(k,2) for k in ("hall","class")]
        self.legs=[(g,1) for g in self.ids]

    def new_grant(self,pool,units,install=True):
        doc=self.h.issue(pool,"A",units,"issue-"+pool+"-"+str(self.h.pool(pool)["free"]))["grant"]
        if install:self.assertEqual(self.e.install(doc)["code"],"INSTALLED")
        return doc["grant"] if install else doc

    def spent(self):
        return [self.e.state(g)["used"] for g in self.ids]

    def test_replay_is_unordered_parent_order_and_child_reserved(self):
        r=self.e.spend_bundle(self.legs,"key")
        self.assertEqual(r["code"],"BUNDLE_ACCEPTED")
        self.assertEqual(self.spent(),[1,1])
        self.assertEqual(self.e.spend_bundle(self.legs[::-1],"key"),r)
        self.assertEqual(Edge(self.p).command("key"),{"code":"ID_CONFLICT"})
        for leg in r["legs"]:
            self.assertEqual(Edge(self.p).command(leg["command"]),{"code":"ID_CONFLICT"})
            self.assertEqual(Edge(self.p).spend(leg["grant"],1,leg["command"])["code"],"ID_CONFLICT")
        self.assertEqual(Edge(self.p).spend(self.ids[0],1,"key")["code"],"ID_CONFLICT")
        self.assertEqual(self.e.spend_bundle([(g,2) for g in self.ids],"key")["code"],"ID_CONFLICT")
        self.assertEqual(self.spent(),[1,1])

    def test_denial_is_durable_with_no_partial_effects(self):
        self.e.spend(self.ids[1],2,"solo")
        r=self.e.spend_bundle(self.legs,"denied")
        self.assertEqual((r["code"],r["reason"]),("BUNDLE_DENIED","NO_LOCAL_RIGHTS"))
        self.assertEqual(self.spent(),[0,2])
        self.assertEqual([len(self.e.events(g)) for g in self.ids],[0,1])
        self.assertEqual(BundleEdge(self.p).spend_bundle(self.legs[::-1],"denied"),r)

    def test_missing_leg_not_sticky_and_seal_is_sticky(self):
        first=self.legs[0]
        doc=self.new_grant("coat",1,install=False)
        pair=[first,(doc["grant"],1)]
        self.assertEqual(self.e.spend_bundle(pair,"late")["code"],"NOT_INSTALLED")
        self.assertEqual(self.e.command("late")["code"],"NOT_FOUND")
        self.e.install(doc)
        self.assertEqual(self.e.spend_bundle(pair,"late")["code"],"BUNDLE_ACCEPTED")
        self.e.seal(first[0],"seal")
        self.assertEqual(self.e.spend_bundle(self.legs,"second")["reason"],"GRANT_SEALED")
        self.assertEqual(self.e.spend_bundle(pair,"late")["code"],"BUNDLE_ACCEPTED")

    def test_bad_inputs_do_not_leave_sticky_identity_or_mutations(self):
        g,h=self.ids
        for bad in ([],[(g,1)],self.legs*5,[(g,1),(g,1)],[(g,True),(h,1)],
                    [(g,-1),(h,1)],[(g,3),(h,1)],[(g,1),(h,"1")],
                    [(g,1),(self.new_grant("hall",1),1)]):
            with self.assertRaises(ValueError):self.e.spend_bundle(bad,"bad")
        self.assertEqual(self.e.command("bad")["code"],"NOT_FOUND")
        self.assertEqual(self.spent(),[0,0])

    def test_two_concurrent_consumers_on_one_intact_writer(self):
        barrier=Barrier(2)
        def spend(key):
            edge=BundleEdge(self.p);barrier.wait(timeout=8)
            return edge.spend_bundle([(g,2) for g in self.ids],key)
        with ThreadPoolExecutor(max_workers=2) as ex:
            results=list(ex.map(spend,["A","B"]))
        self.assertCountEqual([r["code"] for r in results],["BUNDLE_ACCEPTED","BUNDLE_DENIED"])
        self.assertEqual(self.spent(),[2,2])
        self.assertEqual([len(self.e.events(g)) for g in self.ids],[1,1])

    def test_duplicate_parent_race_one_durable_group(self):
        barrier=Barrier(2)
        def run(legs):
            edge=BundleEdge(self.p);barrier.wait(timeout=8)
            return edge.spend_bundle(legs,"same")
        with ThreadPoolExecutor(max_workers=2) as ex:
            r=list(ex.map(run,[self.legs,self.legs[::-1]]))
        self.assertEqual(r[0],r[1])
        self.assertEqual(self.spent(),[1,1])

    def test_coordinator_remains_per_grant_and_supports_replay(self):
        self.e.spend_bundle(self.legs,"book")
        g,h=self.ids
        for index,grant in enumerate(self.ids):
            self.e.seal(grant,"stop"+str(index))
            for ev in self.e.events(grant):
                once=self.h.submit("A",ev)
                self.assertEqual(once,self.h.submit("A",ev))
            if index==0:
                self.assertEqual((self.h.progress(g)["used"],self.h.progress(h)["used"]),(1,0))
        self.assertEqual([self.h.progress(grant)["returned"] for grant in self.ids],[1,1])
        self.assertEqual([self.h.pool(p)["free"] for p in ("hall","class")],[3,3])

    def test_colliding_generated_keys_do_not_commit_half_a_group(self):
        with mock.patch.object(self.e,"_child_key",return_value="repeated"):
            with self.assertRaises(RuntimeError):self.e.spend_bundle(self.legs,"root")
        for name in ("repeated","root"):self.assertEqual(self.e.command(name)["code"],"NOT_FOUND")
        self.assertEqual(self.spent(),[0,0])
        with mock.patch.object(self.e,"_child_key",side_effect=["root","x","x","y"]):
            self.assertEqual(self.e.spend_bundle(self.legs,"root")["code"],"BUNDLE_ACCEPTED")

    def _interrupt(self,mode,was_committed):
        p=mp.get_context("spawn").Process(target=hard_exit,args=(self.p,self.legs,mode))
        p.start();p.join(12)
        if p.is_alive():p.kill();p.join();self.fail("fault child timed out")
        self.assertEqual(p.exitcode,-signal.SIGKILL)
        self.e=BundleEdge(self.p)
        receipt=self.e.lookup_bundle("crash-booking")
        self.assertEqual(receipt["code"],"BUNDLE_RECEIPT" if was_committed else "NOT_FOUND")
        self.assertEqual(self.spent(),[int(was_committed)]*2)
        self.assertEqual([len(self.e.events(g)) for g in self.ids],[int(was_committed)]*2)
        final=self.e.spend_bundle(self.legs,"crash-booking")
        if was_committed:self.assertEqual(final,receipt["local_receipt"])
        self.assertEqual(self.e.spend_bundle(self.legs[::-1],"crash-booking"),final)
        self.assertEqual(self.spent(),[1,1])

    def test_sigkill_after_first_uncommitted_leg(self): self._interrupt("1",False)
    def test_sigkill_after_both_uncommitted_legs(self): self._interrupt("2",False)
    def test_sigkill_after_commit_before_client_receipt(self): self._interrupt("after-commit",True)

if __name__=="__main__": unittest.main(verbosity=2)
