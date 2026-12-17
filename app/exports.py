import csv
from datetime import datetime, timezone
import io
import json
import xml.etree.ElementTree as ET
from xml.dom import minidom

from app.schemas import ExportFormat, WeatherRecordResponse


def _unit_sym(unit: str) -> str:
    return "C" if unit == "celsius" else "F"


def _pdf_escape(text: str) -> str:
    for src, dst in (("°", " deg "), ("—", "-"), ("–", "-"), ("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"')):
        text = text.replace(src, dst)
    safe = text.encode("latin-1", "replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def export_json(records: list[WeatherRecordResponse]) -> bytes:
    payload = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "total_records": len(records),
        "records": [r.model_dump(mode="json") for r in records],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")


def export_csv(records: list[WeatherRecordResponse]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "record_id", "location_name", "display_name", "country", "location_type",
            "latitude", "longitude", "timezone", "start_date", "end_date", "temperature_unit",
            "record_avg_temp", "record_min_temp", "record_max_temp", "weather_summary", "notes",
            "entry_date", "daily_temp_min", "daily_temp_max", "daily_temp_mean",
            "precipitation_mm", "wind_speed_max_kmh", "daily_condition", "google_maps_url",
        ]
    )
    for r in records:
        gmaps_url = ((r.integrations or {}).get("google_maps") or {}).get("map_url", "")
        base = [
            r.id, r.location_name, r.display_name, r.country or "", r.location_type,
            r.latitude, r.longitude, r.timezone, r.start_date.isoformat(), r.end_date.isoformat(),
            r.temperature_unit, r.avg_temp, r.min_temp, r.max_temp, r.weather_summary, r.notes or "",
        ]
        if r.daily_entries:
            for d in r.daily_entries:
                writer.writerow(
                    base + [
                        d.entry_date.isoformat(), d.temp_min, d.temp_max, d.temp_mean,
                        "" if d.precipitation_mm is None else d.precipitation_mm,
                        "" if d.wind_speed_max is None else d.wind_speed_max,
                        d.condition, gmaps_url,
                    ]
                )
        else:
            writer.writerow(base + ["", "", "", "", "", "", "", gmaps_url])
    return buf.getvalue().encode("utf-8-sig")


def export_xml(records: list[WeatherRecordResponse]) -> bytes:
    root = ET.Element("weather_export", exported_at=datetime.now(timezone.utc).isoformat(), total_records=str(len(records)))
    for r in records:
        rec_el = ET.SubElement(root, "weather_record", id=str(r.id))
        fields = {
            "raw_query": r.raw_query,
            "location_name": r.location_name,
            "display_name": r.display_name,
            "country": r.country or "",
            "location_type": r.location_type,
            "latitude": str(r.latitude),
            "longitude": str(r.longitude),
            "timezone": r.timezone,
            "start_date": r.start_date.isoformat(),
            "end_date": r.end_date.isoformat(),
            "temperature_unit": r.temperature_unit,
            "avg_temp": str(r.avg_temp),
            "min_temp": str(r.min_temp),
            "max_temp": str(r.max_temp),
            "current_temp": "" if r.current_temp is None else str(r.current_temp),
            "weather_summary": r.weather_summary,
            "notes": r.notes or "",
            "created_at": r.created_at.isoformat(),
            "updated_at": r.updated_at.isoformat(),
        }
        for k, v in fields.items():
            ET.SubElement(rec_el, k).text = v

        gmaps_url = ((r.integrations or {}).get("google_maps") or {}).get("map_url")
        if gmaps_url:
            ET.SubElement(rec_el, "google_maps_url").text = str(gmaps_url)

        daily_el = ET.SubElement(rec_el, "daily_entries")
        for d in r.daily_entries:
            day_el = ET.SubElement(daily_el, "day", date=d.entry_date.isoformat())
            for k, v in (
                ("temp_min", str(d.temp_min)),
                ("temp_max", str(d.temp_max)),
                ("temp_mean", str(d.temp_mean)),
                ("precipitation_mm", "" if d.precipitation_mm is None else str(d.precipitation_mm)),
                ("wind_speed_max", "" if d.wind_speed_max is None else str(d.wind_speed_max)),
                ("condition", d.condition),
            ):
                ET.SubElement(day_el, k).text = v

    return minidom.parseString(ET.tostring(root, encoding="utf-8")).toprettyxml(indent="  ", encoding="utf-8")


def export_markdown(records: list[WeatherRecordResponse]) -> bytes:
    lines = [
        "# WeatherScope Export Report",
        "",
        f"- **Exported At (UTC):** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}",
        f"- **Total Records:** {len(records)}",
        "",
    ]
    if not records:
        lines.append("_No weather records found._")
        return "\n".join(lines).encode("utf-8")

    lines.extend(["| ID | Location | Type | Date Range | Avg | Min | Max | Condition |", "|---:|---|---|---|---|---|---|---|"])
    for r in records:
        u = f"°{_unit_sym(r.temperature_unit)}"
        lines.append(f"| {r.id} | {r.location_name} ({r.country or 'N/A'}) | {r.location_type} | {r.start_date} to {r.end_date} | {r.avg_temp}{u} | {r.min_temp}{u} | {r.max_temp}{u} | {r.weather_summary} |")
    lines.append("")

    for r in records:
        u = f"°{_unit_sym(r.temperature_unit)}"
        gmaps_url = ((r.integrations or {}).get("google_maps") or {}).get("map_url")
        lines.extend([
            f"### Record #{r.id}: {r.location_name}",
            f"- **Display Name:** {r.display_name}",
            f"- **Coordinates:** `{r.latitude}, {r.longitude}` (`{r.timezone}`)",
            f"- **Date Range:** `{r.start_date}` to `{r.end_date}` | **Avg/Min/Max:** `{r.avg_temp}{u}` / `{r.min_temp}{u}` / `{r.max_temp}{u}`",
        ])
        if r.notes:
            lines.append(f"- **Notes:** {r.notes}")
        if gmaps_url:
            lines.append(f"- **Google Maps:** [Open Map]({gmaps_url})")
        lines.append("")
        if r.daily_entries:
            lines.extend(["| Date | Min | Max | Mean | Precip (mm) | Wind Max (km/h) | Condition |", "|---|---:|---:|---:|---:|---:|---|"])
            for d in r.daily_entries:
                lines.append(
                    f"| {d.entry_date} | {d.temp_min}{u} | {d.temp_max}{u} | {d.temp_mean}{u} | "
                    f"{'-' if d.precipitation_mm is None else d.precipitation_mm} | "
                    f"{'-' if d.wind_speed_max is None else d.wind_speed_max} | {d.condition} |"
                )
            lines.append("")
    return "\n".join(lines).encode("utf-8")


def _wrap(text: str, width: int = 92) -> list[str]:
    if len(text) <= width:
        return [text]
    lines, cur = [], ""
    for word in text.split(" "):
        candidate = f"{cur} {word}".strip()
        if len(candidate) <= width:
            cur = candidate
        else:
            if cur:
                lines.append(cur)
            cur = word[:width]
    if cur:
        lines.append(cur)
    return lines or [text[:width]]


def export_pdf(records: list[WeatherRecordResponse]) -> bytes:
    styled: list[tuple[str, int, str]] = [
        ("F2", 16, "WeatherScope - Export Report"),
        ("F1", 10, f"Generated (UTC): {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} | Total Records: {len(records)}"),
        ("F1", 10, "-" * 92),
    ]
    if not records:
        styled.append(("F1", 11, "No weather records found."))
    else:
        for r in records:
            u = f" deg {_unit_sym(r.temperature_unit)}"
            styled.append(("F2", 12, f"Record #{r.id}: {r.location_name} ({r.country or 'N/A'})"))
            for line in _wrap(f"Full Name: {r.display_name}", 90):
                styled.append(("F1", 9, line))
            styled.append(("F1", 9, f"Coords: {r.latitude:.4f}, {r.longitude:.4f} | Type: {r.location_type} | TZ: {r.timezone}"))
            styled.append(("F1", 9, f"Dates: {r.start_date} to {r.end_date} | Avg: {r.avg_temp}{u} | Min: {r.min_temp}{u} | Max: {r.max_temp}{u}"))
            styled.append(("F1", 9, f"Summary: {r.weather_summary}"))
            if r.notes:
                for line in _wrap(f"Notes: {r.notes}", 90):
                    styled.append(("F1", 9, line))
            if r.daily_entries:
                styled.append(("F2", 9, "Date         Min       Max       Mean      Precip(mm)  Wind(km/h)  Condition"))
                for d in r.daily_entries:
                    precip = "-" if d.precipitation_mm is None else f"{d.precipitation_mm:.1f}"
                    wind = "-" if d.wind_speed_max is None else f"{d.wind_speed_max:.1f}"
                    styled.append(("F3", 8, f"{d.entry_date.isoformat()}   {d.temp_min:<9.1f} {d.temp_max:<9.1f} {d.temp_mean:<9.1f} {precip:<11} {wind:<11} {d.condition[:22]}"))
            styled.append(("F1", 9, "-" * 92))

    pages: list[list[tuple[str, int, str]]] = []
    page: list[tuple[str, int, str]] = []
    y = 752
    for item in styled:
        lh = item[1] + 5
        if y - lh < 48:
            pages.append(page)
            page, y = [], 752
        page.append(item)
        y -= lh
    pages.append(page)

    objects: list[bytes] = [
        b"",
        b"",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
    ]
    page_ids: list[int] = []
    for idx, lines_on_page in enumerate(pages, start=1):
        cmds = ["BT"]
        cy = 752
        for font, size, text in lines_on_page:
            cmds.extend([f"/{font} {size} Tf", f"1 0 0 1 42 {cy} Tm", f"({_pdf_escape(text)}) Tj"])
            cy -= size + 5
        cmds.extend(["/F1 8 Tf", "1 0 0 1 515 26 Tm", f"(Page {idx}/{len(pages)}) Tj", "ET"])
        stream = "\n".join(cmds).encode("latin-1", "replace")
        content_id = len(objects) + 1
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream")
        page_id = len(objects) + 1
        page_ids.append(page_id)
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R >> >> /Contents {content_id} 0 R >>".encode("ascii")
        )

    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(f'{pid} 0 R' for pid in page_ids)}] /Count {len(page_ids)} >>".encode("ascii")

    pdf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for obj_id, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{obj_id} 0 obj\n".encode("ascii") + body + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        pdf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    pdf.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))
    return bytes(pdf)


def generate_export(records: list[WeatherRecordResponse], fmt: ExportFormat, prefix: str = "weather_records") -> tuple[bytes, str, str]:
    table = {
        "json": (export_json, "application/json", "json"),
        "xml": (export_xml, "application/xml", "xml"),
        "csv": (export_csv, "text/csv; charset=utf-8", "csv"),
        "markdown": (export_markdown, "text/markdown; charset=utf-8", "md"),
        "pdf": (export_pdf, "application/pdf", "pdf"),
    }
    fn, mime, ext = table[fmt]
    return fn(records), mime, f"{prefix}.{ext}"
