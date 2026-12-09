"""Render comparison tables, plots and an English report."""

def _plots(aggregates, output):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    plots = []
    for index, (dataset, split) in enumerate(sorted({(r["dataset"], r["split"]) for r in aggregates if r["split"] != "heldout_benign"})):
        figure = Figure(figsize=(9, 5), layout="constrained")
        FigureCanvasAgg(figure)
        tpr, fpr = figure.subplots(1, 2, sharey=True)
        for method in sorted({r["method"] for r in aggregates if r["dataset"] == dataset}):
            selected = sorted((r for r in aggregates if (r["dataset"], r["method"], r["split"]) == (dataset, method, split)), key=lambda r: r["window_size"])
            for axis, metric in ((tpr, "rate_mean"), (fpr, "measured_fpr_mean")):
                axis.plot([r["window_size"] for r in selected], [r[metric] for r in selected], marker="o", label=method)
        for axis, label, target in ((tpr, "Measured TPR", .9), (fpr, "Measured FPR", .05)):
            axis.axhline(target, color="gray", linestyle="--", linewidth=1)
            axis.set(xlabel="Window size", ylabel=label, ylim=(-.02, 1.02))
            axis.set_xticks(sorted({r["window_size"] for r in aggregates if r["dataset"] == dataset}))
            axis.grid(alpha=.2)
        tpr.legend(fontsize=8)
        figure.suptitle(f"{dataset} / {split} - descriptive seed means")
        filename = f"rates_{index + 1}.png"
        figure.savefig(output / filename, dpi=150)
        plots.append((dataset, split, filename))
    return plots


