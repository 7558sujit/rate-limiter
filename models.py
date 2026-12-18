from sqlalchemy import String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Client(Base):
    __tablename__ = "clients"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)  # unique => indexed
    tier: Mapped[str] = mapped_column(String(50))


class Rule(Base):
    __tablename__ = "rules"
    __table_args__ = (UniqueConstraint("tier", "route"),)  # also the lookup index
    id: Mapped[int] = mapped_column(primary_key=True)
    tier: Mapped[str] = mapped_column(String(50))
    route: Mapped[str] = mapped_column(String(200))
    algorithm: Mapped[str] = mapped_column(String(20))
    limit: Mapped[int]
    window_seconds: Mapped[int]
    burst: Mapped[int] = mapped_column(default=0)
