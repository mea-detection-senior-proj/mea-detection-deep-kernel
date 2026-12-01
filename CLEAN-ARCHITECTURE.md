# Clean Architecture guide

This guide explains where the active code lives, what each part owns, and where
to make changes. The package is `mea_detection/`, directly under the repository
root. The current workflow supports fixed RBF MMD, fixed Multi-RBF MMD and
pure-trained deep-kernel MMD.

The architecture separates scientific calculations, experiment coordination and
external operations such as reading data, loading an encoder and saving files.
Folders follow research responsibilities. Numerical code uses Torch and NumPy
directly; small functions and callables provide the boundaries needed for testing.

## 1. Repository map

```text
mea_detection/       Active Python implementation
  cli/              User commands and dependency composition
  data/             Query loading, identity, grouping, splits, windows and audit
  embeddings/       Frozen sentence encoder and embedding cache
  detection/        Detector fitting and scoring; separate checkpoint I/O
    kernels/        Shared fixed-kernel and deep-kernel calculations
  evaluation/       Calibration, decisions, rates and empirical endpoints
  experiments/      Workflow, shared protocol and experiment persistence
  reporting/        Saved-evidence validation, plots and report rendering
configs/            Experiment JSON settings
data/               Research input files
artifacts/          Local models, caches and generated run outputs
old-detectors/      Archived implementations and historical evidence
tests/              Active numerical, integration and architecture checks
docs/               Usage guides, architecture decisions and migration record
```

Root `data/` contains research inputs; `mea_detection/data/` contains Python code
that processes those inputs. Similarly, `artifacts/models/` stores encoder files,
while `mea_detection/detection/` implements the traffic detectors.

## 2. What each active part does

Paths in this table are relative to `mea_detection/`.

| Part | Responsibility | Main files |
| --- | --- | --- |
| `cli/` | Accept commands and flags, resolve configuration, and invoke reusable operations. | `main.py` dispatches `run`, `audit`, `prepare` and `report`; `run.py` parses experiment options. |
| `data/` | Define query identity, keep related queries together, separate purposes, and construct detection windows. Concrete readers and audit writers live alongside the in-memory rules. | `datasets.py`: normalization, grouping and splits. `io.py`: JSONL readers and dataset discovery. `windows.py`: sampling and attacker counts. `capacity.py`: feasibility checks. `audit.py`: in-memory checks. `readiness.py`: audit file I/O. |
| `embeddings/` | Convert query text into frozen sentence embeddings and reuse compatible cached arrays. | `encoder.py` identifies encoder contents, generates normalized embeddings and manages content-addressed cache files. |
| `detection/` | Fit and freeze detectors from permitted embeddings, then score incoming windows against explicit reference draws. | `mmd.py`: fixed-kernel detector. `training.py`: pure-pair fitting and validation-based selection. `settings.py`: training settings. `checkpoints.py`: save and reload selected state. |
| `detection/kernels/` | Hold shared numerical calculations used by the current MMD detectors. | `fixed.py`: distances, median bandwidth, RBF kernels, unbiased MMD and reference-averaged scores. `deep.py`: learned feature map, deep kernel and its scoring model. |
| `evaluation/` | Turn scores into calibrated decisions and descriptive comparison metrics. | `windows.py`: benign calibration, strict threshold decisions and per-window evaluation. `comparison.py`: dataset-separated rates, paired differences and minimum effective window sizes. |
| `experiments/` | Coordinate the experiment lifecycle and shared evidence used across methods. | `workflow.py`: preflight and end-to-end execution. `protocol.py`: partition/draw and compatibility policy. `protocol_io.py`: draw persistence and lock verification. `locked.py`: protocol preparation and locked evaluation. `artifacts.py`: JSON/CSV writers. |
| `reporting/` | Validate completed saved evidence and turn it into tables, plots and an English report. | `comparison.py`: integrity/coverage checks and report generation. `render.py`: plots and report text. |

