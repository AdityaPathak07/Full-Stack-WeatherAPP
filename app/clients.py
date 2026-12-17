import asyncio
from collections import Counter
from datetime import date, timedelta
from difflib import SequenceMatcher
import re
from typing import Any, Optional
from urllib.parse import quote, quote_plus

import httpx

from app.db import GOOGLE_MAPS_API_KEY, REQUEST_TIMEOUT, YOUTUBE_API_KEY
from app.schemas import (
    AirQualitySchema,
    CurrentWeatherDetails,
    CurrentWeatherResponse,
    DailyWeatherSchema,
    LocationCandidate,
    TemperatureUnit,
)

USER_AGENT = "WeatherScopeApp/1.0 (https://github.com/weatherscope)"

OPEN_METEO_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_REVERSE_URL = "https://nominatim.openstreetmap.org/reverse"
PHOTON_SEARCH_URL = "https://photon.komoot.io/api/"
PHOTON_REVERSE_URL = "https://photon.komoot.io/reverse"

FORECAST_API_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_API_URL = "https://archive-api.open-meteo.com/v1/archive"
AIR_QUALITY_API_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"

YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
WIKIPEDIA_SUMMARY_URL = "https://en.wikipedia.org/api/rest_v1/page/summary"
WIKIPEDIA_API_URL = "https://en.wikipedia.org/w/api.php"
NAGER_COUNTRY_URL = "https://date.nager.at/api/v3/CountryInfo"
NAGER_HOLIDAYS_URL = "https://date.nager.at/api/v3/NextPublicHolidays"

COORD_PAIR_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*[,\s]\s*([+-]?\d+(?:\.\d+)?)\s*$")
POSTAL_CODE_RE = re.compile(
    r"^(?:\d{4,6}(?:-\d{4})?|[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}|[A-Z]\d[A-Z]\s*\d[A-Z]\d)$",
    re.IGNORECASE,
)

WMO_CODES: dict[int, tuple[str, str]] = {
    0: ("Clear sky", "sun"),
    1: ("Mainly clear", "sun"),
    2: ("Partly cloudy", "partly-cloudy"),
    3: ("Overcast", "cloud"),
    45: ("Fog", "fog"),
    48: ("Depositing rime fog", "fog"),
    51: ("Light drizzle", "drizzle"),
    53: ("Moderate drizzle", "drizzle"),
    55: ("Dense drizzle", "drizzle"),
    56: ("Light freezing drizzle", "drizzle"),
    57: ("Dense freezing drizzle", "drizzle"),
    61: ("Slight rain", "rain"),
    63: ("Moderate rain", "rain"),
    65: ("Heavy rain", "rain"),
    66: ("Light freezing rain", "rain"),
    67: ("Heavy freezing rain", "rain"),
    71: ("Slight snowfall", "snow"),
    73: ("Moderate snowfall", "snow"),
    75: ("Heavy snowfall", "snow"),
    77: ("Snow grains", "snow"),
    80: ("Slight rain showers", "rain"),
    81: ("Moderate rain showers", "rain"),
    82: ("Violent rain showers", "rain"),
    85: ("Slight snow showers", "snow"),
    86: ("Heavy snow showers", "snow"),
    95: ("Thunderstorm", "thunderstorm"),
    96: ("Thunderstorm with slight hail", "thunderstorm"),
    99: ("Thunderstorm with heavy hail", "thunderstorm"),
}


class LocationValidationError(ValueError):
    pass


class LocationNotFoundError(LookupError):
    pass


class UpstreamServiceError(RuntimeError):
    pass


def parse_coordinates(query: str) -> Optional[tuple[float, float]]:
    match = COORD_PAIR_RE.match(query)
    if not match:
        return None
    lat, lon = float(match.group(1)), float(match.group(2))
    if not (-90.0 <= lat <= 90.0):
        raise LocationValidationError(f"Invalid latitude {lat}: must be between -90 and 90.")
    if not (-180.0 <= lon <= 180.0):
        raise LocationValidationError(f"Invalid longitude {lon}: must be between -180 and 180.")
    return lat, lon


def _similarity(a: str, b: str) -> float:
    return round(SequenceMatcher(None, a.lower().strip(), b.lower().strip()).ratio(), 3)


def _describe_wmo(code: Optional[int]) -> tuple[str, str]:
    if code is None:
        return ("Unknown", "cloud")
    return WMO_CODES.get(int(code), (f"Weather code {code}", "cloud"))


