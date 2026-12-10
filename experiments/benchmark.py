"""Compare rule-based anomaly detectors with a nominal-only Isolation Forest.

Run after installing the optional dependencies:
    python -m pip install -e ".[experiments]"
    python -m experiments.benchmark --seeds 7 13 29
"""

import argparse
import csv
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean, median, pstdev
from typing import Iterable

from spaceops.detection import LIMITS
from spaceops.schemas import ReadingInput
from spaceops.simulator import generate_readings


SCENARIOS = ("normal", "overheating", "voltage_drop", "sensor_stuck", "comm_loss", "gradual_degradation")
METHODS = ("hard_limits", "robust_rules_mad", "isolation_forest")


def rule_predictions(readings: list[ReadingInput], include_robust_rules: bool) -> list[bool]:
    """Mirror the service rules without a database for offline evaluation."""
    histories: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    predictions: list[bool] = []
    for reading in readings:
        value = reading.value
        key = (reading.spacecraft_id, reading.component, reading.metric)
        prior = histories[key]
        low, high = LIMITS.get(reading.metric, (None, None))
        anomalous = value is not None and (
            (low is not None and value < low) or (high is not None and value > high)
        )
        if value is not None and not anomalous and include_robust_rules:
            if len(prior) >= 4 and all(old == value for old in prior[-4:]):
                anomalous = True
            elif len(prior) >= 10:
                window = prior[-30:]
                center = median(window)
                mad = median(abs(old - center) for old in window)
                anomalous = mad > 0 and abs(value - center) > 6 * 1.4826 * mad
        predictions.append(anomalous)
        if value is not None:
            prior.append(value)
    return predictions


def feature_rows(readings: Iterable[ReadingInput]) -> dict[str, list[list[float]]]:
    """Create per-metric features: value, delta, short-window noise, repeat streak."""
    histories: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    features: dict[str, list[list[float]]] = defaultdict(list)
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


def train_isolation_forests(training_seeds: list[int], count: int, random_state: int):
    try:
        from sklearn.ensemble import IsolationForest
        from sklearn.preprocessing import StandardScaler
    except ImportError as exc:
        raise RuntimeError('Instale as dependências experimentais: pip install -e ".[experiments]"') from exc

    training: dict[str, list[list[float]]] = defaultdict(list)
    for seed in training_seeds:
        nominal = generate_readings("normal", count=count, seed=seed)
        for metric, rows in feature_rows(nominal).items():
            training[metric].extend(rows)

    models = {}
    for metric, rows in training.items():
        scaler = StandardScaler().fit(rows)
        classifier = IsolationForest(
            n_estimators=200,
            contamination=0.01,
            random_state=random_state,
            n_jobs=-1,
        ).fit(scaler.transform(rows))
        models[metric] = (scaler, classifier)
    return models


def isolation_forest_predictions(readings: list[ReadingInput], models) -> list[bool]:
    features = feature_rows(readings)
    grouped_predictions: dict[str, list[bool]] = {}
    for metric, rows in features.items():
        scaler, classifier = models[metric]
        grouped_predictions[metric] = [value == -1 for value in classifier.predict(scaler.transform(rows))]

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
    truth = [reading.is_injected_fault for reading in readings]
    tp = sum(expected and predicted for expected, predicted in zip(truth, predictions))
    fp = sum(not expected and predicted for expected, predicted in zip(truth, predictions))
    tn = sum(not expected and not predicted for expected, predicted in zip(truth, predictions))
    fn = sum(expected and not predicted for expected, predicted in zip(truth, predictions))
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = None if precision is None or recall is None else (2 * precision * recall / (precision + recall) if precision + recall else 0.0)
    false_alarm_rate = fp / (fp + tn) if fp + tn else None

    fault_times = [reading.timestamp for reading in readings if reading.is_injected_fault]
    first_fault = min(fault_times) if fault_times else None
    detected_times = [
        reading.timestamp
        for reading, predicted in zip(readings, predictions)
        if predicted and reading.is_injected_fault
    ]
    latency = (min(detected_times) - first_fault).total_seconds() if first_fault and detected_times else None
    timestamps = {reading.timestamp for reading in readings}
    duration_hours = max(len(timestamps) - 1, 1) / 3600
    stream_keys = {(reading.spacecraft_id, reading.component, reading.metric) for reading in readings}
    previous_by_stream: dict[tuple[str, str, str], tuple[datetime, bool]] = {}
    false_alarm_episodes = 0
    for reading, predicted in zip(readings, predictions):
        key = (reading.spacecraft_id, reading.component, reading.metric)
        false_alarm = predicted and not reading.is_injected_fault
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


def run_benchmark(seeds: list[int], count: int, training_seeds: list[int]) -> list[dict]:
    models = train_isolation_forests(training_seeds, count=max(count, 180), random_state=training_seeds[0])
    results = []
    for scenario in SCENARIOS:
        for seed in seeds:
            readings = generate_readings(scenario, count=count, seed=seed)
            detector_predictions = {
                "hard_limits": rule_predictions(readings, include_robust_rules=False),
                "robust_rules_mad": rule_predictions(readings, include_robust_rules=True),
                "isolation_forest": isolation_forest_predictions(readings, models),
            }
            for method, predictions in detector_predictions.items():
                results.append({
                    "scenario": scenario,
                    "seed": seed,
                    "method": method,
                    "samples": len(readings),
                    **calculate_metrics(readings, predictions),
                })
    return results


def write_results(results: list[dict], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows(results)


def print_summary(results: list[dict]) -> None:
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in results:
        grouped[(row["scenario"], row["method"])].append(row)
    print("scenario,method,precision,recall,f1,false_alarms/stream-hour,latency_seconds")
    for (scenario, method), rows in sorted(grouped.items()):
        def avg(field):
            values = [row[field] for row in rows if row[field] is not None]
            return f"{mean(values):.3f}" if values else "n/a"
        print(f"{scenario},{method},{avg('precision')},{avg('recall')},{avg('f1')},{avg('false_alarms_per_stream_hour')},{avg('detection_latency_seconds')}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark regras de telemetria e Isolation Forest.")
    parser.add_argument("--seeds", nargs="+", type=int, default=[7, 13, 29], help="Sementes usadas para cada cenário.")
    parser.add_argument("--training-seeds", nargs="+", type=int, default=[101, 103, 107, 109], help="Sementes nominais usadas para treinar o Isolation Forest.")
    parser.add_argument("--count", type=int, default=90, help="Passos por cenário e semente.")
    parser.add_argument("--output", type=Path, default=Path("reports/benchmark_results.csv"))
    args = parser.parse_args()
    results = run_benchmark(args.seeds, args.count, args.training_seeds)
    write_results(results, args.output)
    print_summary(results)
    print(f"\nCSV salvo em: {args.output.resolve()}")


if __name__ == "__main__":
    main()