The encoder and the deep-kernel detector are separate models. The encoder stays
frozen and produces shared embeddings. Deep-kernel training learns a comparison
function over those embeddings. The fixed RBF methods use the same embeddings
without learning their kernel from attack examples.

### Package-level helpers

| File | Purpose |
| --- | --- |
| `__main__.py` | Enables `python -m mea_detection`. |
| `configuration.py` | Loads JSON, merges defaults/overrides and validates accepted settings. It is reusable outside the CLI. |
| `paths.py` | Anchors project-relative resource paths to the repository root. |
| `runtime.py` | Configures deterministic Torch execution separately from numerical calculations. |
| `identity.py` | Records the Git commit and hashes active-package Python sources for compatibility checks. Archived implementations are excluded. |

## 3. How a run moves through the system

The following is execution flow, rather than a diagram of Python imports:

```text
Command + JSON settings
          |
          v
CLI -> workflow.preflight
          |
          v
Prepare or verify shared protocol
  data rules + readers -> frozen embeddings -> saved pools and window draws
          |
          v
Fit/select/freeze detectors -> calibrate on benign windows -> evaluate test windows
          |
          v
Save scores, selected checkpoints and run metadata
          |
          v
Validate saved evidence -> generate tables, plots and report
```

1. **Preflight:** validate settings, a new output destination and data capacity.
   When reusing a protocol, verify its compatibility and file integrity. Dry-run
   stops here without encoder loading, GPU allocation or run-artifact creation.
2. **Protocol preparation:** load queries, group related rows, partition by
   purpose, obtain embeddings, select benign reference bandwidths and save shared
   calibration/test draws. A supplied compatible protocol reuses its saved snapshot.
3. **Fitting:** instantiate fixed baselines and, when selected, train the deep
   kernel on benign-versus-pure-attack pairs. Select its checkpoint using validation
   objective and freeze the selected parameters.
4. **Calibration and testing:** derive each method's threshold from benign
   calibration windows. Score shared held-out windows with explicit reference
   draws. The alert rule is strictly `score > threshold`.
5. **Reporting:** reconstruct and validate saved evidence, then produce rates,
   empirical endpoints, plots and the report. Record completion or failure states.

The end-to-end lifecycle is implemented by `experiments/workflow.py`. Focused
commands reuse its underlying operations: `prepare` creates a shared protocol,
`audit` writes data-readiness evidence, and `report` consumes saved results.

## 4. Boundaries that matter

- **Data rules own partitions and windows.** Detectors receive prepared embeddings
  and reference indices; they do not reload datasets or choose experiment splits.
- **Numerical modules own calculations.** Filesystem access, encoder integration,
  device setup and checkpoint serialization stay in separate modules. Torch and
  NumPy are allowed wherever the calculations require them.
- **Detection owns fitting and scoring.** Alert thresholds belong to evaluation;
  report output belongs to reporting. Kernel calculations are shared inside
  detection without requiring every future detector to use a kernel.
- **Experiment coordination owns the sequence.** It calls the owning modules and
  concrete adapters. The `encode` callable accepted by the workflow lets tests
  substitute deterministic embeddings while retaining the real downstream stages.
- **Reporting consumes saved evidence.** It may use protocol readers to verify
  locked draws. It does not call the training workflow or choose a new threshold;
  recomputing a saved threshold is an integrity check.
- **CLI is the entry boundary.** Other modules do not import command handlers.
  Data modules do not depend on detectors or experiment coordination. Embedding
  integration does not choose detector methods or outcomes.

Separation also happens within a responsibility: for example, `data/datasets.py`
contains in-memory rules while `data/io.py` reads files; `detection/training.py`
fits a model while `detection/checkpoints.py` serializes it. The package does not
require every file in a responsibility to be free of I/O.

## 5. Data and artifacts

The partitions have distinct purposes:

| Partition | Used for |
| --- | --- |
| `train` | Learning the deep-kernel parameters from permitted training examples. |
| `validation` | Selecting the learned checkpoint before calibration and testing. |
| `reference` | Defining benign reference traffic and fixed-baseline bandwidths. |
| `calibration` | Setting method-specific alert thresholds from benign windows. |
| `test` | Measuring held-out detection and false-positive rates after selection and calibration. |