async def _reverse_geocode(client: httpx.AsyncClient, lat: float, lon: float) -> LocationCandidate:
    name = f"{lat:.4f}, {lon:.4f}"
    display_name = f"Coordinates ({lat:.4f}, {lon:.4f})"
    country = country_code = admin1 = None

    try:
        resp = await client.get(
            NOMINATIM_REVERSE_URL,
            params={"lat": lat, "lon": lon, "format": "jsonv2", "addressdetails": 1},
            headers={"User-Agent": USER_AGENT},
        )
        if resp.status_code == 200 and not resp.json().get("error"):
            data = resp.json()
            addr = data.get("address") or {}
            name = (
                addr.get("city")
                or addr.get("town")
                or addr.get("village")
                or addr.get("municipality")
                or addr.get("state")
                or name
            )
            display_name = data.get("display_name") or display_name
            country = addr.get("country")
            cc = addr.get("country_code")
            country_code = cc.upper() if isinstance(cc, str) else None
            admin1 = addr.get("state") or addr.get("region")
    except (httpx.HTTPError, ValueError):
        try:
            p_resp = await client.get(
                PHOTON_REVERSE_URL,
                params={"lat": lat, "lon": lon, "lang": "en"},
                headers={"User-Agent": USER_AGENT},
            )
            if p_resp.status_code == 200:
                feats = p_resp.json().get("features") or []
                if feats:
                    props = feats[0].get("properties") or {}
                    name = props.get("city") or props.get("town") or props.get("name") or name
                    country = props.get("country")
                    cc = props.get("countrycode")
                    country_code = cc.upper() if isinstance(cc, str) else None
                    admin1 = props.get("state")
                    parts = [props.get("name"), props.get("city"), admin1, country]
                    display_name = ", ".join(dict.fromkeys(p for p in parts if p)) or display_name
        except (httpx.HTTPError, ValueError):
            pass

    return LocationCandidate(
        name=name,
        display_name=display_name,
        country=country,
        country_code=country_code,
        admin1=admin1,
        latitude=lat,
        longitude=lon,
        location_type="coordinates",
        timezone="auto",
        source="coordinates",
    )


