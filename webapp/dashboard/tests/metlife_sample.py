"""Fixture builder: a valid forecast shaped like the VM's forecast.json."""

from datetime import datetime, timedelta, timezone

PLACES = (
    "Jersey City",
    "Union City (MetLife cell)",
    "Upper Manhattan + South Bronx",
    "Paterson",
)


def _row(station, place_index, issued, h):
    valid = issued + timedelta(hours=h)
    new_york = valid - timedelta(hours=5)  # EST
    q50 = round(3.8298 + 0.4 * place_index + 0.25 * h, 4)
    return {
        "station": station,
        "h": h,
        "valid_utc": valid.strftime("%Y-%m-%dT%H:00Z"),
        "valid_new_york": new_york.strftime("%a %d %b %I %p"),
        "q05": round(q50 - 3.6, 4),
        "q25": round(q50 - 1.8, 4),
        "q50": q50,
        "q75": round(q50 + 2.3, 4),
        "q95": round(q50 + 7.5, 4),
        "p30": 0.0017,
        "p60": 0.0005,
        "call30": False,
        "call60": False,
    }


def sample_forecast(issue_time="2026-12-21T22:00Z", **overrides):
    """Return a fresh, valid forecast dict; keyword args replace top-level keys."""
    issued = datetime.strptime(issue_time, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
    data = {
        "issue_time": issue_time,
        "created": "2026-12-21 23:14 UTC",
        "test": False,
        "model": "tl_final, mean of 3 members, calibrated",
        "device": "cpu",
        "model_seconds": 12.3,
        "inputs": {"airnow": "19 monitors"},
        "targets": {
            place: {"hours_with_a_monitor": 22, "newest_value_hours_ago": 2}
            for place in PLACES
        },
        "notes": ["first note", "second note"],
        "problems_while_reading": ["note: 1 AirNow monitors are newer than the training data"],
        "city": {
            "p30_within3": 0.0119,
            "p30_within6": 0.0223,
            "p30_within12": 0.0294,
            "p60_within3": 0.0027,
            "p60_within6": 0.0065,
            "p60_within12": 0.0065,
        },
        "forecast": [
            _row(place, index, issued, h)
            for index, place in enumerate(PLACES)
            for h in range(13)
        ],
    }
    data.update(overrides)
    return data
