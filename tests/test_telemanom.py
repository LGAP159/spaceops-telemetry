import csv

import pytest

np = pytest.importorskip("numpy")

from experiments.telemanom import load_channel


def test_public_dataset_adapter_selects_requested_feature_without_physical_units(tmp_path):
    root = tmp_path / "telemanom"
    (root / "train").mkdir(parents=True)
    (root / "test").mkdir()
    np.save(root / "train" / "S-1.npy", np.array([[1.0, 10.0], [2.0, 20.0]]))
    np.save(root / "test" / "S-1.npy", np.array([[3.0, 30.0], [4.0, 40.0], [5.0, 50.0]]))
    with (root / "labeled_anomalies.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["chan_id", "spacecraft", "anomaly_sequences", "num_values"])
        writer.writeheader()
        writer.writerow({"chan_id": "S-1", "spacecraft": "SMAP", "anomaly_sequences": "[(1, 1)]", "num_values": "3"})

    channel = load_channel(root, "S-1", feature_index=1)

    assert channel.feature_index == 1
    assert [reading.value for reading in channel.training] == [10.0, 20.0]
    assert [reading.value for reading in channel.test] == [30.0, 40.0, 50.0]
    assert channel.test[0].unit == "scaled"
    assert channel.test[0].source_channel == "S-1:feature-1"
    assert [reading.is_anomaly for reading in channel.test] == [False, True, False]


def test_public_dataset_adapter_rejects_feature_index_outside_channel(tmp_path):
    root = tmp_path / "telemanom"
    (root / "train").mkdir(parents=True)
    (root / "test").mkdir()
    np.save(root / "train" / "S-1.npy", np.array([[1.0, 10.0]]))
    np.save(root / "test" / "S-1.npy", np.array([[3.0, 30.0]]))
    with (root / "labeled_anomalies.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["chan_id", "spacecraft", "anomaly_sequences", "num_values"])
        writer.writeheader()
        writer.writerow({"chan_id": "S-1", "spacecraft": "SMAP", "anomaly_sequences": "[]", "num_values": "1"})

    with pytest.raises(ValueError, match="fora do intervalo"):
        load_channel(root, "S-1", feature_index=2)
