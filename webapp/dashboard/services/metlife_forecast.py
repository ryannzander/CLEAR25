"""MetLife PM2.5 forecast: cleaner (validation, field whitelist) and page context. Stdlib only.

The forecast is made on a separate VM and ends up on a public page, so the bytes it
sends are treated as untrusted: anything malformed is refused as a whole, and only the
fields named here are copied into the result.
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime, timedelta, timezone

MAX_BODY = 65536
ISSUE_HOURS = (4, 10, 16, 22)
STALE_HOURS = 8                         # older than this, the forecast is stale
WINDOW_HOURS = 12                       # hours after issue that a forecast covers

_HOURS = range(13)                      # h = 0..12
_PLACE_COUNT = 4
_MAX_TEXT = 300                         # one note or problem
_MAX_NOTES = 30
_MAX_PROBLEMS = 20                      # kept; the rest are only counted
_MAX_FUTURE = timedelta(hours=1)
_HOUR_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:00Z", re.ASCII)
_QUANTILES = ("q05", "q25", "q50", "q75", "q95")
_PROBABILITIES = ("p30", "p60")
_CALLS = ("call30", "call60")
_CITY_KEYS = tuple(f"{p}_within{h}" for p in _PROBABILITIES for h in (3, 6, 12))
_TARGET_KEYS = ("hours_with_a_monitor", "newest_value_hours_ago")


class ForecastRejected(ValueError):
    """The forecast failed validation and must not be stored or shown."""


def _require(ok, reason):
    if not ok:
        raise ForecastRejected(reason)


def _refuse_constant(name):
    raise ForecastRejected(f"{name} is not allowed")


def _number(value, low, high, name):
    """An int or float (not bool) within [low, high]. The range also excludes inf/NaN."""
    _require(type(value) in (int, float) and low <= value <= high, f"bad number: {name}")
    return value


def _text(value, limit, name):
    _require(isinstance(value, str) and len(value) <= limit, f"bad string: {name}")
    # NUL and lone surrogates survive JSON parsing but cannot be stored or served.
    _require(
        not any(c == "\x00" or "\ud800" <= c <= "\udfff" for c in value),
        f"bad characters: {name}",
    )
    return value


def _notes(value):
    """Caveats shown to the public: kept whole, or the forecast is refused."""
    _require(isinstance(value, list) and len(value) <= _MAX_NOTES, "bad list: notes")
    return [_text(item, _MAX_TEXT, "notes") for item in value]


def _problems(value):
    """Diagnostics. A degraded day makes many long ones, so they are cut, not refused."""
    _require(isinstance(value, list), "bad list: problems_while_reading")
    # Every item is checked, also the ones that are then dropped.
    items = [_text(item, MAX_BODY, "problems_while_reading") for item in value]
    kept = [
        item if len(item) <= _MAX_TEXT else item[:_MAX_TEXT - 1] + "…"
        for item in items[:_MAX_PROBLEMS]
    ]
    if len(items) > _MAX_PROBLEMS:
        kept.append(f"… and {len(items) - _MAX_PROBLEMS} more")
    return kept


def _hour_stamp(value, name):
    """Parse 'YYYY-MM-DDTHH:00Z' into an aware UTC datetime."""
    _require(isinstance(value, str) and _HOUR_STAMP.fullmatch(value), f"bad time: {name}")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%MZ")
    except ValueError:
        raise ForecastRejected(f"bad time: {name}") from None
    return parsed.replace(tzinfo=timezone.utc)


def age_hours(issue_time: str, now: datetime) -> float:
    """Hours from a stored issue_time to `now` (aware UTC)."""
    return (now - _hour_stamp(issue_time, "issue_time")).total_seconds() / 3600


def _row(row):
    _require(isinstance(row, dict), "row is not an object")
    h = row.get("h")
    _require(type(h) is int and h in _HOURS, "bad h")
    _hour_stamp(row.get("valid_utc"), "valid_utc")
    clean = {
        "station": _text(row.get("station"), 60, "station"),
        "h": h,
        "valid_utc": row["valid_utc"],
        "valid_new_york": _text(row.get("valid_new_york"), 30, "valid_new_york"),
    }
    for key in _QUANTILES:
        clean[key] = _number(row.get(key), -50, 2000, key)
    values = [clean[key] for key in _QUANTILES]
    _require(values == sorted(values), "quantiles out of order")
    for key in _PROBABILITIES:
        clean[key] = _number(row.get(key), 0, 1, key)
    for key in _CALLS:
        _require(isinstance(row.get(key), bool), f"bad flag: {key}")
        clean[key] = row[key]
    return clean


def _targets(targets, places):
    _require(isinstance(targets, dict), "bad targets")
    clean = {}
    for place in places:
        if place not in targets:
            continue
        entry = targets[place]
        _require(isinstance(entry, dict), "bad target")
        clean[place] = {
            key: None if entry.get(key) is None else _count(entry[key], key)
            for key in _TARGET_KEYS
        }
    return clean


def _count(value, name):
    _require(type(value) is int, f"bad count: {name}")
    return _number(value, 0, 10000, name)


def clean_forecast(raw: bytes, now: datetime) -> dict:
    """Validate the raw request body and return only the whitelisted fields.

    `now` is an aware UTC datetime. Raises ForecastRejected on any problem.
    """
    _require(len(raw) <= MAX_BODY, "body too large")
    try:
        data = json.loads(raw.decode("utf-8"), parse_constant=_refuse_constant)
    except ForecastRejected:
        raise
    except (ValueError, RecursionError):
        raise ForecastRejected("not valid JSON") from None
    _require(isinstance(data, dict), "not a JSON object")
    _require(data.get("test") is False, "test is not false")

    issued = _hour_stamp(data.get("issue_time"), "issue_time")
    _require(issued.hour in ISSUE_HOURS, "not an issue hour")
    _require(issued - now <= _MAX_FUTURE, "issue_time is in the future")

    rows = data.get("forecast")
    _require(
        isinstance(rows, list) and len(rows) == _PLACE_COUNT * len(_HOURS),
        "wrong number of rows",
    )
    rows = [_row(row) for row in rows]
    for row in rows:
        valid = issued + timedelta(hours=row["h"])
        _require(row["valid_utc"] == valid.strftime("%Y-%m-%dT%H:00Z"),
                 "valid_utc is not issue_time plus h")
    places = list(dict.fromkeys(row["station"] for row in rows))
    _require(len(places) == _PLACE_COUNT, "wrong number of places")
    rows.sort(key=lambda row: (places.index(row["station"]), row["h"]))
    # With the row count fixed, this also rules out a missing or repeated hour.
    _require(
        [(row["station"], row["h"]) for row in rows]
        == [(place, h) for place in places for h in _HOURS],
        "each place needs h 0..12 once",
    )

    city = data.get("city")
    _require(isinstance(city, dict) and set(city) == set(_CITY_KEYS), "bad city")

    return {
        "issue_time": data["issue_time"],
        "created": _text(data.get("created"), 40, "created"),
        "model": _text(data.get("model"), 120, "model"),
        "notes": _notes(data.get("notes")),
        "problems_while_reading": _problems(data.get("problems_while_reading")),
        "targets": _targets(data.get("targets"), places),
        "city": {key: _number(city[key], 0, 1, key) for key in _CITY_KEYS},
        "places": places,
        "forecast": rows,
    }


def _age_text(age):
    hours = int(age)
    if hours < 1:
        return "less than an hour ago"
    return "1 hour ago" if hours == 1 else f"{hours} hours ago"


def _alert(rows, stale):
    """Text for the first hour that calls an alert (60 wins over 30), else None.

    A stale forecast's alert is worded as what was forecast, not as current."""
    lead = "Smoke alert was forecast when issued" if stale else "Smoke alert"
    for level in (60, 30):
        for row in rows:
            if row[f"call{level}"]:
                return (f"{lead}: at least a 1 in 4 chance of reaching "
                        f"{level} µg/m³ by {row['valid_new_york']}")
    return None