Held-out test observations and the true incoming attacker fraction must not select
the fitted detector or its checkpoint. Calibration target FPR is distinct from
measured FPR on test windows. An empirical minimum effective window size requires
measured TPR of at least 90% and measured FPR of at most 5%, among tested sizes.

| Location | Contents and lifecycle |
| --- | --- |
| Root `data/` | Input queries. Keep these available for new runs. |
| `artifacts/models/` | Local frozen encoder resources referenced by active configs. |
| `artifacts/cache/` | Reusable embeddings; deleting them requires regeneration. |
| `<run>/protocol/` | Saved embedding snapshot, pools, split manifests, shared draws and lock identity when prepared inside a run. An externally prepared protocol can live elsewhere. |
| `<run>/results/` | Per-window scores, calibration evidence, training records and selected checkpoints. |
| `<run>/report/` | Derived tables, plots and `REPORT.md`. |
| `<run>/run.json` | End-to-end running, complete or failed state. |

`<run>` is the configured output directory. Each new run needs a new destination.
Source relocation or changes can invalidate reuse: protocol execution and checkpoint
reload check compatibility rather than rewriting historical identities. A saved
run and lock that agree can be reported without training, while incompatible source
identities are rejected when combining runs.

## 6. Archive and tests

`old-detectors/` preserves legacy implementations and evidence. Active runtime
and configs do not depend on it. Its [index](old-detectors/INDEX.md) explains the
original locations, roles and execution limitations.

The active numerical test in `tests/test_mmd_pipeline.py` explicitly loads the
preserved original MMD source by file path to compare numerical results. Archive
integrity tests read files to check hashes. These are deliberate test exceptions;
archived test suites are excluded from normal discovery.

`tests/test_architecture.py` checks forbidden imports, dependency cycles and archive
source integrity. Other active tests cover numerical equations, grouping/sampling,
workflow behavior, protocol tampering, checkpoint replay and saved reports.
`tests/test_migration_acceptance.py` compares the migrated workflow with scientific
fixture records captured before relocation and checks held-out independence.

Run active tests with:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## 7. Where to make a change

| Desired change | Start here |
| --- | --- |
| Read a new input format | `mea_detection/data/io.py` |
| Change grouping, duplicate or partition policy | `mea_detection/data/datasets.py`; review scientific decisions first. |
| Change window sampling or capacity rules | `mea_detection/data/windows.py` and `capacity.py` |
| Change encoder integration or embedding caching | `mea_detection/embeddings/encoder.py` |
| Change kernel math | `mea_detection/detection/kernels/`; retain independent numerical checks. |
| Change training objective or checkpoint selection | `mea_detection/detection/training.py` |
| Change checkpoint persistence | `mea_detection/detection/checkpoints.py` |
| Change calibration or empirical endpoint rules | `mea_detection/evaluation/`; review scientific decisions first. |
| Change execution order or shared-protocol behavior | `mea_detection/experiments/` |
| Change report appearance | `mea_detection/reporting/render.py` |
| Add a command option | `mea_detection/cli/`, with validation in `configuration.py` as needed. |

For working commands, use [RUN_EXPERIMENTS.md](docs/RUN_EXPERIMENTS.md).
For the accepted boundaries, see [ADR 0003](docs/adr/0003-restructure-active-code-and-archive-legacy-detectors.md).
Scientific constraints are recorded in [ADR 0001](docs/adr/0001-query-efficiency-and-unseen-attack-evaluation.md)
and [ADR 0002](docs/adr/0002-preserve-upstream-fixed-kernel-baselines.md).
The [migration record](docs/CLEAN_ARCHITECTURE_MIGRATION.md) documents provenance,
validation and known numerical limits. Learned-bandwidth RBF and the MLP classifier
remain subsequent work; the architecture migration does not complete the full
five-method benchmark.
