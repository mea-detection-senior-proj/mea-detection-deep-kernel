"""Evaluate every method on identical windows and reference draws."""
import time

import numpy as np
import torch

from mea_detection.detection.permutation import permutation_mmd


def calibration_threshold(scores, target_fpr):
    """Higher empirical quantile; held-out decisions remain strictly greater."""
    return float(np.quantile(scores, 1 - target_fpr, method="higher"))


def permutation_p_value(exceedances, count):
    return (1 + exceedances) / (1 + count)


@torch.no_grad()
def _first_reference_gram(detector, embeddings, window):
    if len(window.references[0]) != len(window.indices):
        raise ValueError("Permutation pilot requires equal reference and incoming window sizes")
    indices = np.concatenate((window.references[0], window.indices))
    pooled = embeddings[torch.as_tensor(indices, device=embeddings.device)]
    return detector.kernel(pooled, pooled)


def evaluate(methods, embeddings, calibration, test, target_fpr, *, permutation_count=0, seed=0, permutation_seed=0):
    calibration_rows, rows, thresholds = [], [], {}
    for name, detector in methods.items():
        def score(window):
            indices = torch.as_tensor(window.indices, device=embeddings.device)
            refs = torch.as_tensor(window.references, device=embeddings.device)
            return detector.score(embeddings, embeddings[indices], refs)

        null = np.asarray([score(window) for window in calibration])
        threshold = calibration_threshold(null, target_fpr)
        thresholds[name] = threshold
        method_calibration = [{"method": name, "window_id": i, "score": float(value), "threshold": threshold}
                              for i, value in enumerate(null)]
        if permutation_count:
            single_null = [permutation_mmd(_first_reference_gram(detector, embeddings, window))[0]
                           for window in calibration]
            single_threshold = calibration_threshold(single_null, target_fpr)
            for row, value in zip(method_calibration, single_null, strict=True):
                row.update(single_score=value, single_threshold=single_threshold)
        calibration_rows.extend(method_calibration)
        for i, window in enumerate(test):
            started = time.perf_counter() if permutation_count else None
            value = score(window)
            row = {"method": name, "split": window.split, "window_id": i,
                   "window_size": len(window.indices), "requested_ratio": window.requested_ratio,
                   "attacker_count": window.attacker_count,
                   "actual_ratio": window.attacker_count / len(window.indices),
                   "score": value, "threshold": threshold,
                   "p_value": float((1 + np.sum(null >= value)) / (len(null) + 1)),
                   "suspicious": int(value > threshold)}
            if permutation_count:
                reference_seconds = time.perf_counter() - started
                started = time.perf_counter()
                gram = _first_reference_gram(detector, embeddings, window)
                single_score, _ = permutation_mmd(gram)
                single_seconds = time.perf_counter() - started
                rng = np.random.default_rng(np.random.SeedSequence([permutation_seed, seed, len(window.indices), i]))
                _, exceedances = permutation_mmd(gram, rng=rng, count=permutation_count)
                p_value = permutation_p_value(exceedances, permutation_count)
                row.update(single_score=single_score, single_threshold=single_threshold,
                           single_suspicious=int(single_score > single_threshold),
                           permutation_count=permutation_count, permutation_exceedances=exceedances,
                           permutation_p_value=p_value, permutation_suspicious=int(p_value <= target_fpr),
                           reference_seconds=reference_seconds, single_seconds=single_seconds,
                           permutation_seconds=time.perf_counter() - started)
            rows.append(row)
    summary = []
    for method in methods:
        for split in dict.fromkeys(row["split"] for row in rows):
            selected = [r for r in rows if r["method"] == method and r["split"] == split]
            summary.append({"method": method, "split": split, "windows": len(selected),
                            "alerts": sum(r["suspicious"] for r in selected),
                            "detection_rate": float(np.mean([r["suspicious"] for r in selected]))})
    return rows, calibration_rows, summary, thresholds