async def _query_open_meteo(client: httpx.AsyncClient, query: str, count: int = 8) -> tuple[list[LocationCandidate], bool]:
    try:
        resp = await client.get(
            OPEN_METEO_GEOCODE_URL,
            params={"name": query, "count": count, "language": "en", "format": "json"},
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []
    except (httpx.HTTPError, ValueError):
        return [], False

    is_postal = bool(POSTAL_CODE_RE.match(query.strip()))
    out: list[LocationCandidate] = []
    for item in results:
        name, lat, lon = item.get("name"), item.get("latitude"), item.get("longitude")
        if not name or lat is None or lon is None:
            continue
        display_name = ", ".join(p for p in (name, item.get("admin1"), item.get("country")) if p)
        score = max(_similarity(query, name), _similarity(query, display_name))
        feature = (item.get("feature_code") or "").upper()
        loc_type = "postal_code" if is_postal else ("city" if feature in {"PPLC", "PPLA", "PPLA2"} else ("town" if feature.startswith("PPL") else "city"))
        out.append(
            LocationCandidate(
                name=name,
                display_name=display_name,
                country=item.get("country"),
                country_code=(item.get("country_code") or "").upper() or None,
                admin1=item.get("admin1"),
                latitude=float(lat),
                longitude=float(lon),
                location_type=loc_type,
                timezone=item.get("timezone") or "UTC",
                match_score=score,
                fuzzy_matched=score < 0.85,
                source="open-meteo",
            )
        )
    return out, True


async def _query_nominatim(client: httpx.AsyncClient, query: str, limit: int = 6) -> tuple[list[LocationCandidate], bool]:
    try:
        resp = await client.get(
            NOMINATIM_SEARCH_URL,
            params={"q": query, "format": "jsonv2", "addressdetails": 1, "limit": limit, "accept-language": "en"},
            headers={"User-Agent": USER_AGENT},
        )
        resp.raise_for_status()
        results = resp.json()
    except (httpx.HTTPError, ValueError):
        return [], False

    if not isinstance(results, list):
        return [], True

    is_postal = bool(POSTAL_CODE_RE.match(query.strip()))
    out: list[LocationCandidate] = []
    for item in results:
        lat, lon = item.get("lat"), item.get("lon")
        if lat is None or lon is None:
            continue
        addr = item.get("address") or {}
        display_name = item.get("display_name") or query
        name = item.get("name") or addr.get("city") or addr.get("town") or addr.get("postcode") or display_name.split(",")[0].strip()
        cc = addr.get("country_code")
        score = max(_similarity(query, name), _similarity(query, display_name))
        if is_postal and query.strip().lower() in display_name.lower():
            score = max(score, 0.95)
        cat = (item.get("category") or "").lower()
        osm_type = (item.get("type") or "").lower()
        if is_postal or osm_type in {"postcode", "postal_code"}:
            loc_type = "postal_code"
        elif cat in {"tourism", "historic", "amenity", "leisure", "monument", "building", "man_made"}:
            loc_type = "landmark"
        elif osm_type in {"town", "village", "hamlet"}:
            loc_type = "town"
        else:
            loc_type = "city"

        out.append(
            LocationCandidate(
                name=name,
                display_name=display_name,
                country=addr.get("country"),
                country_code=cc.upper() if isinstance(cc, str) else None,
                admin1=addr.get("state") or addr.get("region"),
                latitude=float(lat),
                longitude=float(lon),
                location_type=loc_type,
                timezone="auto",
                match_score=score,
                fuzzy_matched=score < 0.85,
                source="nominatim",
            )
        )
    return out, True


async def _query_photon(client: httpx.AsyncClient, query: str, limit: int = 5) -> tuple[list[LocationCandidate], bool]:
    try:
        resp = await client.get(
            PHOTON_SEARCH_URL,
            params={"q": query, "limit": limit, "lang": "en"},
            headers={"User-Agent": USER_AGENT},
        )
        resp.raise_for_status()
        features = resp.json().get("features") or []
    except (httpx.HTTPError, ValueError):
        return [], False

    out: list[LocationCandidate] = []
    for feat in features:
        coords = (feat.get("geometry") or {}).get("coordinates") or []
        props = feat.get("properties") or {}
        if len(coords) < 2:
            continue
        lon, lat = float(coords[0]), float(coords[1])
        name = props.get("name") or props.get("city") or query
        display_name = ", ".join(dict.fromkeys(p for p in (name, props.get("city"), props.get("state"), props.get("country")) if p))
        score = max(_similarity(query, name), _similarity(query, display_name))
        cc = props.get("countrycode")
        out.append(
            LocationCandidate(
                name=name,
                display_name=display_name,
                country=props.get("country"),
                country_code=cc.upper() if isinstance(cc, str) else None,
                admin1=props.get("state"),
                latitude=lat,
                longitude=lon,
                location_type="landmark" if props.get("osm_key") in {"tourism", "historic", "man_made"} else "city",
                timezone="auto",
                match_score=score,
                fuzzy_matched=score < 0.85,
                source="photon",
            )
        )
    return out, True


def _deduplicate(candidates: list[LocationCandidate]) -> list[LocationCandidate]:
    unique: list[LocationCandidate] = []
    for cand in candidates:
        match = next(
            (u for u in unique if abs(u.latitude - cand.latitude) < 0.05 and abs(u.longitude - cand.longitude) < 0.05),
            None,
        )
        if not match:
            unique.append(cand)
        else:
            if match.timezone == "auto" and cand.timezone not in ("auto", "UTC"):
                match.timezone = cand.timezone
            if not match.country and cand.country:
                match.country = cand.country
    return unique


async def search_locations(query: str, *, allow_fuzzy: bool = True, limit: int = 5) -> list[LocationCandidate]:
    cleaned = query.strip()
    if not cleaned:
        raise LocationValidationError("Location query cannot be empty.")

    coords = parse_coordinates(cleaned)
    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
        if coords is not None:
            return [await _reverse_geocode(client, coords[0], coords[1])]

        is_postal = bool(POSTAL_CODE_RE.match(cleaned))
        (om_res, om_ok), (nom_res, nom_ok) = await asyncio.gather(
            _query_open_meteo(client, cleaned),
            _query_nominatim(client, cleaned),
        )
        if not om_ok and not nom_ok:
            raise UpstreamServiceError("Geocoding providers are currently unreachable.")

        combined = (nom_res + om_res) if is_postal else (om_res + nom_res)
        if not combined:
            photon_res, _ = await _query_photon(client, cleaned)
            combined.extend(photon_res)

        if not combined and allow_fuzzy:
            norm = re.sub(r"\s+", " ", re.sub(r"[^\w\s,.-]", " ", cleaned)).strip()
            variants = [v for v in (norm, norm.split(",")[0].strip() if "," in norm else "", norm[:-1] if " " not in norm and len(norm) >= 5 else "") if v and v.lower() != cleaned.lower()]
            for variant in variants:
                v_om, _ = await _query_open_meteo(client, variant, count=5)
                v_nom, _ = await _query_nominatim(client, variant, limit=4)
                for item in v_om + v_nom:
                    item.fuzzy_matched = True
                    item.match_score = min(item.match_score, _similarity(cleaned, item.name))
                if v_om or v_nom:
                    combined.extend(v_om + v_nom)
                    break

    deduped = sorted(_deduplicate(combined), key=lambda c: c.match_score, reverse=True)
    if not allow_fuzzy:
        deduped = [c for c in deduped if c.match_score >= 0.72]
    return deduped[:limit]


async def resolve_location(query: str, *, allow_fuzzy: bool = True) -> tuple[LocationCandidate, list[LocationCandidate]]:
    candidates = await search_locations(query, allow_fuzzy=allow_fuzzy, limit=5)
    if not candidates:
        raise LocationNotFoundError(
            f"Could not find a location matching '{query.strip()}'. Try a city, postal code, landmark, or 'lat, lon'."
        )
    return candidates[0], candidates[1:]


def _parse_daily(payload: dict[str, Any]) -> list[DailyWeatherSchema]:
    daily = payload.get("daily") or {}
    dates = daily.get("time") or []
    t_min = daily.get("temperature_2m_min") or []
    t_max = daily.get("temperature_2m_max") or []
    t_mean = daily.get("temperature_2m_mean") or []
    precip = daily.get("precipitation_sum") or []
    wind = daily.get("wind_speed_10m_max") or []
    codes = daily.get("weather_code") or []

    entries: list[DailyWeatherSchema] = []
    for idx, day_str in enumerate(dates):
        lo = t_min[idx] if idx < len(t_min) else None
        hi = t_max[idx] if idx < len(t_max) else None
        avg = t_mean[idx] if idx < len(t_mean) else None
        if lo is None and hi is None:
            continue
        lo = hi if lo is None else lo
        hi = lo if hi is None else hi
        avg = (float(lo) + float(hi)) / 2.0 if avg is None else float(avg)
        code = codes[idx] if idx < len(codes) else None
        condition, _ = _describe_wmo(code)
        entries.append(
            DailyWeatherSchema(
                entry_date=date.fromisoformat(day_str),
                temp_min=round(float(lo), 2),
                temp_max=round(float(hi), 2),
                temp_mean=round(avg, 2),
                precipitation_mm=round(float(precip[idx]), 2) if idx < len(precip) and precip[idx] is not None else None,
                wind_speed_max=round(float(wind[idx]), 2) if idx < len(wind) and wind[idx] is not None else None,
                weather_code=int(code) if code is not None else None,
                condition=condition,
            )
        )
    return entries


async def fetch_current_weather(
    location: LocationCandidate,
    alternatives: list[LocationCandidate],
    unit: TemperatureUnit = "celsius",
) -> CurrentWeatherResponse:
    params = {
        "latitude": location.latitude,
        "longitude": location.longitude,
        "temperature_unit": unit,
        "wind_speed_unit": "kmh",
        "timezone": "auto",
        "forecast_days": 7,
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,is_day,precipitation,weather_code,cloud_cover,surface_pressure,wind_speed_10m,wind_direction_10m,wind_gusts_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset,uv_index_max,precipitation_sum,wind_speed_10m_max",
    }
    aqi_params = {
        "latitude": location.latitude,
        "longitude": location.longitude,
        "current": "us_aqi,pm10,pm2_5,nitrogen_dioxide,ozone",
    }

    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
        wx_resp, aqi_resp = await asyncio.gather(
            client.get(FORECAST_API_URL, params=params),
            client.get(AIR_QUALITY_API_URL, params=aqi_params),
            return_exceptions=True,
        )

    if isinstance(wx_resp, Exception):
        raise UpstreamServiceError(f"Weather request failed: {wx_resp}") from wx_resp
    try:
        wx_resp.raise_for_status()
        payload = wx_resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise UpstreamServiceError(f"Failed to retrieve current weather: {exc}") from exc

    cur = payload.get("current") or {}
    if "temperature_2m" not in cur:
        raise UpstreamServiceError("Upstream weather API returned incomplete data.")

    if payload.get("timezone"):
        location.timezone = payload["timezone"]

    w_code = int(cur.get("weather_code", 0))
    condition, icon = _describe_wmo(w_code)
    daily = payload.get("daily") or {}
    uv_list = daily.get("uv_index_max") or []
    sunrise_list = daily.get("sunrise") or []
    sunset_list = daily.get("sunset") or []

    aqi: Optional[AirQualitySchema] = None
    if isinstance(aqi_resp, httpx.Response) and aqi_resp.status_code == 200:
        aqi_cur = aqi_resp.json().get("current") or {}
        if aqi_cur:
            val = aqi_cur.get("us_aqi")
            aqi_int = int(val) if val is not None else None
            cat = None
            if aqi_int is not None:
                cat = next(
                    (label for bound, label in ((50, "Good"), (100, "Moderate"), (150, "Unhealthy for Sensitive Groups"), (200, "Unhealthy"), (300, "Very Unhealthy")) if aqi_int <= bound),
                    "Hazardous",
                )
            aqi = AirQualitySchema(
                us_aqi=aqi_int,
                aqi_category=cat,
                pm2_5=aqi_cur.get("pm2_5"),
                pm10=aqi_cur.get("pm10"),
                ozone=aqi_cur.get("ozone"),
                nitrogen_dioxide=aqi_cur.get("nitrogen_dioxide"),
            )

    details = CurrentWeatherDetails(
        temperature=round(float(cur["temperature_2m"]), 1),
        apparent_temperature=round(float(cur["apparent_temperature"]), 1) if cur.get("apparent_temperature") is not None else None,
        humidity=int(cur["relative_humidity_2m"]) if cur.get("relative_humidity_2m") is not None else None,
        wind_speed=round(float(cur["wind_speed_10m"]), 1) if cur.get("wind_speed_10m") is not None else None,
        wind_direction=int(cur["wind_direction_10m"]) if cur.get("wind_direction_10m") is not None else None,
        wind_gusts=round(float(cur["wind_gusts_10m"]), 1) if cur.get("wind_gusts_10m") is not None else None,
        pressure_hpa=round(float(cur["surface_pressure"]), 1) if cur.get("surface_pressure") is not None else None,
        cloud_cover=int(cur["cloud_cover"]) if cur.get("cloud_cover") is not None else None,
        precipitation_mm=round(float(cur["precipitation"]), 2) if cur.get("precipitation") is not None else None,
        uv_index=round(float(uv_list[0]), 1) if uv_list and uv_list[0] is not None else None,
        is_day=bool(cur.get("is_day")) if cur.get("is_day") is not None else None,
        weather_code=w_code,
        condition=condition,
        icon=icon,
        observed_at=cur.get("time"),
        sunrise=sunrise_list[0] if sunrise_list else None,
        sunset=sunset_list[0] if sunset_list else None,
    )

    return CurrentWeatherResponse(
        location=location,
        alternatives=alternatives,
        temperature_unit=unit,
        unit_symbol="°C" if unit == "celsius" else "°F",
        current=details,
        forecast_daily=_parse_daily(payload),
        air_quality=aqi,
    )


async def _fetch_daily_segment(
    client: httpx.AsyncClient, url: str, lat: float, lon: float, start_date: date, end_date: date, unit: TemperatureUnit
) -> tuple[list[DailyWeatherSchema], Optional[str]]:
    resp = await client.get(
        url,
        params={
            "latitude": lat,
            "longitude": lon,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "temperature_unit": unit,
            "wind_speed_unit": "kmh",
            "timezone": "auto",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,temperature_2m_mean,precipitation_sum,wind_speed_10m_max",
        },
    )
    resp.raise_for_status()
    payload = resp.json()
    return _parse_daily(payload), payload.get("timezone")


async def fetch_date_range_weather(
    lat: float, lon: float, start_date: date, end_date: date, unit: TemperatureUnit = "celsius"
) -> dict[str, Any]:
    # Archive holds historical data older than ~5 days; Forecast handles recent + upcoming dates.
    cutoff = date.today() - timedelta(days=5)

    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
        if end_date < cutoff:
            tasks = [_fetch_daily_segment(client, ARCHIVE_API_URL, lat, lon, start_date, end_date, unit)]
        elif start_date >= cutoff:
            tasks = [_fetch_daily_segment(client, FORECAST_API_URL, lat, lon, start_date, end_date, unit)]
        else:
            tasks = [
                _fetch_daily_segment(client, ARCHIVE_API_URL, lat, lon, start_date, cutoff - timedelta(days=1), unit),
                _fetch_daily_segment(client, FORECAST_API_URL, lat, lon, cutoff, end_date, unit),
            ]

        cur_task = client.get(FORECAST_API_URL, params={"latitude": lat, "longitude": lon, "temperature_unit": unit, "current": "temperature_2m"})
        try:
            segments = await asyncio.gather(*tasks)
        except httpx.HTTPError as exc:
            raise UpstreamServiceError(f"Failed to fetch weather for {start_date}..{end_date}: {exc}") from exc

        current_temp = None
        try:
            cur_resp = await cur_task
            if cur_resp.status_code == 200:
                val = (cur_resp.json().get("current") or {}).get("temperature_2m")
                if val is not None:
                    current_temp = round(float(val), 1)
        except httpx.HTTPError:
            pass

    entries: list[DailyWeatherSchema] = []
    seen: set[date] = set()
    tz = "UTC"
    for seg_entries, seg_tz in segments:
        if seg_tz:
            tz = seg_tz
        for item in seg_entries:
            if item.entry_date not in seen:
                seen.add(item.entry_date)
                entries.append(item)

    entries.sort(key=lambda e: e.entry_date)
    if not entries:
        raise UpstreamServiceError(f"No temperature data returned for {start_date}..{end_date}.")

    return {
        "timezone": tz,
        "avg_temp": round(sum(e.temp_mean for e in entries) / len(entries), 2),
        "min_temp": round(min(e.temp_min for e in entries), 2),
        "max_temp": round(max(e.temp_max for e in entries), 2),
        "current_temp": current_temp,
        "weather_summary": Counter(e.condition for e in entries).most_common(1)[0][0],
        "daily_entries": entries,
    }


def build_google_maps_data(location: LocationCandidate) -> dict[str, Any]:
    lat, lon = location.latitude, location.longitude
    coord = f"{lat},{lon}"
    if GOOGLE_MAPS_API_KEY:
        embed_url = f"https://www.google.com/maps/embed/v1/place?key={quote_plus(GOOGLE_MAPS_API_KEY)}&q={coord}&zoom=11"
        mode = "google_maps_embed_api"
    else:
        embed_url = f"https://maps.google.com/maps?q={coord}&z=11&output=embed"
        mode = "google_maps_public_embed"

    return {
        "mode": mode,
        "coordinates": {"latitude": lat, "longitude": lon},
        "map_url": f"https://www.google.com/maps/search/?api=1&query={coord}",
        "directions_url": f"https://www.google.com/maps/dir/?api=1&destination={coord}",
        "street_view_url": f"https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={coord}",
        "embed_url": embed_url,
    }


async def _fetch_youtube(client: httpx.AsyncClient, location: LocationCandidate) -> dict[str, Any]:
    q = f"{location.name} {location.country}".strip() if location.country else location.name
    if YOUTUBE_API_KEY:
        try:
            resp = await client.get(
                YOUTUBE_SEARCH_URL,
                params={"part": "snippet", "q": f"{q} travel guide weather", "type": "video", "maxResults": 4, "key": YOUTUBE_API_KEY},
            )
            resp.raise_for_status()
            videos = []
            for item in resp.json().get("items") or []:
                vid = (item.get("id") or {}).get("videoId")
                snip = item.get("snippet") or {}
                if not vid:
                    continue
                thumbs = snip.get("thumbnails") or {}
                videos.append(
                    {
                        "video_id": vid,
                        "title": snip.get("title"),
                        "channel": snip.get("channelTitle"),
                        "thumbnail_url": (thumbs.get("medium") or thumbs.get("default") or {}).get("url"),
                        "watch_url": f"https://www.youtube.com/watch?v={vid}",
                        "embed_url": f"https://www.youtube.com/embed/{vid}",
                    }
                )
            if videos:
                return {"mode": "youtube_data_api_v3", "query": q, "videos": videos}
        except (httpx.HTTPError, ValueError):
            pass

    topics = [
        ("Travel & City Guide", f"{q} travel guide"),
        ("4K Walking Tour", f"{q} walking tour 4k"),
        ("Weather & Seasons", f"{q} weather climate"),
        ("Aerial Drone View", f"{q} aerial drone view"),
    ]
    return {
        "mode": "youtube_search_links",
        "query": q,
        "videos": [
            {
                "video_id": None,
                "title": f"{location.name} — {label}",
                "channel": "YouTube Search",
                "thumbnail_url": None,
                "watch_url": f"https://www.youtube.com/results?search_query={quote_plus(topic_q)}",
                "embed_url": None,
            }
            for label, topic_q in topics
        ],
    }


async def _fetch_wikipedia(client: httpx.AsyncClient, location: LocationCandidate) -> Optional[dict[str, Any]]:
    pois: list[dict[str, Any]] = []
    try:
        geo = await client.get(
            WIKIPEDIA_API_URL,
            params={"action": "query", "list": "geosearch", "gscoord": f"{location.latitude}|{location.longitude}", "gsradius": 10000, "gslimit": 5, "format": "json"},
        )
        if geo.status_code == 200:
            for item in ((geo.json().get("query") or {}).get("geosearch")) or []:
                if item.get("title"):
                    pois.append(
                        {
                            "title": item["title"],
                            "distance_m": round(float(item.get("dist", 0)), 1),
                            "url": f"https://en.wikipedia.org/wiki/{quote(item['title'].replace(' ', '_'))}",
                        }
                    )
    except (httpx.HTTPError, ValueError):
        pass

    summary = None
    titles = [location.name] + ([pois[0]["title"]] if pois else [])
    for title in titles:
        if not title or ("," in title and title == location.name):
            continue
        try:
            resp = await client.get(f"{WIKIPEDIA_SUMMARY_URL}/{quote(title.strip().replace(' ', '_'))}")
            if resp.status_code == 200:
                data = resp.json()
                if data.get("type") != "disambiguation" and data.get("extract"):
                    summary = {
                        "title": data.get("title"),
                        "description": data.get("description"),
                        "extract": data.get("extract"),
                        "thumbnail_url": (data.get("thumbnail") or {}).get("source"),
                        "article_url": ((data.get("content_urls") or {}).get("desktop") or {}).get("page"),
                    }
                    break
        except (httpx.HTTPError, ValueError):
            continue

    return {"summary": summary, "nearby_points_of_interest": pois} if (summary or pois) else None


async def _fetch_country_info(client: httpx.AsyncClient, country_code: Optional[str]) -> Optional[dict[str, Any]]:
    if not country_code or len(country_code.strip()) != 2:
        return None
    cc = country_code.strip().upper()
    try:
        info_resp, hol_resp = await asyncio.gather(
            client.get(f"{NAGER_COUNTRY_URL}/{cc}"),
            client.get(f"{NAGER_HOLIDAYS_URL}/{cc}"),
            return_exceptions=True,
        )
        info = info_resp.json() if isinstance(info_resp, httpx.Response) and info_resp.status_code == 200 else {}
        hol_raw = hol_resp.json() if isinstance(hol_resp, httpx.Response) and hol_resp.status_code == 200 else []
        holidays = [
            {"date": str(h["date"]), "name": str(h["name"])}
            for h in (hol_raw[:4] if isinstance(hol_raw, list) else [])
            if isinstance(h, dict) and h.get("date") and h.get("name")
        ]
        if not info and not holidays:
            return None
        return {
            "name": info.get("commonName") or cc,
            "official_name": info.get("officialName"),
            "country_code": cc,
            "region": info.get("region"),
            "borders": [b.get("commonName") for b in (info.get("borders") or []) if isinstance(b, dict) and b.get("commonName")][:6],
            "upcoming_holidays": holidays,
            "flag_emoji": "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in cc) if cc.isalpha() else "",
            "flag_svg": f"https://flagcdn.com/{cc.lower()}.svg",
        }
    except (httpx.HTTPError, ValueError):
        return None


async def fetch_location_integrations(location: LocationCandidate) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
        yt, wiki, country = await asyncio.gather(
            _fetch_youtube(client, location),
            _fetch_wikipedia(client, location),
            _fetch_country_info(client, location.country_code),
            return_exceptions=True,
        )
    return {
        "google_maps": build_google_maps_data(location),
        "youtube": yt if not isinstance(yt, Exception) else {"mode": "unavailable", "videos": []},
        "wikipedia": wiki if not isinstance(wiki, Exception) else None,
        "country_info": country if not isinstance(country, Exception) else None,
    }
