# WeatherScope

Weather lookup, SQLite date-range CRUD, third-party location integrations, and multi-format export built with FastAPI and SQLAlchemy.

## Project Structure

```text
app/
  db.py          # Config (.env), SQLAlchemy engine/session, ORM models
  schemas.py     # Pydantic request/response schemas & date bounds validation
  clients.py     # Geocoding (Open-Meteo, Nominatim, Photon), weather/AQI, Maps/YouTube/Wikipedia/Nager.Date
  exports.py     # JSON, XML, CSV, Markdown, and PDF exporters
  main.py        # FastAPI app and all HTTP endpoints
static/
  index.html     # Dashboard page
  styles.css     # Styles
  app.js         # Client interactions
tests/
  test_app.py    # Unit & API tests
```

## Setup & Run

```bash
pip install -r requirements.txt
copy .env.example .env   # optional: add YOUTUBE_API_KEY / GOOGLE_MAPS_API_KEY
uvicorn app.main:app --reload
```

- Dashboard: `http://127.0.0.1:8000`
- Swagger UI: `http://127.0.0.1:8000/docs`

## Tests

```bash
python -m unittest discover -s tests -v
```
