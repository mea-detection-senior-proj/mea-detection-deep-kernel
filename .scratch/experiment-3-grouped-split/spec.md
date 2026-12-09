# Experiment 3 Grouped Data Split and Benign Holdout

Status: ready-for-agent

## Problem Statement

The current Experiment 3 workflow allocates query groups across Train, Validation, Reference, Calibration, and Test. Its Deep Kernel checkpoint comes from the best Validation objective, and the initial median bandwidth comes from the Reference partition. The revised three-method benchmark needs a simpler split that keeps related queries together, reserves benign traffic outside fitting, and calibrates alerts from the exact MMD score used for evaluation. It must still show which window sizes meet the empirical detection and false-positive targets.

## Solution

For each dataset and seed, split existing query groups 50/50 between Train and Test. From Train, reserve whole groups that supply at least 3,500 distinct benign queries to a shared holdout for Reference and Calibration. Use the remaining Train groups for fitting and bandwidth selection. Fit one Deep Kernel per dataset and seed using the declared training schedule, freeze the final checkpoint, and compare it with fixed RBF and Multi-RBF on shared draws. Calibrate each method on benign holdout windows before evaluating it on Test.

## User Stories

1. As a researcher, I want the split to use existing query groups so that related queries stay on the same side of Train/Test.
2. As a researcher, I want the 50/50 split to count groups so that I can interpret differences in the resulting query counts.
3. As a researcher, I want to retain duplicate and cross-label ambiguity handling so that the revised split uses the established data cleaning policy.
4. As a researcher, I want repeatable group assignments per dataset and seed so that I can reproduce the split from the same inputs.
5. As a maintainer, I want split evidence to show group and per-label query counts so that I can audit the allocation and available data.
6. As a researcher, I want one benign holdout on the Train side so that Reference and Calibration can use the same pool and leave Test reserved for evaluation.
7. As a researcher, I want the holdout to reserve whole groups so that related queries, including attacks in selected groups, stay outside fitting.
8. As a researcher, I want at least 3,500 distinct benign holdout queries so that a 1,500-query Calibration window still leaves multiple possible Reference draws.
9. As a researcher, I want each Calibration window and its Reference draw to use disjoint queries so that their MMD score reflects a comparison between distinct samples.
10. As a researcher, I want distinct queries within each window and Reference draw so that repeated records do not manufacture capacity.
11. As a researcher, I want the same benign fit data to supply the initial median bandwidth so that all three methods start from the same permitted source.
12. As a researcher, I want RBF and Multi-RBF to retain their kernel and MMD calculations so that I can interpret the change as an adapted evaluation protocol.
13. As a researcher, I want pure-attack training with 100 benign and 100 known attack queries per batch so that the revised split preserves the existing learning objective.
14. As a researcher, I want the final Deep Kernel checkpoint after 30 epochs of 16 optimizer steps so that checkpoint selection follows a schedule fixed before calibration and testing.
15. As a researcher, I want one saved frozen Deep Kernel per dataset and seed so that I can replay it across all supported window sizes and attacker fractions.
16. As a researcher, I want all three methods to share incoming windows and their Reference draws so that differences in results are not driven by sampling different traffic.
17. As a researcher, I want to average 20 MMD comparisons for both Calibration and Test so that the threshold applies to the same score statistic used for alerts.
18. As a researcher, I want a benign 95th-percentile threshold for each method, dataset, seed, and window size so that thresholds are determined before Test decisions and do not depend on the attacker fraction.
19. As a researcher, I want benign-only Test windows alongside mixed and pure-attack conditions so that I can measure FPR separately from TPR.
20. As a researcher, I want isolated unsupported conditions reported with reasons so that supported conditions remain usable and missing evidence is distinguishable from zero detections.
21. As a maintainer, I want preflight to identify shortages before encoding or fitting so that I can distinguish missing holdout or training data from isolated Test limitations.
22. As a researcher, I want the smallest supported evaluated window that meets TPR ≥ 90% and FPR ≤ 5% for each attacker fraction so that I can compare query efficiency using measured performance.
23. As a researcher, I want per-window scores, fitted parameters, calibration thresholds, and protocol identities so that I can reproduce the reported decisions.
24. As a maintainer, I want compatible methods to reuse a prepared protocol and incompatible evidence to be rejected so that combined reports compare the same conditions.
25. As a maintainer, I want new output destinations and protocol locks so that historical configurations, checkpoints, and results remain attributable to their original protocols.

