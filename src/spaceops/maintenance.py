"""Opt-in database retention; dry-run is the default."""

import argparse
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select

from spaceops.database import SessionLocal, initialize_database
from spaceops.models import Alert, DetectorBaseline, DetectorMonitorState, SimulationRun, TelemetryReading


def purge_old_data(older_than_days: int, apply: bool = False) -> dict[str, int]:
    if older_than_days < 1:
        raise ValueError("older_than_days precisa ser pelo menos 1.")
    initialize_database()
    cutoff = datetime.now(timezone.utc) - timedelta(days=older_than_days)
    with SessionLocal() as session:
        old_runs = list(session.scalars(
            select(SimulationRun.run_id)
            .where(SimulationRun.finished_at < cutoff)
            .where(~select(Alert.id).where(Alert.simulation_run_id == SimulationRun.run_id, Alert.status == "active").exists())
        ).all())
        standalone_baseline_keys = (
            select(DetectorBaseline.baseline_key)
            .where(
                DetectorBaseline.simulation_run_id.is_(None),
                DetectorBaseline.training_end_at < cutoff,
                ~select(DetectorMonitorState.baseline_key)
                .where(
                    DetectorMonitorState.baseline_key == DetectorBaseline.baseline_key,
                    DetectorMonitorState.last_timestamp >= cutoff,
                )
                .exists(),
            )
        )
        simulation_baseline_keys = (
            select(DetectorBaseline.baseline_key)
            .where(DetectorBaseline.simulation_run_id.in_(old_runs))
            if old_runs
            else select(DetectorBaseline.baseline_key).where(False)
        )
        counts = {
            "standalone_readings": session.scalar(select(func.count()).select_from(TelemetryReading).where(TelemetryReading.simulation_run_id.is_(None), TelemetryReading.timestamp < cutoff)) or 0,
            "resolved_standalone_alerts": session.scalar(select(func.count()).select_from(Alert).where(Alert.simulation_run_id.is_(None), Alert.status == "resolved", Alert.last_seen < cutoff)) or 0,
            "simulation_runs": len(old_runs),
            "simulation_readings": session.scalar(select(func.count()).select_from(TelemetryReading).where(TelemetryReading.simulation_run_id.in_(old_runs))) if old_runs else 0,
            "simulation_alerts": session.scalar(select(func.count()).select_from(Alert).where(Alert.simulation_run_id.in_(old_runs))) if old_runs else 0,
            "standalone_baselines": session.scalar(select(func.count()).select_from(DetectorBaseline).where(DetectorBaseline.baseline_key.in_(standalone_baseline_keys))) or 0,
            "standalone_monitor_states": session.scalar(select(func.count()).select_from(DetectorMonitorState).where(DetectorMonitorState.baseline_key.in_(standalone_baseline_keys))) or 0,
            "simulation_baselines": session.scalar(select(func.count()).select_from(DetectorBaseline).where(DetectorBaseline.baseline_key.in_(simulation_baseline_keys))) or 0,
            "simulation_monitor_states": session.scalar(select(func.count()).select_from(DetectorMonitorState).where(DetectorMonitorState.baseline_key.in_(simulation_baseline_keys))) or 0,
        }
        if not apply:
            return counts

        session.execute(delete(TelemetryReading).where(TelemetryReading.simulation_run_id.is_(None), TelemetryReading.timestamp < cutoff))
        session.execute(delete(Alert).where(Alert.simulation_run_id.is_(None), Alert.status == "resolved", Alert.last_seen < cutoff))
        session.execute(delete(DetectorMonitorState).where(DetectorMonitorState.baseline_key.in_(standalone_baseline_keys)))
        session.execute(delete(DetectorBaseline).where(DetectorBaseline.baseline_key.in_(standalone_baseline_keys)))
        if old_runs:
            session.execute(delete(DetectorMonitorState).where(DetectorMonitorState.baseline_key.in_(simulation_baseline_keys)))
            session.execute(delete(DetectorBaseline).where(DetectorBaseline.baseline_key.in_(simulation_baseline_keys)))
            session.execute(delete(TelemetryReading).where(TelemetryReading.simulation_run_id.in_(old_runs)))
            session.execute(delete(Alert).where(Alert.simulation_run_id.in_(old_runs)))
            session.execute(delete(SimulationRun).where(SimulationRun.run_id.in_(old_runs)))
        session.commit()
        return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspeciona ou aplica a retenção de dados SpaceOps.")
    parser.add_argument("--older-than-days", type=int, default=90)
    parser.add_argument("--apply", action="store_true", help="Apaga os dados elegíveis. Sem esta opção, somente informa o que seria removido.")
    args = parser.parse_args()
    counts = purge_old_data(args.older_than_days, apply=args.apply)
    action = "Removidos" if args.apply else "Elegíveis para remoção (dry-run)"
    print(f"{action}: cutoff de {args.older_than_days} dias")
    for kind, count in counts.items():
        print(f"- {kind}: {count}")
    if not args.apply:
        print("Nada foi apagado. Acrescente --apply somente depois de revisar a contagem.")


if __name__ == "__main__":
    main()
