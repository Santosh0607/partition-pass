"""Private same-desk bundle receipt lookup compatibility regression."""
import json
import multiprocessing as mp
import signal
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from bundle_v2 import BundleEdgeV2 as BundleEdge
from partition_pass import Authority, Edge, connect
from service import Server, edge_route
from test_grouped_spend import hard_exit


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / "a"
        self.authority = Authority.create(self.root / "h", {"hall": 4, "workshop": 4, "coat": 4})
        self.legacy = self.authority.enroll_edge(self.path, "A")
        self.ids = []
        for pool in ("hall", "workshop"):
            envelope = self.authority.issue(pool, "A", 4, "issue-" + pool)["grant"]
            self.assertEqual(self.legacy.install(envelope)["code"], "INSTALLED")
            self.ids.append(envelope["grant"])
        self.legs = [(grant, 1) for grant in self.ids]
        self.edge = BundleEdge(self.path)

    def snapshot(self):
        with closing(connect(self.path)) as db:
            result = {}
            for table, sort in (("metadata", "singleton"), ("grants", "id"), ("events", "grant_id,seq"),
                                ("command", "id"), ("journal", "step"), ("sqlite_master", "name")):
                result[table] = [tuple(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY {sort}")]
            return result

    def expected(self, parent, receipt):
        return {"code": "BUNDLE_RECEIPT", "parent": parent, "local_receipt": receipt,
                "scope": "LOCAL_ONLY", "coordinator": "NOT_CHECKED"}

    def assert_bundle(self, parent, receipt):
        edge = BundleEdge(self.path)
        expected = self.expected(parent, receipt)
        self.assertEqual(edge.lookup_bundle(parent), expected)
        for leg in receipt.get("legs", []):
            self.assertEqual(edge.lookup_bundle(leg["command"]), expected)

    def stdio(self, operations, port=1):
        program = Path(__file__).resolve().with_name("service.py")
        result = subprocess.run([sys.executable, "-B", str(program), "edge", str(self.path), "--port", str(port)],
                                input="".join(json.dumps(op)+"\n" for op in operations),
                                text=True, capture_output=True, timeout=15, check=True)
        replies = list(map(json.loads, result.stdout.splitlines()))
        self.assertEqual(replies[0], {"ready": True, "edge": "A"})
        self.assertEqual(len(replies), len(operations) + 1)
        return replies[1:]

    def test_previous_private_writer_is_refused_without_migration(self):
        child = subprocess.run(
            [sys.executable, "-B", "-c",
             "import json,sys; sys.path.insert(0, str(__import__('pathlib').Path.cwd()/'tests'/'fixtures')); from private_bundle_v1 import BundleEdge; "
             "e=BundleEdge(sys.argv[1]); print(json.dumps(e.spend_bundle(json.loads(sys.argv[2]), 'previous')))",
             str(self.path), json.dumps(self.legs)],
            cwd=Path(__file__).resolve().parent, text=True, capture_output=True, timeout=12, check=True)
        receipt = json.loads(child.stdout)
        self.assertEqual(receipt["code"], "BUNDLE_ACCEPTED")
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "older private bundle layout"):
            BundleEdge(self.path)
        with self.assertRaisesRegex(RuntimeError, "older private bundle writer"):
            self.edge.lookup_bundle("previous")
        self.assertEqual(before, self.snapshot())

    def test_parent_child_lookup_stable_and_read_only(self):
        receipt = self.edge.spend_bundle(self.legs, "booking")
        initial = self.snapshot()
        self.assert_bundle("booking", receipt)
        self.assertEqual(self.edge.spend_bundle(self.legs[::-1], "booking"), receipt)
        self.assertEqual(self.edge.spend_bundle([(g, 2) for g in self.ids], "booking")["code"], "ID_CONFLICT")
        self.assertEqual(self.edge.lookup_bundle("unknown"), {"code": "NOT_FOUND"})
        with self.assertRaises(ValueError):
            self.edge.lookup_bundle("bad key")
        self.assertEqual(self.snapshot(), initial)
        self.assertEqual([self.edge.state(g)["used"] for g in self.ids], [1, 1])

    def test_legacy_database_and_command_names_are_distinct(self):
        self.assertEqual(self.legacy.spend(self.ids[0], 1, "solo")["code"], "ACCEPTED")
        self.assertEqual(self.legacy.spend(self.ids[0], 4, "solo-denied")["code"], "NO_LOCAL_RIGHTS")
        self.assertEqual(self.legacy.seal(self.ids[0], "seal")["code"], "SEALED")
        for key in ("solo", "solo-denied", "seal"):
            self.assertEqual(self.edge.lookup_bundle(key), {"code": "NOT_A_BUNDLE"})
            result = self.edge.spend_bundle(self.legs, key)
            self.assertEqual(result, {"code": "ID_CONFLICT"})
        old = self.snapshot()
        denied = self.edge.spend_bundle(self.legs, "rejected")
        self.assertEqual((denied["code"], denied["reason"]), ("BUNDLE_DENIED", "GRANT_SEALED"))
        self.assert_bundle("rejected", denied)
        self.assertEqual(self.edge.spend_bundle(self.legs[::-1], "rejected"), denied)
        self.assertEqual(self.edge.state(self.ids[1])["used"], 0)
        now = self.snapshot()
        self.assertEqual(now["grants"], old["grants"])
        self.assertEqual(now["events"], old["events"])
        self.assertEqual(now["sqlite_master"], old["sqlite_master"])

    def test_legacy_stdio_and_route_unchanged_for_reserved_keys(self):
        receipt = self.edge.spend_bundle(self.legs, "book")
        before = self.snapshot()
        old = Edge(self.path)
        commands = ["book"] + [leg["command"] for leg in receipt["legs"]] + ["unknown"]
        ops = [{"op": "command", "command": key} for key in commands]
        self.assertEqual(self.stdio(ops), [old.command(key) for key in commands])
        self.assertEqual([edge_route(old, 1, op) for op in ops], [old.command(key) for key in commands])
        for leg in receipt["legs"]:
            marker = old.command(leg["command"])
            self.assertEqual(marker, {"code": "ID_CONFLICT"})
        self.assertEqual(old.command("book"), {"code": "ID_CONFLICT"})
        mutations = [{"op": "spend", "grant": self.ids[0], "units": 1, "command": k} for k in commands[:-1]]
        mutations += [{"op": "seal", "grant": self.ids[1], "command": k} for k in commands[:-1]]
        self.assertEqual(self.stdio(mutations), [{"code": "ID_CONFLICT"}] * len(mutations))
        self.assertEqual(self.stdio([{"op": "lookup-bundle", "command": "book"}]), [{"error": "INVALID_REQUEST"}])
        self.assertEqual(before, self.snapshot())

    def test_missing_leg_before_sealed_leg_does_not_persist(self):
        self.legacy.seal(self.ids[0], "closed")
        envelope = self.authority.issue("coat", "A", 4, "issue-coat")["grant"]
        legs = [(self.ids[0], 1), (envelope["grant"], 1)]
        before = self.snapshot()
        self.assertEqual(self.edge.spend_bundle(legs, "pending"), {"code": "NOT_INSTALLED"})
        self.assertEqual(self.edge.lookup_bundle("pending"), {"code": "NOT_FOUND"})
        self.assertEqual(before, self.snapshot())
        self.legacy.install(envelope)
        denied = self.edge.spend_bundle(legs, "pending")
        self.assertEqual(denied["code"], "BUNDLE_DENIED")
        self.assertEqual(denied["reason"], "GRANT_SEALED")
        self.assert_bundle("pending", denied)
        self.assertEqual(self.edge.state(envelope["grant"])["used"], 0)
        self.assertEqual(self.edge.events(envelope["grant"]), [])

    def test_recovery_reader_cannot_observe_uncommitted_parent_or_child(self):
        paused, proceed = threading.Event(), threading.Event()
        child_ids = iter(["leg-one", "leg-two"])

        class Delayed(BundleEdge):
            def _child_key(self):
                return next(child_ids)

            def _after_leg(self, number):
                if number == 1:
                    paused.set()
                    if not proceed.wait(10):
                        raise RuntimeError("probe timed out")

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(Delayed(self.path).spend_bundle, self.legs, "booking")
            try:
                self.assertTrue(paused.wait(8))
                self.assertEqual(self.edge.lookup_bundle("booking"), {"code": "NOT_FOUND"})
                self.assertEqual(self.edge.lookup_bundle("leg-one"), {"code": "NOT_FOUND"})
                self.assertEqual([self.edge.state(g)["used"] for g in self.ids], [0, 0])
            finally:
                proceed.set()
            receipt = future.result(12)
        self.assert_bundle("booking", receipt)
        self.assertEqual([self.edge.state(g)["used"] for g in self.ids], [1, 1])

    def recover_crash(self, mode, committed):
        process = mp.get_context("spawn").Process(target=hard_exit, args=(self.path, self.legs, mode))
        process.start()
        try:
            process.join(12)
            if process.is_alive():
                self.fail("crash probe timed out")
            self.assertEqual(process.exitcode, -signal.SIGKILL)
        finally:
            if process.is_alive():
                process.kill()
                process.join(5)
            process.close()
        edge = BundleEdge(self.path)
        first = edge.lookup_bundle("crash-booking")
        self.assertEqual(first["code"], "BUNDLE_RECEIPT" if committed else "NOT_FOUND")
        self.assertEqual([edge.state(g)["used"] for g in self.ids], [int(committed)] * 2)
        self.assertEqual([len(edge.events(g)) for g in self.ids], [int(committed)] * 2)
        receipt = edge.spend_bundle(self.legs[::-1], "crash-booking")
        if committed:
            self.assertEqual(first, self.expected("crash-booking", receipt))
        self.assert_bundle("crash-booking", receipt)
        self.assertEqual(edge.spend_bundle(self.legs, "crash-booking"), receipt)
        self.assertEqual([edge.state(g)["used"] for g in self.ids], [1, 1])
        self.assertEqual([len(edge.events(g)) for g in self.ids], [1, 1])

    def test_restart_after_first_uncommitted_leg(self):
        self.recover_crash("1", False)

    def test_restart_after_last_uncommitted_leg(self):
        self.recover_crash("2", False)

    def test_restart_after_commit_before_response(self):
        self.recover_crash("after-commit", True)

    def test_legacy_stdio_wire_lost_reply_and_independent_settlement(self):
        receipt = self.edge.spend_bundle(self.legs, "booking")
        expected = self.expected("booking", receipt)
        for n, grant in enumerate(self.ids):
            self.legacy.seal(grant, "closed-" + str(n))
        self.assertEqual([self.authority.progress(g)["used"] for g in self.ids], [0, 0])
        self.assert_bundle("booking", receipt)

        class LostReply(Server):
            dropped = False

            def emit_reply(self, path, result):
                if not self.dropped and path == "/v1/submit/A" and result["code"] == "APPLIED":
                    self.dropped = True
                    return False
                return True

        def sync(grant, server):
            return self.stdio([{"op": "sync", "grant": grant, "budget": 1}], server.server_port)[0]

        with LostReply(self.authority.path, 0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                first, second = self.ids
                self.assertEqual(sync(first, server)["code"], "SYNC_UNCERTAIN")
                self.assertTrue(server.dropped)
                self.assertEqual([self.authority.progress(g)["used"] for g in self.ids], [1, 0])
                self.assert_bundle("booking", receipt)
                self.assertEqual(sync(first, server)["code"], "SYNCED")
                self.assertEqual([self.authority.progress(g)["phase"] for g in self.ids], ["SETTLED", "OPEN"])
                self.assertEqual(self.edge.lookup_bundle("booking"), expected)
                self.assertEqual(sync(second, server)["code"], "MORE")
                self.assertEqual(sync(second, server)["code"], "SYNCED")
                self.assertEqual(sync(second, server)["code"], "SYNCED")
                self.assertEqual([self.authority.progress(g)["phase"] for g in self.ids], ["SETTLED", "SETTLED"])
                self.assertEqual([self.authority.progress(g)["used"] for g in self.ids], [1, 1])
                self.assertEqual([self.authority.pool(p)["free"] for p in ("hall", "workshop")], [3, 3])
                for leg in receipt["legs"]:
                    event = Edge(self.path).events(leg["grant"])[0]
                    self.assertEqual(event["kind"], "SPEND")
                    self.assertEqual(event["version"], 1)
                    self.assertEqual(event["command"], leg["command"])
                self.assert_bundle("booking", receipt)
                self.assertEqual(self.edge.spend_bundle(self.legs[::-1], "booking"), receipt)
            finally:
                server.shutdown()
                thread.join(5)

    def test_inconsistent_child_reference_fails_closed(self):
        # Synthetic corruption fixture, not a supported repair workflow.
        receipt = self.edge.spend_bundle(self.legs, "booking")
        child = receipt["legs"][0]["command"]
        with closing(connect(self.path)) as db:
            row = db.execute("SELECT request FROM command WHERE id=?", (child,)).fetchone()
            marker = json.loads(row["request"])
            marker["receipt"]["units"] += 1
            db.execute("UPDATE command SET request=? WHERE id=?", (json.dumps(marker), child))
        with self.assertRaisesRegex(RuntimeError, "inconsistent bundle child/parent"):
            self.edge.lookup_bundle(child)
        # The opt-in reader checks the requested relation, not every stored event.
        self.assertEqual(self.edge.lookup_bundle("booking"), self.expected("booking", receipt))


if __name__ == "__main__":
    unittest.main(verbosity=2)