## Implementation Decisions

### Scope and experiment settings

- Implement the revised protocol for `rbf`, `multi_rbf`, and `deep_kernel` through the existing run, prepare, dry-run, and reporting operations. Support running all three together and reusing a compatible prepared protocol for method subsets. Update the intended Experiment 3 configurations and usage guidance. Preserve normal callers outside this benchmark and keep one experiment workflow.
- Use the primary grid. Fit `model_leeching`, `Meaeq_SST-2`, and `ME_BERT_sst2_wiki` independently for seeds 1, 20, and 42. Evaluate window sizes 100, 200, 500, and 1,500 at attacker fractions 1%, 5%, 10%, 25%, and 100%, with benign-only windows for FPR. Use the existing frozen sentence encoder and embedding settings.

### Splitting, holdout, and capacity

- Reuse the existing transitive grouping rules for IDs, normalized query text, and source context where the dataset policy recognizes it. Preserve cross-label text ambiguity handling and within-label deduplication. Shuffle groups reproducibly for each dataset and seed, then divide by group count. If the group count is odd, assign the extra group to Test.
- Within Train, use a reproducible selection order for groups that contain eligible benign queries. Reserve whole groups until the deduplicated benign count reaches at least 3,500. Keep all rows in selected groups out of the fit inputs, including attack rows in mixed-label groups. Only the benign rows enter the shared holdout used for scoring. Record actual group and per-label query counts after allocation. Group granularity can raise the actual holdout count above the minimum.
- For each Calibration score, draw a benign window of size `n` from the holdout. Draw each Reference of size `n` from the remaining holdout queries for that Calibration window. Test windows come from Test and their References come from the full benign holdout. Draw without replacement within every window or individual Reference. Queries may recur across separate windows or Reference draws. Use distinct seeded random streams for training, Calibration, and Test, and share the resulting evaluation draws across all methods.
- Have preflight, preparation, and reporting use the same capacity decisions. Check for the minimum holdout, two disjoint samples of size `n` for Calibration, and 100 distinct benign plus 100 distinct known attack fit queries when Deep Kernel is requested. Report shortages with dataset, seed, and counts. A missing essential fit or holdout pool is an actionable failure for the affected fit or protocol. For an unsupported evaluation condition, record the reason and continue with supported conditions. A window size needs a supported benign-only Test condition for evaluation against the FPR requirement.

### Fitting and scoring

- Compute the median bandwidth from benign fit embeddings with the existing heuristic and sampling settings. Use it for fixed RBF, for the equal-weight Multi-RBF scales 0.5, 1, 2, and 4, and to initialize the original-embedding bandwidth of the Deep Kernel. Continue to initialize the learned-feature bandwidth from mapped benign fit embeddings. Preserve the existing kernel formulas and equal-size MMD scoring calculations.
- Train Deep Kernel with the existing variance-normalized MMD objective and optimizer settings on pure known-attack pairs. Run the declared 30 epochs of 16 optimizer steps, for 480 updates in the benchmark. Use the final state, freeze it before Calibration, and reuse it across the evaluation grid. The revised training path has no Validation partition, Validation-based checkpoint selection, or early stopping based on evaluation outcomes. Record the checkpoint rule, actual step count, fitted parameters, and training history. Surface numerical failure through the existing failed-run behavior.
- For each supported window size, retain 20 Reference draws per score, 500 benign Calibration windows and 200 Test windows per supported condition. Use the same mean-reference unbiased squared MMD statistic in Calibration and Test. Set the threshold to the empirical 95th percentile of Calibration scores using the existing `higher` quantile rule. Alert only when a Test score exceeds that threshold. Apply the frozen threshold to every attacker fraction at the corresponding method, dataset, seed, and window size.

