"""Compare rule-based anomaly detectors with a nominal-only Isolation Forest.

Run after installing the optional dependencies:
    python -m pip install -e ".[experiments]"
    python -m experiments.benchmark --seeds 7 13 29
"""

import argparse
import csv
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path
from statistics import mean, median, pstdev
from typing import Iterable

from spaceops.detection import (
    CONTROL_CHART_STABLE_METRICS,
    MIN_CALIBRATION_SAMPLES,
    ControlChartState,
    baseline_key_for,
    control_chart_step,
    estimate_baseline,
    get_operational_limits,
)
from spaceops.schemas import ReadingInput
from spaceops.simulator import generate_readings


SCENARIOS = ("normal", "overheating", "voltage_drop", "sensor_stuck", "comm_loss", "gradual_degradation")
METHODS = ("hard_limits", "robust_rules_mad", "ewma_cusum", "isolation_forest")


def rule_predictions(
    readings: list[ReadingInput],
    include_robust_rules: bool,
    include_control_charts: bool = False,
    initial_readings: list[ReadingInput] | None = None,
    calibration_readings: list[ReadingInput] | None = None,
    control_chart_metrics: set[str] | frozenset[str] | None = None,
) -> list[bool]:
    """Mirror service rules with a frozen training segment and sequential state."""
    histories: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    for initial in initial_readings or []:
        if initial.value is not None:
            histories[(initial.spacecraft_id, initial.component, initial.metric)].append(float(initial.value))

    calibration_groups: dict[str, list[ReadingInput]] = defaultdict(list)
    calibration_source = calibration_readings if calibration_readings is not None else initial_readings
    for sample in sorted(calibration_source or [], key=lambda item: item.timestamp):
        if sample.value is None or sample.is_injected_fault or sample.is_anomaly is True:
            continue
        calibration_groups[baseline_key_for(sample)].append(sample)
    baselines: dict[str, tuple[float, float, datetime]] = {}
    for key, samples in calibration_groups.items():
        if len(samples) < MIN_CALIBRATION_SAMPLES:
            continue
        center, sigma, _ = estimate_baseline(
            (float(sample.value) for sample in samples), samples[0].metric
        )
        baselines[key] = (center, sigma, samples[-1].timestamp)

    chart_states: dict[str, ControlChartState] = {}
    predictions: list[bool] = []
    for reading in readings:
        value = reading.value
        key = (reading.spacecraft_id, reading.component, reading.metric)
        prior = histories[key]
        window = prior[-60:]
        low, high = get_operational_limits(
            reading.subsystem, reading.component, reading.operating_mode, reading.metric
        )
        anomalous = value is not None and (
            (low is not None and value < low) or (high is not None and value > high)
        )
        if value is not None and not anomalous and include_robust_rules:
            if len(window) >= 4 and all(old == value for old in window[-4:]):
                anomalous = True
            elif len(window) >= 10:
                robust_window = window[-30:]
                center = median(robust_window)
                mad = median(abs(old - center) for old in robust_window)
                anomalous = mad > 0 and abs(value - center) > 6 * 1.4826 * mad
        if (
            value is not None
            and include_control_charts
            and (control_chart_metrics is None or reading.metric in control_chart_metrics)
        ):
            key = baseline_key_for(reading)
            baseline = baselines.get(key)
            if baseline is not None and reading.timestamp > baseline[2]:
                state, findings = control_chart_step(
                    baseline[0], baseline[1], float(value), reading.metric,
                    chart_states.get(key),
                )
                chart_states[key] = state
                if not anomalous and findings:
                    anomalous = True
        predictions.append(anomalous)
        if value is not None:
            prior.append(value)
    return predictions


def feature_rows(
    readings: Iterable[ReadingInput],
    initial_readings: Iterable[ReadingInput] | None = None,
) -> dict[str, list[list[float]]]:
    """Create per-metric features: value, delta, short-window noise, repeat streak."""
    histories: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    features: dict[str, list[list[float]]] = defaultdict(list)
    for initial in initial_readings or []:
        if initial.value is not None:
            histories[(initial.spacecraft_id, initial.component, initial.metric)].append(float(initial.value))
    for reading in readings:
        if reading.value is None:
            continue
        key = (reading.spacecraft_id, reading.component, reading.metric)
        prior = histories[key]
        value = float(reading.value)
        recent = (prior + [value])[-5:]
        streak = 1
        for old in reversed(prior):
            if old != value:
                break
            streak += 1
        delta = value - prior[-1] if prior else 0.0
        noise = pstdev(recent) if len(recent) > 1 else 0.0
        features[reading.metric].append([value, delta, noise, float(streak)])
        prior.append(value)
    return features


