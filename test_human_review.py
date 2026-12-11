import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from human_review import HumanReviewStore, ReviewConflict, measure_contact, user_accepted


CHECKS = {"protected_changed_pixels": 0, "outside_target_changed_pixels": 0, "outside_all_edits_changed_pixels": 0}


class HumanReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = HumanReviewStore(self.temp.name)
        self.geometry = dict(expected=[100, 100], matrix=np.diag([.03, .03, 1.]), image_size=[300, 300],
                             image_sha256="image-a", checks=CHECKS)

    def save(self, **overrides):
        payload = {"revision": self.store.read("binding-a")["revision"], "point": [103, 100],
                   "plausible": True, "repair_quality": "pass", "confirmed": True, "decision": "pending"}
        payload.update(overrides)
        return self.store.update("binding-a", payload, **self.geometry)

    def test_contact_is_a_draft_not_an_acceptance(self):
        record = self.save()
        self.assertEqual(record["decision"], "pending")
        self.assertFalse(user_accepted(record))
        self.assertIsNotNone(record["updated_at"])
        self.assertEqual(HumanReviewStore(self.temp.name).read("binding-a"), record)

    def test_acceptance_requires_all_three_checks_and_confirmation(self):
        for overrides in ({"point": None}, {"point": [105, 100]}, {"point": [109, 100]},
                          {"plausible": False}, {"repair_quality": "unreviewed"}, {"repair_quality": "fail"},
                          {"confirmed": False}, {"failure_reasons": ["pose_anomaly"]}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.save(decision="accept", **overrides)
        accepted = self.save(decision="accept")
        self.assertTrue(user_accepted(accepted))
        self.assertEqual(accepted["image_sha256"], "image-a")
        for key in CHECKS:
            dirty = {**self.geometry, "checks": {**CHECKS, key: 1}}
            with self.assertRaises(ValueError):
                self.store.update("binding-a", {"revision": accepted["revision"], "point": [103, 100],
                    "decision": "accept", "plausible": True, "repair_quality": "pass", "confirmed": True}, **dirty)

    def test_editing_an_accepted_record_returns_to_pending_and_preserves_history(self):
        accepted = self.save(decision="accept")
        draft = self.save(point=[104, 100])
        self.assertFalse(user_accepted(draft))
        self.assertEqual(draft["history"][-1]["decision"], "accept")
        self.assertEqual(draft["revision"], accepted["revision"] + 1)

    def test_reject_needs_reason_but_unclear_can_have_no_contact(self):
        with self.assertRaises(ValueError):
            self.save(decision="reject", point=None)
        with self.assertRaises(ValueError):
            self.save(decision="reject", failure_reasons=["other"])
        rejected = self.save(decision="reject", failure_reasons=["source_repair"], notes="原位球桿殘影", point=None)
        self.assertEqual(rejected["decision"], "reject")
        unclear = self.save(decision="unclear", point=None, notes="冰刀模糊")
        self.assertIsNone(unclear["contact_measurement"])
        self.assertEqual(unclear["notes"], "冰刀模糊")

    def test_conflicts_do_not_overwrite_a_newer_decision(self):
        self.save(decision="accept")
        with self.assertRaises(ReviewConflict):
            self.save(revision=0, decision="unclear")
        self.assertTrue(user_accepted(self.store.read("binding-a")))
        self.assertEqual(self.store.read("changed-image-binding")["revision"], 0)

    def test_synthetic_ui_acceptance_never_counts_as_human_acceptance(self):
        self.store = HumanReviewStore(self.temp.name, origin="automated_ui_test")
        record = self.save(decision="accept")
        self.assertEqual(record["decision"], "accept")
        self.assertFalse(user_accepted(record))
        self.assertEqual(record["origin"], "automated_ui_test")

    def test_invalid_measurements_and_near_threshold_remain_unconfirmed(self):
        for point in ([float("nan"), 1], [-1, 10], [300, 100], [1, 2, 3]):
            with self.assertRaises(ValueError):
                measure_contact(point, [100, 100], self.geometry["matrix"], [300, 300])
        self.assertEqual(measure_contact([105, 100], [100, 100], self.geometry["matrix"], [300, 300])["status"], "near_threshold")


if __name__ == "__main__":
    unittest.main()
