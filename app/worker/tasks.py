import dramatiq
from dramatiq.brokers.redis import RedisBroker
from app.core.database import SessionLocal
from sqlalchemy import text

redis_broker = RedisBroker(host="redis", port=6379)

dramatiq.set_broker(redis_broker)


@dramatiq.actor
def cleanup_expired_messages():
    db = SessionLocal()
    try:
        db.execute(
            text("""
            DELETE FROM messages
            WHERE created_at + (ttl_seconds * interval '1 second') < NOW()
        """)
        )
        db.commit()
    finally:
        db.close()
