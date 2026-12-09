"""Validate locked evidence once, then derive every comparison output from it."""
from collections import defaultdict
import csv
import json
import math
from pathlib import Path
import statistics

import numpy as np
from sklearn.metrics import roc_auc_score

from mea_detection.data.capacity import evaluation_capacity, evaluation_grid
from mea_detection.configuration import project_path
from mea_detection.experiments.artifacts import write_csv, write_json
from mea_detection.experiments.protocol import EVALUATION_SETTINGS, PILOT_RULES, is_grouped_protocol
from mea_detection.evaluation.comparison import _interpret
from mea_detection.evaluation.windows import calibration_threshold, permutation_p_value
from .render import _plots, _report, _permutation_overview


def _csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _split(ratio):
    return "heldout_benign" if ratio == 0 else "attacker" if ratio == 1 else f"mixed_{ratio:g}"


def _availability(lock):
    settings = lock["settings"]
    availability = []
    for seed in settings["seeds"]:
        entry = lock["seeds"][str(seed)]
        grid = evaluation_grid(entry["sizes"], settings["window_sizes"], settings["attacker_ratios"])
        if is_grouped_protocol(lock["protocol"]) and entry.get("evaluation_availability") != grid:
            raise ValueError("Evaluation availability differs from locked pool capacity")
        availability.extend({"dataset": lock["dataset"]["name"], "seed": seed,
                             "split": _split(cell["requested_ratio"]), **cell} for cell in grid)
    return availability


def _pilot_case(scores, cal_scores, settings, dataset, case, methods):
    count, alpha = settings["permutation_count"], settings["target_fpr"]
    thresholds = {}
    for method in methods:
        calibration = [r for r in cal_scores if r["method"] == method]
        null = [float(r["single_score"]) for r in calibration]
        if not all(map(math.isfinite, null)):
            raise ValueError("Non-finite single-reference calibration score")
        threshold = calibration_threshold(null, alpha)
        if any(float(r["single_threshold"]) != threshold for r in calibration):
            raise ValueError("Single-reference calibration threshold differs from saved evidence")
        thresholds[method] = threshold
    grouped = defaultdict(list)
    for row in scores:
        method = row["method"]
        single_score = float(row["single_score"])
        if not math.isfinite(single_score) or float(row["single_threshold"]) != thresholds[method]:
            raise ValueError("Invalid single-reference score or threshold")
        exceedances = int(row["permutation_exceedances"])
        if int(row["permutation_count"]) != count or not 0 <= exceedances <= count:
            raise ValueError("Invalid permutation count or exceedances")
        p_value = permutation_p_value(exceedances, count)
        decisions = (int(row["suspicious"]), int(row["single_suspicious"]), int(row["permutation_suspicious"]))
        if float(row["permutation_p_value"]) != p_value or decisions[1:] != (
                int(single_score > thresholds[method]), int(p_value <= alpha)):
            raise ValueError("Invalid permutation p-value or pilot alert decision")
        times = tuple(float(row[field]) for field in ("reference_seconds", "single_seconds", "permutation_seconds"))
        if any(not math.isfinite(value) or value < 0 for value in times) or times[2] < times[1]:
            raise ValueError("Invalid pilot scoring time")
        for rule, alert, seconds in zip(PILOT_RULES, decisions, times, strict=True):
            grouped[method, row["split"], rule].append((alert, seconds))
    return [{"dataset": dataset, "seed": case["seed"], "window_size": case["window_size"],
             "method": method, "split": split, "decision_rule": rule, "windows": len(entries),
             "alerts": sum(alert for alert, _ in entries),
             "detection_rate": statistics.mean(alert for alert, _ in entries),
             "mean_seconds_per_window": statistics.mean(seconds for _, seconds in entries)}
            for (method, split, rule), entries in grouped.items()]


