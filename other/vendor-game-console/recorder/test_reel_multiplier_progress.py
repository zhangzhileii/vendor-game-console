"""列倍数采集放行边界，正式转换仍需新局生成。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter/lib"))
from reel_multiplier_audit import settled_payout_verified


class SamplingTests(unittest.TestCase):
    def test_only_closed_verified_rounds_with_holdout(self):
        rows = [dict(state=a, next=b, differences=[], capture_wallet_matches=True)
                for a, b in [(1, 4), (4, 1), (1, 1)]]
        self.assertTrue(settled_payout_verified(rows, 2))
        for split in (0, 1, 3):
            self.assertFalse(settled_payout_verified(rows, split))
        for index, change in [(0, dict(next=1)), (2, dict(next=21)),
                              (1, dict(capture_wallet_matches=False)), (2, dict(differences=["tw"]))]:
            altered = rows.copy()
            altered[index] = dict(rows[index], **change)
            self.assertFalse(settled_payout_verified(altered, 2))
