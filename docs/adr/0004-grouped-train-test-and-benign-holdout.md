---
status: accepted
---

# Grouped Train/Test and a shared benign holdout pool for Experiment 3

For the three-method Experiment 3 benchmark (`rbf`, `multi_rbf`, and `deep_kernel`), replace the previous split with a per-dataset, per-seed 50/50 split by the existing query groups and keep Test for final evaluation. Reserve a single benign holdout pool on the Train side for reference and calibration draws, so the Deep Kernel has separate fitting and calibration data without dedicating a partition to each role.

For Deep Kernel, use the final checkpoint from the declared 30 epochs of 16 steps each, replacing validation-based epoch selection for this experiment as described in [ADR 0001](0001-query-efficiency-and-unseen-attack-evaluation.md). Use the existing MMD window score with 20 reference draws and its 95th-percentile benign calibration rule. Draw each benign calibration window and each of its reference windows without overlapping queries within the pair. Share draws across methods and freeze the threshold for each method, seed, and window size before using Test. Evaluate measured FPR on held-out benign windows and apply the existing query-efficiency endpoint. Keep witness scoring as a follow-up experiment.

Estimate the median bandwidth from benign Train queries eligible for fitting, using the existing median calculation. Use it for fixed RBF and Multi-RBF and to initialize the Deep Kernel. The benign holdout supplies the subsequent reference and calibration draws.

For the initial equal-size protocol, reserve whole Train-side query groups until the shared holdout contains at least 3,500 benign queries per dataset and seed. Exclude every query in the selected groups from fitting, including attack queries in mixed-label groups. Use only their benign queries for reference and calibration draws. At the largest window size of 1,500, this leaves at least 2,000 eligible reference queries after drawing the calibration window, allowing the 20 reference draws to vary in membership.

The planned follow-up is to evaluate unequal reference and incoming window sizes using the estimator in Equation (1) of [Wei, Jalali, and Sutherland (2026)](https://openreview.net/forum?id=KjXW75GHHF). Keep the holdout boundary from fitting. Decide the reference sizes, holdout capacity, and training objective for that variant before running it. If retaining percentile calibration, use the same reference size, target window size, and scoring procedure in calibration and evaluation, and estimate a new threshold for each configuration.

Learned Bandwidth RBF and the MLP Classifier remain part of the broader comparison in ADR 0001. Resolve their checkpoint-selection rules before adding them to this benchmark.

A revised split or scoring protocol requires a fresh protocol lock, with the existing results retained under their original protocols.