def _case_results(path, case, lock, methods):
    from mea_detection.experiments.protocol_io import load_draws
    directory = path / f"seed_{case['seed']}/window_{case['window_size']}"
    calibration, test = load_draws(project_path(lock["path"]) / case["draws"])
    if len(calibration) != lock["settings"]["calibration_windows"]:
        raise ValueError("Calibration window count differs from protocol")
    case_meta = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    if case_meta["draws_sha256"] != lock["files"][case["draws"]] or case_meta["locked_draws"] != case["draws"]:
        raise ValueError("Case evaluation draws differ from protocol lock")
    scores, cal_scores = _csv(directory / "scores.csv"), _csv(directory / "calibration_scores.csv")
    if {(r["method"], int(r["window_id"])) for r in scores} != {(m, i) for m in methods for i in range(len(test))} or len(scores) != len(methods) * len(test):
        raise ValueError("Missing, duplicate or unexpected test scores")
    if {(r["method"], int(r["window_id"])) for r in cal_scores} != {(m, i) for m in methods for i in range(len(calibration))} or len(cal_scores) != len(methods) * len(calibration):
        raise ValueError("Missing, duplicate or unexpected calibration scores")
    rows, auc = [], []
    sizes = lock["seeds"][str(case["seed"])]["sizes"]
    conditions = {window.split: window for window in test}
    for method in methods:
        null = [float(r["score"]) for r in cal_scores if r["method"] == method]
        if not null or not all(math.isfinite(v) for v in null):
            raise ValueError("Non-finite or empty calibration scores")
        threshold = calibration_threshold(null, lock["settings"]["target_fpr"])
        if case_meta["thresholds"][method] != threshold or any(float(r["threshold"]) != threshold for r in cal_scores if r["method"] == method):
            raise ValueError("Calibration threshold differs from saved evidence")
        grouped = defaultdict(list)
        for row in (r for r in scores if r["method"] == method):
            window = test[int(row["window_id"])]
            value = float(row["score"])
            if (row["split"] != window.split or int(row["window_size"]) != len(window.indices)
                    or int(row["attacker_count"]) != window.attacker_count
                    or float(row["requested_ratio"]) != window.requested_ratio
                    or float(row["actual_ratio"]) != window.attacker_count / len(window.indices)):
                raise ValueError("Score window identity differs from locked draws")
            if not math.isfinite(value) or float(row["threshold"]) != threshold or int(row["suspicious"]) != int(value > threshold):
                raise ValueError("Invalid score, threshold or alert decision")
            grouped[window.split].append((value, int(row["suspicious"])))
        expected_splits = {_split(r) for r in [0, *lock["settings"]["attacker_ratios"]]
                           if evaluation_capacity(sizes, case["window_size"], r)["supported"]}
        if set(grouped) != expected_splits or "heldout_benign" not in grouped:
            raise ValueError("Locked draws do not cover declared supported conditions")
        negative = [v for v, _ in grouped["heldout_benign"]]
        for split, entries in grouped.items():
            expected_count = lock["settings"]["test_windows"]
            if len(entries) != expected_count:
                raise ValueError("Test window count differs from protocol")
            alerts = sum(alert for _, alert in entries)
            result = {"dataset": lock["dataset"]["name"], "seed": case["seed"], "window_size": case["window_size"],
                      "method": method, "split": split, "windows": len(entries), "alerts": alerts,
                      "detection_rate": alerts / len(entries)}
            if is_grouped_protocol(lock["protocol"]):
                window = conditions[split]
                result.update(attacker_count=window.attacker_count, actual_ratio=window.attacker_count / len(window.indices))
            rows.append(result)
            if split != "heldout_benign":
                positive = [v for v, _ in entries]
                auc.append({"dataset": lock["dataset"]["name"], "method": method, "seed": case["seed"],
                            "window_size": case["window_size"], "split": split,
                            "auroc": float(roc_auc_score([0] * len(negative) + [1] * len(positive), negative + positive))})
    pilot = (_pilot_case(scores, cal_scores, lock["settings"], lock["dataset"]["name"], case, methods)
             if lock["settings"].get("permutation_count") else [])
    return rows, auc, pilot


def _key(row):
    return row["dataset"], row["method"], int(row["seed"]), int(row["window_size"]), row["split"]


