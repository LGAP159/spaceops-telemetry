"""Evaluate classical detectors on a held-out NASA SMAP/MSL channel."""

import argparse
from pathlib import Path

from experiments.benchmark import (
    calculate_metrics,
    feature_rows,
    fit_isolation_forests,
    isolation_forest_predictions,
    rule_predictions,
    write_results,
)
from experiments.telemanom import load_channel


def event_recall(predictions: list[bool], sequences: list[tuple[int, int]]) -> float | None:
    if not sequences:
        return None
    detected = sum(any(predictions[start : end + 1]) for start, end in sequences)
    return detected / len(sequences)


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark de canal público NASA SMAP/MSL Telemanom.")
    parser.add_argument("--data-root", type=Path, required=True, help="Pasta com train/, test/ e labeled_anomalies.csv.")
    parser.add_argument("--channel", required=True, help="ID de canal presente no dataset, por exemplo S-1 ou P-1.")
    parser.add_argument("--feature-index", type=int, default=0, help="Coluna do array .npy a avaliar (padrão: 0).")
    parser.add_argument("--validation-false-alarm-budget", type=float, default=0.01)
    parser.add_argument("--output", type=Path, default=Path("reports/telemanom_results.csv"))
    args = parser.parse_args()
    if not 0.0 < args.validation_false_alarm_budget < 0.5:
        raise ValueError("O orçamento de falsos alarmes deve estar entre 0 e 0,5.")
    channel = load_channel(args.data_root, args.channel, args.feature_index)

    split = int(len(channel.training) * 0.8)
    training = channel.training[:split]
    validation = channel.training[split:]
    models = fit_isolation_forests(
        feature_rows(training),
        feature_rows(validation, initial_readings=training),
        random_state=7,
        validation_false_alarm_budget=args.validation_false_alarm_budget,
    )
    predictions = {
        "robust_rules_mad": rule_predictions(channel.test, include_robust_rules=True, initial_readings=training),
        "ewma_cusum": rule_predictions(
            channel.test, include_robust_rules=True, include_control_charts=True,
            initial_readings=training, calibration_readings=validation,
        ),
        "isolation_forest": isolation_forest_predictions(channel.test, models, initial_readings=channel.training),
    }
    output_rows = []
    print(f"dataset={channel.spacecraft} channel={channel.channel_id} feature_index={channel.feature_index} origin=public_dataset")
    print(f"train_steps={len(training)} validation_steps={len(validation)} test_steps={len(channel.test)} events={len(channel.anomaly_sequences)}")
    print("method,precision,recall,F1,event_recall,false_alarms_per_stream_hour,latency_seconds")
    for method, predicted in predictions.items():
        metrics = calculate_metrics(channel.test, predicted)
        row = {
            "dataset": "NASA SMAP/MSL Telemanom",
            "spacecraft": channel.spacecraft,
            "channel": channel.channel_id,
            "feature_index": channel.feature_index,
            "method": method,
            "origin": "public_dataset",
            "train_steps": len(training),
            "validation_steps": len(validation),
            "test_steps": len(channel.test),
            "anomaly_events": len(channel.anomaly_sequences),
            "validation_false_alarm_budget": args.validation_false_alarm_budget,
            "event_recall": event_recall(predicted, channel.anomaly_sequences),
            **metrics,
        }
        output_rows.append(row)
        print(
            f"{method},{metrics['precision']},{metrics['recall']},{metrics['f1']},"
            f"{row['event_recall']},{metrics['false_alarms_per_stream_hour']},"
            f"{metrics['detection_latency_seconds']}"
        )
    write_results(output_rows, args.output)
    print(f"Resultado salvo em {args.output.resolve()}")
    print("Os timestamps são relativos de 1 Hz; valores normalizados não são unidades físicas.")


if __name__ == "__main__":
    main()
