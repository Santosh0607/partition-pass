"""End-to-end observations of synthetic ledgers only; no live customer data."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from partition_pass import Authority


HERE = Path(__file__).resolve().parent


class GrantAudit(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.dir = Path(workspace.name)
        self.a = Authority.create(self.dir / "authority", {"workshop": 10})
        self.d = self.a.enroll_edge(self.dir / "B.sqlite", "B")
        self.envelope = self.a.issue("workshop", "B", 4, "issue")["grant"]
        self.g = self.envelope["grant"]

    def run_audit(self, expected=0, *, a=True, d=True):
        args = [sys.executable, "-B", str(HERE / "audit_grant.py"), self.g]
        if a:
            args += ["--authority", str(self.a.path if a is True else a)]
        if d:
            args += ["--desk", str(self.d.path if d is True else d)]
        p = subprocess.run(args, capture_output=True, text=True, timeout=5)
        self.assertEqual(p.returncode, expected, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def install(self):
        self.d.install(self.envelope)

    def seal_after_two(self):
        self.install()
        self.d.spend(self.g, 2, "two")
        self.d.seal(self.g, "seal")
        return self.d.events(self.g)

    def test_known_zero_is_not_unknown(self):
        not_installed = self.run_audit(1)
        self.assertEqual(not_installed["desk"]["status"], "not_found")
        self.assertIsNone(not_installed["desk"]["accepted_spent"])
        self.install()
        installed = self.run_audit()
        self.assertEqual(installed["desk"]["accepted_spent"], 0)
        self.assertEqual(installed["authority"]["confirmed_spent"], 0)
        self.assertEqual(installed["diagnosis"], "open_totals_match")

    def test_missing_desk_never_created_or_inferred(self):
        self.install()
        self.d.spend(self.g, 2, "two")
        missing = self.dir / "does-not-exist.sqlite"
        r = self.run_audit(1, d=missing)
        self.assertIsNone(r["desk"]["accepted_spent"])
        self.assertEqual(r["desk"]["status"], "unavailable")
        self.assertFalse(missing.exists())
        r = self.run_audit(1, d=False)
        self.assertEqual(r["desk"]["status"], "not_provided")
        self.assertEqual(r["authority"]["confirmed_spent"], 0)

    def test_two_quota_booking_can_confirm_one_grant_at_a_time(self):
        from bundle_v2 import BundleEdgeV2
        self.a = Authority.create(self.dir / "two-pools", {"hall": 5, "workshop": 5})
        self.d = self.a.enroll_edge(self.dir / "two-quotas", "B")
        grants = []
        for pool in ("hall", "workshop"):
            envelope = self.a.issue(pool, "B", 3, "issue-" + pool)["grant"]
            self.d.install(envelope)
            grants.append(envelope["grant"])
        h, w = grants
        api = BundleEdgeV2(self.d.path)
        legs = [(h, 2), (w, 1)]
        accepted = api.spend_bundle(legs, "booking")
        self.assertEqual(accepted["code"], "BUNDLE_ACCEPTED")
        self.assertEqual(api.spend_bundle([(h, 3), (w, 1)], "denied")["code"], "BUNDLE_DENIED")

        def check(grant, diagnosis, local, confirmed):
            self.g = grant
            r = self.run_audit()
            self.assertEqual((r["diagnosis"], r["desk"]["accepted_spent"],
                              r["authority"]["confirmed_spent"]), (diagnosis, local, confirmed))

        check(h, "local_spends_not_confirmed", 2, 0)
        check(w, "local_spends_not_confirmed", 1, 0)
        first = self.d.events(h)[0]
        self.a.submit("B", first)
        self.a.submit("B", first)  # lost reply, exact replay
        check(h, "open_totals_match", 2, 2)
        check(w, "local_spends_not_confirmed", 1, 0)
        missing = self.run_audit(1, d=False)
        self.assertIsNone(missing["desk"]["accepted_spent"])
        self.assertEqual(missing["authority"]["confirmed_spent"], 0)
        self.a.submit("B", self.d.events(w)[0])
        check(w, "open_totals_match", 1, 1)
        self.assertEqual(api.lookup_bundle("booking")["local_receipt"], accepted)

    def test_missing_authority_keeps_local_only(self):
        self.seal_after_two()
        r = self.run_audit(1, a=False)
        self.assertEqual(r["desk"]["accepted_spent"], 2)
        self.assertEqual(r["desk"]["sealed_unspent"], 2)
        self.assertIsNone(r["authority"]["confirmed_spent"])
        self.assertIsNone(r["authority"]["confirmed_returned"])

    def test_early_close_partial_prefix_replay_and_settlement(self):
        spend, close = self.seal_after_two()
        self.assertEqual(self.a.submit("B", close)["code"], "GAP")
        for step in ("gap", "partial", "duplicate-spend"):
            if step != "gap":
                self.a.submit("B", spend)
            r = self.run_audit()
            self.assertEqual(r["diagnosis"], "close_not_confirmed")
            self.assertEqual(r["desk"]["sealed_unspent"], 2)
            self.assertEqual(r["authority"]["confirmed_spent"], 0 if step == "gap" else 2)
            self.assertEqual(r["authority"]["confirmed_returned"], 0)
        for _ in range(2):
            self.a.submit("B", close)
            r = self.run_audit()
            self.assertEqual(r["diagnosis"], "settled_totals_match")
            self.assertEqual(r["authority"]["confirmed_returned"], 2)
            self.assertEqual(self.a.pool("workshop")["free"], 8)
        absent = self.run_audit(1, d=False)
        self.assertEqual(absent["authority"]["confirmed_returned"], 2)
        self.assertIsNone(absent["desk"]["accepted_spent"])

    def test_halted_desk_does_not_look_healthy(self):
        self.install()
        self.d.install(dict(self.envelope, units=5))
        self.assertEqual(self.run_audit(1)["diagnosis"], "desk_halted")

    def test_unrelated_role_desk_and_lineage(self):
        self.install()
        other = self.a.enroll_edge(self.dir / "other", "A")
        foreign = Authority.create(self.dir / "foreign", {"workshop": 10})
        same_label = foreign.enroll_edge(self.dir / "foreign-desk", "B")
        for path in (other.path, same_label.path):
            r = self.run_audit(1, d=path)
            self.assertEqual(r["diagnosis"], "unrelated_sources")
            self.assertIsNone(r["desk"]["accepted_spent"])
        r = self.run_audit(1, d=self.a.path)
        self.assertEqual(r["desk"]["status"], "wrong_store")


    def test_unrelated_authority_without_grant_does_not_show_desk_totals(self):
        self.seal_after_two()
        foreign = Authority.create(self.dir / "other-workshop", {"workshop": 10})
        r = self.run_audit(1, a=foreign.path)
        self.assertEqual(r["authority"]["status"], "not_found")
        self.assertEqual(r["diagnosis"], "unrelated_sources")
        self.assertEqual(r["desk"]["status"], "mismatched_source")
        self.assertIsNone(r["desk"]["accepted_spent"])
        self.assertIsNone(r["desk"]["sealed_unspent"])
        self.assertIsNone(r["authority"]["confirmed_returned"])
        self.assertEqual(self.run_audit()["desk"]["accepted_spent"], 2)

    def test_same_lineage_before_issue_snapshot_preserves_local_observation(self):
        snapshot = self.dir / "before-issue"
        with closing(sqlite3.connect(self.a.path)) as live, closing(sqlite3.connect(snapshot)) as older:
            live.backup(older)
        self.envelope = self.a.issue("workshop", "B", 4, "issue-later")["grant"]
        self.g = self.envelope["grant"]
        self.seal_after_two()
        r = self.run_audit(1, a=snapshot)
        self.assertEqual(r["authority"]["status"], "not_found")
        self.assertEqual(r["diagnosis"], "incomplete_observations")
        self.assertEqual(r["desk"]["status"], "observed")
        self.assertEqual(r["desk"]["accepted_spent"], 2)
        self.assertEqual(r["desk"]["sealed_unspent"], 2)
        self.assertIsNone(r["authority"]["confirmed_returned"])

    def test_divergent_boundary_matches_count_but_not_receipt(self):
        self.install()
        self.d.spend(self.g, 2, "local-event")
        event = self.d.events(self.g)[0]
        # A trusted-protocol scope failure: divergent input from the same origin.
        self.a.submit("B", dict(event, command="different-event"))
        r = self.run_audit(1)
        self.assertEqual(r["authority"]["confirmed_spent"], r["desk"]["accepted_spent"])
        self.assertEqual(r["diagnosis"], "confirmed_boundary_unverified")

    def test_no_new_rights_or_receipts_from_observing(self):
        self.seal_after_two()
        def ledger_dump(path):
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
                return tuple(db.iterdump())
        before = [ledger_dump(p) for p in (self.a.path, self.d.path)]
        self.run_audit()
        self.run_audit()
        self.assertEqual(before, [ledger_dump(p) for p in (self.a.path, self.d.path)])

    def test_real_wal_commit_visible_while_writer_remains_connected(self):
        self.install()
        with closing(sqlite3.connect(self.d.path)) as keeper:
            keeper.execute("SELECT * FROM metadata").fetchone()
            self.d.spend(self.g, 1, "offline")
            self.assertTrue(Path(str(self.d.path) + "-wal").exists())
            result = self.run_audit()
            self.assertEqual(result["diagnosis"], "local_spends_not_confirmed")
            self.assertEqual(result["desk"]["accepted_spent"], 1)
            self.assertEqual(result["authority"]["confirmed_spent"], 0)

    def test_unreadable_sqlite_is_not_zero(self):
        not_a_db = self.dir / "text"
        not_a_db.write_bytes(b"this is not a ledger file at all")
        self.assertEqual(self.run_audit(1, d=not_a_db)["desk"]["status"], "unavailable")

    def test_last_confirmed_observation_can_be_ahead_of_supplied_snapshot(self):
        self.install()
        old = self.dir / "old-desk"
        with closing(sqlite3.connect(self.d.path)) as live, closing(sqlite3.connect(old)) as pre:
            live.backup(pre)
        self.d.spend(self.g, 2, "next")
        self.a.submit("B", self.d.events(self.g)[0])
        r = self.run_audit(1, d=old)
        self.assertEqual(r["diagnosis"], "incompatible_observations")
        self.assertEqual(r["authority"]["confirmed_spent"], 2)


if __name__ == "__main__":
    unittest.main()
