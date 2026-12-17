import csv
from datetime import date, timedelta
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.clients import (
    LocationNotFoundError,
    LocationValidationError,
    parse_coordinates,
    resolve_location,
    search_locations,
)
from app.db import Base, get_db
from app.main import app
from app.schemas import (
    AirQualitySchema,
    CurrentWeatherDetails,
    CurrentWeatherResponse,
    DailyWeatherSchema,
    LocationCandidate,
)


def _loc(name: str = "London", lat: float = 51.5074, lon: float = -0.1278) -> LocationCandidate:
    return LocationCandidate(
        name=name,
        display_name=f"{name}, United Kingdom",
        country="United Kingdom",
        country_code="GB",
        admin1="England",
        latitude=lat,
        longitude=lon,
        location_type="city",
        timezone="Europe/London",
    )


def _range_wx(start: date, end: date, offset: float = 0.0) -> dict:
    days, cur = [], start
    while cur <= end:
        days.append(
            DailyWeatherSchema(
                entry_date=cur,
                temp_min=10.0 + offset,
                temp_max=18.0 + offset,
                temp_mean=14.0 + offset,
                precipitation_mm=1.2,
                wind_speed_max=20.5,
                weather_code=2,
                condition="Partly cloudy",
            )
        )
        cur += timedelta(days=1)
    return {
        "timezone": "Europe/London",
        "avg_temp": round(14.0 + offset, 2),
        "min_temp": round(10.0 + offset, 2),
        "max_temp": round(18.0 + offset, 2),
        "current_temp": round(15.5 + offset, 1),
        "weather_summary": "Partly cloudy",
        "daily_entries": days,
    }


class TestGeocoding(unittest.TestCase):
    def test_coordinates_and_postal_codes(self) -> None:
        self.assertEqual(parse_coordinates("40.7128, -74.0060"), (40.7128, -74.0060))
        self.assertEqual(parse_coordinates("-33.8688 151.2093"), (-33.8688, 151.2093))
        self.assertIsNone(parse_coordinates("90210"))
        self.assertIsNone(parse_coordinates("Eiffel Tower"))
        with self.assertRaises(LocationValidationError):
            parse_coordinates("95.0, 10.0")
        with self.assertRaises(LocationValidationError):
            parse_coordinates("10.0, 185.0")


class TestGeocodingAsync(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_location_and_fuzzy_match(self) -> None:
        with (
            patch("app.clients._query_open_meteo", new=AsyncMock(return_value=([], True))),
            patch("app.clients._query_nominatim", new=AsyncMock(return_value=([], True))),
            patch("app.clients._query_photon", new=AsyncMock(return_value=([], True))),
        ):
            with self.assertRaises(LocationNotFoundError):
                await resolve_location("zzzznotarealplace12345")

        paris = _loc("Paris", 48.8566, 2.3522)

        async def fake_om(_client, query: str, count: int = 8):
            return ([paris], True) if query == "Paris" else ([], True)

        with (
            patch("app.clients._query_open_meteo", side_effect=fake_om),
            patch("app.clients._query_nominatim", new=AsyncMock(return_value=([], True))),
            patch("app.clients._query_photon", new=AsyncMock(return_value=([], True))),
        ):
            found = await search_locations("Pariss", allow_fuzzy=True)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].name, "Paris")
            self.assertTrue(found[0].fuzzy_matched)


