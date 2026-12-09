"""Check pooled MMD scores, random permutation ties, and the null rejection rate."""
from itertools import combinations
import unittest

import numpy as np
import torch

from mea_detection.detection.kernels.fixed import mmd2_unbiased, rbf_kernel
from mea_detection.detection.permutation import permutation_mmd
from mea_detection.evaluation.windows import permutation_p_value


class PermutationTests(unittest.TestCase):
    def test_exceedances_match_enumerated_equal_size_assignments(self):
        points = torch.tensor([[0.], [.2], [1.], [1.3], [4.], [5.]], dtype=torch.float64)
        bandwidths = (.8, 1.3)
        gram = rbf_kernel(points, points, bandwidths)
        assignments = list(combinations(range(len(points)), 3))
        direct = []
        signs = np.full((len(assignments), len(points)), -1, dtype=np.int8)
        for i, left in enumerate(assignments):
            right = sorted(set(range(len(points))) - set(left))
            signs[i, list(left)] = 1
            direct.append(float(mmd2_unbiased(points[list(left)], points[right], bandwidths)))

        class ExhaustiveAssignments:
            def permuted(self, batch, axis):
                return signs

        observed, exceedances = permutation_mmd(gram, rng=ExhaustiveAssignments(), count=len(assignments))
        self.assertAlmostEqual(observed, direct[0], places=14)
        self.assertEqual(exceedances, sum(value >= direct[0] - 1e-14 for value in direct))

    def test_seeded_randomization_and_constant_gram_ties(self):
        points = torch.arange(20, dtype=torch.float64).reshape(-1, 1)
        gram = rbf_kernel(points, points, (8.,))
        first = permutation_mmd(gram, rng=np.random.default_rng(42), count=199)
        self.assertEqual(first, permutation_mmd(gram, rng=np.random.default_rng(42), count=199))
        observed, exceedances = permutation_mmd(torch.ones_like(gram), rng=np.random.default_rng(42), count=199)
        self.assertEqual(observed, 0.)
        self.assertEqual(permutation_p_value(exceedances, 199), 1.)
        self.assertEqual(permutation_p_value(9, 199), .05)
        self.assertEqual(permutation_p_value(0, 199), .005)

    def test_rejection_rate_on_independent_samples_from_the_same_distribution(self):
        rng = np.random.default_rng(2020)
        alerts = 0
        for _ in range(400):
            points = torch.as_tensor(rng.standard_normal((20, 2)))
            gram = rbf_kernel(points, points, (1.,))
            _, exceedances = permutation_mmd(gram, rng=rng, count=199)
            alerts += permutation_p_value(exceedances, 199) <= .05
        self.assertTrue(8 <= alerts <= 35, f"Observed {alerts}/400 rejections under the null")
