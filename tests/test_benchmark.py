from datetime import datetime, timedelta, timezone

from experiments.benchmark import calculate_metrics, rule_predictions
from spaceops.schemas import ReadingInput


def test_robust_rules_detect_a_stuck_sensor():
    start = datetime.now(timezone.utc)
    readings = [
        ReadingInput(
            timestamp=start + timedelta(seconds=offset), spacecraft_id="TEST", subsystem="THERMAL",
            component="OBC", metric="temperature_c", value=28.4, unit="degC",
            is_injected_fault=offset >= 2,
        )
        for offset in range(8)
    ]

    predictions = rule_predictions(readings, include_robust_rules=True)

    assert predictions[:4] == [False, False, False, False]
    assert predictions[4:]
    score = calculate_metrics(readings, predictions)
    assert score["true_positives"] == 4
    assert score["false_positives"] == 0


def test_control_charts_need_a_separate_calibration_segment():
    start = datetime.now(timezone.utc)
    def reading(timestamp, value):
        return ReadingInput(
            timestamp=timestamp, spacecraft_id="TEST", subsystem="THERMAL", component="OBC",
            metric="temperature_c", value=value, unit="degC", data_origin="operational",
        )

    calibration = [reading(start - timedelta(seconds=10 - offset), 28.0) for offset in range(10)]
    evaluation = [reading(start + timedelta(seconds=offset), 28.0 if offset == 0 else 29.5) for offset in range(4)]

    without_calibration = rule_predictions(evaluation, include_robust_rules=False, include_control_charts=True)
    with_calibration = rule_predictions(
        evaluation, include_robust_rules=False, include_control_charts=True,
        calibration_readings=calibration,
    )

    assert without_calibration == [False, False, False, False]
    assert with_calibration[0] is False
    assert any(with_calibration[1:])
