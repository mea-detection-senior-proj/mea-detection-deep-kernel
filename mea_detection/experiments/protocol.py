"""Protocol compatibility policy independent of file handling."""

import numpy as np

from mea_detection.data.datasets import GROUPED_SPLIT, LEGACY_SPLIT, split_rows
from mea_detection.data.capacity import evaluation_capacity, require_evaluation_capacity, require_training_capacity
from mea_detection.data.windows import make_windows, sample

GROUPED_PROTOCOL = "locked-grouped-holdout-v1"
PILOT_RULES = ("percentile_multi_reference", "percentile_single_reference", "permutation_single_reference")
EVALUATION_SETTINGS = ("dtype", "seeds", "window_sizes", "attacker_ratios", "reference_repeats",
                       "calibration_windows", "test_windows", "target_fpr", "bandwidth_sample_size")
LOCK_KEYS = ("data_root", "embedding_model", "embedding_revision", "query_prefix", *EVALUATION_SETTINGS)


def protocol_name(config):
    if config.get("split_policy") != GROUPED_SPLIT:
        return "locked-fixed-window-v1"
    policy = config.get("calibration_policy", "shared")
    fraction = config.get("grouped_train_fraction", .5)
    if policy != "shared":
        name = f"locked-grouped-{policy}-{int(fraction * 100)}-v1"
    else:
        name = GROUPED_PROTOCOL if fraction == .5 else "locked-grouped-holdout-80-20-v3"
    return f"{name}-permutation-pilot-v1" if config.get("permutation_count") else name


def is_grouped_protocol(name):
    return name.startswith("locked-grouped-")


def protocol_settings(config):
    selector = {"dataset": config["dataset"]} if config.get("dataset") else {"dataset_config": config["dataset_config"]}
    if config.get("split_policy") == GROUPED_SPLIT:
        selector["split_policy"] = GROUPED_SPLIT
        fraction = config.get("grouped_train_fraction", .5)
        policy = config.get("calibration_policy", "shared")
        if policy != "shared" or fraction != .5:
            selector.update(calibration_policy=policy, grouped_train_fraction=fraction)
    if config.get("permutation_count"):
        selector.update(permutation_count=config["permutation_count"], permutation_seed=config.get("permutation_seed", 0))
    return {**selector, **{key: config[key] for key in LOCK_KEYS}}


def validate_settings(metadata, config, *, allow_historical=False):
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
    expected_protocol = protocol_name(config)
    if (allow_historical and metadata["protocol"] == "locked-grouped-holdout-80-20-v2"
            and expected_protocol == GROUPED_PROTOCOL
            and "grouped_train_fraction" not in config and "calibration_policy" not in config):
        expected_protocol = "locked-grouped-holdout-80-20-v2"
    if metadata["protocol"] != expected_protocol:
        raise ValueError("Incompatible protocol identity; prepare a new protocol lock")


def partition_plans(config, spec, benign, attack, *, require_fit=True):
    split_policy = config.get("split_policy", LEGACY_SPLIT)
    plans = [(seed, *split_rows(benign, attack, seed, spec["grouping_policy"], split_policy=split_policy,
                               train_fraction=config.get("grouped_train_fraction", .5),
                               separate_calibration=config.get("calibration_policy", "shared") != "shared"))
             for seed in config["seeds"]]
    for seed, _, audit, _ in plans:
        check_capacity(config, spec["name"], seed, audit["sizes"], require_fit=require_fit)
    return plans


def check_capacity(config, dataset, seed, sizes, *, require_fit=True):
    try:
        require_evaluation_capacity(sizes, config["window_sizes"], config["attacker_ratios"],
                                    grouped=config.get("split_policy") == GROUPED_SPLIT)
        if require_fit and "deep_kernel" in config["methods"]:
            require_training_capacity(sizes, config["training"]["window_size"])
    except ValueError as exc:
        raise ValueError(f"Dataset {dataset}, seed {seed}, {exc}") from exc


def evaluation_draws(config, pools, seed, size, sizes):
    cal_rng, test_rng = [np.random.default_rng(s) for s in np.random.SeedSequence([seed, size, 1]).spawn(2)]
    shared_holdout = "holdout" in pools
    policy = config.get("calibration_policy", "shared")
    # All 80/20 arms use independent streams for target and reference sampling.
    separate_rng = config.get("grouped_train_fraction", .5) == .8 or policy != "shared"
    cal_ref_rng, test_ref_rng, bank_rng = [
        np.random.default_rng(s) for s in np.random.SeedSequence([seed, size, 2]).spawn(3)
    ] if separate_rng else (None, None, None)
    reference = pools["holdout" if shared_holdout else "reference"]["benign"]
    calibration_pool = reference if shared_holdout else pools["calibration"]["benign"]
    ratios = [ratio for ratio in [0, *config["attacker_ratios"]] if evaluation_capacity(sizes, size, ratio)["supported"]]
    bank = None
    if policy == "separate-fixed":
        bank = np.stack([sample(reference, size, bank_rng) for _ in range(config["reference_repeats"])])
    calibration = make_windows(calibration_pool, [], reference, size, config["reference_repeats"],
                               config["calibration_windows"], [0], cal_rng, exclude_target=shared_holdout,
                               reference_rng=cal_ref_rng, reference_bank=bank)
    test = make_windows(pools["test"]["benign"], pools["test"]["attack"], reference, size,
                        config["reference_repeats"], config["test_windows"], ratios, test_rng,
                        reference_rng=test_ref_rng, reference_bank=bank)
    return calibration, test
