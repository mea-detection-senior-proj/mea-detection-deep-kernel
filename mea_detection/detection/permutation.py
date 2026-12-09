"""Equal-size MMD permutation testing for a fixed pooled Gram matrix."""
import math

import numpy as np
import torch


def _mmd_scores(gram, signs, off_diagonal_total, diagonal_total):
    # With balanced +/-1 labels, z'Kz gives within-group sums minus cross-group sums.
    # Removing the diagonal reproduces the current unbiased MMD with all cross pairs.
    n = gram.shape[0] // 2
    signed_sum = ((signs @ gram) * signs).sum(dim=-1) - diagonal_total
    return (off_diagonal_total + (2 * n - 1) * signed_sum) / (2 * n * n * (n - 1))


@torch.no_grad()
def permutation_mmd(gram, *, rng=None, count=0):
    """Return observed MMD and the number of random statistics at least as large."""
    if gram.ndim != 2 or gram.shape[0] != gram.shape[1] or gram.shape[0] < 4 or gram.shape[0] % 2:
        raise ValueError("Expected a Gram matrix for two equal groups of at least two samples")
    if count < 0 or (count and rng is None):
        raise ValueError("Random permutations require a generator and a nonnegative count")
    size = gram.shape[0]
    labels = np.ones(size, dtype=np.int8)
    labels[size // 2:] = -1
    diagonal_total = gram.diagonal().sum()
    off_diagonal_total = gram.sum() - diagonal_total
    signs = torch.as_tensor(labels, dtype=gram.dtype, device=gram.device).unsqueeze(0)
    observed = float(_mmd_scores(gram, signs, off_diagonal_total, diagonal_total)[0])
    if not math.isfinite(observed):
        raise ValueError("Non-finite observed MMD score")

    exceedances = 0
    if count:
        # Treat roundoff from different accumulation orders as a tie.
        cutoff = observed - 16 * torch.finfo(gram.dtype).eps * gram.abs().amax()
        hits = torch.zeros((), dtype=torch.int64, device=gram.device)
        for offset in range(0, count, 128):
            batch = np.broadcast_to(labels, (min(128, count - offset), size))
            shuffled = rng.permuted(batch, axis=1)
            signs = torch.as_tensor(shuffled, dtype=gram.dtype, device=gram.device)
            values = _mmd_scores(gram, signs, off_diagonal_total, diagonal_total)
            hits += (values >= cutoff).sum()
        exceedances = int(hits)
    return observed, exceedances
