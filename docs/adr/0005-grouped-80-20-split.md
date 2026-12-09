---
status: accepted
---

# Grouped 80/20 Train/Test split for Experiment 3

Replace the 50/50 group allocation in ADR 0004 with an 80/20 allocation for
new Experiment 3 runs. For each dataset and seed, shuffle the same query groups,
allocate floor(0.8 * group count) to the Train side, and allocate the remainder
to Test. Row counts can differ from 80/20 because group sizes differ. Reserve at
least 3,500 distinct benign queries in whole Train-side groups as the shared
reference/calibration holdout as specified in ADR 0004. All other rules remain.

This is an exploratory protocol change, not a guarantee of FPR control. A smaller
Test pool can make conditions unavailable and repeated windows are dependent.
Use a fresh `locked-grouped-holdout-80-20-v2` lock and a new output directory.
Historical `locked-grouped-holdout-v1` artifacts retain their original 50/50
identity and remain reportable, but cannot be executed as the new protocol.