def fit_isolation_forests(
    training: dict[str, list[list[float]]],
    validation_scores: dict[str, list[list[float]]],
    random_state: int,
    validation_false_alarm_budget: float = 0.01,
):
    try:
        import numpy as np
        from sklearn.ensemble import IsolationForest
        from sklearn.preprocessing import StandardScaler
    except ImportError as exc:
        raise RuntimeError('Instale as dependências experimentais: pip install -e ".[experiments]"') from exc

    models = {}
    for metric, rows in training.items():
        scaler = StandardScaler().fit(rows)
        classifier = IsolationForest(
            n_estimators=200,
            contamination="auto",
            random_state=random_state,
            n_jobs=-1,
        ).fit(scaler.transform(rows))
        calibration = validation_scores.get(metric, [])
        if not calibration:
            raise ValueError(f"Sem dados nominais de validação para a métrica {metric}.")
        calibration_scores = -classifier.decision_function(scaler.transform(calibration))
        cutoff = float(np.quantile(calibration_scores, 1.0 - validation_false_alarm_budget))
        models[metric] = (scaler, classifier, cutoff)
    return models


def train_isolation_forests(
    training_seeds: list[int],
    validation_seeds: list[int],
    count: int,
    random_state: int,
    validation_false_alarm_budget: float = 0.01,
):
    training: dict[str, list[list[float]]] = defaultdict(list)
    validation: dict[str, list[list[float]]] = defaultdict(list)
    for seed in training_seeds:
        nominal = generate_readings("normal", count=count, seed=seed)
        for metric, rows in feature_rows(nominal).items():
            training[metric].extend(rows)
    for seed in validation_seeds:
        nominal = generate_readings("normal", count=count, seed=seed)
        for metric, rows in feature_rows(nominal).items():
            validation[metric].extend(rows)
    return fit_isolation_forests(training, validation, random_state, validation_false_alarm_budget)


def isolation_forest_predictions(
    readings: list[ReadingInput],
    models,
    initial_readings: list[ReadingInput] | None = None,
) -> list[bool]:
    features = feature_rows(readings, initial_readings=initial_readings)
    grouped_predictions: dict[str, list[bool]] = {}
    for metric, rows in features.items():
        scaler, classifier, cutoff = models[metric]
        anomaly_scores = -classifier.decision_function(scaler.transform(rows))
        grouped_predictions[metric] = [float(score) > cutoff for score in anomaly_scores]

    offsets: dict[str, int] = defaultdict(int)
    predictions = []
    for reading in readings:
        if reading.value is None:
            predictions.append(False)
        else:
            index = offsets[reading.metric]
            predictions.append(grouped_predictions[reading.metric][index])
            offsets[reading.metric] += 1
    return predictions


def calculate_metrics(readings: list[ReadingInput], predictions: list[bool]) -> dict:
    truth = [reading.is_anomaly if reading.is_anomaly is not None else reading.is_injected_fault for reading in readings]
    tp = sum(expected and predicted for expected, predicted in zip(truth, predictions))
    fp = sum(not expected and predicted for expected, predicted in zip(truth, predictions))
    tn = sum(not expected and not predicted for expected, predicted in zip(truth, predictions))
    fn = sum(expected and not predicted for expected, predicted in zip(truth, predictions))
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = None if precision is None or recall is None else (2 * precision * recall / (precision + recall) if precision + recall else 0.0)
    false_alarm_rate = fp / (fp + tn) if fp + tn else None

    fault_times = [reading.timestamp for reading, anomaly in zip(readings, truth) if anomaly]
    first_fault = min(fault_times) if fault_times else None
    detected_times = [
        reading.timestamp
        for reading, predicted in zip(readings, predictions)
        for anomaly in [reading.is_anomaly if reading.is_anomaly is not None else reading.is_injected_fault]
        if predicted and anomaly
    ]
    latency = (min(detected_times) - first_fault).total_seconds() if first_fault and detected_times else None
    timestamps = {reading.timestamp for reading in readings}
    duration_hours = max(len(timestamps) - 1, 1) / 3600
    stream_keys = {(reading.spacecraft_id, reading.component, reading.metric) for reading in readings}
    previous_by_stream: dict[tuple[str, str, str], tuple[datetime, bool]] = {}
    false_alarm_episodes = 0
    for reading, predicted in zip(readings, predictions):
        key = (reading.spacecraft_id, reading.component, reading.metric)
        is_anomaly = reading.is_anomaly if reading.is_anomaly is not None else reading.is_injected_fault
        false_alarm = predicted and not is_anomaly
        previous = previous_by_stream.get(key)
        if false_alarm and (
            previous is None
            or not previous[1]
            or (reading.timestamp - previous[0]).total_seconds() > 1.5
        ):
            false_alarm_episodes += 1
        previous_by_stream[key] = (reading.timestamp, false_alarm)
    false_alarms_per_stream_hour = false_alarm_episodes / (duration_hours * max(len(stream_keys), 1))
    return {
        "true_positives": tp,
        "false_positives": fp,
        "true_negatives": tn,
        "false_negatives": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "false_alarm_rate": false_alarm_rate,
        "false_alarm_episodes": false_alarm_episodes,
        "false_alarms_per_stream_hour": false_alarms_per_stream_hour,
        "detection_latency_seconds": latency,
    }