def _overview(dataset, aggregates, endpoints, availability, rows, config):
    ends = [r for r in endpoints if r['dataset'] == dataset]
    subset = [r for r in rows if r['dataset'] == dataset]
    methods = sorted({r['method'] for r in ends})
    ratios = sorted({r['attacker_fraction'] for r in ends})
    lines = ['### Seeds meeting both goals', '', 'A seed passes if any supported tested window has TPR >= 90% and measured FPR <= 5%. Unavailable seeds remain in the total and are identified separately.', '', '| Method | ' + ' | '.join(f'{100*r:g}% attack' for r in ratios) + ' |', '|---|' + '---:|' * len(ratios)] if ends else []
    for method in methods:
        cells = []
        for ratio in ratios:
            group = [r for r in ends if r['method'] == method and r['attacker_fraction'] == ratio]
            missing = sum(r['status'] == 'unavailable' for r in group)
            cells.append(f"{sum(r['status'] == 'reached' for r in group)}/{len(group)}" + (f' ({missing} unavailable)' if missing else ''))
        lines.append('| ' + method + ' | ' + ' | '.join(cells) + ' |')
    if config:
        keys = [('Seeds', 'seeds'), ('Windows', 'window_sizes'), ('Attack fractions', 'attacker_ratios'), ('Methods', 'methods'), ('Split policy', 'split_policy'), ('Grouped train fraction', 'grouped_train_fraction'), ('Calibration policy', 'calibration_policy'), ('Calibration target FPR', 'target_fpr'), ('Calibration windows', 'calibration_windows'), ('Test windows per condition', 'test_windows'), ('Reference draws per score', 'reference_repeats')]
        lines += ['', '### Experiment settings', '', '| Setting | Value |', '|---|---|']
        lines += [f"| {label} | {config.get(key, 'not recorded')} |" for label, key in keys]
    cells = [r for r in availability if r['dataset'] == dataset]
    if cells:
        supported = sum(bool(r['supported']) for r in cells)
        lines += ['', '### Data availability', '', f'Supported seed/window/condition cells: {supported}/{len(cells)}; unavailable: {len(cells) - supported}.',
                  'Supported means a window can be sampled, not that all sampled windows are independent. Row-count bounds do not establish statistical independence.', '']
        bounds = [r for r in cells if r['split'] == 'heldout_benign' and 'benign_disjoint_test_windows_row_bound' in r]
        if bounds:
            lines += ['| Seed | Window | Maximum non-overlapping benign test windows by row count |', '|---:|---:|---:|']
            lines += [f"| {r['seed']} | {r['window_size']} | {r['benign_disjoint_test_windows_row_bound']} |" for r in bounds]
    benign = [r for r in subset if r['split'] == 'heldout_benign']
    if benign:
        seeds = sorted({r['seed'] for r in benign})
        lines += ['', '### Measured benign FPR by seed (%)', '', '| Method | Window | ' + ' | '.join(f'Seed {s}' for s in seeds) + ' | Mean and sample SD |', '|---|---:|' + '---:|' * (len(seeds) + 1)]
        for method, size in sorted({(r['method'], r['window_size']) for r in benign}):
            group = [r for r in benign if r['method'] == method and r['window_size'] == size]
            values = {r['seed']: r['detection_rate'] for r in group}
            agg = next(r for r in aggregates if r['dataset'] == dataset and r['method'] == method and r['window_size'] == size and r['split'] == 'heldout_benign')
            avg = f"{100 * agg['rate_mean']:.2f}"
            if agg['rate_std_between_seeds'] is not None: avg += f" \u00b1 {100 * agg['rate_std_between_seeds']:.2f}"
            lines.append(f'| {method} | {size} | ' + ' | '.join(f'{100 * values[s]:.2f}' if s in values else 'unavailable' for s in seeds) + f' | {avg} |')
    if ends:
        lines += ['', '### Minimum window summary', '', '| Method | Attack fraction | Passed / total | Passing seed: minimum window | Not reached seeds | Unavailable seeds |', '|---|---:|---:|---|---|---|']
        for method in methods:
            for ratio in ratios:
                group = [r for r in ends if r['method'] == method and r['attacker_fraction'] == ratio]
                passed = [r for r in group if r['status'] == 'reached']
                detail = ', '.join(f"{r['seed']}: {r['minimum_effective_window_size']}" for r in passed) or '-'
                failed = ', '.join(str(r['seed']) for r in group if r['status'] == 'not_reached') or '-'
                missing = ', '.join(str(r['seed']) for r in group if r['status'] == 'unavailable') or '-'
                lines.append(f'| {method} | {100*ratio:g}% | {len(passed)}/{len(group)} | {detail} | {failed} | {missing} |')
    if subset:
        lines += ['', '<details>', '<summary>Per-window TPR, FPR and reasons</summary>', '', '| Method | Window | Seed | Condition | TPR % | FPR % | Outcome |', '|---|---:|---:|---|---:|---:|---|']
        for r in sorted((r for r in subset if r['split'] != 'heldout_benign'), key=lambda r: (r['method'], r['window_size'], r['seed'], r['split'])):
            reason = []
            if r['detection_rate'] < .9: reason.append('TPR below 90%')
            if r['measured_fpr'] > .05: reason.append('FPR above 5%')
            lines.append(f"| {r['method']} | {r['window_size']} | {r['seed']} | {r['split']} | {100*r['detection_rate']:.2f} | {100*r['measured_fpr']:.2f} | {'; '.join(reason) or 'Pass'} |")
        lines += ['', '</details>']
    return lines + ['', '### Aggregate rates', '']


