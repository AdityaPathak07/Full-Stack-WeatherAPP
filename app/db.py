from collections.abc import Generator
from datetime import date, datetime, timezone
import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from sqlalchemy import Date, DateTime, Float, ForeignKey, Integer, String, Text, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATABASE_URL = os.getenv("DATABASE_URL") or f"sqlite:///{(BASE_DIR / 'weather_app.db').as_posix()}"
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY") or ""
GOOGLE_MAPS_API_KEY = os.getenv("GOOGLE_MAPS_API_KEY") or ""
REQUEST_TIMEOUT = 12.0
MAX_DATE_RANGE_DAYS = 90
FORECAST_HORIZON_DAYS = 15
EARLIEST_ARCHIVE_DATE = "1940-01-01"


class Base(DeclarativeBase):
    pass


connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, future=True)

if DATABASE_URL.startswith("sqlite"):

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_conn, _record) -> None:
        # Required so ON DELETE CASCADE works in SQLite
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class WeatherRecord(Base):
    __tablename__ = "weather_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    raw_query: Mapped[str] = mapped_column(String(255), nullable=False)
    location_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(500), nullable=False)
    country: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    country_code: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    admin1: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    location_type: Mapped[str] = mapped_column(String(50), nullable=False, default="city")

    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    timezone: Mapped[str] = mapped_column(String(100), nullable=False, default="UTC")

    start_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    end_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    temperature_unit: Mapped[str] = mapped_column(String(20), nullable=False, default="celsius")

    avg_temp: Mapped[float] = mapped_column(Float, nullable=False)
    min_temp: Mapped[float] = mapped_column(Float, nullable=False)
    max_temp: Mapped[float] = mapped_column(Float, nullable=False)
    current_temp: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    weather_summary: Mapped[str] = mapped_column(String(255), nullable=False)

    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    integrations_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    daily_entries: Mapped[list["DailyWeatherEntry"]] = relationship(
        "DailyWeatherEntry",
        back_populates="record",
        cascade="all, delete-orphan",
        order_by="DailyWeatherEntry.entry_date",
    )


class DailyWeatherEntry(Base):
    __tablename__ = "daily_weather_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    record_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("weather_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entry_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    temp_min: Mapped[float] = mapped_column(Float, nullable=False)
    temp_max: Mapped[float] = mapped_column(Float, nullable=False)
    temp_mean: Mapped[float] = mapped_column(Float, nullable=False)
    precipitation_mm: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    wind_speed_max: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    weather_code: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    condition: Mapped[str] = mapped_column(String(120), nullable=False)

    record: Mapped["WeatherRecord"] = relationship("WeatherRecord", back_populates="daily_entries")


def init_db() -> None:
    Base.metadata.create_all(bind=engine)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
