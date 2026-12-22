"""Celery worker and Beat schedule. Durable state stays in PostgreSQL.

Start with:  celery -A leo.worker worker --loglevel=info
             celery -A leo.worker beat --loglevel=info
"""

from __future__ import annotations

import os
import uuid
from typing import Any

from celery import Celery
from celery.schedules import crontab

from leo.alerts import configured_transport, deliver_pending, generate_alerts
from leo.db import get_sessionmaker
from leo.runs import daily_maintenance, execute_run, schedule_due

celery_app = Celery("leo", broker=os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
celery_app.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_ignore_result=True,
    timezone="UTC",
    beat_schedule={
        "schedule-due-sources": {"task": "leo.schedule_due_sources", "schedule": 60.0},
        "alerts": {"task": "leo.alerts", "schedule": 120.0},
        "daily-maintenance": {
            "task": "leo.daily_maintenance",
            "schedule": crontab(hour=3, minute=15),
        },
    },
)


@celery_app.task(name="leo.run_collection")  # type: ignore[untyped-decorator]
def run_collection(run_id: str) -> str:
    with get_sessionmaker()() as session:
        decision = execute_run(session, uuid.UUID(run_id))
    if decision.retry_in is not None:
        run_collection.apply_async(args=[run_id], countdown=decision.retry_in)
    return decision.status


@celery_app.task(name="leo.schedule_due_sources")  # type: ignore[untyped-decorator]
def schedule_due_sources() -> int:
    with get_sessionmaker()() as session:
        run_ids = schedule_due(session)
        session.commit()
    for run_id in run_ids:
        run_collection.delay(str(run_id))
    return len(run_ids)


@celery_app.task(name="leo.daily_maintenance")  # type: ignore[untyped-decorator]
def daily_maintenance_task() -> dict[str, Any]:
    with get_sessionmaker()() as session:
        result = daily_maintenance(session)
        session.commit()
    return result


@celery_app.task(name="leo.alerts")  # type: ignore[untyped-decorator]
def alerts_task() -> dict[str, int]:
    """Create any missing alerts, then deliver pending Telegram ones (test transport by default)."""
    transport = configured_transport()
    with get_sessionmaker()() as session:
        created = generate_alerts(session)
        session.commit()
        result = deliver_pending(session, transport)
        session.commit()
    return {"created": created, **result}


def dispatch_run(run_id: uuid.UUID) -> None:
    """Send a run to the queue. Raises if the broker is unreachable."""
    run_collection.apply_async(args=[str(run_id)], retry=False)
