from fastapi import APIRouter, Depends, HTTPException
from cryptography.fernet import Fernet
from app.core.config import settings
from app.core.database import SessionLocal, Message
from sqlalchemy.orm import Session
from app.api.schema import MessageBase
from starlette.requests import Request
import redis.asyncio as aioredis
import uuid
from app.redis import (
    get_redis,
    claim_message,
    register_message,
    rate_limit,
    record_miss,
    is_burned,
    clear_misses,
)

fernet = Fernet(settings.FERNET_KEY)


router = APIRouter()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_user_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


# ------ POST /message : Create self detructing message ------


@router.post("/message")
async def create_message(
    payload: MessageBase,
    db: Session = Depends(get_db),
    r: aioredis.Redis = Depends(get_redis),
    user_ip=Depends(get_user_ip),
):

    # First : check if rate limit exceeded
    allowed = await rate_limit(r, user_ip)
    if not allowed:
        raise HTTPException(status_code=429, detail="Too many requests, try again")

    # Second : Encryption and db
    encrypted = fernet.encrypt(payload.message.encode()).decode()
    message_id = str(uuid.uuid4())
    msg = Message(
        message_id=message_id, message=encrypted, ttl_seconds=payload.ttl_seconds
    )

    db.add(msg)
    db.commit()

    # Redis and DB connect, initiating ticking clock for the message.
    await register_message(r, message_id, payload.ttl_seconds)
    return {"message_id": message_id}


# ------ GET /message/{message_id} : Read(& destroy) a message ------


@router.get("/message/{message_id}")
async def read_message(
    message_id: str,
    db: Session = Depends(get_db),
    r: aioredis.Redis = Depends(get_redis),
    user_ip=Depends(get_user_ip),
):

    # Burn check
    if await is_burned(r, user_ip):
        raise HTTPException(status_code=404, detail="Message not found or already read")

    # Atomic claim in redis
    claimed = await claim_message(r, message_id)

    if not claimed:
        await record_miss(r, user_ip)
        raise HTTPException(status_code=404, detail="Message not found or already read")

    # Fetch from the DB
    msg = db.query(Message).filter(Message.message_id == message_id).first()

    if not msg:
        # Edge case : redis claim success but pg row deleted by worker
        raise HTTPException(status_code=404, detail="Message not found")

    # Decryption
    plaintext = fernet.decrypt(msg.message.encode()).decode()

    # Cleanup
    db.delete(msg)
    db.commit()

    # Clearing miss counter
    await clear_misses(r, user_ip)

    return {"message": plaintext}
