"""Single-command orchestration with side-effect-free capacity preflight."""
import json

from mea_detection.data.capacity import evaluation_grid
from mea_detection.data.datasets import GROUPED_SPLIT
from mea_detection.data.io import load_dataset
from mea_detection.data.windows import attacker_count
from mea_detection.configuration import ROOT, project_path
from mea_detection.identity import code_identity
from mea_detection.experiments.artifacts import write_json
from mea_detection.experiments.protocol import PILOT_RULES, check_capacity, partition_plans


def preflight(config):
    output = project_path(config["output"])
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite existing output: {output}")
    if config.get("protocol_lock"):
        from mea_detection.experiments.protocol_io import verify_lock
        lock = verify_lock(project_path(config["protocol_lock"]), config)
        name = lock["dataset"]["name"]
        sizes_by_seed = {int(seed): details["sizes"] for seed, details in lock["seeds"].items()}
        for seed, sizes in sizes_by_seed.items():
            check_capacity(config, name, seed, sizes)
        protocol_action = "reuse verified protocol lock"
    else:
        spec, benign, attack = load_dataset(config, ROOT)
        plans = partition_plans(config, spec, benign, attack)
        sizes_by_seed = {seed: audit["sizes"] for seed, _, audit, _ in plans}
        name = spec["name"]
        protocol_action = "prepare new shared protocol under output/protocol"
    count = len(config["seeds"]) * len(config["window_sizes"])
    plan = {"dataset": name, "methods": config["methods"], "device": config["device"],
            "embedding_model": config["embedding_model"], "evaluation_window_sizes": config["window_sizes"],
            "seeds": config["seeds"], "seed_window_cases": count,
            "method_cases": count * len(config["methods"]),
            "training": config["training"] if "deep_kernel" in config["methods"] else "not selected",
            "reference_repeats": config["reference_repeats"], "calibration_windows_per_case": config["calibration_windows"],
            "test_windows_per_condition": config["test_windows"],
            "test_windows_per_case": config["test_windows"] * (1 + len(config["attacker_ratios"])),
            "actual_attack_conditions": [{"window_size": size, "requested_ratio": ratio,
                                          "attacker_count": attacker_count(size, ratio),
                                          "actual_ratio": attacker_count(size, ratio) / size}
                                         for size in config["window_sizes"] for ratio in config["attacker_ratios"]],
            "target_fpr": config["target_fpr"], "protocol_action": protocol_action,
            "output": str(output), "split_sizes": sizes_by_seed,
            "capacity_check": "passed; repeated windows may reuse queries",
            "device_check": "not allocated or checked by preflight"}
    if config.get("split_policy") == GROUPED_SPLIT:
        cells = [{"seed": seed, **cell} for seed, sizes in sizes_by_seed.items()
                 for cell in evaluation_grid(sizes, config["window_sizes"], config["attacker_ratios"])]
        cases = sum(cell["supported"] for cell in cells if cell["requested_ratio"] == 0)
        plan.update(split_policy=GROUPED_SPLIT, evaluation_availability=cells,
                    grouped_train_fraction=config.get("grouped_train_fraction", .5),
                    calibration_policy=config.get("calibration_policy", "shared"),
                    group_counts_by_seed={seed: audit["group_counts"] for seed, _, audit, _ in plans}
                    if not config.get("protocol_lock") else {
                        int(seed): entry.get("group_counts", {}) for seed, entry in lock["seeds"].items()
                    },
                    seed_window_cases=cases, method_cases=cases * len(config["methods"]),
                    maximum_test_windows_per_case=plan.pop("test_windows_per_case"))
    if config.get("permutation_count"):
        plan.update(permutation_count=config["permutation_count"], permutation_seed=config["permutation_seed"],
                    decision_rules=list(PILOT_RULES))
    return plan


def execute(config, dry_run=False, *, encode=None):
    plan = preflight(config)
    print(json.dumps(plan, indent=2, ensure_ascii=False), flush=True)
    if dry_run:
        return plan
    # Heavy work starts only after successful preflight.
    from mea_detection.experiments.locked import prepare, run_locked
    from mea_detection.reporting.comparison import summarize
    output = project_path(config["output"])
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "config.json", config)
    write_json(output / "plan.json", plan)
    status = {"status": "running", "phase": "preparing", "code": code_identity()}
    write_json(output / "run.json", status)
    try:
        lock_path = project_path(config["protocol_lock"]) if config.get("protocol_lock") else prepare(config, output / "protocol", encode=encode)
        effective = {**config, "protocol_lock": str(lock_path), "output": str(output / "results")}
        write_json(output / "resolved_config.json", effective)
        status.update(phase="running selected methods", protocol_lock=str(lock_path))
        write_json(output / "run.json", status)
        run_locked(effective)
        status["phase"] = "summarizing"
        write_json(output / "run.json", status)
        summarize([output / "results"], output / "report")
        status.update(status="complete", phase="complete")
        write_json(output / "run.json", status)
    except Exception as exc:
        status.update(status="failed", error=str(exc))
        write_json(output / "run.json", status)
        raise
    print(f"Finished: {output / 'report' / 'REPORT.md'}", flush=True)
    return output
