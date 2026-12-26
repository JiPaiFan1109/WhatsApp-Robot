"""One short transaction to claim a message and another to complete it."""

import time
from uuid import uuid4

from sqlalchemy import Boolean, Column, Integer, String, create_engine, delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()
LEASE_SECONDS = 60


class Conversation(Base):
    # Keep the original table layout. This table is optional.
    __tablename__ = "conversations"

    id = Column(Integer, primary_key=True)
    sender = Column(String)
    message = Column(String)
    response = Column(String)


class Receipt(Base):
    __tablename__ = "message_receipts"

    sid = Column(String(34), primary_key=True)
    owner = Column(String(32), nullable=False)
    lease_until = Column(Integer, nullable=False)
    completed = Column(Boolean, nullable=False, default=False)


class Inbox:
    def __init__(self, database_url: str, save_conversations: bool = False):
        self.engine = create_engine(database_url, pool_pre_ping=True)
        self.sessions = sessionmaker(bind=self.engine)
        self.save_conversations = save_conversations

    def initialize(self):
        tables = [Receipt.__table__]
        if self.save_conversations:
            tables.append(Conversation.__table__)
        Base.metadata.create_all(self.engine, tables=tables)

    def claim(self, sid: str) -> str | None:
        """Only one worker may own a pending SID. A crashed worker's lease expires."""
        now = int(time.time())
        owner = uuid4().hex
        expires = now + LEASE_SECONDS
        try:
            with self.sessions.begin() as db:
                db.add(Receipt(sid=sid, owner=owner, lease_until=expires))
            return owner
        except IntegrityError:
            with self.sessions.begin() as db:
                if db.get(Receipt, sid) is None:
                    raise
                takeover = db.execute(
                    update(Receipt)
                    .where(
                        Receipt.sid == sid,
                        Receipt.completed.is_(False),
                        Receipt.lease_until <= now,
                    )
                    .values(owner=owner, lease_until=expires)
                )
                return owner if takeover.rowcount == 1 else None

    def release(self, sid: str, owner: str):
        with self.sessions.begin() as db:
            db.execute(
                delete(Receipt).where(
                    Receipt.sid == sid,
                    Receipt.owner == owner,
                    Receipt.completed.is_(False),
                )
            )

    def complete(
        self, sid: str, owner: str, sender: str, message: str, response: str
    ) -> bool:
        with self.sessions.begin() as db:
            result = db.execute(
                update(Receipt)
                .where(
                    Receipt.sid == sid,
                    Receipt.owner == owner,
                    Receipt.completed.is_(False),
                )
                .values(completed=True)
            )
            if result.rowcount != 1:
                return False
            if self.save_conversations:
                db.add(Conversation(sender=sender, message=message, response=response))
            return True
