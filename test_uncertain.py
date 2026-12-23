"""Ambiguous commit outcomes at a *simulated* persistence seam, not hardware I/O."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from partition_pass import Authority, Edge, connect


class UncertainCommit:
    def __init__(self,c,committed): self.c=c;self.committed=committed
    def __getattr__(self,name): return getattr(self.c,name)
    def commit(self):
        if self.committed: self.c.commit()
        # Before underlying commit, closing the connection will roll back.
        raise sqlite3.OperationalError("injected uncertain COMMIT; no reply")


class Ambiguous(unittest.TestCase):
    def test_issue_resolves_from_same_intact_authority_after_ambiguous_commit(self):
        for committed in (False,True):
            with self.subTest(committed=committed), TemporaryDirectory() as tmp:
                p=Path(tmp);h=Authority.create(p/"h",{"P":1});h.enroll_edge(p/"a","A")
                with patch("partition_pass.connect",lambda f:UncertainCommit(connect(f),committed)):
                    with self.assertRaisesRegex(sqlite3.OperationalError,"uncertain"):
                        h.issue("P","A",1,"i")
                h=Authority(p/"h")
                r=h.command("i")
                self.assertEqual(r["code"],"ISSUED" if committed else "NOT_FOUND")
                effect=h.issue("P","A",1,"i")
                if committed:self.assertEqual(r,effect)
                self.assertEqual(h.issue("P","A",1,"i"),effect)
                self.assertEqual(h.pool("P")["free"],0)
                with closing(connect(p/"h")) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM grants").fetchone()[0],1)

    def test_close_credit_resolves_from_same_intact_authority_after_ambiguous_commit(self):
        for committed in (False,True):
            with self.subTest(committed=committed), TemporaryDirectory() as tmp:
                p=Path(tmp);h=Authority.create(p/"h",{"P":2});a=h.enroll_edge(p/"a","A")
                g=h.issue("P","A",2,"i")["grant"];k=g["grant"];a.install(g)
                a.spend(k,1,"s");a.seal(k,"z");s,z=a.events(k);h.submit("A",s)
                with patch("partition_pass.connect",lambda f:UncertainCommit(connect(f),committed)):
                    with self.assertRaisesRegex(sqlite3.OperationalError,"uncertain"):h.submit("A",z)
                h=Authority(p/"h")
                self.assertEqual(h.pool("P")["free"],int(committed))
                result=h.submit("A",z);self.assertEqual(result,h.submit("A",z))
                self.assertEqual(h.pool("P")["free"],1);self.assertEqual(h.progress(k)["phase"],"SETTLED")
