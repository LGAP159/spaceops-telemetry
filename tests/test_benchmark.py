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