def _load_results(paths):
    from mea_detection.experiments.protocol_io import verify_lock
    runs, rows, auc, availability, locks, pilot_rows = [], [], [], [], {}, []
    method_sets = defaultdict(set)
    sources, protocols = set(), set()
    comparison_settings = None
    for path in map(lambda p: project_path(str(p)), paths):
        meta = json.loads((path / "metadata.json").read_text(encoding="utf-8"))
        if meta["status"] != "complete":
            raise ValueError(f"Incomplete run: {path}")
        config = json.loads((path / "config.json").read_text(encoding="utf-8"))
        lock = verify_lock(project_path(meta["protocol_lock"]), config, require_current_source=False)
        if meta.get("code") != lock.get("code") or not meta.get("code"):
            raise ValueError("Run source identity differs from protocol lock")
        source = meta["code"].get("pipeline_source_sha256")
        if not source:
            raise ValueError("Missing run source identity")
        sources.add(source)
        if len(sources) > 1:
            raise ValueError("Incompatible source identities across compared runs")
        protocols.add(lock["protocol"])
        if len(protocols) > 1:
            raise ValueError("Incompatible protocols across compared runs")
        grouped = is_grouped_protocol(lock["protocol"])
        if grouped:
            settings = {key: lock["settings"][key] for key in EVALUATION_SETTINGS}
            for key in ("permutation_count", "permutation_seed"):
                if key in lock["settings"]:
                    settings[key] = lock["settings"][key]
            settings["encoder"] = {key: value for key, value in lock["encoder"].items() if key != "cache_key"}
            if comparison_settings is None:
                comparison_settings = settings
            elif comparison_settings != settings:
                different = [key for key in settings if settings[key] != comparison_settings[key]]
                raise ValueError(f"Incompatible evaluation settings across compared runs: {', '.join(different)}")
        dataset = lock["dataset"]["name"]
        if meta["lock_id"] != lock["lock_id"] or meta["dataset"] != lock["dataset"] or meta["protocol"] != lock["protocol"]:
            raise ValueError("Run identity differs from protocol lock")
        if dataset in locks and locks[dataset] != lock["lock_id"]:
            raise ValueError("Protocol lock IDs differ for the same dataset")
        declared = _availability(lock)
        if dataset not in locks:
            locks[dataset] = lock["lock_id"]
            availability.extend(declared)
        lock["path"] = meta["protocol_lock"]
        expected_cases = {(seed, size) for seed in lock["settings"]["seeds"] for size in lock["settings"]["window_sizes"]}
        if grouped:
            expected_cases = {(cell["seed"], cell["window_size"]) for cell in declared
                              if cell["split"] == "heldout_benign" and cell["supported"]}
        locked_cases = {(c["seed"], c["window_size"]) for c in lock["cases"]}
        if locked_cases != expected_cases or len(lock["cases"]) != len(expected_cases):
            raise ValueError("Protocol cases differ from the declared seed/window grid")
        signatures = {(c["seed"], c["window_size"], c["draws_sha256"]) for c in meta["cases"]}
        expected = {(c["seed"], c["window_size"], lock["files"][c["draws"]]) for c in lock["cases"]}
        if signatures != expected or len(meta["cases"]) != len(expected):
            raise ValueError("Evaluation windows/references differ from the declared protocol")
        methods = config["methods"]
        if not methods or len(set(methods)) != len(methods):
            raise ValueError("Need distinct selected methods")
        if method_sets[dataset].intersection(methods):
            raise ValueError("Duplicate dataset/method results")
        reconstructed = []
        for case in lock["cases"]:
            case_rows, case_auc, case_pilot = _case_results(path, case, lock, methods)
            reconstructed.extend(case_rows)
            auc.extend(case_auc)
            pilot_rows.extend(case_pilot)
        summary_path = path / "summary.csv"
        summary = _csv(summary_path) if reconstructed or summary_path.exists() else []
        by_key = {_key(r): r for r in summary}
        if len(by_key) != len(summary) or set(by_key) != {_key(r) for r in reconstructed}:
            raise ValueError("Summary coverage differs from locked score evidence")
        for row in reconstructed:
            key = _key(row)
            saved = by_key[key]
            if (int(saved["windows"]) != row["windows"] or int(saved["alerts"]) != row["alerts"]
                    or not math.isclose(float(saved["detection_rate"]), row["detection_rate"], rel_tol=0, abs_tol=1e-15)):
                raise ValueError("Summary rates differ from per-window scores")
        method_sets[dataset].update(methods)
        rows.extend(reconstructed)
        run = {"path": str(path), "metadata": meta, "calibration_target_fpr": lock["settings"]["target_fpr"]}
        if lock["settings"].get("permutation_count"):
            run["permutation_count"] = lock["settings"]["permutation_count"]
        runs.append(run)
    if not runs:
        raise ValueError("No completed comparison results")
    if len({frozenset(m) for m in method_sets.values()}) != 1:
        raise ValueError("Datasets do not have identical selected methods")
    by_key = {_key(r): r for r in rows}
    for cell in availability:
        for method in method_sets[cell["dataset"]]:
            key = cell["dataset"], method, cell["seed"], cell["window_size"], cell["split"]
            if (key in by_key) != cell["supported"]:
                raise ValueError("Methods do not cover the declared supported conditions")
    return runs, rows, auc, availability, locks, method_sets, pilot_rows


