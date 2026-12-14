"""Adapter for the public NASA SMAP/MSL Telemanom benchmark files."""

from __future__ import annotations

import ast
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from spaceops.schemas import ReadingInput


DATASET_NAME = "NASA SMAP/MSL Telemanom"


@dataclass(frozen=True)
class TelemanomChannel:
    spacecraft: str
    channel_id: str
    feature_index: int
    training: list[ReadingInput]
    test: list[ReadingInput]
    anomaly_sequences: list[tuple[int, int]]


def _resolve_data_root(data_root: Path) -> Path:
    data_root = data_root.resolve()
    if (data_root / "train").is_dir() and (data_root / "test").is_dir():
        return data_root
    nested = data_root / "data"
    if (nested / "train").is_dir() and (nested / "test").is_dir():
        return nested
    raise FileNotFoundError("Esperava pastas train/ e test/ no diretório do Telemanom ou em data/.")


def _values(path: Path, feature_index: int = 0) -> np.ndarray:
    values = np.load(path, allow_pickle=False)
    if values.ndim == 1:
        if feature_index != 0:
            raise ValueError(f"{path} possui um único recurso; feature-index precisa ser 0.")
        return values.astype(float)
    if values.ndim != 2 or values.shape[1] < 1:
        raise ValueError(f"Formato inválido para {path}: esperado (passos, features).")
    if feature_index < 0 or feature_index >= values.shape[1]:
        raise ValueError(f"feature-index {feature_index} fora do intervalo 0..{values.shape[1] - 1} em {path}.")
    return values[:, feature_index].astype(float)


def load_channel(data_root: Path, channel_id: str, feature_index: int = 0) -> TelemanomChannel:
    """Read one selected feature and inclusive test anomaly intervals.

    Telemanom timestamps are anonymized, so the adapter creates a relative
    one-second UTC index solely to maintain ordered time-series semantics. The
    selected feature remains scaled and is never assigned a physical unit.
    """
    root = _resolve_data_root(data_root)
    labels_file = root / "labeled_anomalies.csv"
    if not labels_file.is_file():
        labels_file = root.parent / "labeled_anomalies.csv"
    if not labels_file.is_file():
        raise FileNotFoundError("Não encontrei labeled_anomalies.csv no diretório do dataset.")

    with labels_file.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    metadata = next((row for row in rows if (row.get("chan_id") or row.get("channel_id")) == channel_id), None)
    if metadata is None:
        raise ValueError(f"Canal {channel_id!r} não encontrado em {labels_file}.")

    spacecraft = metadata["spacecraft"].upper()
    training_values = _values(root / "train" / f"{channel_id}.npy", feature_index)
    test_values = _values(root / "test" / f"{channel_id}.npy", feature_index)
    sequences = ast.literal_eval(metadata.get("anomaly_sequences") or "[]")
    anomaly_sequences = [(int(start), int(end)) for start, end in sequences]
    for start, end in anomaly_sequences:
        if start < 0 or end < start or end >= len(test_values):
            raise ValueError(f"Intervalo de anomalia [{start}, {end}] fora do canal de teste ({len(test_values)} passos).")

    declared_length = metadata.get("num_values")
    if declared_length and int(declared_length) != len(test_values):
        raise ValueError(f"O metadata declara {declared_length} amostras, mas {channel_id} tem {len(test_values)}.")

    train_start = datetime(2000, 1, 1, tzinfo=timezone.utc)
    test_start = train_start + timedelta(seconds=len(training_values))
    common = {
        "spacecraft_id": spacecraft,
        "subsystem": "TELEMANOM",
        "component": channel_id,
        "metric": "telemetry_value",
        "unit": "scaled",
        "operating_mode": "unknown",
        "data_origin": "public_dataset",
        "source_dataset": DATASET_NAME,
        "source_channel": f"{channel_id}:feature-{feature_index}",
    }
    training = [
        ReadingInput(timestamp=train_start + timedelta(seconds=index), value=float(value) if np.isfinite(value) else None, is_anomaly=False, **common)
        for index, value in enumerate(training_values)
    ]
    labels = np.zeros(len(test_values), dtype=bool)
    for start, end in anomaly_sequences:
        labels[start : end + 1] = True
    test = [
        ReadingInput(timestamp=test_start + timedelta(seconds=index), value=float(value) if np.isfinite(value) else None, is_anomaly=bool(labels[index]), **common)
        for index, value in enumerate(test_values)
    ]
    return TelemanomChannel(spacecraft, channel_id, feature_index, training, test, anomaly_sequences)