### Evidence and reporting

- Record the split policy, holdout membership and usable Reference indices, query and group counts, source and embedding identities, capacity and reasons, draw identities, and bandwidth provenance in the protocol evidence. Persist the method and protocol identities with fitted state, calibration scores, thresholds, Test scores and decisions. Reuse existing artifact and report interfaces with the additions needed for the revised roles.
- Use a fresh protocol identity and new output destinations for the revised split. Reject incompatible lock or checkpoint reuse and incompatible combined reports. Keep the historical artifacts available to the existing reporting path when their recorded identities agree.
- Report each seed, measured benign FPR, attack TPR, and actual attacker counts and fractions. For each dataset, method, seed, and attacker fraction, identify the smallest supported evaluated window size with TPR ≥ 90% and FPR ≤ 5%. Report `not reached` when supported sizes exist and none qualifies, and `unavailable` when none can be evaluated. Preserve existing per-seed and descriptive summaries. Label the percentile as the calibration target and use measured Test FPR for the endpoint.

## Testing Decisions

- Use the existing public experiment workflow as the primary test seam. Exercise preflight, protocol preparation, configured runs, checkpoint reload, and report generation with deterministic fixture embeddings. Assert saved outcomes and actionable errors. Keep actual splitting, sampling, training, calibration, and scoring in the test path. Reuse the CLI and migration acceptance fixtures and their encoder substitution. Small test windows and a shorter fixture training schedule may keep tests fast. Verify the real grid, holdout minimum, and 480-update schedule in the resolved benchmark configs and acceptance checks.
- Use existing grouping, capacity, and sampling tests for focused regressions. Verify deterministic group-level Train/Test assignment, deduplicated holdout capacity, and that a reserved mixed-label group contributes no queries to fitting. Inspect persisted draws to verify per-pair Calibration/Reference disjointness, correct pool membership, exact sample counts, and draw reuse across methods. Cover an isolated Test shortage and a fundamental training or holdout shortage.
- Use existing numerical and workflow tests to verify the bandwidth from the fit pool, final checkpoint metadata and replay, mean-reference MMD, and threshold semantics. In a deterministic fixture, changing only Test embeddings while keeping the split fixed must leave the fitted state and threshold unchanged. Changing only holdout embeddings in the same split must leave the fitted state and initial bandwidth unchanged. Use numeric tolerances appropriate to the existing tests.
- Use the existing reporting tests to distinguish unsupported conditions, measured zero TPR, and a supported condition that misses the endpoint. Check inclusive TPR/FPR boundaries, common method coverage, fresh lock identity, incompatible lock rejection, and historical report reconstruction. Run the active test suite and dry-run the primary configurations for all three datasets. A run that meets the acceptance criteria can report low detection rates or excessive measured FPR.

## Out of Scope

- Unequal-size scoring and its associated training objective, Witness Score, mixed-attack training, and unseen-family transfer.
- Learned Bandwidth RBF, MLP Classifier, and their checkpoint-selection policies for this protocol.
- New kernel formulas, encoder fine-tuning, hyperparameter searches, and full performance sweeps as implementation acceptance requirements.
- Retuning thresholds or selecting methods and seeds using Test outcomes. The evaluation estimates measured performance on the selected datasets and seeds.

## Further Notes

- The accepted three-method changes are recorded in [ADR 0004](../../docs/adr/0004-grouped-train-test-and-benign-holdout.md). The [broader Phase 1 specification](../deep-kernel-phase1/spec.md) provides the existing experimental settings and evaluation semantics where ADR 0004 leaves them in place.
- These datasets have been used in development. A new split and repeated window draws provide reproducible evidence for this protocol on the available queries. Independent confirmation requires new evaluation data.