def summarize(paths, output):
    output = project_path(str(output))
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite comparison: {output}")
    runs, rows, auc, availability, locks, method_sets, pilot_rows = _load_results(paths)
    aggregates, endpoints, paired = _interpret(rows, availability, method_sets)
    pilot_count = runs[0].get("permutation_count", 0)
    pilot_endpoints = []
    if pilot_count:
        for rule in PILOT_RULES:
            selected = [r for r in pilot_rows if r["decision_rule"] == rule]
            _, rule_endpoints, _ = _interpret(selected, availability, method_sets)
            pilot_endpoints.extend({**row, "decision_rule": rule} for row in rule_endpoints)
    output.mkdir(parents=True, exist_ok=False)
    metadata = {"status": "running", "lock_id": next(iter(locks.values())) if len(locks) == 1 else None,
                "lock_ids": locks, "runs": runs, "endpoint": {"minimum_tpr": .9, "maximum_measured_fpr": .05},
                "uncertainty": "Between-seed descriptive variation only; no independent-window confidence intervals",
                "operating_point": "Same calibration target; report measured FPR; no test threshold adjustment"}
    write_json(output / "metadata.json", metadata)
    try:
        for filename, values in (("per_seed.csv", rows), ("overall.csv", aggregates), ("minimum_windows.csv", endpoints),
                                 ("availability.csv", availability), ("auroc_per_seed.csv", auc), ("paired_differences.csv", paired),
                                 ("permutation_pilot_per_seed.csv", pilot_rows), ("permutation_pilot_minimum_windows.csv", pilot_endpoints)):
            if values:
                write_csv(output / filename, values)
        plots = _plots(aggregates, output)
        grouped_target = runs[0]["calibration_target_fpr"] if is_grouped_protocol(runs[0]["metadata"]["protocol"]) else None
        configs = {run["metadata"]["dataset"]["name"]: json.loads((Path(run["path"]) / "config.json").read_text(encoding="utf-8")) for run in runs}
        report = _report(aggregates, endpoints, availability, plots, grouped_target=grouped_target, rows=rows, configs=configs)
        if pilot_count:
            report += _permutation_overview(pilot_endpoints, pilot_count, runs[0]["calibration_target_fpr"])
        (output / "REPORT.md").write_text(report, encoding="utf-8")
        metadata["status"] = "complete"
        write_json(output / "metadata.json", metadata)
    except Exception as exc:
        metadata.update(status="failed", error=str(exc))
        write_json(output / "metadata.json", metadata)
        raise
    print(f"Comparison: {output / 'REPORT.md'}")
    return output


