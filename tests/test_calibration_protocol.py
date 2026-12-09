import unittest

import numpy as np

from mea_detection.data.datasets import GROUPED_SPLIT
from mea_detection.experiments.protocol import evaluation_draws, partition_plans, protocol_name


class CalibrationProtocolTests(unittest.TestCase):
    def test_paired_arms_keep_fit_and_test_targets_and_fix_reference_bank(self):
        benign = [{"id": f"b{i}", "query": f"benign {i}"} for i in range(5000)]
        attack = [{"id": f"a{i}", "query": f"attack {i}"} for i in range(500)]
        offsets = {row["id"]: index for index, row in enumerate(benign + attack)}
        config = {
            "split_policy": GROUPED_SPLIT,
            "grouped_train_fraction": .8,
            "seeds": [42],
            "window_sizes": [30],
            "attacker_ratios": [.05, .1],
            "methods": ["rbf"],
            "reference_repeats": 3,
            "calibration_windows": 4,
            "test_windows": 3,
        }
        pools_by_policy = {}
        draws_by_policy = {}
        names = set()
        for policy in ("shared", "separate-resampled", "separate-fixed"):
            config["calibration_policy"] = policy
            [(seed, parts, audit, _)] = partition_plans(
                config, {"name": "fixture", "grouping_policy": "id-text-only"}, benign, attack
            )
            pools = {name: {label: [offsets[row["id"]] for row in rows] for label, rows in labels.items()}
                     for name, labels in parts.items()}
            pools_by_policy[policy] = pools
            draws_by_policy[policy] = evaluation_draws(config, pools, seed, 30, audit["sizes"])
            names.add(protocol_name(config))
        self.assertEqual(len(names), 3)
        control = pools_by_policy["shared"]
        separate = pools_by_policy["separate-resampled"]
        self.assertEqual(separate, pools_by_policy["separate-fixed"])
        for label in ("benign", "attack"):
            self.assertEqual(control["train"][label], separate["train"][label])
            self.assertEqual(control["test"][label], separate["test"][label])
            reference, calibration = (set(separate[p][label]) for p in ("reference", "calibration"))
            self.assertFalse(reference & calibration)
            self.assertEqual(reference | calibration, set(control["holdout"][label]))
        cal_a, test_a = draws_by_policy["shared"]
        cal_b, test_b = draws_by_policy["separate-resampled"]
        cal_c, test_c = draws_by_policy["separate-fixed"]
        for a, b, c in zip(test_a, test_b, test_c, strict=True):
            np.testing.assert_array_equal(a.indices, b.indices)
            np.testing.assert_array_equal(b.indices, c.indices)
            self.assertEqual((a.split, a.attacker_count), (c.split, c.attacker_count))
        for a in cal_a:
            self.assertTrue(set(a.indices).isdisjoint(a.references.ravel()))
        for b, c in zip(cal_b, cal_c, strict=True):
            np.testing.assert_array_equal(b.indices, c.indices)
            self.assertTrue(set(c.indices).isdisjoint(c.references.ravel()))
        self.assertFalse(np.array_equal(test_b[0].references, test_b[1].references))
        for window in cal_c + test_c:
            np.testing.assert_array_equal(window.references, cal_c[0].references)