def run_benchmark(
    seeds: list[int],
    count: int,
    training_seeds: list[int],
    validation_seeds: list[int] | None = None,
    validation_false_alarm_budget: float = 0.01,
) -> list[dict]:
    validation_seeds = validation_seeds or list(range(200, 210))
    overlapping = set(seeds) & (set(training_seeds) | set(validation_seeds))
    if overlapping or set(training_seeds) & set(validation_seeds):
        raise ValueError("As sementes de treino, validação e teste precisam ser independentes.")
    if not 0.0 < validation_false_alarm_budget < 0.5:
        raise ValueError("O orçamento de falsos alarmes deve estar entre 0 e 0,5.")
    models = train_isolation_forests(
        training_seeds,
        validation_seeds,
        count=count,
        random_state=training_seeds[0],
        validation_false_alarm_budget=validation_false_alarm_budget,
    )
    calibration_readings: list[ReadingInput] = []
    calibration_start = datetime(2000, 1, 1, tzinfo=timezone.utc)
    calibration_count = count
    for seed_index, seed in enumerate(validation_seeds):
        nominal = generate_readings("normal", count=calibration_count, seed=seed)
        calibration_readings.extend(
            sample.model_copy(update={
                "timestamp": calibration_start + timedelta(
                    seconds=seed_index * (calibration_count + 1) + reading_index // 7
                )
            })
            for reading_index, sample in enumerate(nominal)
        )
    results = []
    for scenario in SCENARIOS:
        for seed in seeds:
            readings = generate_readings(scenario, count=count, seed=seed)
            detector_predictions = {
                "hard_limits": rule_predictions(readings, include_robust_rules=False),
                "robust_rules_mad": rule_predictions(readings, include_robust_rules=True),
                "ewma_cusum": rule_predictions(
                    readings, include_robust_rules=True, include_control_charts=True,
                    calibration_readings=calibration_readings,
                    control_chart_metrics=CONTROL_CHART_STABLE_METRICS,
                ),
                "isolation_forest": isolation_forest_predictions(readings, models),
            }
            for method, predictions in detector_predictions.items():
                results.append({
                    "scenario": scenario,
                    "seed": seed,
                    "method": method,
                    "samples": len(readings),
                    "validation_false_alarm_budget": validation_false_alarm_budget,
                    **calculate_metrics(readings, predictions),
                })
    return results


