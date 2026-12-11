import os
from uuid import uuid4

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker


DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./spaceops.db")
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def initialize_database() -> None:
    # Import models so SQLAlchemy registers their tables before create_all.
    from spaceops import models  # noqa: F401

    Base.metadata.create_all(bind=engine)

    # Safe additive migration for databases created by earlier MVP versions.
    # Existing readings stay intact; their provenance becomes `unknown`.
    additions_by_table = {
        "telemetry_readings": {
            "simulation_run_id": "VARCHAR(36)",
            "is_anomaly": "BOOLEAN",
            "operating_mode": "VARCHAR(80) NOT NULL DEFAULT 'nominal'",
            "data_origin": "VARCHAR(30) NOT NULL DEFAULT 'unknown'",
            "source_dataset": "VARCHAR(100)",
            "source_channel": "VARCHAR(80)",
        },
        "alerts": {
            "simulation_run_id": "VARCHAR(36)",
            "operating_mode": "VARCHAR(80) NOT NULL DEFAULT 'nominal'",
            "data_origin": "VARCHAR(30) NOT NULL DEFAULT 'unknown'",
            "source_dataset": "VARCHAR(100)",
            "source_channel": "VARCHAR(80)",
            "correlation_id": "VARCHAR(36)",
            "resolved_at": "TIMESTAMP",
            "resolution_reason": "VARCHAR(200)",
        },
        "simulation_runs": {
            "operating_mode": "VARCHAR(80) NOT NULL DEFAULT 'nominal'",
            "data_origin": "VARCHAR(30) NOT NULL DEFAULT 'synthetic'",
            "source_dataset": "VARCHAR(100)",
        },
    }
    inspector = inspect(engine)
    additions: list[tuple[str, str, str]] = []
    for table, columns_to_add in additions_by_table.items():
        columns = {column["name"] for column in inspector.get_columns(table)}
        for column, definition in columns_to_add.items():
            if column not in columns:
                additions.append((table, column, definition))
    if additions:
        with engine.begin() as connection:
            for table, column, definition in additions:
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_reading_run_time "
            "ON telemetry_readings (simulation_run_id, timestamp)"
        ))
        connection.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_alert_run_last_seen "
            "ON alerts (simulation_run_id, last_seen)"
        ))
        connection.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_reading_detector_context "
            "ON telemetry_readings (spacecraft_id, component, metric, operating_mode, data_origin, timestamp)"
        ))
        connection.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_alert_correlation_id ON alerts (correlation_id)"
        ))
        legacy_alert_ids = connection.execute(
            text("SELECT id FROM alerts WHERE correlation_id IS NULL")
        ).scalars().all()
        for alert_id in legacy_alert_ids:
            connection.execute(
                text("UPDATE alerts SET correlation_id = :correlation_id WHERE id = :alert_id"),
                {"correlation_id": str(uuid4()), "alert_id": alert_id},
            )
