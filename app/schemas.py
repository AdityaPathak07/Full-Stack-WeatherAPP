from datetime import date, datetime, timedelta
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.db import EARLIEST_ARCHIVE_DATE, FORECAST_HORIZON_DAYS, MAX_DATE_RANGE_DAYS

TemperatureUnit = Literal["celsius", "fahrenheit"]
ExportFormat = Literal["json", "xml", "csv", "pdf", "markdown"]


def validate_date_bounds(start_date: date, end_date: date) -> None:
    earliest = date.fromisoformat(EARLIEST_ARCHIVE_DATE)
    latest = date.today() + timedelta(days=FORECAST_HORIZON_DAYS)

    if start_date > end_date:
        raise ValueError(f"start_date ({start_date}) must be on or before end_date ({end_date}).")

    span_days = (end_date - start_date).days + 1
    if span_days > MAX_DATE_RANGE_DAYS:
        raise ValueError(f"Date range spans {span_days} days; max allowed is {MAX_DATE_RANGE_DAYS} days.")

    if start_date < earliest:
        raise ValueError(f"start_date ({start_date}) cannot be earlier than {earliest.isoformat()}.")

    if end_date > latest:
        raise ValueError(f"end_date ({end_date}) exceeds {FORECAST_HORIZON_DAYS}-day forecast limit ({latest.isoformat()}).")


class LocationCandidate(BaseModel):
    name: str
    display_name: str
    country: Optional[str] = None
    country_code: Optional[str] = None
    admin1: Optional[str] = None
    latitude: float
    longitude: float
    location_type: str = "city"
    timezone: str = "UTC"
    match_score: float = 1.0
    fuzzy_matched: bool = False
    source: str = "geocoder"


class DailyWeatherSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    entry_date: date
    temp_min: float
    temp_max: float
    temp_mean: float
    precipitation_mm: Optional[float] = None
    wind_speed_max: Optional[float] = None
    weather_code: Optional[int] = None
    condition: str


class AirQualitySchema(BaseModel):
    us_aqi: Optional[int] = None
    aqi_category: Optional[str] = None
    pm2_5: Optional[float] = None
    pm10: Optional[float] = None
    ozone: Optional[float] = None
    nitrogen_dioxide: Optional[float] = None


class CurrentWeatherDetails(BaseModel):
    temperature: float
    apparent_temperature: Optional[float] = None
    humidity: Optional[int] = None
    wind_speed: Optional[float] = None
    wind_direction: Optional[int] = None
    wind_gusts: Optional[float] = None
    pressure_hpa: Optional[float] = None
    cloud_cover: Optional[int] = None
    precipitation_mm: Optional[float] = None
    uv_index: Optional[float] = None
    is_day: Optional[bool] = None
    weather_code: int = 0
    condition: str
    icon: str
    observed_at: Optional[str] = None
    sunrise: Optional[str] = None
    sunset: Optional[str] = None


class CurrentWeatherResponse(BaseModel):
    location: LocationCandidate
    alternatives: list[LocationCandidate] = Field(default_factory=list)
    temperature_unit: TemperatureUnit
    unit_symbol: str
    current: CurrentWeatherDetails
    forecast_daily: list[DailyWeatherSchema] = Field(default_factory=list)
    air_quality: Optional[AirQualitySchema] = None
    integrations: dict[str, Any] = Field(default_factory=dict)


class WeatherRecordCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    location: str = Field(..., min_length=1, max_length=255)
    start_date: date
    end_date: date
    temperature_unit: TemperatureUnit = "celsius"
    notes: Optional[str] = Field(default=None, max_length=1000)
    allow_fuzzy: bool = True

    @field_validator("location")
    @classmethod
    def clean_location(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Location cannot be blank.")
        return cleaned

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, v: Optional[str]) -> Optional[str]:
        return v.strip() or None if v is not None else None

    @model_validator(mode="after")
    def check_dates(self) -> "WeatherRecordCreate":
        validate_date_bounds(self.start_date, self.end_date)
        return self


class WeatherRecordUpdate(BaseModel):
    # extra="forbid" blocks overwriting computed weather metrics or coordinates directly
    model_config = ConfigDict(extra="forbid")

    location: Optional[str] = Field(default=None, min_length=1, max_length=255)
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    temperature_unit: Optional[TemperatureUnit] = None
    notes: Optional[str] = Field(default=None, max_length=1000)
    allow_fuzzy: bool = True

    @field_validator("location")
    @classmethod
    def clean_location(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Location cannot be blank.")
        return cleaned

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, v: Optional[str]) -> Optional[str]:
        return v.strip() or None if v is not None else None

    @model_validator(mode="after")
    def check_partial_dates(self) -> "WeatherRecordUpdate":
        if all(x is None for x in (self.location, self.start_date, self.end_date, self.temperature_unit, self.notes)):
            raise ValueError("Provide at least one field to update (location, start_date, end_date, temperature_unit, or notes).")
        if self.start_date is not None and self.end_date is not None:
            validate_date_bounds(self.start_date, self.end_date)
        return self


class WeatherRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    raw_query: str
    location_name: str
    display_name: str
    country: Optional[str] = None
    country_code: Optional[str] = None
    admin1: Optional[str] = None
    location_type: str
    latitude: float
    longitude: float
    timezone: str
    start_date: date
    end_date: date
    temperature_unit: TemperatureUnit
    avg_temp: float
    min_temp: float
    max_temp: float
    current_temp: Optional[float] = None
    weather_summary: str
    notes: Optional[str] = None
    daily_entries: list[DailyWeatherSchema] = Field(default_factory=list)
    integrations: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class WeatherRecordListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[WeatherRecordResponse]
