"""
Celery application.

Run a worker:  ``celery -A tasks.celery_app worker --loglevel=info``
Run the scheduler (celery beat):  ``celery -A tasks.celery_app beat --loglevel=info``

Beat only *sends* scheduled tasks to Redis; a worker picks them up and runs them.
"""
from celery import Celery

from config import get_settings

settings = get_settings()

celery_app = Celery(
    "online_cinema",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=["tasks.tokens"],
)

celery_app.conf.update(
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    beat_schedule={
        "delete-expired-tokens": {
            "task": "tasks.tokens.delete_expired_tokens_task",
            "schedule": settings.TOKEN_CLEANUP_INTERVAL_MINUTES * 60,
        },
    },
)
