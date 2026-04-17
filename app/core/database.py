from sqlalchemy import create_engine, String, func, Integer, DateTime
from sqlalchemy.orm import sessionmaker, declarative_base, Mapped, mapped_column
from app.core.config import settings
import uuid
from sqlalchemy.dialects.postgresql import UUID


# ----- Database Configuration -----

engine = create_engine(settings.DATABASE_URL)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)

Base = declarative_base()


# ----- Models -----


class Message(Base):
    __tablename__ = "messages"

    message_id: Mapped[UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )

    created_at: Mapped["DateTime"] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    ttl_seconds: Mapped[int] = mapped_column(Integer, default=86400)

    message: Mapped[str] = mapped_column(String(1000))