def _chart(rows, ymax):
    """SVG point strings for one place, in a 300x112 viewBox (numbers only)."""
    def x(h):
        return 10 + h * (280 / 12)

    def points(key, ordered):
        # Negative values are drawn on the zero line so nothing leaves the plot.
        return [f"{x(r['h']):.1f},{110 - max(r[key], 0) / ymax * 100:.1f}" for r in ordered]

    def band(low, high):
        return " ".join(points(high, rows) + points(low, rows[::-1]))

    return {
        "band90": band("q05", "q95"),
        "band50": band("q25", "q75"),
        "line": " ".join(points("q50", rows)),
        "ymax": ymax,
        "ticks": [
            (round(x(r["h"])), " ".join(r["valid_new_york"].split()[-2:]))
            for r in rows[::4]
        ],
    }


def _card(name, rows, target, ymax, stale):
    peak = max(rows, key=lambda row: row["q50"])
    return {
        "name": name,
        "now": round(rows[0]["q50"]),
        "peak": round(peak["q50"]),
        "peak_at": peak["valid_new_york"],
        "low": round(peak["q25"]),
        "high": round(peak["q75"]),
        "alert": _alert(rows, stale),
        "monitor_hours": target.get("hours_with_a_monitor"),
        "newest_hours_ago": target.get("newest_value_hours_ago"),
        "svg": _chart(rows, ymax),
    }


def page_context(readings: dict | None, now: datetime) -> dict:
    """Template context for /metlife/ from a stored (cleaned) forecast, or None."""
    if readings is None:
        return {"available": False}
    rows = readings["forecast"]
    age = age_hours(readings["issue_time"], now)
    stale = age > STALE_HOURS
    # One scale for all four charts, so the cards compare.
    ymax = max(20, math.ceil(max(row["q95"] for row in rows) / 5) * 5)
    city = readings["city"]
    return {
        "available": True,
        "issued_new_york": rows[0]["valid_new_york"],     # h 0 is the issue hour
        "age_text": _age_text(age),
        "stale": stale,
        "window_passed": age > WINDOW_HOURS,
        "cards": [
            _card(place, [row for row in rows if row["station"] == place],
                  readings["targets"].get(place, {}), ymax, stale)
            for place in readings["places"]
        ],
        "chance30": [(w, round(city[f"p30_within{w}"] * 100)) for w in (3, 6, 12)],
        "chance60": [(w, round(city[f"p60_within{w}"] * 100)) for w in (3, 6, 12)],
        "notes": readings["notes"],
        "details": {key: readings[key]
                    for key in ("model", "created", "problems_while_reading")},
    }
