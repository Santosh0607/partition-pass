"""System tests with real, independent processes on one host, synthetic SQLite only."""
import contextlib
import http.client
import io
import json
import os
import signal
import sqlite3
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from unittest.mock import patch

from partition_pass import Authority, Edge
from process_lab import Child, Lab, example
from service import LOOP, MAX_BODY, Server, TransportError, init_lab, post, serve, sync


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
    def test_sync_when_another_client_just_confirmed_the_same_grant(self):
        x = self.lab
        for seal in (False, True):
            with self.subTest(seal=seal):
                grant = x.issue("A", 2, "issue-" + str(seal))
                reader = Edge(x.root / "A.sqlite")
                def interleave(port, path, req):
                    if path == "/v1/progress":
                        # The first client took its local snapshot. A second client
                        # now spends and syncs the same grant on the same intact DB.
                        suffix = str(seal)
                        x.edge("A", "spend", grant=grant, units=1, command="s"+suffix)
                        if seal:
                            x.edge("A", "seal", grant=grant, command="z"+suffix)
                        self.assertEqual(x.edge("A", "sync", grant=grant, budget=2)["code"], "SYNCED")
                    return post(port, path, req)
                with patch("service.post", side_effect=interleave):
                    result = sync(reader, x.port, grant, budget=1)
                high = 2 if seal else 1
                self.assertEqual(result, dict(code="SYNCED", confirmed=high, as_of_local_seq=high))
                state = x.call("progress", grant=grant)
                self.assertEqual((state["used"], state["returned"]), (1, int(seal)))
        # Running two sync clients did not debit a second spend or credit a second close.
        self.assertEqual(x.call("pool", pool="workshop")["free"], 7)

    def test_sync_still_holds_if_confirmed_prefix_is_ahead_of_current_desk(self):
        x = self.lab
        grant = x.issue("A", 2, "i")
        reader = Edge(x.root / "A.sqlite")
        remote = x.call("progress", grant=grant)
        # Deliberately inconsistent remote observation. Never roll back or clone a writer.
        cases = ({"seq": 1, "used": 1, "next": 2},
                 {"seq": 1, "phase": "SETTLED", "returned": 2, "next": None})
        for mismatch in cases:
            if mismatch.get("phase") == "SETTLED":
                # Same sequence on both sides, but an open spend is not a close.
                self.assertEqual(reader.spend(grant, 1, "local")["code"], "ACCEPTED")
            with self.subTest(mismatch=mismatch), patch("service.post", return_value=remote | mismatch) as send:
                self.assertEqual(sync(reader, x.port, grant),
                                 {"code": "HOLD", "reason": "INCOMPATIBLE_PREFIX"})
                send.assert_called_once_with(x.port, "/v1/progress", {"grant": grant})
        self.assertEqual([event["command"] for event in reader.events(grant)], ["local"])
        self.assertEqual(x.call("progress", grant=grant)["seq"], 0)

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

def _serve_one_doomed_close(db, phase):
    """Private child process only; no fault injection exposed to HTTP clients."""
    def die(witness):
        print(json.dumps(witness), flush=True)
        os.kill(os.getpid(), signal.SIGKILL)
        raise AssertionError("SIGKILL returned")

    if phase == "before":
        normal_db = Authority.db

        @contextlib.contextmanager
        def at_commit(owner, write=False):
            with normal_db(owner, write) as tx:
                yield tx
                if write:
                    # This connection sees the CLOSE entry, but has not committed.
                    n = tx.execute("SELECT count(*) FROM journal WHERE kind='APPLY_CLOSE'").fetchone()[0]
                    die({"inside_transaction": tx.in_transaction, "close_entries": n})

        with patch.object(Authority, "db", at_commit):
            serve(db, 0)
    elif phase == "after":
        class BeforeHTTPReply(Server):
            def emit_reply(self, path, result):
                if path == "/v1/submit/B" and result.get("code") == "SETTLED":
                    die({"undelivered_ack": result})
                return super().emit_reply(path, result)

        serve(db, 0, BeforeHTTPReply)
    else:
        raise ValueError("unknown test boundary")


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux process-kill regression")
class CloseCrashReplay(unittest.TestCase):
    def test_unacknowledged_close_either_side_of_commit(self):
        # Same client error, two different durable states. Neither allows a second credit.
        for phase in ("before", "after"):
            with self.subTest(phase=phase), TemporaryDirectory() as tmp, contextlib.ExitStack() as jobs:
                root = Path(tmp) / "lab"
                init_lab(root, capacity=3)
                db = root / "authority.sqlite"
                h, edge = Authority(db), Edge(root / "B.sqlite")
                envelope = h.issue("workshop", "B", 3, "issue")["grant"]
                g = envelope["grant"]
                edge.install(envelope)
                edge.spend(g, 1, "spend")
                edge.seal(g, "close")
                spend, close = edge.events(g)
                self.assertEqual(h.submit("B", spend)["code"], "APPLIED")
                ack = {"code": "SETTLED", "grant": g, "edge": "B", "seq": 2,
                       "command": "close", "returned": 2}

                child = Child("-c", "from test_network import _serve_one_doomed_close as run;"
                              " import sys; run(*sys.argv[1:])", db, phase)
                jobs.callback(child.stop)
                with self.assertRaisesRegex(TransportError, "^NO_CONFIRMED_REPLY$"):
                    post(child.ready["port"], "/v1/submit/B", {"event": close})
                self.assertEqual(child.p.wait(timeout=8), -signal.SIGKILL)
                self.assertEqual(child.read(), {"inside_transaction": True, "close_entries": 1}
                                 if phase == "before" else {"undelivered_ack": ack})

                # An ordinary server on the same intact database, before any retry.
                restarted = Child("service.py", "serve", db, "--port", 0)
                jobs.callback(restarted.stop)
                port = restarted.ready["port"]

                def state():
                    r = post(port, "/v1/progress", {"grant": g})
                    free = post(port, "/v1/pool", {"pool": "workshop"})["free"]
                    return r["phase"], r["seq"], r["used"], r["returned"], free

                open_state = ("OPEN", 1, 1, 0, 0)
                settled = ("SETTLED", 2, 1, 2, 2)
                self.assertEqual(state(), open_state if phase == "before" else settled)
                for _ in range(2):
                    self.assertEqual(post(port, "/v1/submit/B", {"event": close}), ack)
                    self.assertEqual(state(), settled)
                with contextlib.closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
                    for table, kind in (("events", "CLOSE"), ("journal", "APPLY_CLOSE")):
                        count, = conn.execute(f"SELECT count(*) FROM {table} WHERE kind=?", (kind,)).fetchone()
                        self.assertEqual(count, 1, table)


if __name__=="__main__":unittest.main(verbosity=2)
