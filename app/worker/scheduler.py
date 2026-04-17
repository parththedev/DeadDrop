from apscheduler.schedulers.blocking import BlockingScheduler
from app.worker.tasks import cleanup_expired_messages

scheduler = BlockingScheduler()


@scheduler.scheduled_job("cron", minute="*/10")
def trigger_cleanup():
    cleanup_expired_messages.send()


if __name__ == "__main__":
    scheduler.start()
