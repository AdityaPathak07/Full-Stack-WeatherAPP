from contextlib import asynccontextmanager
import json
from typing import Any, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Response, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.clients import (
    LocationNotFoundError,
    LocationValidationError,
    UpstreamServiceError,
    fetch_current_weather,
    fetch_date_range_weather,
    fetch_location_integrations,
    resolve_location,
    search_locations,
)
from app.db import BASE_DIR, DailyWeatherEntry, WeatherRecord, get_db, init_db
from app.exports import generate_export
from app.schemas import (
    CurrentWeatherResponse,
    DailyWeatherSchema,
    ExportFormat,
    LocationCandidate,
    TemperatureUnit,
    WeatherRecordCreate,
    WeatherRecordListResponse,
    WeatherRecordResponse,
    WeatherRecordUpdate,
    validate_date_bounds,
)

STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="WeatherScope", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _parse_integrations(raw: Optional[str]) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def _serialize_record(record: WeatherRecord) -> WeatherRecordResponse:
    return WeatherRecordResponse(
        id=record.id,
        raw_query=record.raw_query,
        location_name=record.location_name,
        display_name=record.display_name,
        country=record.country,
        country_code=record.country_code,
        admin1=record.admin1,
        location_type=record.location_type,
        latitude=record.latitude,
        longitude=record.longitude,
        timezone=record.timezone,
        start_date=record.start_date,
        end_date=record.end_date,
        temperature_unit=record.temperature_unit,  # type: ignore[arg-type]
        avg_temp=record.avg_temp,
        min_temp=record.min_temp,
        max_temp=record.max_temp,
        current_temp=record.current_temp,
        weather_summary=record.weather_summary,
        notes=record.notes,
        daily_entries=[DailyWeatherSchema.model_validate(d) for d in record.daily_entries],
        integrations=_parse_integrations(record.integrations_json),
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _get_or_404(db: Session, record_id: int) -> WeatherRecord:
    stmt = select(WeatherRecord).options(selectinload(WeatherRecord.daily_entries)).where(WeatherRecord.id == record_id)
    record = db.scalar(stmt)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Weather record {record_id} not found.")
    return record


def _set_daily_entries(record: WeatherRecord, entries: list[DailyWeatherSchema]) -> None:
    record.daily_entries.clear()
    for d in entries:
        record.daily_entries.append(
            DailyWeatherEntry(
                entry_date=d.entry_date,
                temp_min=d.temp_min,
                temp_max=d.temp_max,
                temp_mean=d.temp_mean,
                precipitation_mm=d.precipitation_mm,
                wind_speed_max=d.wind_speed_max,
                weather_code=d.weather_code,
                condition=d.condition,
            )
        )


def _query_records(
    db: Session,
    search: Optional[str] = None,
    location_type: Optional[str] = None,
    sort: str = "newest",
    limit: int = 50,
    offset: int = 0,
) -> WeatherRecordListResponse:
    filters = []
    if search and search.strip():
        pat = f"%{search.strip()}%"
        filters.append(
            or_(
                WeatherRecord.location_name.ilike(pat),
                WeatherRecord.display_name.ilike(pat),
                WeatherRecord.raw_query.ilike(pat),
                WeatherRecord.country.ilike(pat),
                WeatherRecord.notes.ilike(pat),
            )
        )
    if location_type and location_type.strip():
        filters.append(WeatherRecord.location_type == location_type.strip())

    count_stmt = select(func.count(WeatherRecord.id))
    for cond in filters:
        count_stmt = count_stmt.where(cond)
    total = int(db.scalar(count_stmt) or 0)

    order_map = {
        "newest": WeatherRecord.created_at.desc(),
        "oldest": WeatherRecord.created_at.asc(),
        "temp_high": WeatherRecord.avg_temp.desc(),
        "temp_low": WeatherRecord.avg_temp.asc(),
    }
    stmt = (
        select(WeatherRecord)
        .options(selectinload(WeatherRecord.daily_entries))
        .order_by(order_map.get(sort, WeatherRecord.created_at.desc()), WeatherRecord.id.desc())
        .limit(limit)
        .offset(offset)
    )
    for cond in filters:
        stmt = stmt.where(cond)

    items = [_serialize_record(row) for row in db.scalars(stmt).all()]
    return WeatherRecordListResponse(total=total, limit=limit, offset=offset, items=items)


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/locations/search", response_model=list[LocationCandidate])
async def search_location_candidates(
    q: str = Query(..., min_length=1),
    allow_fuzzy: bool = Query(True),
    limit: int = Query(5, ge=1, le=10),
) -> list[LocationCandidate]:
    try:
        return await search_locations(q, allow_fuzzy=allow_fuzzy, limit=limit)
    except LocationValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except UpstreamServiceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/weather/current", response_model=CurrentWeatherResponse)
async def get_current_weather(
    location: str = Query(..., min_length=1),
    unit: TemperatureUnit = Query("celsius"),
    allow_fuzzy: bool = Query(True),
) -> CurrentWeatherResponse:
    try:
        resolved, alternatives = await resolve_location(location, allow_fuzzy=allow_fuzzy)
        wx = await fetch_current_weather(resolved, alternatives, unit=unit)
        wx.integrations = await fetch_location_integrations(resolved)
        return wx
    except LocationValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LocationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UpstreamServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/records", response_model=WeatherRecordResponse, status_code=status.HTTP_201_CREATED)
async def create_record(payload: WeatherRecordCreate, db: Session = Depends(get_db)) -> WeatherRecordResponse:
    try:
        loc, _ = await resolve_location(payload.location, allow_fuzzy=payload.allow_fuzzy)
        wx = await fetch_date_range_weather(loc.latitude, loc.longitude, payload.start_date, payload.end_date, payload.temperature_unit)
        integrations = await fetch_location_integrations(loc)
    except (LocationValidationError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LocationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UpstreamServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    record = WeatherRecord(
        raw_query=payload.location,
        location_name=loc.name,
        display_name=loc.display_name,
        country=loc.country,
        country_code=loc.country_code,
        admin1=loc.admin1,
        location_type=loc.location_type,
        latitude=loc.latitude,
        longitude=loc.longitude,
        timezone=wx["timezone"] or loc.timezone,
        start_date=payload.start_date,
        end_date=payload.end_date,
        temperature_unit=payload.temperature_unit,
        avg_temp=wx["avg_temp"],
        min_temp=wx["min_temp"],
        max_temp=wx["max_temp"],
        current_temp=wx["current_temp"],
        weather_summary=wx["weather_summary"],
        notes=payload.notes,
        integrations_json=json.dumps(integrations),
    )
    _set_daily_entries(record, wx["daily_entries"])
    db.add(record)
    db.commit()
    return _serialize_record(_get_or_404(db, record.id))


@app.get("/api/records", response_model=WeatherRecordListResponse)
def list_records(
    search: Optional[str] = Query(None),
    location_type: Optional[str] = Query(None),
    sort: str = Query("newest", pattern="^(newest|oldest|temp_high|temp_low)$"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> WeatherRecordListResponse:
    return _query_records(db, search=search, location_type=location_type, sort=sort, limit=limit, offset=offset)


@app.get("/api/records/{record_id}", response_model=WeatherRecordResponse)
def get_record(record_id: int, db: Session = Depends(get_db)) -> WeatherRecordResponse:
    return _serialize_record(_get_or_404(db, record_id))


@app.put("/api/records/{record_id}", response_model=WeatherRecordResponse)
@app.patch("/api/records/{record_id}", response_model=WeatherRecordResponse)
async def update_record(record_id: int, payload: WeatherRecordUpdate, db: Session = Depends(get_db)) -> WeatherRecordResponse:
    record = _get_or_404(db, record_id)
    new_start = payload.start_date if payload.start_date is not None else record.start_date
    new_end = payload.end_date if payload.end_date is not None else record.end_date
    new_unit = payload.temperature_unit if payload.temperature_unit is not None else record.temperature_unit

    try:
        validate_date_bounds(new_start, new_end)
        location_changed = payload.location is not None and payload.location.strip() != record.raw_query.strip()
        dates_or_unit_changed = new_start != record.start_date or new_end != record.end_date or new_unit != record.temperature_unit

        if location_changed and payload.location is not None:
            loc, _ = await resolve_location(payload.location, allow_fuzzy=payload.allow_fuzzy)
            record.raw_query = payload.location
            record.location_name = loc.name
            record.display_name = loc.display_name
            record.country = loc.country
            record.country_code = loc.country_code
            record.admin1 = loc.admin1
            record.location_type = loc.location_type
            record.latitude = loc.latitude
            record.longitude = loc.longitude
            record.integrations_json = json.dumps(await fetch_location_integrations(loc))

        if location_changed or dates_or_unit_changed:
            wx = await fetch_date_range_weather(record.latitude, record.longitude, new_start, new_end, new_unit)  # type: ignore[arg-type]
            record.start_date = new_start
            record.end_date = new_end
            record.temperature_unit = new_unit
            record.timezone = wx["timezone"] or record.timezone
            record.avg_temp = wx["avg_temp"]
            record.min_temp = wx["min_temp"]
            record.max_temp = wx["max_temp"]
            record.current_temp = wx["current_temp"]
            record.weather_summary = wx["weather_summary"]
            _set_daily_entries(record, wx["daily_entries"])
    except (LocationValidationError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LocationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UpstreamServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if "notes" in payload.model_fields_set:
        record.notes = payload.notes

    db.commit()
    return _serialize_record(_get_or_404(db, record.id))


@app.delete("/api/records/{record_id}")
def delete_record(record_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    record = _get_or_404(db, record_id)
    summary = {
        "deleted": True,
        "id": record.id,
        "location_name": record.location_name,
        "start_date": record.start_date.isoformat(),
        "end_date": record.end_date.isoformat(),
    }
    db.delete(record)
    db.commit()
    return summary


@app.get("/api/records/{record_id}/export")
def export_single_record(record_id: int, format: ExportFormat = Query("json"), db: Session = Depends(get_db)) -> Response:
    rec = _serialize_record(_get_or_404(db, record_id))
    content, media_type, filename = generate_export([rec], format, prefix=f"weather_record_{record_id}")
    return Response(content=content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/api/export")
def export_all_records(
    format: ExportFormat = Query("json"),
    search: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> Response:
    listing = _query_records(db, search=search, limit=200, offset=0)
    content, media_type, filename = generate_export(listing.items, format, prefix="weatherscope_export")
    return Response(content=content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{filename}"'})