def write_results(results: list[dict], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows(results)


def bootstrap_mean_ci(values: list[float], seed: int = 7, iterations: int = 3000) -> tuple[float, float]:
    if not values:
        return float("nan"), float("nan")
    import numpy as np

    array = np.asarray(values, dtype=float)
    rng = np.random.default_rng(seed)
    samples = rng.choice(array, size=(iterations, len(array)), replace=True).mean(axis=1)
    low, high = np.quantile(samples, [0.025, 0.975])
    return float(low), float(high)


def summarize_results(results: list[dict]) -> list[dict]:
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in results:
        grouped[(row["scenario"], row["method"])].append(row)
    summary = []
    metrics = ("precision", "recall", "f1", "false_alarm_rate", "false_alarms_per_stream_hour", "detection_latency_seconds")
    for (scenario, method), rows in sorted(grouped.items()):
        entry = {"scenario": scenario, "method": method, "seeds": len(rows)}
        for metric in metrics:
            values = [float(row[metric]) for row in rows if row[metric] is not None]
            low, high = bootstrap_mean_ci(values, seed=sum(map(ord, scenario + method + metric)))
            entry[f"{metric}_mean"] = mean(values) if values else None
            entry[f"{metric}_ci95_low"] = low if values else None
            entry[f"{metric}_ci95_high"] = high if values else None
        summary.append(entry)
    return summary


def paired_f1_comparisons(results: list[dict]) -> list[dict]:
    paired: dict[str, dict[tuple[str, int], dict[str, float]]] = defaultdict(lambda: defaultdict(dict))
    for row in results:
        if row["f1"] is not None:
            paired[row["scenario"]][(row["scenario"], row["seed"])][row["method"]] = float(row["f1"])
    comparisons = []
    for scenario, cases in sorted(paired.items()):
        methods = sorted({method for case in cases.values() for method in case})
        for baseline, method in combinations(methods, 2):
            deltas = [case[method] - case[baseline] for case in cases.values() if method in case and baseline in case]
            if not deltas:
                continue
            low, high = bootstrap_mean_ci(deltas, seed=sum(map(ord, scenario + method)))
            comparisons.append({
                "scenario": scenario,
                "baseline": baseline,
                "method": method,
                "paired_seeds": len(deltas),
                "mean_f1_delta": mean(deltas),
                "ci95_low": low,
                "ci95_high": high,
                "ci_excludes_zero": low > 0.0 or high < 0.0,
            })
    return comparisons


def print_summary(summary: list[dict]) -> None:
    print("scenario,method,f1_mean,IC95%,false_alarms/stream-hour_mean,latency_seconds_mean,seeds")
    for row in summary:
        def display(field):
            value = row.get(field)
            return "n/a" if value is None else f"{value:.3f}"
        interval = f"[{display('f1_ci95_low')}, {display('f1_ci95_high')}]"
        print(f"{row['scenario']},{row['method']},{display('f1_mean')},{interval},{display('false_alarms_per_stream_hour_mean')},{display('detection_latency_seconds_mean')},{row['seeds']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark de anomalias com treino, calibração e teste separados.")
    parser.add_argument("--seeds", nargs="+", type=int, default=list(range(300, 330)), help="30 sementes de teste independentes por padrão.")
    parser.add_argument("--training-seeds", nargs="+", type=int, default=list(range(100, 120)), help="Sementes nominais usadas somente no treino.")
    parser.add_argument("--validation-seeds", nargs="+", type=int, default=list(range(200, 210)), help="Sementes nominais usadas somente para calibrar a taxa-alvo de falsos alarmes.")
    parser.add_argument("--validation-false-alarm-budget", type=float, default=0.01, help="Taxa de alarmes falsos-alvo na validação nominal (1%% por padrão).")
    parser.add_argument("--count", type=int, default=90, help="Passos por cenário e semente.")
    parser.add_argument("--output", type=Path, default=Path("reports/benchmark_results.csv"))
    parser.add_argument("--summary-output", type=Path, default=Path("reports/benchmark_summary.csv"))
    parser.add_argument("--comparison-output", type=Path, default=Path("reports/benchmark_f1_comparisons.csv"))
    args = parser.parse_args()
    results = run_benchmark(args.seeds, args.count, args.training_seeds, args.validation_seeds, args.validation_false_alarm_budget)
    summary = summarize_results(results)
    comparisons = paired_f1_comparisons(results)
    write_results(results, args.output)
    write_results(summary, args.summary_output)
    write_results(comparisons, args.comparison_output)
    print_summary(summary)
    print("\nComparações pareadas de F1; IC95% que exclui zero indica diferença no bootstrap:")
    for row in comparisons:
            print(f"{row['scenario']},{row['method']},delta_F1={row['mean_f1_delta']:.3f},IC95%=[{row['ci95_low']:.3f},{row['ci95_high']:.3f}],exclui_zero={row['ci_excludes_zero']}")
    print(f"\nCSV por execução: {args.output.resolve()}")
    print(f"CSV de resumo: {args.summary_output.resolve()}")
    print(f"CSV de comparações: {args.comparison_output.resolve()}")


if __name__ == "__main__":
    main()