def _report(aggregates, endpoints, availability, plots, *, grouped_target=None, rows=(), configs=None):
    lines = ["# Locked comparison", "", "Adapted common evaluation protocol; not an unchanged reproduction of the original full detector.",
             "Rates are percentages. Variation is descriptive sample SD across seeds, not a confidence interval.",
             "For a single seed only the mean is shown; between-seed variation cannot be estimated.",
             "Repeated draws reuse finite pools; they do not establish source-population uncertainty or population FPR control.", ""]
    for dataset in sorted({r["dataset"] for r in availability}):
        selected = [r for r in aggregates if r["dataset"] == dataset]
        lines += [f"## {dataset}", ""]
        lines += _overview(dataset, aggregates, endpoints, availability, rows, (configs or {}).get(dataset, {}))
        if selected:
            lines += ["| Window | Method | Condition | Seeds | Rate (mean and sample SD) | Paired benign FPR (mean) |", "|---:|---|---|---:|---:|---:|"]
        else:
            lines.append("All evaluation conditions were unavailable.")
        for row in selected:
            label = "Benign FPR" if row["split"] == "heldout_benign" else f"TPR {100 * (1 if row['split'] == 'attacker' else float(row['split'][6:])):g}%"
            value = f"{100 * row['rate_mean']:.2f}"
            if row["seeds"] > 1:
                value += f" \u00b1 {100 * row['rate_std_between_seeds']:.2f}"
            lines.append(f"| {row['window_size']} | {row['method']} | {label} | {row['seeds']} | {value} | {100 * row['measured_fpr_mean']:.2f} |")
        lines += ["", "### Per-seed minimum effective window size", "",
                  "Requires measured TPR >= 90% AND measured FPR <= 5%. Only tested supported sizes qualify; no interpolation.",
                  "not_reached: supported sizes exist but none qualifies. unavailable: no supported size exists.", "",
                  "| Seed | Method | Attack fraction | Status | Minimum window | TPR | Measured FPR |", "|---:|---|---:|---|---:|---:|---:|"]
        for row in (r for r in endpoints if r["dataset"] == dataset):
            values = [str(row["minimum_effective_window_size"]) if row["minimum_effective_window_size"] is not None else "-",
                      f"{100 * row['tpr']:.2f}" if row["tpr"] is not None else "-",
                      f"{100 * row['measured_fpr']:.2f}" if row["measured_fpr"] is not None else "-"]
            lines.append(f"| {row['seed']} | {row['method']} | {100 * row['attacker_fraction']:g}% | {row['status']} | " + " | ".join(values) + " |")
        unavailable = [c for c in availability if c["dataset"] == dataset and not c["supported"]]
        if unavailable:
            lines += ["", "### Unavailable conditions (all methods)", "", "| Seed | Window | Condition | Reason |", "|---:|---:|---|---|"]
            lines += [f"| {c['seed']} | {c['window_size']} | {c['split']} | {c['shortages']} |" for c in unavailable]
        for name, split, filename in plots:
            if name == dataset:
                lines += ["", f"![{dataset} {split}: TPR and measured FPR]({filename})"]
    evidence = "Full per-seed rates and paired measured FPR: per_seed.csv. " if aggregates else ""
    if grouped_target is None:
        calibration_note = "Thresholds use benign calibration; learned checkpoint selection uses validation."
    else:
        quantile = 100 * (1 - grouped_target)
        calibration_note = (f"Thresholds use the empirical {quantile:g}th percentile of benign calibration scores "
                            f"(calibration target FPR {grouped_target:.2%}). Deep Kernel uses the final scheduled checkpoint.")
    lines += ["", evidence + "Availability: availability.csv.",
              "All compared methods use the same verified locked windows and reference draws within each dataset.",
              "Same nominal calibration target does not prove matched measured FPR. No test threshold adjustment.",
              calibration_note,
              "No unseen-family or cross-dataset transfer claim. Existing datasets are development-exposed benchmarks."]
    return "\n".join(lines) + "\n"


def _permutation_overview(endpoints, count, alpha):
    lines = ["", "## Per-window permutation pilot", "",
             f"The permutation rule uses {count} shuffles per window and alerts at p <= {alpha:g}.",
             "The two single-reference rules use the same first locked reference draw and observed MMD.",
             "The main tables above show the multi-reference percentile rule.", "",
             "| Dataset | Method | Attack fraction | Decision rule | Seeds passing both goals | Unavailable seeds |",
             "|---|---|---:|---|---:|---:|"]
    groups = {}
    for row in endpoints:
        key = row["dataset"], row["method"], row["attacker_fraction"], row["decision_rule"]
        groups.setdefault(key, []).append(row)
    for (dataset, method, fraction, rule), rows in groups.items():
        passed = sum(r["status"] == "reached" for r in rows)
        unavailable = sum(r["status"] == "unavailable" for r in rows)
        lines.append(f"| {dataset} | {method} | {fraction:.0%} | {rule} | {passed}/{len(rows)} | {unavailable} |")
    lines += ["", "Per-seed FPR, TPR and mean scoring time are in `permutation_pilot_per_seed.csv`.",
              "The smallest qualifying windows per seed are in `permutation_pilot_minimum_windows.csv`."]
    return "\n".join(lines) + "\n"