class TestApiCrudAndExports(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.tmp_dir.name) / "test.db"
        self.engine = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False}, future=True)

        @event.listens_for(self.engine, "connect")
        def _fk_on(conn, _rec) -> None:
            cur = conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        Base.metadata.create_all(bind=self.engine)
        TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=self.engine, future=True)

        def override_db():
            db = TestingSession()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_db
        self.client = TestClient(app)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.engine.dispose()
        self.tmp_dir.cleanup()

    def test_ui_health_and_current_weather(self) -> None:
        self.assertEqual(self.client.get("/health").status_code, 200)
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("WeatherScope", home.text)

        loc = _loc("Tokyo", 35.6762, 139.6503)
        wx = CurrentWeatherResponse(
            location=loc,
            temperature_unit="celsius",
            unit_symbol="°C",
            current=CurrentWeatherDetails(temperature=22.4, humidity=55, weather_code=1, condition="Mainly clear", icon="sun"),
            air_quality=AirQualitySchema(us_aqi=32, aqi_category="Good"),
        )
        integ = {"google_maps": {"map_url": "https://www.google.com/maps/search/?api=1&query=35.6762,139.6503"}}
        with (
            patch("app.main.resolve_location", new=AsyncMock(return_value=(loc, []))),
            patch("app.main.fetch_current_weather", new=AsyncMock(return_value=wx)),
            patch("app.main.fetch_location_integrations", new=AsyncMock(return_value=integ)),
        ):
            r = self.client.get("/api/weather/current?location=Tokyo")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["current"]["temperature"], 22.4)

    def test_crud_validation_and_all_exports(self) -> None:
        today = date.today()
        d1 = (today - timedelta(days=2)).isoformat()
        d2 = (today - timedelta(days=1)).isoformat()

        async def fake_resolve(q: str, allow_fuzzy: bool = True):
            if q == "badplace":
                raise LocationNotFoundError("Location not found")
            return (_loc("Paris", 48.8566, 2.3522), []) if q == "Paris" else (_loc("London"), [])

        async def fake_range(lat: float, lon: float, s: date, e: date, unit: str = "celsius"):
            offset = (30.0 if unit == "fahrenheit" else 0.0) + (2.0 if round(lat, 2) == 48.86 else 0.0)
            return _range_wx(s, e, offset)

        integ = {"google_maps": {"map_url": "https://www.google.com/maps/search/?api=1&query=51.5074,-0.1278"}}

        with (
            patch("app.main.resolve_location", side_effect=fake_resolve),
            patch("app.main.fetch_date_range_weather", side_effect=fake_range),
            patch("app.main.fetch_location_integrations", new=AsyncMock(return_value=integ)),
        ):
            self.assertEqual(self.client.post("/api/records", json={"location": "London", "start_date": d2, "end_date": d1}).status_code, 422)
            self.assertEqual(self.client.post("/api/records", json={"location": "London", "start_date": "1920-01-01", "end_date": "1920-01-03"}).status_code, 422)
            self.assertEqual(self.client.post("/api/records", json={"location": "badplace", "start_date": d1, "end_date": d2}).status_code, 404)

            created = self.client.post("/api/records", json={"location": "London", "start_date": d1, "end_date": d2, "notes": "Trip"})
            self.assertEqual(created.status_code, 201)
            rid = created.json()["id"]
            self.assertEqual(len(created.json()["daily_entries"]), 2)

            self.assertEqual(self.client.get("/api/records?search=London").json()["total"], 1)
            self.assertEqual(self.client.patch(f"/api/records/{rid}", json={"avg_temp": 999.0}).status_code, 422)
            self.assertEqual(self.client.patch(f"/api/records/{rid}", json={"start_date": (today + timedelta(days=1)).isoformat()}).status_code, 422)

            updated = self.client.patch(f"/api/records/{rid}", json={"location": "Paris", "temperature_unit": "fahrenheit", "notes": "Paris trip"})
            self.assertEqual(updated.status_code, 200)
            self.assertEqual(updated.json()["avg_temp"], 46.0)

            # Verify all 5 export formats
            j = json.loads(self.client.get("/api/export?format=json").content)
            self.assertEqual(j["records"][0]["location_name"], "Paris")

            x = ET.fromstring(self.client.get(f"/api/records/{rid}/export?format=xml").content)
            self.assertEqual(x.find(".//location_name").text, "Paris")

            rows = list(csv.reader(io.StringIO(self.client.get("/api/export?format=csv").content.decode("utf-8-sig"))))
            self.assertEqual(len(rows), 3)

            md = self.client.get("/api/export?format=markdown").content.decode("utf-8")
            self.assertIn("Paris trip", md)

            pdf_bytes = self.client.get(f"/api/records/{rid}/export?format=pdf").content
            pdf_text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_bytes)).pages)
            self.assertIn("Paris", pdf_text)

            self.assertEqual(self.client.delete(f"/api/records/{rid}").status_code, 200)
            self.assertEqual(self.client.get(f"/api/records/{rid}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
