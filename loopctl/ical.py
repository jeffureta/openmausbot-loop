"""Pure-Python RFC 5545 (.ics) exporter for Allocate Loop shifts."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Sequence

from loopctl.models import Shift


def _escape_ics_text(value: str) -> str:
    """Escape special characters according to RFC 5545 section 3.3.11."""
    return (
        value.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fold_ics_line(line: str) -> str:
    """Fold lines longer than 75 octets with CRLF + single space per RFC 5545."""
    encoded = line.encode("utf-8")
    if len(encoded) <= 75:
        return line
    chunks: list[str] = []
    current = ""
    limit = 75
    for ch in line:
        candidate = current + ch
        if len(candidate.encode("utf-8")) > limit:
            chunks.append(current)
            current = " " + ch
            limit = 75
        else:
            current = candidate
    if current:
        chunks.append(current)
    return "\r\n".join(chunks)


def _parse_hhmm(raw: str) -> time:
    parts = [int(p) for p in raw.strip().split(":")]
    if len(parts) == 2:
        return time(parts[0], parts[1], 0)
    if len(parts) == 3:
        return time(parts[0], parts[1], parts[2])
    raise ValueError(f"Invalid time format: {raw!r}")


def _format_dt_local(d: date, t: time) -> str:
    return f"{d.strftime('%Y%m%d')}T{t.strftime('%H%M%S')}"


def export_shifts_to_ics(
    shifts: Sequence[Shift],
    *,
    dtstamp: datetime | None = None,
) -> str:
    """Render Shift objects as an RFC 5545 VCALENDAR string with CRLF endings."""
    stamp_dt = (dtstamp or datetime.now(timezone.utc)).astimezone(timezone.utc)
    stamp_str = stamp_dt.strftime("%Y%m%dT%H%M%SZ")

    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//loopctl//Allocate Loop Exporter//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]

    for shift in shifts:
        shift_date = date.fromisoformat(shift.date)
        start_t = _parse_hhmm(shift.start_time)
        end_t = _parse_hhmm(shift.end_time)
        end_date = shift_date + timedelta(days=1) if end_t <= start_t else shift_date

        summary = f"{shift.title} ({shift.ward})" if shift.ward else shift.title
        location = shift.location or shift.ward

        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{_escape_ics_text(shift.shift_id)}@loopctl",
                f"DTSTAMP:{stamp_str}",
                f"DTSTART:{_format_dt_local(shift_date, start_t)}",
                f"DTEND:{_format_dt_local(end_date, end_t)}",
                f"SUMMARY:{_escape_ics_text(summary)}",
                f"LOCATION:{_escape_ics_text(location)}",
            ]
        )
        desc_parts = [p for p in (shift.role, shift.notes) if p]
        if desc_parts:
            lines.append(f"DESCRIPTION:{_escape_ics_text(' - '.join(desc_parts))}")
        lines.append("END:VEVENT")

    lines.append("END:VCALENDAR")
    folded = [_fold_ics_line(line) for line in lines]
    return "\r\n".join(folded) + "\r\n"
