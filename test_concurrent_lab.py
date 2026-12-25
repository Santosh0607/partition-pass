"""The model checks per-desk order and amounts, not just final global totals."""
import tempfile
import unittest
from pathlib import Path

from concurrent_lab import CASES, check_desk, run_case


class ConcurrentConservation(unittest.TestCase):
    def test_skewed_real_workers(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = run_case(Path(tmp), CASES["skewed"])
        self.assertEqual((r["attempts"], r["accepted"], r["denied"], r["final_free"]),
                         (32, 26, 6, 6))
        self.assertEqual(len({d["pid"] for d in r["desks"]}), 4)
        self.assertEqual([d["returned"] for d in r["desks"]], [0, 0, 2, 4])

    def test_receipts_cannot_be_swapped_even_when_totals_match(self):
        with self.assertRaisesRegex(RuntimeError, "receipt oracle"):
            check_desk(9, ["NO_LOCAL_RIGHTS"] + ["ACCEPTED"] * 8, [])

    def test_close_amount_is_checked_independently(self):
        with self.assertRaisesRegex(RuntimeError, "persisted event oracle"):
            check_desk(1, ["ACCEPTED"], [
                dict(kind="SPEND", seq=1, command="buy-0", units=1),
                dict(kind="CLOSE", seq=2, command="close", spent=1, returned=6),
            ])
