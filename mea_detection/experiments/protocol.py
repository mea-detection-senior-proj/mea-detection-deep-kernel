"""Protocol compatibility policy independent of file handling."""

import numpy as np

from mea_detection.data.datasets import GROUPED_SPLIT, LEGACY_SPLIT, split_rows
from mea_detection.data.capacity import evaluation_capacity, require_evaluation_capacity, require_training_capacity
from mea_detection.data.windows import make_windows

GROUPED_PROTOCOL = "locked-grouped-holdout-v1"
EVALUATION_SETTINGS = ("dtype", "seeds", "window_sizes", "attacker_ratios", "reference_repeats",
                       "calibration_windows", "test_windows", "target_fpr", "bandwidth_sample_size")
LOCK_KEYS = ("data_root", "embedding_model", "embedding_revision", "query_prefix", *EVALUATION_SETTINGS)


def protocol_name(config):
    return GROUPED_PROTOCOL if config.get("split_policy") == GROUPED_SPLIT else "locked-fixed-window-v1"


def protocol_settings(config):
    selector = {"dataset": config["dataset"]} if config.get("dataset") else {"dataset_config": config["dataset_config"]}
    if config.get("split_policy") == GROUPED_SPLIT:
        selector["split_policy"] = GROUPED_SPLIT
    return {**selector, **{key: config[key] for key in LOCK_KEYS}}


def validate_settings(metadata, config):
    requested = protocol_settings(config)
    # Old locks retain their embedded dataset snapshot; no old JSON file is needed.
    if config.get("dataset") and "dataset_config" in metadata["settings"] and config["dataset"] == metadata["dataset"]["name"]:
        requested.pop("dataset")
        requested["dataset_config"] = metadata["settings"]["dataset_config"]
    keys = set(requested) | set(metadata["settings"])
    differences = [f"{key}: requested={requested.get(key)!r}, locked={metadata['settings'].get(key)!r}"
                   for key in sorted(keys) if requested.get(key) != metadata["settings"].get(key)]
    if differences:
        raise ValueError("Experiment settings differ from the locked evaluation protocol:\n" + "\n".join(differences)
                         + "\nUse a new protocol lock for these settings.")
    if metadata["protocol"] != protocol_name(config):
        raise ValueError("Incompatible protocol identity; prepare a new protocol lock")


def partition_plans(config, spec, benign, attack, *, require_fit=True):
    split_policy = config.get("split_policy", LEGACY_SPLIT)
    plans = [(seed, *split_rows(benign, attack, seed, spec["grouping_policy"], split_policy=split_policy))
             for seed in config["seeds"]]
    for seed, _, audit, _ in plans:
        check_capacity(config, spec["name"], seed, audit["sizes"], require_fit=require_fit)
    return plans


def check_capacity(config, dataset, seed, sizes, *, require_fit=True):
    try:
        require_evaluation_capacity(sizes, config["window_sizes"], config["attacker_ratios"])
        if require_fit and "deep_kernel" in config["methods"]:
            require_training_capacity(sizes, config["training"]["window_size"])
    except ValueError as exc:
        raise ValueError(f"Dataset {dataset}, seed {seed}, {exc}") from exc


def evaluation_draws(config, pools, seed, size, sizes):
    cal_rng, test_rng = [np.random.default_rng(s) for s in np.random.SeedSequence([seed, size, 1]).spawn(2)]
    shared_holdout = config.get("split_policy") == GROUPED_SPLIT
    reference = pools["holdout" if shared_holdout else "reference"]["benign"]
    calibration_pool = reference if shared_holdout else pools["calibration"]["benign"]
    ratios = [ratio for ratio in [0, *config["attacker_ratios"]] if evaluation_capacity(sizes, size, ratio)["supported"]]
    calibration = make_windows(calibration_pool, [], reference, size, config["reference_repeats"],
                               config["calibration_windows"], [0], cal_rng, exclude_target=shared_holdout)
    test = make_windows(pools["test"]["benign"], pools["test"]["attack"], reference, size,
                        config["reference_repeats"], config["test_windows"], ratios, test_rng)
    return calibration, test
