"""System tests with real, independent processes on one host, synthetic SQLite only."""
import contextlib
import http.client
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from process_lab import Lab,example
from service import LOOP, MAX_BODY


class ProcessTransport(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup)
        self.lab=Lab(Path(t.name)/"lab");self.addCleanup(self.lab.close)
    def req(self,path,data,ctype="application/json",extra=None,verb="POST"):
        port=self.lab.port
        c=http.client.HTTPConnection(LOOP,port,timeout=3)
        try:
            c.request(verb,path,data,{"Content-Type":ctype,**(extra or {})})
            r=c.getresponse();return r.status,r.read()
        finally:c.close()
    def test_three_real_processes_different_files_and_offline(self):
        x=self.lab
        pids={x.h.p.pid,x.edges["A"].p.pid,x.edges["B"].p.pid};self.assertEqual(len(pids),3)
        self.assertEqual(len({(x.root/f).stat().st_ino for f in ("A.sqlite","B.sqlite","authority.sqlite")}),3)
        g=x.issue("A",3,"i");x.stop_server()
        s=x.edge("A","spend",grant=g,units=2,command="s")
        self.assertEqual(s["code"],"ACCEPTED")
        self.assertEqual(x.edge("A","sync",grant=g,budget=1)["code"],"SYNC_UNCERTAIN")
        x.stop_edge("A");x.start_edge("A")
        self.assertEqual(x.edge("A","command",command="s"),s)
        self.assertEqual(x.edge("A","spend",grant=g,units=2,command="s"),s)
        x.start_server();self.assertEqual(x.call("progress",grant=g)["used"],0)
        self.assertEqual(x.edge("A","sync",grant=g,budget=1)["code"],"SYNCED")
        self.assertEqual(x.call("progress",grant=g)["used"],2)
    def test_budgeted_sync_and_replay(self):
        x=self.lab;g=x.issue("B",4,"i")
        for i in range(3):x.edge("B","spend",grant=g,units=1,command=str(i))
        x.edge("B","seal",grant=g,command="z")
        reports=[x.edge("B","sync",grant=g,budget=1) for _ in range(5)]
        self.assertEqual([r["confirmed"] for r in reports],[1,2,3,4,4])
        self.assertEqual([r["code"] for r in reports],["MORE","MORE","MORE","SYNCED","SYNCED"])
        self.assertEqual(x.call("pool",pool="workshop")["free"],7)
    def test_edge_bound_submit_and_recoverable_gap(self):
        x=self.lab;g=x.issue("A",2,"i");x.edge("A","spend",grant=g,units=1,command="x")
        x.edge("A","seal",grant=g,command="z")
        q=x.edge("A","export-event",grant=g,seq=2)["event"]
        self.assertEqual(x.call("submit/B",event=q),{"code":"WRONG_OWNER"})
        self.assertEqual(x.call("submit/A",event=q),{"code":"GAP","expected":1})
        self.assertEqual(x.call("progress",grant=g)["seq"],0)
        self.assertEqual(x.call("pool",pool="workshop")["free"],8)
        x.edge("A","sync",grant=g,budget=5)
        before=x.call("submit/A",event=q)
        x.stop_server();x.start_server()
        self.assertEqual(x.call("submit/A",event=q),before)
        self.assertEqual(x.call("pool",pool="workshop")["free"],9)
    def test_http_input_contract_failures_do_not_mutate(self):
        p="/v1/issue"
        bad=['{}','{"pool":"workshop","edge":"A","units":true,"command":"x"}',
             '{"pool":"workshop","edge":"A","units":"1","command":"x"}',
             '{"pool":"workshop","edge":"A","units":1,"command":"x","unexpected":0}',
             '{"pool":"workshop","edge":"A","units":2,"units":1,"command":"x"}',
             '[]','{"nested":[[]]','{"x":Infinity}']
        for b in bad:
            self.assertEqual(self.req(p,b)[0],400,b)
        self.assertEqual(self.req(p," "* (MAX_BODY+1))[0],413)
        self.assertEqual(self.req("/anything","{}")[0],404)
        self.assertEqual(self.req(p,"{}","text/plain")[0],415)
        self.assertEqual(self.req(p,"{}",extra={"Host":"example.invalid"})[0],403)
        self.assertEqual(self.req(p,"{}",extra={"Origin":"http://example.invalid"})[0],403)
        self.assertNotEqual(self.req(p,None,verb="GET")[0],200)
        self.assertEqual(self.lab.call("authority-command",command="x"),{"code":"NOT_FOUND"})
        self.assertEqual(self.lab.call("pool",pool="workshop")["free"],10)
    def test_edge_schema_and_correct_same_id(self):
        x=self.lab;g=x.issue("A",1,"i")
        self.assertEqual(x.edge("A","spend",grant=g,units=2,command="q"),{"error":"INVALID_REQUEST"})
        self.assertEqual(x.edge("A","command",command="q"),{"code":"NOT_FOUND"})
        self.assertEqual(x.edge("A","spend",grant=g,units=1,command="q")["code"],"ACCEPTED")
        self.assertEqual(x.edge("A","spend",grant=g,units=2,command="q")["code"],"ID_CONFLICT")
        self.assertEqual(x.edge("A","sync",grant=g,budget=False),{"error":"INVALID_REQUEST"})
        self.assertEqual(x.edge("A","state",grant=g,extra=1),{"error":"INVALID_REQUEST"})
    def test_bad_oversize_stdio_line_then_valid_command(self):
        x=self.lab;c=x.edges["A"];c.p.stdin.write(" "* (MAX_BODY+20)+"\n");c.p.stdin.flush()
        self.assertEqual(c.read(),{"error":"INVALID_LINE"})
        self.assertEqual(c.send({"op":"command","command":"absent"}),{"code":"NOT_FOUND"})


class EndToEnd(unittest.TestCase):
    def test_live_http_reply_loss_with_restart_then_regrant(self):
        output=io.StringIO()
        with contextlib.redirect_stdout(output):example()
        self.assertIn("accepted/confirmed = 10, coordinator free = 0",output.getvalue())

if __name__=="__main__":unittest.main(verbosity=2)
