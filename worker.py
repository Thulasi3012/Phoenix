from celery import Celery
from config.config import AppConfig
from services.transcription_service import TranscriptionService


config = AppConfig.get_config()

celery_app = Celery(
        "worker",
        backend = config.celery_backend_url,
        broker = config.celery_broker_url,
        result = config.celery_result_backend_url
    )

celery_app.conf.update(task_track_started = True)
celery_app.conf.update(worker_prefetch_multiplier = 1)
celery_app.conf.update(worker_concurrency = 1)
celery_app.autodiscover_tasks()

@celery_app.task(acks_late=False)
def perform_transcription_task(task_id: int):
    TranscriptionService.process_transcription_task(task_id)
