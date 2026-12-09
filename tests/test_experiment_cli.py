"""CLI precedence, no-side-effect dry runs and complete selected-method workflows."""
import contextlib
import csv
import io
import json
from pathlib import Path
import tempfile
import shutil
import unittest
from unittest.mock import patch

import numpy as np

from mea_detection.cli.run import parse_config
from mea_detection.configuration import load_config
from mea_detection.experiments.workflow import execute, preflight
from mea_detection.cli.main import main


class ExperimentCLITests(unittest.TestCase):
    def setUp(self):
        temporary_root = Path(__file__).resolve().parents[1] / "artifacts" / "test_tmp"
        temporary_root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=temporary_root)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dataset = self.root / "fixture"
        for label in ("benign", "attack"):
            rows = [{"id": f"{label}-{i}", "query": f"{label} text {i}"} for i in range(150)]
            directory = self.dataset / ("normal" if label == "benign" else "attacker")
            directory.mkdir(parents=True)
            (directory / "queries.jsonl").write_text("\n".join(json.dumps(row) for row in rows))
        self.settings = {"dataset": "fixture", "data_root": str(self.root),
                         "embedding_model": str(self.root), "output": str(self.root / "run"), "device": "cpu", "dtype": "float64",
                         "cache_dir": str(self.root / "cache"), "methods": ["rbf", "multi_rbf", "deep_kernel"],
                         "seeds": [42], "window_sizes": [4], "attacker_ratios": [.02, 1.], "reference_repeats": 2,
                         "calibration_windows": 4, "test_windows": 2,
                         "training": {"window_size": 4, "epochs": 1, "steps_per_epoch": 1,
                                      "validation_pairs": 2, "hidden_dim": 4, "feature_dim": 2}}
        self.path = self.root / "config.json"
        self.path.write_text(json.dumps(self.settings))

    def parse(self, *extra):
        return parse_config(["--config", str(self.path), *extra])[1:]

    def test_flags_override_only_supplied_values_and_merge_training(self):
        config, dry = self.parse("--window", "250", "--seed", "20", "--epochs", "3", "--test-windows", "500")
        self.assertEqual(config["window_sizes"], [250])
        self.assertEqual(config["seeds"], [20])
        self.assertEqual(config["test_windows"], 500)
        self.assertEqual(config["reference_repeats"], 2)
        self.assertEqual(config["training"]["epochs"], 3)
        self.assertEqual(config["training"]["window_size"], 4)
        self.assertEqual(config["training"]["hidden_dim"], 4)
        self.assertFalse(dry)
        self.assertEqual(json.loads(self.path.read_text()), self.settings)
        multiple, _ = self.parse("--window-sizes", "4", "8", "--seeds", "1", "20", "42")
        self.assertEqual(multiple["window_sizes"], [4, 8])
        self.assertEqual(multiple["seeds"], [1, 20, 42])

    def test_dataset_flags_and_config_optional(self):
        _, config, _ = parse_config(["--dataset", "Meaeq_SST-2", "--embedding-model", str(self.root),
                                     "--window", "100", "--seed", "42"])
        self.assertEqual(config["dataset"], "Meaeq_SST-2")
        self.assertIsNone(config["dataset_config"])
        self.assertEqual(config["training"]["epochs"], 30)

    def test_copied_dataset_needs_no_registry_or_json(self):
        shutil.copytree(self.dataset, self.root / "fixture v2")
        config, _ = self.parse("--dataset", "fixture v2", "--methods", "rbf")
        self.assertEqual(preflight(config)["dataset"], "fixture v2")
        self.assertEqual(preflight(config)["split_sizes"], preflight(load_config(self.path))["split_sizes"])
        (self.root / "fixture v2/attacker/queries.jsonl").unlink()
        with self.assertRaisesRegex(FileNotFoundError, "attacker"):
            preflight(config)

    def test_conflicting_flags_and_invalid_values_are_rejected(self):
        invalid = [("--window", "4", "--window-sizes", "4", "8"), ("--seed", "1", "--seeds", "42"),
                   ("--dataset", "../bad"), ("--reference-repeats", "0"), ("--attacker-ratios", "5"),
                   ("--window-sizes", "4", "4")]
        for flags in invalid:
            with self.subTest(flags=flags), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.parse(*flags)

    def test_dry_run_checks_capacity_without_encoder_gpu_or_writes(self):
        config, dry = self.parse("--device", "cuda", "--dry-run")
        before = set(self.root.rglob("*"))
        with patch("mea_detection.experiments.locked.embed_texts", side_effect=AssertionError("Encoder must not load")), \
             patch("torch.cuda._lazy_init", side_effect=AssertionError("GPU must not initialize")), \
             contextlib.redirect_stdout(io.StringIO()):
            plan = execute(config, dry_run=dry)
        self.assertEqual(plan["capacity_check"], "passed; repeated windows may reuse queries")
        self.assertEqual(plan["method_cases"], 3)
        self.assertEqual(set(self.root.rglob("*")), before)
        bad = {**config, "window_sizes": [10000]}
        with self.assertRaisesRegex(ValueError, "evaluation window"):
            preflight(bad)
        self.assertFalse(Path(config["output"]).exists())

    def test_grouped_preflight_requires_the_benign_holdout_minimum(self):
        config = load_config(self.path, {"split_policy": "grouped-train-test"})
        with self.assertRaisesRegex(ValueError, r"Dataset fixture, seed 42, .*holdout.*3500"):
            preflight(config)
        self.assertFalse(Path(config["output"]).exists())

    def test_grouped_run_shares_disjoint_draws_and_reports_unavailable_conditions(self):
        from migration_fixture import fixture_encoder
        from mea_detection.experiments.protocol_io import load_draws

        benign = [{"id": f"b-{i}", "query": f"benign text {i}"} for i in range(7402)]
        benign.extend({"id": row["id"], "query": row["query"].upper()} for row in benign[:12])
        attack = [{"id": f"b-{i}" if i < 15 else f"a-{i}", "query": f"attack text {i}"} for i in range(30)]
        for folder, rows in (("normal", benign), ("attacker", attack)):
            (self.dataset / folder / "queries.jsonl").write_text("\n".join(json.dumps(row) for row in rows))
        config = load_config(self.path, {"split_policy": "grouped-train-test", "window_sizes": [4, 40, 100, 1800],
                                        "attacker_ratios": [.02, 1., .01499999],
                                        "bandwidth_sample_size": 512, "training": {"epochs": 2, "steps_per_epoch": 3}})
        with contextlib.redirect_stdout(io.StringIO()):
            output = execute(config, encode=fixture_encoder)

        protocol = output / "protocol/seed_42"
        audit = json.loads((protocol / "split_audit.json").read_text())
        self.assertEqual(audit["sizes"]["holdout"]["benign"], 3500)
        self.assertGreater(audit["sizes"]["holdout"]["attack"], 0)
        counts = audit["group_counts"]
        self.assertEqual(counts["test"], counts["train"] + counts["holdout"] + 1)
        manifest = json.loads((protocol / "split_manifest.json").read_text())
        fit_ids = {row["id_sha256"] for rows in manifest["train"].values() for row in rows}
        holdout_ids = {row["id_sha256"] for rows in manifest["holdout"].values() for row in rows}
        self.assertTrue(fit_ids.isdisjoint(holdout_ids))
        pools = json.loads((protocol / "pools.json").read_text())
        holdout = set(pools["holdout"]["benign"])
        calibration, test = load_draws(protocol / "window_40.npz")
        self.assertEqual({window.requested_ratio for window in test}, {0, .02, .01499999})
        self.assertTrue(all(set(window.indices) <= holdout for window in calibration))
        test_pool = set(pools["test"]["benign"] + pools["test"]["attack"])
        self.assertTrue(all(set(window.indices) <= test_pool for window in test))
        for window in calibration + test:
            for reference in window.references:
                self.assertEqual(len(set(reference)), 40)
                self.assertTrue(set(reference) <= holdout)
                self.assertTrue(set(reference).isdisjoint(window.indices))

        training = json.loads((output / "results/seed_42/training.json").read_text())
        self.assertEqual(training["selected_epoch"], 2)
        self.assertEqual(training["optimizer_steps"], 6)
        self.assertNotIn("best_validation_objective", training)
        with (output / "report/availability.csv").open(newline="") as stream:
            cells = {(int(row["window_size"]), row["split"]): row for row in csv.DictReader(stream)}
        self.assertEqual(cells[40, "attacker"]["supported"], "False")
        self.assertIn("test_attack", cells[40, "attacker"]["shortages"])
        self.assertEqual(cells[40, "mixed_0.02"]["supported"], "True")
        self.assertIn("holdout_benign", cells[1800, "heldout_benign"]["shortages"])
        self.assertFalse((protocol / "window_1800.npz").exists())
        with (output / "report/per_seed.csv").open(newline="") as stream:
            near_boundary = [row for row in csv.DictReader(stream)
                             if row["window_size"] == "100" and row["split"] == "mixed_0.015"]
        self.assertEqual(len(near_boundary), 3)
        self.assertEqual({row["attacker_count"] for row in near_boundary}, {"1"})
        self.assertEqual({row["actual_ratio"] for row in near_boundary}, {"0.01"})

        import torch
        from mea_detection.detection.checkpoints import load_detector
        lock = json.loads((output / "protocol/lock.json").read_text())
        checkpoint = output / "results/seed_42/deep_kernel.pt"
        reference_model = load_detector(checkpoint, expected_lock_id=lock["lock_id"])
        self.assertFalse(reference_model.training)
        self.assertTrue(all(not parameter.requires_grad for parameter in reference_model.parameters()))
        seeds = lock["seeds"]
        self.assertEqual(seeds["42"]["median_bandwidth_source"], "train_benign")
        z = torch.as_tensor(np.load(output / "protocol/embeddings.npy"), dtype=torch.float64)
        fit = z[pools["train"]["benign"]].numpy()
        first, second = np.triu_indices(len(fit), k=1)
        distances = np.sort(np.linalg.norm(fit[first] - fit[second], axis=1))
        self.assertLess(len(fit), config["bandwidth_sample_size"])
        self.assertAlmostEqual(seeds["42"]["median_bandwidth"], distances[(len(distances) - 1) // 2], places=12)
        with (output / "results/seed_42/window_40/scores.csv").open(newline="") as stream:
            scores = list(csv.DictReader(stream))
        for row in (row for row in scores if row["method"] == "deep_kernel"):
            draw = test[int(row["window_id"])]
            self.assertAlmostEqual(float(row["score"]), reference_model.score(
                z, z[draw.indices], torch.as_tensor(draw.references)), places=12)

        for part, indices in (("holdout", holdout), ("test", test_pool)):
            with self.subTest(edited_embeddings=part):
                def perturbed_encoder(texts, *args):
                    embeddings, metadata = fixture_encoder(texts, *args)
                    embeddings[sorted(indices)] += 50
                    return embeddings, metadata

                altered_config = {**config, "output": str(self.root / f"altered-{part}"), "window_sizes": [40]}
                with contextlib.redirect_stdout(io.StringIO()):
                    altered = execute(altered_config, encode=perturbed_encoder)
                altered_lock = json.loads((altered / "protocol/lock.json").read_text())
                self.assertEqual(seeds["42"]["median_bandwidth"], altered_lock["seeds"]["42"]["median_bandwidth"])
                altered_model = load_detector(altered / "results/seed_42/deep_kernel.pt")
                for name, tensor in reference_model.state_dict().items():
                    torch.testing.assert_close(tensor, altered_model.state_dict()[name], rtol=0, atol=0)
                if part == "test":
                    case = "results/seed_42/window_40/metadata.json"
                    self.assertEqual(json.loads((output / case).read_text())["thresholds"],
                                     json.loads((altered / case).read_text())["thresholds"])

        reuse = {**config, "methods": ["rbf"], "protocol_lock": str(output / "protocol"),
                 "output": str(self.root / "grouped-reuse")}
        with contextlib.redirect_stdout(io.StringIO()):
            reused = execute(reuse, encode=lambda *_: self.fail("A prepared lock should not re-encode"))
        reused_run = json.loads((reused / "results/metadata.json").read_text())
        self.assertEqual(reused_run["lock_id"], lock["lock_id"])
        with self.assertRaisesRegex(ValueError, "split_policy"):
            preflight({**reuse, "split_policy": "legacy", "output": str(self.root / "legacy-conflict")})

    def test_all_methods_then_baseline_only_reuse_and_lock_conflict(self):
        config = load_config(self.path)
        def fake_encoder(texts, *args):
            return np.random.default_rng(123).normal(size=(len(texts), 3)).astype(np.float32), {"fixture": True}
        with patch("mea_detection.experiments.locked.embed_texts", side_effect=fake_encoder), contextlib.redirect_stdout(io.StringIO()):
            output = execute(config)
        self.assertEqual(json.loads((output / "run.json").read_text())["status"], "complete")
        self.assertTrue((output / "results/seed_42/deep_kernel.pt").is_file())
        report = (output / "report/REPORT.md").read_text()
        self.assertIn("deep_kernel", report)
        self.assertIn("TPR 2%", report)
        self.assertNotIn("±", report)
        with self.assertRaises(FileExistsError):
            execute(config)
        baseline = {**config, "output": str(self.root / "baseline"), "methods": ["rbf"],
                    "protocol_lock": str(output / "protocol"), "training": {**config["training"], "window_size": 999}}
        with patch("mea_detection.experiments.locked.fit_detector", side_effect=AssertionError("Baseline must not train")), \
             patch("mea_detection.experiments.locked.embed_texts", side_effect=AssertionError("Reuse must not encode")), \
             contextlib.redirect_stdout(io.StringIO()):
            selected = execute(baseline)
        self.assertFalse((selected / "protocol").exists())
        report = (selected / "report/REPORT.md").read_text()
        self.assertNotIn("deep_kernel", report)
        self.assertNotIn("multi_rbf", report)
        self.assertFalse((selected / "report/paired_differences.csv").exists())
        with self.assertRaisesRegex(ValueError, "reference_repeats"):
            execute({**baseline, "output": str(self.root / "conflict"), "reference_repeats": 3})
        self.assertFalse((self.root / "conflict").exists())

    def test_permutation_pilot_locks_draws_and_rebuilds_validated_report(self):
        from migration_fixture import fixture_encoder
        from mea_detection.detection.training import fit_detector
        from mea_detection.experiments.artifacts import write_csv
        from mea_detection.reporting.comparison import summarize

        benign = [{"id": f"b-{i}", "query": f"benign text {i}"} for i in range(5000)]
        (self.dataset / "normal/queries.jsonl").write_text("\n".join(json.dumps(row) for row in benign))
        self.settings.update(split_policy="grouped-train-test", grouped_train_fraction=.8,
                             calibration_policy="separate-resampled", bandwidth_sample_size=16)
        self.path.write_text(json.dumps(self.settings))
        config, _ = self.parse("--permutation-count", "19", "--permutation-seed", "7")
        with contextlib.redirect_stdout(io.StringIO()):
            with patch("mea_detection.experiments.locked.fit_detector", wraps=fit_detector) as fit:
                output = execute(config, encode=fixture_encoder)
            self.assertEqual(fit.call_count, 1)
            summarize([output / "results"], self.root / "rebuilt")

        report = output / "report"
        for name in ("REPORT.md", "permutation_pilot_per_seed.csv", "permutation_pilot_minimum_windows.csv"):
            self.assertEqual((report / name).read_bytes(), (self.root / "rebuilt" / name).read_bytes())
        with (report / "permutation_pilot_per_seed.csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 3 * 3 * 3)
        self.assertTrue(all(row["windows"] == "2" for row in rows))

        lock = json.loads((output / "protocol/lock.json").read_text())
        self.assertEqual(lock["settings"]["permutation_count"], 19)
        self.assertEqual(lock["settings"]["permutation_seed"], 7)
        with self.assertRaisesRegex(ValueError, "permutation_count"):
            preflight({**config, "output": str(self.root / "mismatched"),
                       "protocol_lock": str(output / "protocol"), "permutation_count": 199})

        scores_path = output / "results/seed_42/window_4/scores.csv"
        with scores_path.open(newline="") as stream:
            scores = list(csv.DictReader(stream))
        scores[0]["permutation_p_value"] = "0"
        write_csv(scores_path, scores)
        with self.assertRaisesRegex(ValueError, "Invalid permutation p-value"):
            summarize([output / "results"], self.root / "tampered")

    def test_failure_records_status_without_overwriting_results(self):
        config = load_config(self.path)
        with patch("mea_detection.experiments.locked.embed_texts", side_effect=RuntimeError("Encoder unavailable")), \
             contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, "Encoder unavailable"):
            execute(config)
        status = json.loads((self.root / "run/run.json").read_text())
        self.assertEqual(status["status"], "failed")
        self.assertEqual(status["phase"], "preparing")
        self.assertFalse((self.root / "run/results").exists())

    def test_public_operations_share_preparation_and_saved_evidence(self):
        from migration_fixture import fixture_encoder
        common = ["--config", str(self.path)]
        with contextlib.redirect_stdout(io.StringIO()), \
             patch("torch.cuda._lazy_init", side_effect=AssertionError("No GPU")), \
             patch("mea_detection.experiments.locked.embed_texts", side_effect=AssertionError("No encoder")):
            before = set(self.root.rglob("*"))
            main(["run", *common, "--dry-run", "--device", "cuda"])
            self.assertEqual(set(self.root.rglob("*")), before)
            main(["audit", "--data-root", str(self.root), "--output", str(self.root / "audit")])
            self.assertTrue((self.root / "audit/audit.json").is_file())
        with contextlib.redirect_stdout(io.StringIO()), \
             patch("mea_detection.experiments.locked.embed_texts", side_effect=fixture_encoder):
            main(["prepare", *common, "--output", str(self.root / "protocol")])
        with contextlib.redirect_stdout(io.StringIO()), \
             patch("mea_detection.experiments.locked.embed_texts", side_effect=AssertionError("Reuse must not encode")):
            output = main(["run", *common, "--protocol-lock", str(self.root / "protocol")])
            main(["report", "--runs", str(output / "results"), "--output", str(self.root / "report")])
        self.assertFalse((output / "protocol").exists())
        self.assertEqual((output / "report/REPORT.md").read_bytes(), (self.root / "report/REPORT.md").read_bytes())


if __name__ == "__main__":
    unittest.main()
